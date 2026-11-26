# pos_billing/sync_client/status_widget.py
"""
Compact Tkinter Sync Status Indicator Widget.

Displays: Online / Offline / Syncing / Pending count in the existing top bar
without altering any billing UI or workflows. Clicking opens a lightweight
configuration & manual sync modal.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox

from .config import SyncConfig, load_sync_config, save_sync_config
from .worker import get_sync_worker, start_sync_worker


class SyncStatusWidget(tk.Frame):
    """Non-intrusive sync status pill for Tkinter topbars."""

    _PALETTE = {
        "ONLINE": ("#065F46", "#D1FAE5", "● Online"),
        "OFFLINE": ("#991B1B", "#FEE2E2", "● Offline"),
        "SYNCING": ("#1E40AF", "#DBEAFE", "↻ Syncing"),
        "DISABLED": ("#334155", "#E2E8F0", "○ Local Mode"),
    }

    def __init__(self, parent: tk.Widget, poll_ms: int = 2000) -> None:
        super().__init__(parent, bg="#E2E8F0", padx=8, pady=3, cursor="hand2")
        self._poll_ms = poll_ms
        self._after_id: str | None = None

        self._label = tk.Label(
            self,
            text="○ Local Mode | Pending: 0",
            font=("Segoe UI", 8, "bold"),
            bg="#E2E8F0",
            fg="#334155",
            cursor="hand2",
        )
        self._label.pack()

        self.bind("<Button-1>", self._on_click)
        self._label.bind("<Button-1>", self._on_click)
        self.bind("<Destroy>", self._on_destroy)

        # Ensure background sync worker is running
        start_sync_worker()
        self._refresh()

    def _refresh(self) -> None:
        try:
            if not self.winfo_exists():
                return
            worker = get_sync_worker()
            worker.refresh_pending_count()
            snap = worker.get_status()
            fg, bg, prefix = self._PALETTE.get(snap.state, self._PALETTE["OFFLINE"])
            self.config(bg=bg)
            self._label.config(
                bg=bg,
                fg=fg,
                text=f"{prefix} | Pending: {snap.pending_count}",
            )
            self._after_id = self.after(self._poll_ms, self._refresh)
        except Exception:
            pass

    def _on_destroy(self, _event=None) -> None:
        if self._after_id:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _on_click(self, _event=None) -> None:
        _SyncConfigDialog(self)


class _SyncConfigDialog(tk.Toplevel):
    """Lightweight modal to view sync status, trigger sync, or set branch API key."""

    def __init__(self, parent: tk.Widget) -> None:
        super().__init__(parent)
        self.title("Cloud Sync Status & Branch Settings")
        self.geometry("430x340")
        self.resizable(False, False)
        self.configure(bg="#F8FAFC")

        worker = get_sync_worker()
        snap = worker.get_status()
        cfg = load_sync_config()

        tk.Label(
            self,
            text="☁️ Branch Cloud Sync",
            font=("Segoe UI", 13, "bold"),
            bg="#F8FAFC",
            fg="#0F172A",
        ).pack(anchor="w", padx=18, pady=(14, 4))

        info = (
            f"Status: {snap.state}   |   Pending Queue: {snap.pending_count}\n"
            f"Last Sync: {snap.last_sync_at or 'Never'}"
        )
        if snap.last_error:
            info += f"\nLast Error: {snap.last_error[:90]}"
        tk.Label(
            self,
            text=info,
            font=("Segoe UI", 9),
            bg="#F8FAFC",
            fg="#475569",
            justify="left",
        ).pack(anchor="w", padx=18, pady=(0, 10))

        frm = tk.Frame(self, bg="#F8FAFC", padx=18)
        frm.pack(fill="x")

        self._enabled = tk.BooleanVar(value=cfg.enabled)
        tk.Checkbutton(
            frm,
            text="Enable background cloud sync",
            variable=self._enabled,
            bg="#F8FAFC",
            font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))

        fields = [
            ("Central Server URL:", cfg.central_url),
            ("Branch Code:", cfg.branch_code),
            ("Device API Key:", cfg.api_key),
            ("Interval (sec):", str(cfg.sync_interval_seconds)),
        ]
        self._entries: dict[str, tk.Entry] = {}
        for idx, (lbl, val) in enumerate(fields, start=1):
            tk.Label(frm, text=lbl, bg="#F8FAFC", font=("Segoe UI", 9)).grid(
                row=idx, column=0, sticky="w", pady=4
            )
            e = tk.Entry(frm, width=32, font=("Segoe UI", 9), show="•" if "Key" in lbl else "")
            e.insert(0, val)
            e.grid(row=idx, column=1, padx=(8, 0), pady=4)
            self._entries[lbl] = e

        btns = tk.Frame(self, bg="#F8FAFC", pady=14)
        btns.pack(fill="x", padx=18)

        tk.Button(
            btns,
            text="Save & Sync Now",
            bg="#0D9488",
            fg="white",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            padx=12,
            pady=6,
            command=self._save_and_sync,
        ).pack(side="left")

        tk.Button(
            btns,
            text="Close",
            bg="#E2E8F0",
            fg="#0F172A",
            font=("Segoe UI", 9),
            relief="flat",
            padx=12,
            pady=6,
            command=self.destroy,
        ).pack(side="right")

        self.transient(parent.winfo_toplevel())
        self.grab_set()

    def _save_and_sync(self) -> None:
        try:
            interval = max(3, int(self._entries["Interval (sec):"].get().strip() or 15))
        except ValueError:
            messagebox.showerror("Invalid Interval", "Interval must be a number of seconds.", parent=self)
            return

        old = load_sync_config()
        new_cfg = SyncConfig(
            enabled=self._enabled.get(),
            central_url=self._entries["Central Server URL:"].get().strip().rstrip("/"),
            branch_code=self._entries["Branch Code:"].get().strip() or "BR-001",
            branch_name=old.branch_name,
            device_name=old.device_name,
            api_key=self._entries["Device API Key:"].get().strip(),
            sync_interval_seconds=interval,
            batch_size=old.batch_size,
            request_timeout_seconds=old.request_timeout_seconds,
            base_backoff_seconds=old.base_backoff_seconds,
            max_backoff_seconds=old.max_backoff_seconds,
        )
        save_sync_config(new_cfg)
        get_sync_worker().reload_config()
        messagebox.showinfo("Saved", "Sync settings updated. Background sync triggered.", parent=self)
        self.destroy()
