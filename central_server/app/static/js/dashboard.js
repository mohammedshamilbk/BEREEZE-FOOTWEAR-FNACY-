// central_server/app/static/js/dashboard.js
(() => {
  "use strict";

  const state = {
    user: null,
    csrfToken: "",
    activeTab: "dashboard",
    branches: [],
    pages: { bills: 1, stock: 1, customers: 1 },
    sorts: {
      bills: { by: "bill_date", dir: "desc" },
      stock: { by: "item_name", dir: "asc" },
      customers: { by: "customer_name", dir: "asc" },
    },
    charts: { daily: null, branch: null, payment: null },
    sse: null,
    pollTimer: null,
  };

  const $ = (id) => document.getElementById(id);
  const esc = (v) =>
    String(v ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  const money = (v) => `₹ ${Number(v || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

  async function api(url, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    if (opts.body && !(opts.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
    }
    if (opts.method && !["GET", "HEAD"].includes(opts.method.toUpperCase()) && state.csrfToken) {
      headers["X-CSRF-Token"] = state.csrfToken;
    }
    const resp = await fetch(url, { credentials: "same-origin", ...opts, headers });
    const data = await resp.json().catch(() => ({}));
    if (resp.status === 401 && state.user) {
      showLogin();
      throw new Error(data.error || "Session expired");
    }
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  function currentFilterParams(extra = {}) {
    const params = new URLSearchParams();
    const br = $("filter-branch").value;
    const start = $("filter-start").value;
    const end = $("filter-end").value;
    const usr = $("filter-user").value;
    const q = $("filter-search").value.trim();
    if (br) params.set("branch_id", br);
    if (start) params.set("start_date", start);
    if (end) params.set("end_date", end);
    if (usr) params.set("user", usr);
    if (q) params.set("q", q);
    Object.entries(extra).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") params.set(k, v);
    });
    return params.toString();
  }

  function updateExportLinks() {
    const qs = currentFilterParams();
    $("btn-export-excel").href = `/api/export/excel?${qs}`;
    $("btn-export-pdf").href = `/api/export/pdf?${qs}`;
  }

  function showLogin() {
    state.user = null;
    stopLiveUpdates();
    $("app-shell").classList.add("hidden");
    $("login-screen").classList.remove("hidden");
  }

  async function enterApp(user, csrf) {
    state.user = user;
    state.csrfToken = csrf || state.csrfToken;
    $("login-screen").classList.add("hidden");
    $("app-shell").classList.remove("hidden");

    const isAdmin = ["ADMIN", "SUPER_ADMIN"].includes((user.role || "").toUpperCase());
    $("sidebar-user-name").textContent = user.full_name || user.username;
    $("sidebar-user-meta").textContent = `${user.role} • ${user.branch_name || "HQ"}`;

    document.querySelectorAll(".admin-only").forEach((el) => {
      el.classList.toggle("hidden", !isAdmin);
    });

    await loadBranchesDropdown(isAdmin);
    updateExportLinks();
    await refreshActiveTab();
    startLiveUpdates();
  }

  async function loadBranchesDropdown(isAdmin) {
    const res = await api("/api/branches");
    state.branches = res.branches || [];
    const sel = $("filter-branch");
    sel.innerHTML = isAdmin ? '<option value="">All Branches</option>' : "";
    state.branches.forEach((b) => {
      const opt = document.createElement("option");
      opt.value = b.id;
      opt.textContent = `${b.code} — ${b.name}`;
      sel.appendChild(opt);
    });
    if (!isAdmin && state.user.branch_id) {
      sel.value = String(state.user.branch_id);
      sel.disabled = true;
    } else {
      sel.disabled = false;
    }

    if (isAdmin) {
      const devSel = $("new-device-branch");
      const usrSel = $("new-user-branch");
      devSel.innerHTML = "";
      usrSel.innerHTML = '<option value="">HQ (All Branches)</option>';
      state.branches.forEach((b) => {
        devSel.innerHTML += `<option value="${b.id}">${esc(b.code)} — ${esc(b.name)}</option>`;
        usrSel.innerHTML += `<option value="${b.id}">${esc(b.code)} — ${esc(b.name)}</option>`;
      });
    }
  }

  function startLiveUpdates() {
    stopLiveUpdates();
    const pill = $("live-pill");
    if (window.EventSource) {
      try {
        const es = new EventSource("/api/stream");
        state.sse = es;
        es.addEventListener("connected", () => {
          pill.textContent = "● Live SSE";
          pill.classList.remove("offline");
        });
        es.addEventListener("update", () => {
          refreshActiveTab();
        });
        es.onerror = () => {
          pill.textContent = "● Polling (8s)";
        };
      } catch (_) {
        pill.textContent = "● Polling (8s)";
      }
    }
    state.pollTimer = setInterval(() => {
      if (state.user && state.activeTab === "dashboard") {
        loadDashboard();
      }
    }, 8000);
  }

  function stopLiveUpdates() {
    if (state.sse) {
      state.sse.close();
      state.sse = null;
    }
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  async function refreshActiveTab() {
    updateExportLinks();
    switch (state.activeTab) {
      case "dashboard":
        return loadDashboard();
      case "bills":
        return loadBills();
      case "stock":
        return loadStock();
      case "customers":
        return loadCustomers();
      case "branches":
        return loadAdminBranchesAndDevices();
      case "users":
        return loadAdminUsers();
      case "activity":
        return loadActivityLogs();
    }
  }

  async function loadDashboard() {
    const qs = currentFilterParams();
    const data = await api(`/api/dashboard/summary?${qs}`);

    $("kpi-today-sales").textContent = money(data.kpis.today_sales);
    $("kpi-today-bills").textContent = `${data.kpis.today_bills} bills today`;
    $("kpi-period-sales").textContent = money(data.kpis.period_sales);
    $("kpi-period-bills").textContent = `${data.kpis.period_bills} completed bills`;
    $("kpi-expenses").textContent = money(data.kpis.total_expenses);
    $("kpi-low-stock").textContent = String(data.kpis.low_stock_count);
    $("kpi-customers").textContent = `${data.kpis.customer_count} customers`;

    // Staff filter options
    const staffSel = $("filter-user");
    const prevStaff = staffSel.value;
    staffSel.innerHTML = '<option value="">All Staff</option>';
    (data.staff_filters || []).forEach((u) => {
      staffSel.innerHTML += `<option value="${u.local_user_id}">${esc(u.full_name)} (${esc(u.username)})</option>`;
    });
    staffSel.value = prevStaff;

    $("tbl-branch-totals").innerHTML =
      (data.branch_totals || [])
        .map(
          (b) => `<tr>
            <td><strong>${esc(b.branch_code)}</strong></td>
            <td>${esc(b.branch_name)}</td>
            <td>${money(b.today_sales)}</td>
            <td><strong>${money(b.period_sales)}</strong></td>
            <td>${b.bill_count}</td>
          </tr>`
        )
        .join("") || '<tr><td colspan="5" class="muted">No branches synced yet.</td></tr>';

    $("tbl-top-items").innerHTML =
      (data.top_items || [])
        .map(
          (it) => `<tr>
            <td>${esc(it.item_code)}</td>
            <td>${esc(it.item_name)}</td>
            <td>${it.qty_sold}</td>
            <td>${money(it.revenue)}</td>
          </tr>`
        )
        .join("") || '<tr><td colspan="4" class="muted">No item sales yet.</td></tr>';

    $("tbl-low-stock").innerHTML =
      (data.low_stock_items || [])
        .map(
          (it) => `<tr>
            <td>${esc(it.branch_code)}</td>
            <td>${esc(it.item_code)}</td>
            <td>${esc(it.item_name)}</td>
            <td><span class="badge badge-bad">${it.stock_quantity}</span></td>
            <td>${it.reorder_level}</td>
          </tr>`
        )
        .join("") || '<tr><td colspan="5" class="muted">No low-stock items.</td></tr>';

    $("tbl-recent-bills").innerHTML =
      (data.recent_bills || [])
        .map(
          (b) => `<tr>
            <td>${esc(b.branch_code)}</td>
            <td><a href="#" class="bill-link" data-uuid="${esc(b.uuid)}">${esc(b.bill_number)}</a></td>
            <td>${esc(b.customer_name)}</td>
            <td><strong>${money(b.total_amount)}</strong></td>
            <td>${esc(b.payment_mode)}</td>
          </tr>`
        )
        .join("") || '<tr><td colspan="5" class="muted">No bills yet.</td></tr>';

    renderCharts(data);
  }

  function renderCharts(data) {
    if (!window.Chart) return;
    const trend = data.daily_trend || [];
    const branches = data.branch_totals || [];
    const modes = data.payment_breakdown || [];

    if (state.charts.daily) state.charts.daily.destroy();
    state.charts.daily = new Chart($("chart-daily-trend"), {
      type: "line",
      data: {
        labels: trend.map((x) => x.date),
        datasets: [
          {
            label: "Revenue (₹)",
            data: trend.map((x) => x.revenue),
            borderColor: "#0d9488",
            backgroundColor: "rgba(13, 148, 136, 0.14)",
            fill: true,
            tension: 0.3,
          },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false },
    });

    if (state.charts.branch) state.charts.branch.destroy();
    state.charts.branch = new Chart($("chart-branch-sales"), {
      type: "bar",
      data: {
        labels: branches.map((b) => b.branch_code),
        datasets: [
          {
            label: "Today (₹)",
            data: branches.map((b) => b.today_sales),
            backgroundColor: "#0d9488",
          },
          {
            label: "Period (₹)",
            data: branches.map((b) => b.period_sales),
            backgroundColor: "#2563eb",
          },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false },
    });

    if (state.charts.payment) state.charts.payment.destroy();
    state.charts.payment = new Chart($("chart-payment-modes"), {
      type: "doughnut",
      data: {
        labels: modes.map((m) => m.mode),
        datasets: [
          {
            data: modes.map((m) => m.amount),
            backgroundColor: ["#0d9488", "#2563eb", "#f59e0b", "#8b5cf6", "#ec4899"],
          },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false },
    });
  }

  function renderPager(containerId, pagination, onPage) {
    const el = $(containerId);
    const { page, pages, total } = pagination;
    el.innerHTML = `
      <span class="muted">Page ${page} of ${pages} (${total} total)</span>
      <button class="btn btn-outline btn-sm" ${page <= 1 ? "disabled" : ""} data-go="${page - 1}">Prev</button>
      <button class="btn btn-outline btn-sm" ${page >= pages ? "disabled" : ""} data-go="${page + 1}">Next</button>
    `;
    el.querySelectorAll("button[data-go]").forEach((b) => {
      b.addEventListener("click", () => onPage(Number(b.dataset.go)));
    });
  }

  async function loadBills() {
    const s = state.sorts.bills;
    const qs = currentFilterParams({
      page: state.pages.bills,
      per_page: 20,
      sort_by: s.by,
      sort_dir: s.dir,
    });
    const res = await api(`/api/bills?${qs}`);
    $("bills-total-label").textContent = `${res.pagination.total} records`;
    $("tbl-bills").innerHTML =
      (res.items || [])
        .map(
          (b) => `<tr>
            <td>${esc(b.branch_code)}</td>
            <td><strong>${esc(b.bill_number)}</strong></td>
            <td>${esc((b.bill_date || "").slice(0, 16).replace("T", " "))}</td>
            <td>${esc(b.customer_name)}</td>
            <td>${esc(b.customer_phone)}</td>
            <td>${esc(b.payment_mode)}</td>
            <td><strong>${money(b.total_amount)}</strong></td>
            <td><span class="badge ${b.status === "COMPLETED" ? "badge-ok" : "badge-warn"}">${esc(b.status)}</span></td>
            <td><button class="btn btn-outline btn-sm bill-link" data-uuid="${esc(b.uuid)}">View</button></td>
          </tr>`
        )
        .join("") || '<tr><td colspan="9" class="muted">No matching bills.</td></tr>';

    renderPager("pager-bills", res.pagination, (p) => {
      state.pages.bills = p;
      loadBills();
    });
  }

  async function loadStock() {
    const s = state.sorts.stock;
    const qs = currentFilterParams({
      page: state.pages.stock,
      per_page: 25,
      sort_by: s.by,
      sort_dir: s.dir,
      low_stock: $("chk-low-stock").checked ? "true" : "",
    });
    const res = await api(`/api/stock?${qs}`);
    $("tbl-stock").innerHTML =
      (res.items || [])
        .map(
          (it) => `<tr>
            <td>${esc(it.branch_code)}</td>
            <td>${esc(it.item_code)}</td>
            <td><strong>${esc(it.item_name)}</strong></td>
            <td>${esc(it.category)}</td>
            <td>${money(it.purchase_price)}</td>
            <td>${money(it.selling_price)}</td>
            <td><span class="badge ${it.is_low_stock ? "badge-bad" : "badge-ok"}">${it.stock_quantity}</span></td>
            <td>${it.reorder_level}</td>
            <td>${esc(it.status)}</td>
          </tr>`
        )
        .join("") || '<tr><td colspan="9" class="muted">No stock records.</td></tr>';

    renderPager("pager-stock", res.pagination, (p) => {
      state.pages.stock = p;
      loadStock();
    });
  }

  async function loadCustomers() {
    const s = state.sorts.customers;
    const qs = currentFilterParams({
      page: state.pages.customers,
      per_page: 25,
      sort_by: s.by,
      sort_dir: s.dir,
    });
    const res = await api(`/api/customers?${qs}`);
    $("customers-total-label").textContent = `${res.pagination.total} records`;
    $("tbl-customers").innerHTML =
      (res.items || [])
        .map(
          (c) => `<tr>
            <td>${esc(c.branch_code)}</td>
            <td>${esc(c.customer_code)}</td>
            <td><strong>${esc(c.customer_name)}</strong></td>
            <td>${esc(c.phone)}</td>
            <td>${esc(c.city)}</td>
            <td>${Number(c.loyalty_points || 0).toFixed(1)}</td>
            <td>${money(c.outstanding_amount)}</td>
          </tr>`
        )
        .join("") || '<tr><td colspan="7" class="muted">No customers found.</td></tr>';

    renderPager("pager-customers", res.pagination, (p) => {
      state.pages.customers = p;
      loadCustomers();
    });
  }

  async function loadAdminBranchesAndDevices() {
    const [brRes, devRes] = await Promise.all([api("/api/branches"), api("/api/devices")]);
    $("tbl-branches").innerHTML = (brRes.branches || [])
      .map(
        (b) => `<tr>
          <td><strong>${esc(b.code)}</strong></td>
          <td>${esc(b.name)}</td>
          <td>${esc(b.phone)}</td>
          <td><span class="badge ${b.is_active ? "badge-ok" : "badge-bad"}">${b.is_active ? "ACTIVE" : "INACTIVE"}</span></td>
        </tr>`
      )
      .join("");

    $("tbl-devices").innerHTML =
      (devRes.devices || [])
        .map(
          (d) => `<tr>
            <td>${esc(d.branch_code)}</td>
            <td>${esc(d.device_name)}</td>
            <td><code>${esc(d.api_key_prefix)}...</code></td>
            <td>${esc((d.last_seen_at || "Never").slice(0, 16).replace("T", " "))}</td>
            <td><span class="badge ${d.is_active ? "badge-ok" : "badge-bad"}">${d.is_active ? "ACTIVE" : "REVOKED"}</span></td>
            <td>${d.is_active ? `<button class="btn btn-danger btn-sm btn-revoke-dev" data-id="${d.id}">Revoke</button>` : "-"}</td>
          </tr>`
        )
        .join("") || '<tr><td colspan="6" class="muted">No devices registered.</td></tr>';
  }

  async function loadAdminUsers() {
    const res = await api("/api/users");
    $("tbl-users").innerHTML = (res.users || [])
      .map(
        (u) => `<tr>
          <td><strong>${esc(u.username)}</strong></td>
          <td>${esc(u.full_name)}</td>
          <td>${esc(u.role)}</td>
          <td>${esc(u.branch_name)}</td>
          <td><span class="badge ${u.is_active ? "badge-ok" : "badge-bad"}">${u.is_active ? "ACTIVE" : "INACTIVE"}</span></td>
          <td>${u.id !== state.user.id ? `<button class="btn btn-danger btn-sm btn-del-user" data-id="${u.id}">Delete</button>` : "-"}</td>
        </tr>`
      )
      .join("");
  }

  async function loadActivityLogs() {
    const qs = currentFilterParams({ per_page: 50 });
    const res = await api(`/api/activity-logs?${qs}`);
    $("tbl-activity").innerHTML =
      (res.items || [])
        .map(
          (l) => `<tr>
            <td>${esc((l.created_at || "").slice(0, 19).replace("T", " "))}</td>
            <td>${esc(l.branch_code)}</td>
            <td>${esc(l.actor_label)}</td>
            <td><span class="badge badge-warn">${esc(l.action)}</span></td>
            <td>${esc(l.entity_type)}</td>
            <td class="json-diff"><strong>New:</strong> ${esc((l.new_values || "").slice(0, 180))}</td>
          </tr>`
        )
        .join("") || '<tr><td colspan="6" class="muted">No activity logs yet.</td></tr>';
  }

  async function openBillDetail(billUuid) {
    const res = await api(`/api/bills/${billUuid}`);
    const b = res.bill;
    $("modal-bill-title").textContent = `Bill ${b.bill_number} (${b.branch_code})`;
    const itemsRows = (b.items || [])
      .map(
        (i) => `<tr>
          <td>${esc(i.item_code)}</td>
          <td>${esc(i.item_name)}</td>
          <td>${i.quantity}</td>
          <td>${money(i.unit_price)}</td>
          <td>${money(i.discount)}</td>
          <td><strong>${money(i.total_amount)}</strong></td>
        </tr>`
      )
      .join("");
    $("modal-bill-body").innerHTML = `
      <p><strong>Customer:</strong> ${esc(b.customer_name)} (${esc(b.customer_phone || "-")})</p>
      <p><strong>Date:</strong> ${esc((b.bill_date || "").replace("T", " ").slice(0, 19))} &nbsp;|&nbsp; <strong>Payment:</strong> ${esc(b.payment_mode)}</p>
      <div class="table-scroll" style="margin-top:0.75rem;">
        <table class="data-table">
          <thead><tr><th>Code</th><th>Item</th><th>Qty</th><th>Rate</th><th>Disc</th><th>Total</th></tr></thead>
          <tbody>${itemsRows || '<tr><td colspan="6" class="muted">No line items</td></tr>'}</tbody>
        </table>
      </div>
      <p style="text-align:right;margin-top:0.85rem;font-size:1.05rem;"><strong>Grand Total: ${money(b.total_amount)}</strong></p>
    `;
    $("bill-modal").classList.remove("hidden");
  }

  // Event wiring
  document.addEventListener("DOMContentLoaded", async () => {
    $("login-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      $("login-error").classList.add("hidden");
      try {
        const res = await api("/api/auth/login", {
          method: "POST",
          body: JSON.stringify({
            username: $("login-username").value.trim(),
            password: $("login-password").value,
          }),
        });
        await enterApp(res.user, res.csrf_token);
      } catch (err) {
        $("login-error").textContent = err.message;
        $("login-error").classList.remove("hidden");
      }
    });

    $("btn-logout").addEventListener("click", async () => {
      try {
        await api("/api/auth/logout", { method: "POST" });
      } catch (_) {}
      showLogin();
    });

    // Navigation & Mobile Drawer
    const closeDrawer = () => {
      $("sidebar").classList.remove("open");
      $("sidebar-backdrop").classList.add("hidden");
    };
    $("btn-menu-toggle").addEventListener("click", () => {
      $("sidebar").classList.toggle("open");
      $("sidebar-backdrop").classList.toggle("hidden");
    });
    $("sidebar-backdrop").addEventListener("click", closeDrawer);

    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.activeTab = btn.dataset.tab;
        $("page-title").textContent = btn.textContent.trim();
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
        $(`tab-${state.activeTab}`).classList.remove("hidden");
        closeDrawer();
        refreshActiveTab();
      });
    });

    $("btn-apply-filters").addEventListener("click", () => {
      state.pages = { bills: 1, stock: 1, customers: 1 };
      refreshActiveTab();
    });
    $("btn-reset-filters").addEventListener("click", () => {
      if (!$("filter-branch").disabled) $("filter-branch").value = "";
      $("filter-start").value = "";
      $("filter-end").value = "";
      $("filter-user").value = "";
      $("filter-search").value = "";
      state.pages = { bills: 1, stock: 1, customers: 1 };
      refreshActiveTab();
    });
    $("chk-low-stock").addEventListener("change", () => {
      state.pages.stock = 1;
      loadStock();
    });

    // Sortable headers
    document.querySelectorAll("table.sortable th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const tab = th.closest("table").dataset.tab;
        const field = th.dataset.sort;
        const cur = state.sorts[tab];
        cur.dir = cur.by === field && cur.dir === "asc" ? "desc" : "asc";
        cur.by = field;
        refreshActiveTab();
      });
    });

    // Dynamic row clicks (bill modal, revoke device, delete user)
    document.body.addEventListener("click", async (e) => {
      const billBtn = e.target.closest(".bill-link");
      if (billBtn) {
        e.preventDefault();
        openBillDetail(billBtn.dataset.uuid);
        return;
      }
      const revokeBtn = e.target.closest(".btn-revoke-dev");
      if (revokeBtn) {
        if (!confirm("Revoke this device API key? The POS terminal will stop syncing immediately.")) return;
        await api(`/api/devices/${revokeBtn.dataset.id}/revoke`, { method: "POST" });
        loadAdminBranchesAndDevices();
        return;
      }
      const delUserBtn = e.target.closest(".btn-del-user");
      if (delUserBtn) {
        if (!confirm("Delete this web user?")) return;
        await api(`/api/users/${delUserBtn.dataset.id}`, { method: "DELETE" });
        loadAdminUsers();
      }
    });

    $("btn-close-bill-modal").addEventListener("click", () => $("bill-modal").classList.add("hidden"));
    $("btn-refresh-logs").addEventListener("click", loadActivityLogs);

    $("form-new-branch").addEventListener("submit", async (e) => {
      e.preventDefault();
      await api("/api/branches", {
        method: "POST",
        body: JSON.stringify({
          code: $("new-branch-code").value.trim(),
          name: $("new-branch-name").value.trim(),
          phone: $("new-branch-phone").value.trim(),
          address: $("new-branch-address").value.trim(),
        }),
      });
      e.target.reset();
      await loadBranchesDropdown(true);
      loadAdminBranchesAndDevices();
    });

    $("form-new-device").addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await api("/api/devices", {
        method: "POST",
        body: JSON.stringify({
          branch_id: Number($("new-device-branch").value),
          device_name: $("new-device-name").value.trim(),
        }),
      });
      $("new-api-key-box").textContent = `Save this API key now (shown once): ${res.api_key}`;
      $("new-api-key-box").classList.remove("hidden");
      e.target.reset();
      loadAdminBranchesAndDevices();
    });

    $("form-new-user").addEventListener("submit", async (e) => {
      e.preventDefault();
      const brVal = $("new-user-branch").value;
      await api("/api/users", {
        method: "POST",
        body: JSON.stringify({
          username: $("new-user-username").value.trim(),
          full_name: $("new-user-fullname").value.trim(),
          password: $("new-user-password").value,
          role: $("new-user-role").value,
          branch_id: brVal ? Number(brVal) : null,
        }),
      });
      e.target.reset();
      loadAdminUsers();
    });

    // Check existing session on load
    try {
      const me = await api("/api/auth/me");
      if (me && me.user) {
        await enterApp(me.user, me.csrf_token);
      }
    } catch (_) {
      showLogin();
    }
  });
})();
