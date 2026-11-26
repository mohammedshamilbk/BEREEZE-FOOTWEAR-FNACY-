# central_server/tests/test_sync_and_server.py
"""
End-to-End Integration Tests:
  1. Safe SQLite sync migration + initial upload queueing
  2. Offline POS writes -> outbox accumulation -> backoff -> online sync
  3. Idempotent sync push (re-sending same batch never duplicates bills or stock deltas)
  4. Last-Write-Wins conflict resolution & delta stock math + central->branch pull
  5. RBAC, branch staff isolation, CSRF protection, login rate limiting, device revocation
  6. Dashboard summary, global search, pagination, Excel & PDF exports
"""

from __future__ import annotations

import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

import openpyxl

from central_server.app import create_app
from central_server.config import _normalize_db_url
from central_server.app.extensions import db
from central_server.app.models import Bill, Branch, Item, Role, User
from central_server.app.security import hash_password, login_rate_limiter
from pos_billing.database import connection as pos_conn
from pos_billing.database import dao, db_init
from pos_billing.database.models import Bill as LocalBill, BillItem as LocalBillItem, Customer as LocalCustomer, Expense as LocalExpense, ItemMaster as LocalItem
from pos_billing.sync_client.client import SyncClientError
from pos_billing.sync_client.config import SyncConfig
from pos_billing.sync_client.worker import SyncWorker


class _SyncClientAdapter:
    """Routes SyncClient HTTP calls through Flask's test_client (or simulates offline)."""

    def __init__(self, flask_client, api_key: str, branch_code: str, online: bool = True):
        self.flask_client = flask_client
        self.api_key = api_key
        self.branch_code = branch_code
        self.online = online

    def _headers(self):
        return {"X-API-Key": self.api_key, "X-Branch-Code": self.branch_code}

    def push_batch(self, events):
        if not self.online:
            raise SyncClientError("Simulated offline network disconnect")
        resp = self.flask_client.post(
            "/api/sync/push",
            headers=self._headers(),
            json={"branch_code": self.branch_code, "events": events},
        )
        if resp.status_code >= 400:
            raise SyncClientError(f"HTTP {resp.status_code}: {resp.get_data(as_text=True)}")
        return resp.get_json()

    def pull_changes(self, since: str = ""):
        if not self.online:
            raise SyncClientError("Simulated offline network disconnect")
        qs = f"?since={since}" if since else ""
        resp = self.flask_client.get(f"/api/sync/pull{qs}", headers=self._headers())
        if resp.status_code >= 400:
            raise SyncClientError(f"HTTP {resp.status_code}: {resp.get_data(as_text=True)}")
        return resp.get_json()


class TestMultiBranchSyncAndServer(unittest.TestCase):
    def setUp(self):
        login_rate_limiter._failures.clear()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.local_db_path = Path(self.tmpdir.name) / "branch_pos.sqlite"

        # Point local POS connection to isolated temporary SQLite DB
        self._orig_sqlite_path = pos_conn._SQLITE_PATH
        self._orig_mysql_avail = pos_conn._mysql_available
        pos_conn._SQLITE_PATH = self.local_db_path
        pos_conn._mysql_available = False

        # Initialize isolated local SQLite DB (runs existing schema + safe sync migration)
        db_init.initialize_database()

        # Spin up isolated in-memory central Flask server
        self.app = create_app("testing", auto_seed=True)
        self.client = self.app.test_client()

        with self.app.app_context():
            self.branch1 = Branch.query.filter_by(code="BR-001").first()
            self.branch2 = Branch(code="BR-002", name="Second Shop", is_active=True)
            db.session.add(self.branch2)
            db.session.flush()

            staff_role = Role.query.filter_by(name="MANAGER").first()
            self.staff_user = User(
                username="br1_manager",
                password_hash=hash_password("StaffPass!123"),
                full_name="Branch 1 Manager",
                role_id=staff_role.id,
                branch_id=self.branch1.id,
                is_active=True,
            )
            db.session.add(self.staff_user)
            db.session.commit()
            self.branch1_id = self.branch1.id
            self.branch2_id = self.branch2.id

        # Admin logs in via test client to issue a Device API Key for BR-001
        login_resp = self.client.post(
            "/api/auth/login",
            json={"username": "admin", "password": self.app.config["INITIAL_ADMIN_PASSWORD"]},
        )
        self.assertEqual(login_resp.status_code, 200)
        login_data = login_resp.get_json()
        self.admin_jwt = login_data["access_token"]
        self.admin_csrf = login_data["csrf_token"]

        dev_resp = self.client.post(
            "/api/devices",
            headers={"X-CSRF-Token": self.admin_csrf},
            json={"branch_id": self.branch1_id, "device_name": "Shop1-Counter1"},
        )
        self.assertEqual(dev_resp.status_code, 201)
        dev_json = dev_resp.get_json()
        self.api_key = dev_json["api_key"]
        self.device_id = dev_json["device"]["id"]

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        pos_conn._SQLITE_PATH = self._orig_sqlite_path
        pos_conn._mysql_available = self._orig_mysql_avail
        self.tmpdir.cleanup()

    def test_01_safe_migration_columns_and_offline_to_online_sync(self):
        # Verify migration added extra sync columns & kept existing seeded items
        conn = sqlite3.connect(str(self.local_db_path))
        cols = {r[1] for r in conn.execute("PRAGMA table_info(bill)").fetchall()}
        self.assertTrue({"uuid", "updated_at", "synced", "branch_id", "is_deleted"}.issubset(cols))
        seeded_items = dao.get_all_items()
        self.assertGreaterEqual(len(seeded_items), 5)
        conn.close()

        # 1. OFFLINE PHASE: simulate unreachable central server
        adapter = _SyncClientAdapter(self.client, self.api_key, "BR-001", online=False)
        cfg = SyncConfig(
            enabled=True,
            central_url="http://central.local",
            branch_code="BR-001",
            api_key=self.api_key,
            base_backoff_seconds=2,
        )
        worker = SyncWorker(config=cfg, client_factory=lambda _c: adapter)

        # Create a new item, customer, sale bill + stock deduction, and expense while offline
        new_item = LocalItem(
            item_code="SLIP-900",
            item_name="Bereeze Comfort Slipper",
            category="Casual",
            manufacturer="Bereeze",
            purchase_price=300.0,
            selling_price=699.0,
            barcode="8909990009001",
            size="9",
            color="Tan",
            material="EVA",
            stock_quantity=20,
        )
        self.assertTrue(dao.save_item(new_item))

        cust = LocalCustomer(
            customer_code="CUST900",
            customer_name="Kiran Nair",
            phone="9895001122",
            email="kiran@example.com",
            city="Kasaragod",
        )
        self.assertTrue(dao.save_customer(cust))

        # Sell 3 units -> local stock becomes 17, delta = -3
        self.assertTrue(dao.update_stock(new_item.item_id, 17))

        bill = LocalBill(
            bill_number="INV-20261127-9001",
            bill_type="SALES",
            customer_id=cust.customer_id,
            customer_name=cust.customer_name,
            customer_phone=cust.phone,
            user_id=1,
            subtotal=2097.0,
            total_discount=97.0,
            total_amount=2000.0,
            paid_amount=2000.0,
            payment_mode="UPI",
            status="COMPLETED",
        )
        bill.add_bill_item(
            LocalBillItem(
                item_id=new_item.item_id,
                item_code=new_item.item_code,
                item_name=new_item.item_name,
                quantity=3,
                unit_price=699.0,
            )
        )
        self.assertTrue(dao.save_bill(bill))

        exp = LocalExpense(category="Tea / Snacks / Food", description="Staff tea", amount=120.0, payment_mode="CASH", user_id=1)
        dao.save_expense(exp)

        # Attempt sync while offline -> must record OFFLINE + exponential backoff
        snap_off = worker.run_once()
        self.assertEqual(snap_off.state, "OFFLINE")
        self.assertGreater(snap_off.pending_count, 0)

        # Clear next_retry_at so online recovery runs immediately without waiting 2s
        c = sqlite3.connect(str(self.local_db_path))
        retry_set = c.execute("SELECT next_retry_at FROM sync_outbox LIMIT 1").fetchone()[0]
        self.assertIsNotNone(retry_set)
        c.execute("UPDATE sync_outbox SET next_retry_at = NULL")
        c.commit()
        c.close()

        # 2. ONLINE RECOVERY: reconnect and flush outbox + pull master changes
        adapter.online = True
        snap_on = worker.run_once()
        self.assertEqual(snap_on.state, "ONLINE")
        self.assertEqual(snap_on.pending_count, 0)

        # Verify central DB received initial upload + offline transactions accurately
        with self.app.app_context():
            c_bill = Bill.query.filter_by(bill_number="INV-20261127-9001").first()
            self.assertIsNotNone(c_bill)
            self.assertEqual(c_bill.total_amount, 2000.0)
            self.assertEqual(len(c_bill.items), 1)
            self.assertEqual(c_bill.items[0].quantity, 3)

            c_item = Item.query.filter_by(item_code="SLIP-900").first()
            self.assertIsNotNone(c_item)
            self.assertEqual(c_item.stock_quantity, 17)  # 20 initial - 3 delta!

    def test_02_idempotent_push_and_lww_and_pull(self):
        # Push a batch with an item + stock delta TWICE with the same event_uuid
        item_uuid = "11111111-1111-4111-8111-111111111111"
        bill_uuid = "22222222-2222-4222-8222-222222222222"
        batch_payload = {
            "branch_code": "BR-001",
            "events": [
                {
                    "event_uuid": "evt-item-001",
                    "entity_type": "item_master",
                    "record_uuid": item_uuid,
                    "operation": "UPSERT",
                    "updated_at": "2026-11-27T01:00:00Z",
                    "data": {
                        "uuid": item_uuid,
                        "itemCode": "IDEM-10",
                        "itemName": "Idempotent Sneaker",
                        "category": "Sports",
                        "purchasePrice": 1000,
                        "sellingPrice": 2000,
                        "initial_stock": 50,
                        "updated_at": "2026-11-27T01:00:00Z",
                    },
                },
                {
                    "event_uuid": "evt-delta-001",
                    "entity_type": "item_stock_delta",
                    "record_uuid": item_uuid,
                    "operation": "STOCK_DELTA",
                    "stock_delta": -4,
                    "updated_at": "2026-11-27T01:05:00Z",
                    "data": {"uuid": item_uuid, "item_code": "IDEM-10", "stock_delta": -4},
                },
                {
                    "event_uuid": "evt-bill-001",
                    "entity_type": "bill",
                    "record_uuid": bill_uuid,
                    "operation": "UPSERT",
                    "updated_at": "2026-11-27T01:05:00Z",
                    "data": {
                        "uuid": bill_uuid,
                        "billNumber": "INV-IDEM-1",
                        "billDate": "2026-11-27 01:05:00",
                        "customerName": "Walk-In",
                        "subtotal": 8000,
                        "totalAmount": 8000,
                        "paidAmount": 8000,
                        "paymentMode": "CASH",
                        "status": "COMPLETED",
                        "items": [
                            {
                                "uuid": "33333333-3333-4333-8333-333333333333",
                                "item_uuid": item_uuid,
                                "itemCode": "IDEM-10",
                                "itemName": "Idempotent Sneaker",
                                "quantity": 4,
                                "unitPrice": 2000,
                                "discount": 0,
                                "totalAmount": 8000,
                            }
                        ],
                    },
                },
            ],
        }
        r1 = self.client.post("/api/sync/push", headers={"X-API-Key": self.api_key}, json=batch_payload)
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.get_json()["applied"], 3)

        # Re-send EXACT same batch (simulating network timeout retry)
        r2 = self.client.post("/api/sync/push", headers={"X-API-Key": self.api_key}, json=batch_payload)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.get_json()["applied"], 0)
        self.assertEqual(r2.get_json()["duplicates"], 3)

        with self.app.app_context():
            self.assertEqual(Bill.query.filter_by(bill_number="INV-IDEM-1").count(), 1)
            it = Item.query.filter_by(uuid=item_uuid).first()
            self.assertEqual(it.stock_quantity, 46)  # 50 - 4 once, NOT 42!

        # Test LWW: send stale older timestamp for item name -> should NOT overwrite newer name
        r_new = self.client.post(
            "/api/sync/push",
            headers={"X-API-Key": self.api_key},
            json={
                "events": [
                    {
                        "event_uuid": "evt-item-newer",
                        "entity_type": "item_master",
                        "record_uuid": item_uuid,
                        "operation": "UPSERT",
                        "updated_at": "2026-11-27T02:00:00Z",
                        "data": {
                            "uuid": item_uuid,
                            "itemCode": "IDEM-10",
                            "itemName": "Updated Sneaker Pro",
                            "sellingPrice": 2499,
                            "updated_at": "2026-11-27T02:00:00Z",
                        },
                    }
                ]
            },
        )
        self.assertEqual(r_new.status_code, 200)

        r_stale = self.client.post(
            "/api/sync/push",
            headers={"X-API-Key": self.api_key},
            json={
                "events": [
                    {
                        "event_uuid": "evt-item-stale",
                        "entity_type": "item_master",
                        "record_uuid": item_uuid,
                        "operation": "UPSERT",
                        "updated_at": "2026-11-27T01:30:00Z",
                        "data": {
                            "uuid": item_uuid,
                            "itemCode": "IDEM-10",
                            "itemName": "Old Stale Name",
                            "sellingPrice": 1500,
                            "updated_at": "2026-11-27T01:30:00Z",
                        },
                    }
                ]
            },
        )
        self.assertEqual(r_stale.status_code, 200)
        with self.app.app_context():
            it = Item.query.filter_by(uuid=item_uuid).first()
            self.assertEqual(it.item_name, "Updated Sneaker Pro")
            self.assertEqual(it.selling_price, 2499.0)
            self.assertEqual(it.stock_quantity, 46)  # Upsert did NOT overwrite stock!

        # Test Pull endpoint returns updated item
        pull = self.client.get("/api/sync/pull?since=2026-11-27T00:00:00Z", headers={"X-API-Key": self.api_key})
        self.assertEqual(pull.status_code, 200)
        pulled_items = pull.get_json()["changes"]["items"]
        self.assertTrue(any(x["uuid"] == item_uuid and x["item_name"] == "Updated Sneaker Pro" for x in pulled_items))

    def test_03_security_rbac_csrf_ratelimit_revocation_and_exports(self):
        # Seed bills in both Branch 1 and Branch 2
        with self.app.app_context():
            b1 = Bill(branch_id=self.branch1_id, bill_number="BR1-001", customer_name="Alice", total_amount=1500, status="COMPLETED")
            b2 = Bill(branch_id=self.branch2_id, bill_number="BR2-001", customer_name="Bob", total_amount=2500, status="COMPLETED")
            db.session.add_all([b1, b2])
            db.session.commit()

        # 1. CSRF check on session cookie mutation without X-CSRF-Token -> 403
        no_csrf = self.client.post("/api/branches", json={"code": "BR-999", "name": "No CSRF"})
        self.assertEqual(no_csrf.status_code, 403)

        # 2. Branch staff login & strict branch isolation
        staff_client = self.app.test_client()
        s_login = staff_client.post("/api/auth/login", json={"username": "br1_manager", "password": "StaffPass!123"})
        self.assertEqual(s_login.status_code, 200)
        s_jwt = s_login.get_json()["access_token"]

        # Staff tries to access admin endpoints -> 403
        self.assertEqual(staff_client.get("/api/users").status_code, 403)
        self.assertEqual(staff_client.get("/api/devices").status_code, 403)
        # Staff tries to query Branch 2 bills -> 403
        self.assertEqual(staff_client.get(f"/api/bills?branch_id={self.branch2_id}").status_code, 403)
        # Staff queries own bills -> sees only BR1-001
        own_bills = staff_client.get("/api/bills").get_json()["items"]
        self.assertEqual([b["bill_number"] for b in own_bills], ["BR1-001"])

        # Admin sees BOTH branches & search works
        all_bills = self.client.get("/api/bills", headers={"Authorization": f"Bearer {self.admin_jwt}"}).get_json()["items"]
        self.assertEqual(len(all_bills), 2)
        search_bob = self.client.get("/api/bills?q=Bob").get_json()["items"]
        self.assertEqual(len(search_bob), 1)
        self.assertEqual(search_bob[0]["bill_number"], "BR2-001")

        # 3. Web dashboard HTML, analytics endpoints, summary + Excel & PDF export
        html_resp = self.client.get("/")
        self.assertEqual(html_resp.status_code, 200)
        self.assertIn(b"Bereeze Central POS", html_resp.data)

        for ep in ("/api/sales", "/api/stock", "/api/customers", "/api/expenses", "/api/activity-logs", "/api/sync-logs"):
            self.assertEqual(self.client.get(ep).status_code, 200)

        summary = self.client.get("/api/dashboard/summary").get_json()
        self.assertIn("kpis", summary)
        self.assertEqual(len(summary["branch_totals"]), 2)

        xlsx_resp = self.client.get("/api/export/excel")
        self.assertEqual(xlsx_resp.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.data))
        self.assertIn("Bills", wb.sheetnames)

        pdf_resp = self.client.get("/api/export/pdf")
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.data.startswith(b"%PDF-"))

        # Logout check
        logout_resp = staff_client.post("/api/auth/logout", headers={"X-CSRF-Token": s_login.get_json()["csrf_token"]})
        self.assertEqual(logout_resp.status_code, 200)
        self.assertEqual(staff_client.get("/api/bills").status_code, 401)

        # 4. Device API key revocation blocks subsequent sync push
        rev = self.client.post(f"/api/devices/{self.device_id}/revoke", headers={"X-CSRF-Token": self.admin_csrf})
        self.assertEqual(rev.status_code, 200)
        revoked_push = self.client.post("/api/sync/push", headers={"X-API-Key": self.api_key}, json={"events": []})
        self.assertEqual(revoked_push.status_code, 401)

        # 5. Rate-limited login after 5 failures -> 429
        rl_client = self.app.test_client()
        for _ in range(5):
            r = rl_client.post("/api/auth/login", json={"username": "br1_manager", "password": "wrong"})
            self.assertEqual(r.status_code, 401)
        blocked = rl_client.post("/api/auth/login", json={"username": "br1_manager", "password": "StaffPass!123"})
        self.assertEqual(blocked.status_code, 429)

    def test_04_deployment_url_normalization_and_healthcheck(self):
        self.assertEqual(
            _normalize_db_url("postgres://u:p@h:5432/db"),
            "postgresql+psycopg2://u:p@h:5432/db",
        )
        self.assertEqual(
            _normalize_db_url("postgresql://u:p@h:5432/db"),
            "postgresql+psycopg2://u:p@h:5432/db",
        )
        self.assertEqual(
            _normalize_db_url("postgresql+psycopg2://u:p@h:5432/db"),
            "postgresql+psycopg2://u:p@h:5432/db",
        )
        self.assertEqual(
            _normalize_db_url("sqlite:///tmp/test.sqlite"),
            "sqlite:///tmp/test.sqlite",
        )

        # Health probe on /api/health must succeed over internal HTTP even with FORCE_HTTPS=True
        prev_force = self.app.config.get("FORCE_HTTPS")
        self.app.config["FORCE_HTTPS"] = True
        try:
            self.assertEqual(self.client.get("/api/health").status_code, 200)
            self.assertEqual(self.client.get("/api/bills").status_code, 400)
        finally:
            self.app.config["FORCE_HTTPS"] = prev_force


if __name__ == "__main__":
    unittest.main()
