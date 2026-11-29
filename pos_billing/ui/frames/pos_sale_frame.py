# ============================================================
# pos_billing/ui/frames/pos_sale_frame.py  (POSSaleFrame.java → Python)
# ============================================================
"""POS Sale screen – main billing / invoice creation panel."""

from __future__ import annotations

import logging
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk
from typing import Callable, List, Optional

from ...database import dao
from ...database.models import Bill, BillItem, User
from ...payment.payment_method import PaymentProcessor
from ...utils import save_draft_cart, load_draft_cart, clear_draft_cart
from ..constants import (
    APP_BACKGROUND, BORDER_COLOR, DANGER_COLOR, DARK_COLOR,
    HEADING_FONT, LIGHT_BG, NORMAL_FONT, PRIMARY_COLOR, SMALL_FONT,
)
from ..widgets import (
    create_button, create_danger_button, create_entry, create_label,
    create_success_button, create_table, create_warning_button,
)

logger = logging.getLogger(__name__)


def _parse_discount_value(disc_str: str, base_amount: float) -> float:
    """Parse discount input string like '50' (₹50) or '10%' (10% of base_amount)."""
    s = disc_str.strip()
    if not s:
        return 0.0
    try:
        if s.endswith("%"):
            pct = float(s[:-1].strip())
            return max(0.0, (pct / 100.0) * base_amount)
        else:
            amt = float(s)
            return max(0.0, amt)
    except ValueError:
        return 0.0


class POSSaleFrame(tk.Frame):
    """POS Sale panel – mirrors Java POSSaleFrame."""

    def __init__(self, parent: tk.Widget, user: User) -> None:
        super().__init__(parent, bg=APP_BACKGROUND)
        self.user = user
        self._current_bill: Bill | None = None
        self._bill_counter = 1001
        self._build()
        self._new_bill()

    # ── UI construction ────────────────────────────────────────────────────
    def _build(self) -> None:
        # Title
        tk.Label(
            self, text="🛒  POS Sale",
            font=HEADING_FONT, bg=APP_BACKGROUND, fg=DARK_COLOR,
        ).pack(anchor=tk.W, padx=16, pady=(12, 6))

        # Main body: left (form) + right (bill)
        body = tk.Frame(self, bg=APP_BACKGROUND)
        body.pack(fill=tk.BOTH, expand=True, padx=10)

        self._build_left(body)
        self._build_right(body)

    def _build_left(self, parent: tk.Widget) -> None:
        left = tk.Frame(parent, bg=APP_BACKGROUND)
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=False, padx=4)

        # ── Bill info ──────────────────────────────────────────────────────
        info = tk.LabelFrame(left, text=" Bill Info ", font=SMALL_FONT,
                             bg=APP_BACKGROUND, fg=PRIMARY_COLOR)
        info.pack(fill=tk.X, pady=4)

        self._bill_no_var = tk.StringVar()
        self._customer_var = tk.StringVar()

        r = 0
        for lbl, var in [("Bill No:", self._bill_no_var), ("Customer:", self._customer_var)]:
            create_label(info, lbl).grid(row=r, column=0, sticky=tk.W, padx=6, pady=3)
            tk.Entry(info, textvariable=var, font=NORMAL_FONT, width=22,
                     state="readonly").grid(row=r, column=1, padx=6, pady=3)
            r += 1

        # Customer search
        create_label(info, "Search Customer (Phone):").grid(
            row=r, column=0, sticky=tk.W, padx=6, pady=3
        )
        self._cust_search = create_entry(info, width=22)
        self._cust_search.grid(row=r, column=1, padx=6, pady=3)
        self._cust_search.bind("<Return>", lambda _: self._search_customer())
        r += 1
        cust_btn_box = tk.Frame(info, bg=APP_BACKGROUND)
        cust_btn_box.grid(row=r, column=1, sticky=tk.W, padx=6, pady=3)
        create_button(cust_btn_box, "Find", command=self._search_customer).pack(side=tk.LEFT, padx=(0, 4))
        create_button(cust_btn_box, "📜 Prev Bills", command=self._show_customer_previous_bills).pack(side=tk.LEFT)

        # ── Add item ──────────────────────────────────────────────────────
        item_box = tk.LabelFrame(left, text=" Add Item ", font=SMALL_FONT,
                                  bg=APP_BACKGROUND, fg=PRIMARY_COLOR)
        item_box.pack(fill=tk.X, pady=6)

        self._item_code_var = tk.StringVar()
        self._qty_var = tk.StringVar(value="1")

        create_label(item_box, "Item Code / Barcode:").grid(
            row=0, column=0, sticky=tk.W, padx=6, pady=3
        )
        self._item_entry = create_entry(item_box, width=22)
        self._item_entry.grid(row=0, column=1, padx=6, pady=3)
        self._item_entry.bind("<Return>", lambda _: self._add_item())
        self._item_entry.bind("<KeyRelease>", lambda e: self._preview_item_cost())

        self._preview_lbl = create_label(item_box, "📷 Ready for Barcode Scanner Machine or Manual Entry", font=SMALL_FONT)
        self._preview_lbl.grid(row=1, column=0, columnspan=2, sticky=tk.W, padx=6, pady=2)
        self.after(150, lambda: self._item_entry.focus_set())

        # Quantity & Item Discount in same row
        q_frame = tk.Frame(item_box, bg=APP_BACKGROUND)
        q_frame.grid(row=2, column=0, columnspan=2, sticky=tk.W, padx=6, pady=3)

        create_label(q_frame, "Qty:").pack(side=tk.LEFT, padx=(0, 2))
        self._qty_entry = create_entry(q_frame, width=6)
        self._qty_entry.insert(0, "1")
        self._qty_entry.pack(side=tk.LEFT, padx=(0, 10))
        self._qty_entry.bind("<Return>", lambda _: self._add_item())

        create_label(q_frame, "Item Disc (₹ / %):").pack(side=tk.LEFT, padx=(0, 2))
        self._item_disc_entry = create_entry(q_frame, width=8)
        self._item_disc_entry.insert(0, "0")
        self._item_disc_entry.pack(side=tk.LEFT)
        self._item_disc_entry.bind("<Return>", lambda _: self._add_item())

        btn_add_box = tk.Frame(item_box, bg=APP_BACKGROUND)
        btn_add_box.grid(row=3, column=0, columnspan=2, sticky=tk.W, padx=6, pady=4)

        create_success_button(btn_add_box, "Add Item ➕", command=self._add_item).pack(side=tk.LEFT, padx=(0, 4))
        create_warning_button(btn_add_box, "📦 Old Stock / Direct Item", command=self._open_add_custom_item).pack(side=tk.LEFT)

        # ── Payment & actions ─────────────────────────────────────────────
        pay_box = tk.LabelFrame(left, text=" Payment & Bill Discount ", font=SMALL_FONT,
                                 bg=APP_BACKGROUND, fg=PRIMARY_COLOR)
        pay_box.pack(fill=tk.X, pady=4)

        pay_methods = ["CASH", "UPI", "CARD", "SPLIT (CASH + UPI)", "SPLIT (CASH + CARD)", "ONLINE", "CHEQUE"]
        self._pay_method = tk.StringVar(value="CASH")
        create_label(pay_box, "Method:").grid(row=0, column=0, sticky=tk.W, padx=6, pady=2)
        self._method_combo = ttk.Combobox(pay_box, textvariable=self._pay_method,
                                          values=pay_methods, width=19,
                                          state="readonly")
        self._method_combo.grid(row=0, column=1, padx=6, pady=2)
        self._method_combo.bind("<<ComboboxSelected>>", lambda e: self._on_method_change())

        create_label(pay_box, "Bill Disc (₹ / %):").grid(row=1, column=0, sticky=tk.W, padx=6, pady=2)
        self._bill_disc_entry = create_entry(pay_box, width=19)
        self._bill_disc_entry.insert(0, "0")
        self._bill_disc_entry.grid(row=1, column=1, padx=6, pady=2)
        self._bill_disc_entry.bind("<KeyRelease>", lambda e: self._refresh_table())

        # Payment input containers (single vs split/dual)
        self._pay_inputs_container = tk.Frame(pay_box, bg=APP_BACKGROUND)
        self._pay_inputs_container.grid(row=2, column=0, columnspan=2, sticky=tk.EW, padx=4, pady=2)

        # 1. Single payment frame
        self._single_pay_frame = tk.Frame(self._pay_inputs_container, bg=APP_BACKGROUND)
        self._paid_var = tk.StringVar(value="0")
        create_label(self._single_pay_frame, "Amount Paid (₹):").pack(side=tk.LEFT, padx=(2, 6))
        self._paid_entry = create_entry(self._single_pay_frame, width=15, textvariable=self._paid_var)
        self._paid_entry.pack(side=tk.RIGHT, padx=(0, 2))
        self._paid_entry.bind("<KeyRelease>", lambda e: self._update_balance())
        self._single_pay_frame.pack(fill=tk.X)

        # 2. Split / Dual payment frame
        self._split_pay_frame = tk.Frame(self._pay_inputs_container, bg=APP_BACKGROUND)
        self._split_cash_var = tk.StringVar(value="0.00")
        self._split_other_var = tk.StringVar(value="0.00")
        self._updating_split = False

        row_c = tk.Frame(self._split_pay_frame, bg=APP_BACKGROUND)
        row_c.pack(fill=tk.X, pady=1)
        create_label(row_c, "💵 Cash Paid (₹):").pack(side=tk.LEFT, padx=(2, 6))
        self._split_cash_entry = create_entry(row_c, width=14, textvariable=self._split_cash_var)
        self._split_cash_entry.pack(side=tk.RIGHT, padx=(0, 2))
        self._split_cash_entry.bind("<KeyRelease>", self._on_split_cash_change)

        row_o = tk.Frame(self._split_pay_frame, bg=APP_BACKGROUND)
        row_o.pack(fill=tk.X, pady=1)
        self._split_other_lbl = create_label(row_o, "📱 UPI / GPay (₹):")
        self._split_other_lbl.pack(side=tk.LEFT, padx=(2, 6))
        self._split_other_entry = create_entry(row_o, width=14, textvariable=self._split_other_var)
        self._split_other_entry.pack(side=tk.RIGHT, padx=(0, 2))
        self._split_other_entry.bind("<KeyRelease>", self._on_split_other_change)

        row_t = tk.Frame(self._split_pay_frame, bg=APP_BACKGROUND)
        row_t.pack(fill=tk.X, pady=1)
        create_label(row_t, "Total Dual Paid:").pack(side=tk.LEFT, padx=(2, 6))
        self._split_total_lbl = tk.Label(row_t, text="₹ 0.00", font=("Segoe UI", 9, "bold"),
                                         fg=PRIMARY_COLOR, bg=APP_BACKGROUND)
        self._split_total_lbl.pack(side=tk.RIGHT, padx=(0, 2))

        btn_box = tk.Frame(pay_box, bg=APP_BACKGROUND)
        btn_box.grid(row=3, column=0, columnspan=2, pady=(6, 4), sticky=tk.EW)

        # Row 1: Primary actions (Complete, UPI QR, New Bill)
        r1 = tk.Frame(btn_box, bg=APP_BACKGROUND)
        r1.pack(fill=tk.X, pady=(0, 3))
        create_success_button(r1, "✅ Complete Bill",
                              command=self._complete_bill).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        create_button(r1, "📱 Show UPI QR",
                      command=self._show_upi_qr).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        create_warning_button(r1, "🔄 New Bill",
                              command=self._new_bill).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)

        # Row 2: Secondary actions (Previous Bills, Printer, Clear)
        r2 = tk.Frame(btn_box, bg=APP_BACKGROUND)
        r2.pack(fill=tk.X)
        create_button(r2, "📜 Previous Bills",
                      command=self._show_previous_bills).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        create_button(r2, "⚙️ Printer",
                      command=self._open_printer_settings).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        create_danger_button(r2, "🗑 Clear",
                             command=self._clear_bill).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)

    def _build_right(self, parent: tk.Widget) -> None:
        right = tk.Frame(parent, bg=APP_BACKGROUND)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(8, 4))

        # Header row: Title + Queue Action Buttons
        hdr = tk.Frame(right, bg=APP_BACKGROUND)
        hdr.pack(fill=tk.X, pady=(4, 6))

        tk.Label(hdr, text="🧾 Bill Items Queue", font=("Segoe UI", 12, "bold"),
                 bg=APP_BACKGROUND, fg=DARK_COLOR).pack(side=tk.LEFT)

        create_danger_button(hdr, "🗑️ Remove",
                             command=self._remove_item).pack(side=tk.RIGHT, padx=(2, 0))
        create_button(hdr, "✏️ Edit",
                      command=self._edit_item).pack(side=tk.RIGHT, padx=2)
        self._held_btn = create_button(hdr, f"▶️ Held ({len(POSSaleFrame._HELD_BILLS)})",
                                      command=self._show_held_bills)
        self._held_btn.pack(side=tk.RIGHT, padx=2)
        create_warning_button(hdr, "⏸️ Hold",
                              command=self._hold_bill).pack(side=tk.RIGHT, padx=2)

        # Table container
        tbl_frame = tk.Frame(right, bg=APP_BACKGROUND)
        tbl_frame.pack(fill=tk.BOTH, expand=True)

        cols = [
            ("#",         32, "#"),
            ("code",      80, "Code"),
            ("name",     170, "Item Name"),
            ("qty",       45, "Qty"),
            ("cost",      70, "Cost (₹)"),
            ("price",     75, "Price (₹)"),
            ("disc",      60, "Disc"),
            ("total",     85, "Total (₹)"),
        ]
        self._bill_tree = create_table(tbl_frame, cols, height=10)
        self._bill_tree.column("name", stretch=True)
        self._bill_tree.column("total", stretch=True)
        self._bill_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._bill_tree.bind("<Double-1>", lambda e: self._edit_item())

        vsb = ttk.Scrollbar(tbl_frame, orient=tk.VERTICAL,
                            command=self._bill_tree.yview)
        self._bill_tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        # Checkout Summary Card (Compact 2x2 Layout)
        tot_card = tk.Frame(right, bg="#F8FAFC", bd=1, relief=tk.SOLID, padx=16, pady=10)
        tot_card.config(highlightbackground=BORDER_COLOR, highlightthickness=1, bd=0)
        tot_card.pack(fill=tk.X, pady=(6, 4))

        self._subtotal_var   = tk.StringVar(value="₹ 0.00")
        self._discount_var   = tk.StringVar(value="₹ 0.00")
        self._total_var      = tk.StringVar(value="₹ 0.00")
        self._balance_var    = tk.StringVar(value="₹ 0.00")

        # Row 1: Subtotal & Grand Total
        r1 = tk.Frame(tot_card, bg="#F8FAFC")
        r1.pack(fill=tk.X, pady=2)

        f_sub = tk.Frame(r1, bg="#F8FAFC")
        f_sub.pack(side=tk.LEFT)
        create_label(f_sub, "Subtotal:", font=NORMAL_FONT, bg="#F8FAFC", fg="#475569").pack(side=tk.LEFT)
        tk.Label(f_sub, textvariable=self._subtotal_var, font=("Segoe UI", 11, "bold"),
                 bg="#F8FAFC", fg=DARK_COLOR).pack(side=tk.LEFT, padx=6)

        f_tot = tk.Frame(r1, bg="#F8FAFC")
        f_tot.pack(side=tk.RIGHT)
        create_label(f_tot, "GRAND TOTAL:", font=("Segoe UI", 11, "bold"), bg="#F8FAFC", fg="#1E293B").pack(side=tk.LEFT)
        tk.Label(f_tot, textvariable=self._total_var, font=("Segoe UI", 16, "bold"),
                 bg="#F8FAFC", fg="#10B981").pack(side=tk.LEFT, padx=6)

        # Row 2: Discount & Balance
        r2 = tk.Frame(tot_card, bg="#F8FAFC")
        r2.pack(fill=tk.X, pady=2)

        f_disc = tk.Frame(r2, bg="#F8FAFC")
        f_disc.pack(side=tk.LEFT)
        create_label(f_disc, "Discount:", font=NORMAL_FONT, bg="#F8FAFC", fg="#475569").pack(side=tk.LEFT)
        tk.Label(f_disc, textvariable=self._discount_var, font=("Segoe UI", 11, "bold"),
                 bg="#F8FAFC", fg=DARK_COLOR).pack(side=tk.LEFT, padx=6)

        f_bal = tk.Frame(r2, bg="#F8FAFC")
        f_bal.pack(side=tk.RIGHT)
        create_label(f_bal, "Payment Status:", font=("Segoe UI", 10, "bold"), bg="#F8FAFC", fg="#475569").pack(side=tk.LEFT)
        tk.Label(f_bal, textvariable=self._balance_var, font=("Segoe UI", 13, "bold"),
                 bg="#F8FAFC", fg="#0284C7").pack(side=tk.LEFT, padx=6)

    # ── Business logic ─────────────────────────────────────────────────────
    def _new_bill(self) -> None:
        bill_no = f"INV-{datetime.now():%Y%m%d}-{self._bill_counter}"
        self._bill_counter += 1
        self._current_bill = Bill(
            bill_number=bill_no,
            bill_type="SALES",
            customer_id=0,
            customer_name="Walk-In Customer",
        )
        self._current_bill.user_id = self.user.user_id
        self._bill_no_var.set(bill_no)
        self._customer_var.set("Walk-In Customer")
        if hasattr(self, "_bill_disc_entry"):
            self._bill_disc_entry.delete(0, tk.END)
            self._bill_disc_entry.insert(0, "0")
        if hasattr(self, "_item_disc_entry"):
            self._item_disc_entry.delete(0, tk.END)
            self._item_disc_entry.insert(0, "0")

        # Auto-restore pending draft cart if available
        draft = load_draft_cart()
        if draft and isinstance(draft, dict) and draft.get("items"):
            for idict in draft.get("items", []):
                bi = BillItem(
                    bill_id=0,
                    item_id=idict.get("item_id", 0),
                    item_code=idict.get("item_code", "ITEM"),
                    item_name=idict.get("item_name", "Item"),
                    quantity=idict.get("quantity", 1),
                    unit_price=float(idict.get("unit_price", 0.0)),
                    discount=float(idict.get("discount", 0.0)),
                )
                bi.purchase_price = float(idict.get("purchase_price", 0.0))
                bi.calculate_amount()
                self._current_bill.bill_items.append(bi)
            if draft.get("customer_name"):
                self._customer_var.set(draft["customer_name"])

        self._refresh_table()

    def _clear_bill(self) -> None:
        clear_draft_cart()
        if self._current_bill:
            self._current_bill.bill_items.clear()
            if hasattr(self, "_bill_disc_entry"):
                self._bill_disc_entry.delete(0, tk.END)
                self._bill_disc_entry.insert(0, "0")
            if hasattr(self, "_item_disc_entry"):
                self._item_disc_entry.delete(0, tk.END)
                self._item_disc_entry.insert(0, "0")
            self._refresh_table()

    def _search_customer(self) -> None:
        phone = self._cust_search.get().strip()
        if not phone:
            messagebox.showwarning("Input", "Enter phone number to search.", parent=self)
            return
        cust = dao.search_customer_by_phone(phone)
        if cust:
            if self._current_bill:
                self._current_bill.customer_id = cust.customer_id
                self._current_bill.customer_name = cust.customer_name
                self._current_bill.customer_phone = cust.phone
            self._customer_var.set(str(cust))
        else:
            messagebox.showinfo("Not Found", f"No customer with phone {phone}.", parent=self)

    def _on_code_enter(self) -> None:
        self._preview_item_cost()
        self._qty_entry.focus_set()

    def _preview_item_cost(self) -> None:
        code = self._item_entry.get().strip()
        if not code:
            self._preview_lbl.config(
                text="💡 Type code/barcode to preview Cost & Stock",
                fg=DARK_COLOR
            )
            return
        item = dao.search_item_by_barcode(code) or dao.search_item_by_code(code)
        if item:
            self._preview_lbl.config(
                text=f"💰 Cost: ₹ {item.purchase_price:,.2f} | 🏷️ Price: ₹ {item.selling_price:,.2f} | Stock: {item.stock_quantity}",
                fg=PRIMARY_COLOR
            )
        else:
            self._preview_lbl.config(
                text=f"❌ Item '{code}' not found.",
                fg=DANGER_COLOR
            )

    def _add_item(self) -> None:
        code = self._item_entry.get().strip()
        qty_str = self._qty_entry.get().strip()
        disc_str = self._item_disc_entry.get().strip() if hasattr(self, "_item_disc_entry") else "0"

        if not code:
            messagebox.showwarning("Input Required", "Enter or scan item code / barcode.", parent=self)
            self._item_entry.focus_set()
            return

        try:
            qty = int(qty_str)
            if qty <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid", "Quantity must be a positive integer.", parent=self)
            self._item_entry.focus_set()
            return

        # Search by barcode first, then by item code (case-insensitive)
        item = dao.search_item_by_barcode(code) or dao.search_item_by_code(code)
        if not item:
            if messagebox.askyesno(
                "Item Not Found 📦",
                f"Item / Barcode '{code}' was not found in inventory master.\n\n"
                f"Would you like to add it directly as an Old Stock / Custom Item with custom cost and sale rate?",
                parent=self
            ):
                self._open_add_custom_item(preset_code=code)
            else:
                self._item_entry.focus_set()
            return

        # Check if item already exists in bill to increment quantity seamlessly
        existing_bi = None
        if self._current_bill:
            for bi in self._current_bill.bill_items:
                if bi.item_code.lower() == item.item_code.lower() or bi.item_id == item.item_id:
                    existing_bi = bi
                    break

        new_total_qty = (existing_bi.quantity + qty) if existing_bi else qty

        if item.stock_quantity < new_total_qty:
            messagebox.showwarning(
                "Stock Limit", f"Only {item.stock_quantity} units available in stock for '{item.item_name}'.", parent=self
            )
            self._item_entry.focus_set()
            return

        # Calculate item-level discount
        base_item_total = item.selling_price * qty
        disc_val = _parse_discount_value(disc_str, base_item_total)
        item_disc_per_unit = disc_val / qty

        if existing_bi:
            existing_bi.quantity += qty
            if disc_val > 0:
                existing_bi.discount = item_disc_per_unit
            existing_bi.calculate_amount()
        else:
            bill_item = BillItem(
                item_id=item.item_id,
                item_code=item.item_code,
                item_name=item.item_name,
                quantity=qty,
                unit_price=item.selling_price,
                discount=item_disc_per_unit,
            )
            bill_item.purchase_price = item.purchase_price
            if self._current_bill:
                self._current_bill.add_bill_item(bill_item)

        # Clear inputs and re-focus for rapid barcode scanning / manual entry
        self._item_entry.delete(0, tk.END)
        self._qty_entry.delete(0, tk.END)
        self._qty_entry.insert(0, "1")
        if hasattr(self, "_item_disc_entry"):
            self._item_disc_entry.delete(0, tk.END)
            self._item_disc_entry.insert(0, "0")
        self._preview_item_cost()
        self._refresh_table()
        self._item_entry.focus_set()

    def _open_add_custom_item(self, preset_code: str = "") -> None:
        """Open dialog to add an old stock / direct custom item to bill queue."""
        _AddCustomItemDialog(self, preset_code=preset_code, on_add=self._add_custom_bill_item)

    def _add_custom_bill_item(self, bill_item: BillItem) -> None:
        """Add a custom / old stock bill item directly to current bill queue."""
        if self._current_bill:
            self._current_bill.add_bill_item(bill_item)
        self._item_entry.delete(0, tk.END)
        self._qty_entry.delete(0, tk.END)
        self._qty_entry.insert(0, "1")
        if hasattr(self, "_item_disc_entry"):
            self._item_disc_entry.delete(0, tk.END)
            self._item_disc_entry.insert(0, "0")
        self._preview_item_cost()
        self._refresh_table()
        self._item_entry.focus_set()

    def _remove_item(self) -> None:
        selected = self._bill_tree.selection()
        if not selected or not self._current_bill:
            return
        idx = self._bill_tree.index(selected[0])
        self._current_bill.remove_bill_item(idx)
        self._refresh_table()

    _HELD_BILLS: List[dict] = []

    def _hold_bill(self) -> None:
        """Park/Hold current customer's bill without deleting items."""
        if not self._current_bill or not self._current_bill.bill_items:
            messagebox.showinfo("Empty Bill", "No items in current bill to hold.", parent=self)
            return

        held_time = datetime.now().strftime("%I:%M %p")
        held_id = f"HOLD-{len(POSSaleFrame._HELD_BILLS) + 1}"
        cust_name = self._current_bill.customer_name or "Walk-In Customer"

        held_data = {
            "id": held_id,
            "bill": self._current_bill,
            "customer_var": self._customer_var.get() if hasattr(self, "_customer_var") else "Walk-In Customer",
            "cust_search": self._cust_search.get() if hasattr(self, "_cust_search") else "",
            "bill_disc": self._bill_disc_entry.get() if hasattr(self, "_bill_disc_entry") else "0",
            "held_time": held_time,
            "items_count": len(self._current_bill.bill_items),
            "total_amount": self._current_bill.total_amount,
        }

        POSSaleFrame._HELD_BILLS.append(held_data)

        old_no = self._current_bill.bill_number
        self._new_bill()
        self._update_held_btn_label()

        messagebox.showinfo(
            "Bill Parked ⏸️",
            f"Bill {old_no} ({cust_name}) held successfully at {held_time}.\n"
            f"You can now serve the next customer!",
            parent=self
        )

    def _show_held_bills(self) -> None:
        """Open modal dialog to view and resume held bills."""
        if not POSSaleFrame._HELD_BILLS:
            messagebox.showinfo("No Held Bills", "There are currently no held or parked bills.", parent=self)
            return

        _HeldBillsDialog(self, on_resume=self._resume_held_bill, on_update=self._update_held_btn_label)

    def _resume_held_bill(self, held_data: dict) -> None:
        """Restore a held bill into the active cart."""
        if self._current_bill and self._current_bill.bill_items:
            ans = messagebox.askyesnocancel(
                "Active Bill Exists",
                "Current bill has items!\n\n"
                "• Click YES to park/hold current bill first, then resume.\n"
                "• Click NO to overwrite current bill.\n"
                "• Click CANCEL to stop.",
                parent=self
            )
            if ans is None:
                return
            if ans is True:
                self._hold_bill()

        self._current_bill = held_data["bill"]
        if hasattr(self, "_customer_var") and "customer_var" in held_data:
            self._customer_var.set(held_data["customer_var"])
        if hasattr(self, "_cust_search") and "cust_search" in held_data:
            self._cust_search.delete(0, tk.END)
            self._cust_search.insert(0, held_data["cust_search"])
        if hasattr(self, "_bill_disc_entry") and "bill_disc" in held_data:
            self._bill_disc_entry.delete(0, tk.END)
            self._bill_disc_entry.insert(0, held_data["bill_disc"])

        if held_data in POSSaleFrame._HELD_BILLS:
            POSSaleFrame._HELD_BILLS.remove(held_data)

        self._bill_no_var.set(self._current_bill.bill_number)
        self._refresh_table()
        self._update_held_btn_label()

    def _update_held_btn_label(self) -> None:
        cnt = len(POSSaleFrame._HELD_BILLS)
        if hasattr(self, "_held_btn"):
            self._held_btn.config(text=f"▶️ Held ({cnt})")

    def _show_previous_bills(self, initial_query: str = "") -> None:
        """Open interactive customer bills history and reprint manager."""
        _PreviousBillsDialog(self, initial_query=initial_query)

    def _show_customer_previous_bills(self) -> None:
        """Filter previous bills specifically for the current searched customer."""
        q = (self._cust_search.get() if hasattr(self, "_cust_search") else "").strip()
        if not q and hasattr(self, "_customer_var"):
            c_name = self._customer_var.get().strip()
            if c_name and c_name != "Walk-In Customer":
                q = c_name
        self._show_previous_bills(initial_query=q)

    def _edit_item(self) -> None:
        selected = self._bill_tree.selection()
        if not selected or not self._current_bill:
            messagebox.showinfo("Select Item", "Please select an item from the queue to edit.", parent=self)
            return
        idx = self._bill_tree.index(selected[0])
        if 0 <= idx < len(self._current_bill.bill_items):
            bi = self._current_bill.bill_items[idx]
            _EditCartItemDialog(self, bi, on_save=self._refresh_table)

    def _on_method_change(self) -> None:
        """Switch between standard single-payment mode and split/dual payment mode."""
        method = self._pay_method.get().upper()
        tot = self._current_bill.total_amount if self._current_bill else 0.0

        if "SPLIT" in method:
            self._single_pay_frame.pack_forget()
            self._split_pay_frame.pack(fill=tk.X, pady=2)
            if "CARD" in method:
                self._split_other_lbl.config(text="💳 Card Paid (₹):")
            else:
                self._split_other_lbl.config(text="📱 UPI / GPay (₹):")

            # Default split: 50% Cash, 50% UPI/Card
            half = round(tot / 2.0, 2)
            self._updating_split = True
            self._split_cash_var.set(f"{half:.2f}")
            self._split_other_var.set(f"{max(0.0, tot - half):.2f}")
            self._updating_split = False
            if "UPI" in method and tot > 0:
                self.after(200, self._show_upi_qr)
        else:
            self._split_pay_frame.pack_forget()
            self._single_pay_frame.pack(fill=tk.X, pady=2)
            self._paid_var.set(f"{tot:.2f}")
            if method in ("UPI", "ONLINE") and tot > 0:
                self.after(200, self._show_upi_qr)

        self._update_balance()

    def _on_split_cash_change(self, event=None) -> None:
        """When Cash portion is modified, automatically calculate remaining for UPI/Card."""
        if getattr(self, "_updating_split", False):
            return
        if not self._current_bill:
            return
        tot = self._current_bill.total_amount
        try:
            val = self._split_cash_var.get().strip()
            if not val:
                return
            cash = float(val)
            rem = max(0.0, tot - cash)
            self._updating_split = True
            self._split_other_var.set(f"{rem:.2f}")
            self._updating_split = False
        except ValueError:
            pass
        self._update_balance()

    def _on_split_other_change(self, event=None) -> None:
        """When UPI/Card portion is modified, update dual total and balance."""
        if getattr(self, "_updating_split", False):
            return
        self._update_balance()

    def _complete_bill(self) -> None:
        if not self._current_bill or not self._current_bill.bill_items:
            messagebox.showwarning("Empty Bill", "Add at least one item.", parent=self)
            return

        self._refresh_table()

        method_name = self._pay_method.get()
        if "SPLIT" in method_name.upper():
            try:
                cash_amt = float(self._split_cash_var.get())
            except ValueError:
                messagebox.showerror("Invalid", "Enter a valid cash payment amount.", parent=self)
                return
            try:
                other_amt = float(self._split_other_var.get())
            except ValueError:
                messagebox.showerror("Invalid", "Enter a valid digital / card payment amount.", parent=self)
                return

            paid = cash_amt + other_amt
            other_label = "Card" if "CARD" in method_name.upper() else "UPI"
            from pos_billing.utils.payment_helper import format_split_payment_mode
            payment_mode_str = format_split_payment_mode(cash_amt, other_amt, other_label)

            payment = PaymentProcessor.create_payment(
                method_name,
                cash_amount=cash_amt,
                other_amount=other_amt,
                other_method=other_label,
                amount_due=self._current_bill.total_amount,
            )
            if not PaymentProcessor.process(payment, self._current_bill.total_amount):
                messagebox.showerror("Payment", "Split payment total is less than bill amount.", parent=self)
                return

            if not self._current_bill.complete_bill(paid, payment_mode_str):
                messagebox.showerror("Payment", "Amount paid is less than total.", parent=self)
                return
        else:
            try:
                paid = float(self._paid_var.get())
            except ValueError:
                messagebox.showerror("Invalid", "Enter a valid payment amount.", parent=self)
                return

            payment = PaymentProcessor.create_payment(
                method_name,
                amount_tendered=paid,
                amount_due=self._current_bill.total_amount,
            )
            if not PaymentProcessor.process(payment, self._current_bill.total_amount):
                messagebox.showerror("Payment", "Payment could not be processed.", parent=self)
                return

            if not self._current_bill.complete_bill(paid, method_name):
                messagebox.showerror("Payment", "Amount paid is less than total.", parent=self)
                return

        # Update stock quantities (only for registered inventory items)
        for bi in self._current_bill.bill_items:
            if bi.item_id and bi.item_id > 0:
                item = dao.search_item_by_code(bi.item_code)
                if item:
                    dao.update_stock(item.item_id, item.stock_quantity - bi.quantity)

        # Update customer loyalty
        if self._current_bill.customer_id:
            dao.update_customer_loyalty(
                self._current_bill.customer_id,
                self._current_bill.total_amount * 0.1,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )

        # Save to DB
        dao.save_bill(self._current_bill)
        clear_draft_cart()

        # Print receipt to console (mirrors Bill.printBill)
        self._current_bill.print_bill()

        change = max(0.0, paid - self._current_bill.total_amount)
        paid_info = f"Paid:  ₹ {paid:,.2f}  [{self._current_bill.payment_mode}]" if "SPLIT" in self._current_bill.payment_mode else f"Paid:  ₹ {paid:,.2f}"
        messagebox.showinfo(
            "Bill Completed ✅",
            f"Bill {self._current_bill.bill_number} completed!\n"
            f"Total: ₹ {self._current_bill.total_amount:,.2f}\n"
            f"{paid_info}\n"
            f"Change: ₹ {change:,.2f}",
            parent=self,
        )

        completed_bill = self._current_bill
        self._new_bill()
        try:
            from pos_billing.utils.printer_manager import load_printer_settings, print_receipt_to_system_printer
            pr_cfg = load_printer_settings()
            if pr_cfg.get("auto_print_bill", False):
                pr_name = pr_cfg.get("pos_receipt_printer")
                print_receipt_to_system_printer(completed_bill, printer_name=pr_name, paid=paid, change=change)
            from pos_billing.ui.app import _ReceiptDlg
            _ReceiptDlg(self, completed_bill, paid, change)
        except Exception as exc:
            logger.error("Error printing or displaying receipt: %s", exc)

    def _open_printer_settings(self) -> None:
        from pos_billing.utils.printer_manager import open_printer_settings_dialog
        open_printer_settings_dialog(self)

    def _show_upi_qr(self) -> None:
        if not self._current_bill or not self._current_bill.bill_items:
            messagebox.showwarning("Empty Bill", "Add at least one item first to generate a payment QR code.", parent=self)
            return
        self._refresh_table()
        from pos_billing.utils.qr_generator import show_live_upi_dialog

        method = self._pay_method.get().upper()
        if "SPLIT" in method:
            try:
                upi_amt = float(self._split_other_var.get())
            except ValueError:
                upi_amt = self._current_bill.total_amount
            try:
                cash_amt = float(self._split_cash_var.get())
            except ValueError:
                cash_amt = 0.0

            show_live_upi_dialog(
                self,
                self._current_bill,
                custom_amount=upi_amt,
                note=f"Split Bill Payment: ₹ {upi_amt:,.2f} via UPI (₹ {cash_amt:,.2f} in Cash)",
                on_complete_callback=self._complete_bill,
            )
        else:
            show_live_upi_dialog(
                self,
                self._current_bill,
                on_complete_callback=self._complete_bill,
            )

    def _update_balance(self) -> None:
        """Dynamically update change / balance when amount paid changes."""
        if not self._current_bill:
            return
        tot = self._current_bill.total_amount
        method = self._pay_method.get().upper()
        if "SPLIT" in method:
            try:
                cash = float(self._split_cash_var.get())
            except ValueError:
                cash = 0.0
            try:
                other = float(self._split_other_var.get())
            except ValueError:
                other = 0.0
            paid = cash + other
            if hasattr(self, "_split_total_lbl"):
                self._split_total_lbl.config(text=f"₹ {paid:,.2f}")
        else:
            try:
                paid = float(self._paid_var.get())
            except ValueError:
                paid = 0.0

        self._current_bill.paid_amount = paid
        change = paid - tot
        if change >= 0:
            self._balance_var.set(f"Change: ₹ {change:,.2f}")
        else:
            self._balance_var.set(f"Due: ₹ {abs(change):,.2f}")

    def _refresh_table(self) -> None:
        """Refresh the bill items table and recalculate totals with discounts."""
        for row in self._bill_tree.get_children():
            self._bill_tree.delete(row)

        if not self._current_bill:
            return

        gross_subtotal = 0.0
        item_discounts = 0.0

        for i, bi in enumerate(self._current_bill.bill_items, start=1):
            bi.calculate_amount()
            item_gross = bi.unit_price * bi.quantity
            item_disc = bi.discount * bi.quantity
            gross_subtotal += item_gross
            item_discounts += item_disc

            cost_val = getattr(bi, "purchase_price", 0.0)
            self._bill_tree.insert("", tk.END, values=(
                i, bi.item_code, bi.item_name,
                bi.quantity,
                f"{cost_val:.2f}",
                f"{bi.unit_price:.2f}",
                f"{bi.discount:.2f}",
                f"{bi.total_amount:.2f}",
            ))

        # Check overall bill discount
        bill_disc_str = self._bill_disc_entry.get().strip() if hasattr(self, "_bill_disc_entry") else "0"
        net_after_item_disc = max(0.0, gross_subtotal - item_discounts)
        overall_disc = _parse_discount_value(bill_disc_str, net_after_item_disc)

        total_discount = item_discounts + overall_disc
        grand_total = max(0.0, gross_subtotal - total_discount)

        self._current_bill.subtotal = gross_subtotal
        self._current_bill.total_discount = total_discount
        self._current_bill.total_amount = grand_total

        if hasattr(self, "_pay_method") and "SPLIT" in self._pay_method.get().upper():
            try:
                cash = float(self._split_cash_var.get())
            except ValueError:
                cash = round(grand_total / 2.0, 2)
            other = max(0.0, grand_total - cash)
            self._updating_split = True
            self._split_cash_var.set(f"{cash:.2f}")
            self._split_other_var.set(f"{other:.2f}")
            self._updating_split = False
            paid = cash + other
        else:
            paid = grand_total
            self._paid_var.set(f"{grand_total:.2f}")

        change = paid - grand_total
        self._current_bill.paid_amount = paid
        self._current_bill.balance_amount = change

        self._subtotal_var.set(f"₹ {gross_subtotal:,.2f}")
        self._discount_var.set(f"₹ {total_discount:,.2f}")
        self._total_var.set(f"₹ {grand_total:,.2f}")

        self._update_balance()

        # Auto-save draft cart for recovery
        if self._current_bill and self._current_bill.bill_items:
            cart_data = {
                "bill_no": self._current_bill.bill_number,
                "customer_name": self._current_bill.customer_name or "Walk-In Customer",
                "items": [
                    {
                        "item_id": bi.item_id,
                        "item_code": bi.item_code,
                        "item_name": bi.item_name,
                        "quantity": bi.quantity,
                        "unit_price": bi.unit_price,
                        "discount": bi.discount,
                        "purchase_price": getattr(bi, "purchase_price", 0.0),
                        "total_amount": bi.total_amount
                    }
                    for bi in self._current_bill.bill_items
                ]
            }
            save_draft_cart(cart_data)
        else:
            clear_draft_cart()


class _EditCartItemDialog(tk.Toplevel):
    """Dialog to edit item quantity, cost price, selling price, and discount directly from table selection."""

    def __init__(self, parent: tk.Widget, bill_item: BillItem, on_save: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent)
        self.title(f"Edit Cart Item - {bill_item.item_code}")
        self.configure(bg=APP_BACKGROUND)
        self.geometry("420x440")
        self.resizable(False, False)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        self._bi = bill_item
        self._on_save = on_save

        tk.Label(
            self, text="✏️  Edit Cart Item",
            font=HEADING_FONT, bg=APP_BACKGROUND, fg=DARK_COLOR,
        ).pack(anchor=tk.W, padx=20, pady=(16, 4))

        tk.Label(
            self, text=f"{bill_item.item_name} ({bill_item.item_code})",
            font=NORMAL_FONT, bg=APP_BACKGROUND, fg=PRIMARY_COLOR,
        ).pack(anchor=tk.W, padx=20, pady=(0, 10))

        frm = tk.Frame(self, bg=APP_BACKGROUND, padx=20, pady=10)
        frm.pack(fill=tk.BOTH, expand=True)

        cost_val = getattr(bill_item, "purchase_price", 0.0)
        create_label(frm, "Cost Price (₹) *").grid(row=0, column=0, sticky=tk.W, pady=6)
        self._cost_entry = create_entry(frm, width=18)
        self._cost_entry.insert(0, f"{cost_val:.2f}")
        self._cost_entry.grid(row=0, column=1, pady=6)

        create_label(frm, "Selling Price / Rate (₹) *").grid(row=1, column=0, sticky=tk.W, pady=6)
        self._price_entry = create_entry(frm, width=18)
        self._price_entry.insert(0, f"{bill_item.unit_price:.2f}")
        self._price_entry.grid(row=1, column=1, pady=6)

        create_label(frm, "Quantity *").grid(row=2, column=0, sticky=tk.W, pady=6)
        self._qty_entry = create_entry(frm, width=18)
        self._qty_entry.insert(0, str(bill_item.quantity))
        self._qty_entry.grid(row=2, column=1, pady=6)

        create_label(frm, "Discount (₹ / %)").grid(row=3, column=0, sticky=tk.W, pady=6)
        self._disc_entry = create_entry(frm, width=18)
        self._disc_entry.insert(0, f"{bill_item.discount:.2f}")
        self._disc_entry.grid(row=3, column=1, pady=6)

        btn_box = tk.Frame(self, bg=APP_BACKGROUND, pady=12)
        btn_box.pack(fill=tk.X)

        create_success_button(btn_box, "💾 Save Changes", command=self._save).pack(side=tk.LEFT, padx=20)
        create_button(btn_box, "✖ Cancel", command=self.destroy).pack(side=tk.LEFT)

    def _save(self) -> None:
        try:
            cost = float(self._cost_entry.get().strip())
            if cost < 0: raise ValueError
        except ValueError:
            messagebox.showerror("Invalid", "Cost price must be a non-negative number.", parent=self)
            return

        try:
            price = float(self._price_entry.get().strip())
            if price < 0: raise ValueError
        except ValueError:
            messagebox.showerror("Invalid", "Selling price must be a non-negative number.", parent=self)
            return

        try:
            qty = int(self._qty_entry.get().strip())
            if qty <= 0: raise ValueError
        except ValueError:
            messagebox.showerror("Invalid", "Quantity must be a positive integer.", parent=self)
            return

        disc_str = self._disc_entry.get().strip()
        disc_val = _parse_discount_value(disc_str, price * qty)
        unit_disc = disc_val / qty if qty > 0 else 0.0

        self._bi.purchase_price = cost
        self._bi.unit_price = price
        self._bi.quantity = qty
        self._bi.discount = unit_disc
        self._bi.calculate_amount()

        if self._on_save:
            self._on_save()
        self.destroy()


class _AddCustomItemDialog(tk.Toplevel):
    """Dialog to add direct / old stock item with customizable cost and selling price."""

    def __init__(self, parent: tk.Widget, preset_code: str = "", on_add: Optional[Callable[[BillItem], None]] = None) -> None:
        super().__init__(parent)
        self.title("Add Direct / Old Stock Item")
        self.configure(bg=APP_BACKGROUND)
        self.geometry("450x490")
        self.resizable(False, False)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        self._on_add = on_add

        tk.Label(
            self, text="📦  Add Direct / Old Stock Item",
            font=HEADING_FONT, bg=APP_BACKGROUND, fg=DARK_COLOR,
        ).pack(anchor=tk.W, padx=20, pady=(16, 4))

        tk.Label(
            self, text="Add old stock or custom items with custom Cost Price & Sale Rate:",
            font=SMALL_FONT, bg=APP_BACKGROUND, fg=PRIMARY_COLOR,
        ).pack(anchor=tk.W, padx=20, pady=(0, 10))

        frm = tk.Frame(self, bg=APP_BACKGROUND, padx=20, pady=10)
        frm.pack(fill=tk.BOTH, expand=True)

        create_label(frm, "Item Code / Barcode *").grid(row=0, column=0, sticky=tk.W, pady=6)
        self._code_entry = create_entry(frm, width=20)
        self._code_entry.insert(0, preset_code if preset_code else f"OLD-{datetime.now():%S%f}"[:10])
        self._code_entry.grid(row=0, column=1, pady=6)

        create_label(frm, "Item Name / Description *").grid(row=1, column=0, sticky=tk.W, pady=6)
        self._name_entry = create_entry(frm, width=20)
        self._name_entry.insert(0, "Old Stock Item")
        self._name_entry.grid(row=1, column=1, pady=6)

        create_label(frm, "Selling Price / Rate (₹) *").grid(row=2, column=0, sticky=tk.W, pady=6)
        self._price_entry = create_entry(frm, width=20)
        self._price_entry.insert(0, "0.00")
        self._price_entry.grid(row=2, column=1, pady=6)

        create_label(frm, "Cost Price (₹) *").grid(row=3, column=0, sticky=tk.W, pady=6)
        self._cost_entry = create_entry(frm, width=20)
        self._cost_entry.insert(0, "0.00")
        self._cost_entry.grid(row=3, column=1, pady=6)

        create_label(frm, "Quantity *").grid(row=4, column=0, sticky=tk.W, pady=6)
        self._qty_entry = create_entry(frm, width=20)
        self._qty_entry.insert(0, "1")
        self._qty_entry.grid(row=4, column=1, pady=6)

        create_label(frm, "Discount (₹ / %)").grid(row=5, column=0, sticky=tk.W, pady=6)
        self._disc_entry = create_entry(frm, width=20)
        self._disc_entry.insert(0, "0")
        self._disc_entry.grid(row=5, column=1, pady=6)

        btn_box = tk.Frame(self, bg=APP_BACKGROUND, pady=12)
        btn_box.pack(fill=tk.X)

        create_success_button(btn_box, "➕ Add to Bill Queue", command=self._add).pack(side=tk.LEFT, padx=20)
        create_button(btn_box, "✖ Cancel", command=self.destroy).pack(side=tk.LEFT)

        self.after(100, lambda: self._name_entry.focus_set() if preset_code else self._code_entry.focus_set())

    def _add(self) -> None:
        code = self._code_entry.get().strip() or "OLD-STOCK"
        name = self._name_entry.get().strip() or "Old Stock Item"

        try:
            price = float(self._price_entry.get().strip())
            if price < 0: raise ValueError
        except ValueError:
            messagebox.showerror("Invalid", "Selling price must be a non-negative number.", parent=self)
            return

        try:
            cost = float(self._cost_entry.get().strip())
            if cost < 0: raise ValueError
        except ValueError:
            messagebox.showerror("Invalid", "Cost price must be a non-negative number.", parent=self)
            return

        try:
            qty = int(self._qty_entry.get().strip())
            if qty <= 0: raise ValueError
        except ValueError:
            messagebox.showerror("Invalid", "Quantity must be a positive integer.", parent=self)
            return

        disc_str = self._disc_entry.get().strip()
        disc_val = _parse_discount_value(disc_str, price * qty)
        unit_disc = disc_val / qty if qty > 0 else 0.0

        bi = BillItem(
            item_id=0,
            item_code=code,
            item_name=name,
            quantity=qty,
            unit_price=price,
            discount=unit_disc,
        )
        bi.purchase_price = cost
        bi.calculate_amount()

        if self._on_add:
            self._on_add(bi)
        self.destroy()


class _HeldBillsDialog(tk.Toplevel):
    """Dialog to view and resume parked/held customer bills."""

    def __init__(self, parent: POSSaleFrame, on_resume: Optional[Callable[[dict], None]] = None, on_update: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent)
        self.title("Parked / Held Bills Manager")
        self.configure(bg=APP_BACKGROUND)
        self.geometry("600x420")
        self.resizable(False, False)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        self._parent = parent
        self._on_resume = on_resume
        self._on_update = on_update

        tk.Label(
            self, text="⏸️  Parked / Held Bills Manager",
            font=HEADING_FONT, bg=APP_BACKGROUND, fg=DARK_COLOR,
        ).pack(anchor=tk.W, padx=20, pady=(16, 4))

        tk.Label(
            self, text="Select a held bill to resume serving that customer:",
            font=NORMAL_FONT, bg=APP_BACKGROUND, fg=PRIMARY_COLOR,
        ).pack(anchor=tk.W, padx=20, pady=(0, 10))

        tbl_frame = tk.Frame(self, bg=APP_BACKGROUND)
        tbl_frame.pack(fill=tk.BOTH, expand=True, padx=20)

        cols = [
            ("#",          35, "#"),
            ("bill_no",   140, "Bill No"),
            ("time",       90, "Held Time"),
            ("customer",  140, "Customer"),
            ("items",      60, "Items"),
            ("total",     100, "Total (₹)"),
        ]
        self._tree = create_table(tbl_frame, cols, height=8)
        self._tree.column("customer", stretch=True)
        self._tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        vsb = ttk.Scrollbar(tbl_frame, orient=tk.VERTICAL, command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        self._load_table()

        btn_box = tk.Frame(self, bg=APP_BACKGROUND, pady=12, padx=20)
        btn_box.pack(fill=tk.X)

        create_success_button(btn_box, "▶️ Resume Selected Bill", command=self._resume).pack(side=tk.LEFT, padx=(0, 8))
        create_danger_button(btn_box, "🗑️ Discard Held Bill", command=self._discard).pack(side=tk.LEFT, padx=8)
        create_button(btn_box, "✖ Close", command=self.destroy).pack(side=tk.RIGHT)

        self._tree.bind("<Double-1>", lambda e: self._resume())

    def _load_table(self) -> None:
        for r in self._tree.get_children():
            self._tree.delete(r)

        for i, h in enumerate(POSSaleFrame._HELD_BILLS, start=1):
            b = h["bill"]
            self._tree.insert("", tk.END, iid=str(i-1), values=(
                i, b.bill_number, h["held_time"],
                b.customer_name or "Walk-In",
                h["items_count"],
                f"{h['total_amount']:,.2f}"
            ))

    def _resume(self) -> None:
        sel = self._tree.selection()
        if not sel:
            messagebox.showinfo("Select", "Please select a held bill from the list to resume.", parent=self)
            return
        idx = int(sel[0])
        if 0 <= idx < len(POSSaleFrame._HELD_BILLS):
            held_data = POSSaleFrame._HELD_BILLS[idx]
            self.destroy()
            if self._on_resume:
                self._on_resume(held_data)

    def _discard(self) -> None:
        sel = self._tree.selection()
        if not sel:
            messagebox.showinfo("Select", "Please select a held bill to discard.", parent=self)
            return
        idx = int(sel[0])
        if 0 <= idx < len(POSSaleFrame._HELD_BILLS):
            if messagebox.askyesno("Discard", "Are you sure you want to discard this held bill?", parent=self):
                POSSaleFrame._HELD_BILLS.pop(idx)
                self._load_table()
                if self._on_update:
                    self._on_update()


class _PreviousBillsDialog(tk.Toplevel):
    """
    Interactive Previous Bills & Customer Sales Invoices History Manager.
    Allows searching, filtering, inspecting line items, re-printing, and exporting invoices.
    """

    def __init__(self, parent: tk.Widget, initial_query: str = "") -> None:
        super().__init__(parent)
        self.title("📜 Previous Customer Bills & Sales History – Bereeze Footwear Fancy")
        self.configure(bg=APP_BACKGROUND)
        self.geometry("1060x660")
        self.minsize(920, 560)
        self.transient(parent.winfo_toplevel())
        self.grab_set()

        # Center on parent window
        self.update_idletasks()
        try:
            pw = parent.winfo_width()
            ph = parent.winfo_height()
            px = parent.winfo_rootx()
            py = parent.winfo_rooty()
            x = max(0, px + (pw - 1060) // 2)
            y = max(0, py + (ph - 660) // 2)
            self.geometry(f"1060x660+{x}+{y}")
        except Exception:
            pass

        self._all_bills: List[Bill] = []
        self._filtered_bills: List[Bill] = []
        self._selected_bill: Optional[Bill] = None

        self._build_ui(initial_query)
        self._load_bills()

    def _build_ui(self, initial_query: str) -> None:
        # Top Header
        top = tk.Frame(self, bg=PRIMARY_COLOR, padx=20, pady=12)
        top.pack(fill=tk.X)

        tk.Label(
            top, text="📜 Previous Customer Bills & Sales History",
            font=HEADING_FONT, fg="white", bg=PRIMARY_COLOR
        ).pack(side=tk.LEFT)

        tk.Label(
            top, text="⚡ Double-click any bill to view full receipt & QR code",
            font=SMALL_FONT, fg="#CCFBF1", bg=PRIMARY_COLOR
        ).pack(side=tk.RIGHT)

        # Filter Strip
        filter_box = tk.Frame(self, bg=LIGHT_BG, bd=1, relief=tk.SOLID, padx=14, pady=10)
        filter_box.config(highlightbackground=BORDER_COLOR, highlightthickness=1, bd=0)
        filter_box.pack(fill=tk.X, padx=16, pady=(12, 6))

        tk.Label(filter_box, text="🔍 Search:", font=("Segoe UI", 9, "bold"), bg=LIGHT_BG, fg=DARK_COLOR).pack(side=tk.LEFT, padx=(0, 4))
        self._search_var = tk.StringVar(value=initial_query)
        self._search_entry = create_entry(filter_box, textvariable=self._search_var, width=24)
        self._search_entry.pack(side=tk.LEFT, padx=(0, 12))
        self._search_var.trace_add("write", lambda *args: self._filter_bills())

        tk.Label(filter_box, text="📅 Date:", font=("Segoe UI", 9, "bold"), bg=LIGHT_BG, fg=DARK_COLOR).pack(side=tk.LEFT, padx=(0, 4))
        self._date_var = tk.StringVar(value="All Bills")
        self._date_combo = ttk.Combobox(
            filter_box, textvariable=self._date_var, width=14, state="readonly",
            values=["All Bills", "Today", "Yesterday", "Last 7 Days", "This Month"]
        )
        self._date_combo.pack(side=tk.LEFT, padx=(0, 12))
        self._date_combo.bind("<<ComboboxSelected>>", lambda e: self._filter_bills())

        tk.Label(filter_box, text="💳 Mode:", font=("Segoe UI", 9, "bold"), bg=LIGHT_BG, fg=DARK_COLOR).pack(side=tk.LEFT, padx=(0, 4))
        self._mode_var = tk.StringVar(value="All Modes")
        self._mode_combo = ttk.Combobox(
            filter_box, textvariable=self._mode_var, width=14, state="readonly",
            values=["All Modes", "CASH", "UPI", "SPLIT", "CARD"]
        )
        self._mode_combo.pack(side=tk.LEFT, padx=(0, 12))
        self._mode_combo.bind("<<ComboboxSelected>>", lambda e: self._filter_bills())

        create_button(filter_box, "🔄 Refresh", command=self._load_bills).pack(side=tk.LEFT, padx=4)

        self._summary_lbl = tk.Label(
            filter_box, text="Loading bills...", font=("Segoe UI", 9, "bold"),
            fg=PRIMARY_COLOR, bg=LIGHT_BG
        )
        self._summary_lbl.pack(side=tk.RIGHT, padx=6)

        # Body: Dual Paned Layout (Bills List on Left, Bill Details Preview on Right)
        body = tk.Frame(self, bg=APP_BACKGROUND)
        body.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 8))

        # Left: Bills Table
        left_frame = tk.Frame(body, bg=APP_BACKGROUND)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))

        tbl_box = tk.Frame(left_frame, bg=APP_BACKGROUND)
        tbl_box.pack(fill=tk.BOTH, expand=True)

        cols = [
            ("#",         32, "#"),
            ("bill_no",  135, "Bill No"),
            ("date",     125, "Date & Time"),
            ("customer", 130, "Customer"),
            ("phone",     90, "Phone"),
            ("items",     45, "Items"),
            ("total",     95, "Total (₹)"),
            ("mode",     130, "Payment Mode"),
        ]
        self._tree = create_table(tbl_box, cols, height=14)
        self._tree.column("customer", stretch=True)
        self._tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        vsb = ttk.Scrollbar(tbl_box, orient=tk.VERTICAL, command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        self._tree.bind("<<TreeviewSelect>>", self._on_select_bill)
        self._tree.bind("<Double-1>", lambda e: self._view_full_receipt())

        # Right: Invoice Preview Card
        right_frame = tk.Frame(body, bg=LIGHT_BG, bd=1, relief=tk.SOLID, width=340)
        right_frame.config(highlightbackground=BORDER_COLOR, highlightthickness=1, bd=0)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=False)
        right_frame.pack_propagate(False)

        top_prev = tk.Frame(right_frame, bg="#F1F5F9", padx=10, pady=8)
        top_prev.pack(fill=tk.X)
        self._prev_title = tk.Label(top_prev, text="🧾 Select a Bill to View", font=("Segoe UI", 10, "bold"), fg=DARK_COLOR, bg="#F1F5F9")
        self._prev_title.pack(side=tk.LEFT)

        self._prev_meta = tk.Label(
            right_frame, text="Click any bill in the list to inspect its line items and payment breakdown.",
            font=SMALL_FONT, fg="#64748B", bg=LIGHT_BG, justify=tk.LEFT, wraplength=320
        )
        self._prev_meta.pack(fill=tk.X, padx=12, pady=(8, 4))

        # Items Sub-Table
        sub_tbl_frame = tk.Frame(right_frame, bg=LIGHT_BG)
        sub_tbl_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=4)

        sub_cols = [
            ("name",  140, "Item Name"),
            ("qty",    40, "Qty"),
            ("price",  60, "Rate"),
            ("total",  70, "Total"),
        ]
        self._sub_tree = create_table(sub_tbl_frame, sub_cols, height=7)
        self._sub_tree.column("name", stretch=True)
        self._sub_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        sub_vsb = ttk.Scrollbar(sub_tbl_frame, orient=tk.VERTICAL, command=self._sub_tree.yview)
        self._sub_tree.configure(yscrollcommand=sub_vsb.set)
        sub_vsb.pack(side=tk.RIGHT, fill=tk.Y)

        # Totals Panel on Preview Card
        self._prev_totals = tk.Label(
            right_frame, text="", font=("Segoe UI", 9, "bold"),
            fg=PRIMARY_COLOR, bg=LIGHT_BG, justify=tk.RIGHT
        )
        self._prev_totals.pack(fill=tk.X, padx=12, pady=(4, 6))

        # Bottom Actions Bar
        bot = tk.Frame(self, bg=LIGHT_BG, padx=16, pady=10, bd=1)
        bot.config(highlightbackground=BORDER_COLOR, highlightthickness=1)
        bot.pack(fill=tk.X)

        create_success_button(bot, "🧾 View Full Receipt & QR", command=self._view_full_receipt).pack(side=tk.LEFT, padx=(0, 6))
        create_button(bot, "🖨️ Re-Print Receipt", command=self._reprint_bill).pack(side=tk.LEFT, padx=6)
        create_button(bot, "💾 Export Invoice", command=self._export_bill).pack(side=tk.LEFT, padx=6)
        create_danger_button(bot, "✖ Close", command=self.destroy).pack(side=tk.RIGHT)

    def _load_bills(self) -> None:
        """Fetch all historical bills from database."""
        try:
            from pos_billing.database import dao
            self._all_bills = dao.get_all_bills(limit=1500)
            self._filter_bills()
        except Exception as exc:
            messagebox.showerror("Error", f"Failed to load bills: {exc}", parent=self)

    def _filter_bills(self) -> None:
        """Filter bills by search term, date range, and payment mode."""
        q = self._search_var.get().strip().lower()
        d_mode = self._date_var.get()
        p_mode = self._mode_var.get().upper()

        now = datetime.now()
        today_date = now.date()

        filtered: List[Bill] = []
        for b in self._all_bills:
            # 1. Search Query
            if q:
                match = (
                    q in b.bill_number.lower()
                    or q in (b.customer_name or "").lower()
                    or q in (getattr(b, "customer_phone", "") or "").lower()
                    or q in (b.payment_mode or "").lower()
                    or any(q in item.item_name.lower() for item in b.bill_items)
                )
                if not match:
                    continue

            # 2. Date Filter
            b_dt = b.bill_date.date() if hasattr(b.bill_date, "date") else None
            if b_dt:
                if d_mode == "Today" and b_dt != today_date:
                    continue
                elif d_mode == "Yesterday":
                    from datetime import timedelta
                    if b_dt != (today_date - timedelta(days=1)):
                        continue
                elif d_mode == "Last 7 Days":
                    from datetime import timedelta
                    if b_dt < (today_date - timedelta(days=7)):
                        continue
                elif d_mode == "This Month":
                    if b_dt.month != today_date.month or b_dt.year != today_date.year:
                        continue

            # 3. Payment Mode Filter
            if p_mode != "ALL MODES":
                b_pm = (b.payment_mode or "").upper()
                if p_mode not in b_pm:
                    continue

            filtered.append(b)

        self._filtered_bills = filtered

        # Refresh Tree
        for r in self._tree.get_children():
            self._tree.delete(r)

        total_sales = 0.0
        for i, b in enumerate(filtered, start=1):
            total_sales += b.total_amount
            dt_str = b.bill_date.strftime("%Y-%m-%d %H:%M") if hasattr(b.bill_date, "strftime") else str(b.bill_date)
            cust = b.customer_name or "Walk-In Customer"
            phone = getattr(b, "customer_phone", "") or ""
            items_cnt = len(b.bill_items)
            self._tree.insert("", tk.END, iid=str(i - 1), values=(
                i, b.bill_number, dt_str, cust, phone, items_cnt,
                f"{b.total_amount:,.2f}", b.payment_mode or "CASH"
            ))

        self._summary_lbl.config(
            text=f"📊 Showing {len(filtered)} Bills  |  Total Sales: ₹ {total_sales:,.2f}"
        )

        if filtered:
            first_iid = "0"
            self._tree.selection_set(first_iid)
            self._tree.focus(first_iid)
            self._selected_bill = filtered[0]
            self._update_preview(filtered[0])
        else:
            self._selected_bill = None
            self._clear_preview()

    def _on_select_bill(self, event=None) -> None:
        sel = self._tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self._filtered_bills):
            self._selected_bill = self._filtered_bills[idx]
            self._update_preview(self._selected_bill)

    def _update_preview(self, bill: Bill) -> None:
        """Update right-side details preview card with bill item lines and totals."""
        dt_str = bill.bill_date.strftime("%d-%b-%Y  %I:%M %p") if hasattr(bill.bill_date, "strftime") else str(bill.bill_date)
        cust = bill.customer_name or "Walk-In Customer"
        phone = getattr(bill, "customer_phone", "") or "N/A"
        self._prev_title.config(text=f"🧾 {bill.bill_number}")
        self._prev_meta.config(
            text=f"📅 {dt_str}\n👤 Customer: {cust} ({phone})\n💳 Payment: {bill.payment_mode or 'CASH'}"
        )

        for r in self._sub_tree.get_children():
            self._sub_tree.delete(r)

        for bi in bill.bill_items:
            self._sub_tree.insert("", tk.END, values=(
                bi.item_name[:20],
                bi.quantity,
                f"{bi.unit_price:.1f}",
                f"{bi.total_amount:.2f}"
            ))

        disc_str = f"  Discount: -₹ {bill.total_discount:,.2f}\n" if bill.total_discount > 0 else ""
        paid_str = f"Paid: ₹ {bill.paid_amount:,.2f}" if bill.paid_amount > 0 else ""
        self._prev_totals.config(
            text=f"Subtotal: ₹ {bill.subtotal:,.2f}\n"
                 f"{disc_str}"
                 f"GRAND TOTAL: ₹ {bill.total_amount:,.2f}\n"
                 f"{paid_str}"
        )

    def _clear_preview(self) -> None:
        self._prev_title.config(text="🧾 No Bill Selected")
        self._prev_meta.config(text="No matching bills found.")
        for r in self._sub_tree.get_children():
            self._sub_tree.delete(r)
        self._prev_totals.config(text="")

    def _view_full_receipt(self) -> None:
        """Open official receipt modal with UPI QR code and printer selector."""
        if not self._selected_bill:
            messagebox.showinfo("Select Bill", "Please select a bill from the list to view.", parent=self)
            return
        try:
            from pos_billing.ui.app import _ReceiptDlg
            b = self._selected_bill
            paid = b.paid_amount if b.paid_amount > 0 else b.total_amount
            change = max(0.0, paid - b.total_amount)
            _ReceiptDlg(self, b, paid=paid, change=change)
        except Exception as exc:
            messagebox.showerror("Error", f"Could not display receipt: {exc}", parent=self)

    def _reprint_bill(self) -> None:
        """Instantly dispatch receipt to system default configured printer."""
        if not self._selected_bill:
            messagebox.showinfo("Select Bill", "Please select a bill from the list to print.", parent=self)
            return
        try:
            from pos_billing.utils.printer_manager import print_receipt_to_system_printer
            b = self._selected_bill
            paid = b.paid_amount if b.paid_amount > 0 else b.total_amount
            change = max(0.0, paid - b.total_amount)
            success, msg = print_receipt_to_system_printer(b, paid=paid, change=change)
            if success:
                messagebox.showinfo("Print Job Dispatched ✅", msg, parent=self)
            else:
                messagebox.showerror("Printing Error ⚠️", msg, parent=self)
        except Exception as exc:
            messagebox.showerror("Error", f"Failed to reprint: {exc}", parent=self)

    def _export_bill(self) -> None:
        """Export selected bill to text or HTML receipt file."""
        if not self._selected_bill:
            messagebox.showinfo("Select Bill", "Please select a bill from the list to export.", parent=self)
            return
        from tkinter import filedialog
        b = self._selected_bill
        default_name = f"Receipt_{b.bill_number}.txt"
        path = filedialog.asksaveasfilename(
            initialfile=default_name,
            defaultextension=".txt",
            filetypes=[("Text Receipt", "*.txt"), ("HTML Receipt", "*.html")],
            title="Export Customer Invoice",
            parent=self
        )
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write("=" * 60 + "\n")
                    f.write("      BEREEZE FOOTWEAR FANCY - CUSTOMER INVOICE\n")
                    f.write("Anar Complex, Naya Bazar, Melparamba, Kasaragod - 671317\n")
                    f.write("Mob: +91 8086790086 | Email: breezefootwearfancy@gmail.com\n")
                    f.write("=" * 60 + "\n")
                    f.write(f"Invoice No : {b.bill_number}\n")
                    f.write(f"Date & Time: {b.bill_date}\n")
                    f.write(f"Customer   : {b.customer_name or 'Walk-In Customer'}\n")
                    if getattr(b, "customer_phone", ""):
                        f.write(f"Phone      : {b.customer_phone}\n")
                    f.write(f"Pay Mode   : {b.payment_mode or 'CASH'}\n")
                    f.write("-" * 60 + "\n")
                    f.write(f"{'Item Name':<28} {'Qty':>4} {'Rate':>9} {'Total':>10}\n")
                    f.write("-" * 60 + "\n")
                    for bi in b.bill_items:
                        f.write(f"{bi.item_name[:26]:<28} {bi.quantity:>4} {bi.unit_price:>9.2f} {bi.total_amount:>10.2f}\n")
                    f.write("-" * 60 + "\n")
                    f.write(f"{'Subtotal:':<43} Rs. {b.subtotal:>10.2f}\n")
                    if b.total_discount > 0:
                        f.write(f"{'Discount:':<43} -Rs. {b.total_discount:>10.2f}\n")
                    f.write(f"{'GRAND TOTAL:':<43} Rs. {b.total_amount:>10.2f}\n")
                    f.write(f"{'Paid:':<43} Rs. {b.paid_amount:>10.2f}\n")
                    f.write("=" * 60 + "\n")
                    f.write("   Thank you for shopping at Bereeze Footwear Fancy!\n")
                messagebox.showinfo("Export Successful ✅", f"Invoice saved to:\n{path}", parent=self)
            except Exception as exc:
                messagebox.showerror("Export Error", f"Could not save invoice: {exc}", parent=self)
