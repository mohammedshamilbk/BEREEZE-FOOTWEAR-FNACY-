# ============================================================
# pos_billing/utils/printer_manager.py
# ============================================================
"""
Unified System Printer Manager & Dispatcher for Bereeze Footwear POS.

Manages:
1. High-speed Windows registry-based enumeration of all physical & virtual printers.
2. System default printer detection (< 50ms).
3. Configuration persistence for:
   - POS Receipt Printer (Thermal 80mm/58mm or Laser/Inkjet)
   - Barcode Label Printer (Zebra, TSC, Roll, A4)
   - Auto-print toggle
4. Direct receipt rendering & spooling to physical Windows printers.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
import tkinter as tk
from tkinter import ttk, messagebox
from typing import TYPE_CHECKING, List, Dict, Any, Optional, Tuple

try:
    from PIL import Image, ImageDraw, ImageFont
    import PIL.PdfImagePlugin
    import PIL.PngImagePlugin
    _ = (PIL.PdfImagePlugin, PIL.PngImagePlugin)
except ImportError:
    Image = None  # type: ignore[assignment,misc]
    ImageDraw = None  # type: ignore[assignment,misc]
    ImageFont = None  # type: ignore[assignment,misc]

if TYPE_CHECKING:
    from ..database.models import Bill

logger = logging.getLogger(__name__)

_MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
_ASSETS_DIR = os.path.normpath(os.path.join(_MODULE_DIR, "..", "assets"))
PRINTER_SETTINGS_FILE = os.path.join(_ASSETS_DIR, "printer_settings.json")

_cached_printers: List[str] = []
_cached_default_printer: str = ""


# ─────────────────────────────────────────────────────────────
# 1. Fast Native Windows Printer Discovery
# ─────────────────────────────────────────────────────────────
def get_default_printer() -> str:
    """Instantly detect the Windows default system printer using winreg."""
    global _cached_default_printer
    if _cached_default_printer:
        return _cached_default_printer

    # 1. Native Windows Registry lookup (Fastest, zero dependencies, < 5ms)
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows NT\CurrentVersion\Windows")
        val, _ = winreg.QueryValueEx(key, "Device")
        winreg.CloseKey(key)
        if val:
            name = str(val).split(",")[0].strip()
            if name:
                _cached_default_printer = name
                return name
    except Exception as exc:
        logger.debug("winreg default printer lookup failed: %s", exc)

    # 2. win32print C-API fallback
    try:
        import win32print
        name = win32print.GetDefaultPrinter()
        if name:
            _cached_default_printer = name
            return name
    except Exception:
        pass

    # 3. PowerShell fallback
    try:
        cmd = ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Printer | Where-Object {$_.Default -eq $true}).Name"]
        creationflags = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        out = subprocess.check_output(cmd, text=True, creationflags=creationflags, timeout=4).strip()
        if out:
            _cached_default_printer = out
            return out
    except Exception:
        pass

    return "System Default Printer"


def get_available_printers(force_refresh: bool = False) -> List[str]:
    """
    Enumerate all connected physical and virtual Windows system printers.
    Uses native Windows Registry query for instant zero-lag response.
    """
    global _cached_printers
    if _cached_printers and not force_refresh:
        return _cached_printers

    printers: List[str] = []
    def_printer = get_default_printer()

    # 1. Fast Native Windows Registry enumeration (HKCU\...\Devices)
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows NT\CurrentVersion\Devices")
        count = winreg.QueryInfoKey(key)[1]
        for i in range(count):
            name, _, _ = winreg.EnumValue(key, i)
            clean = name.strip()
            if clean and clean not in printers:
                printers.append(clean)
        winreg.CloseKey(key)
    except Exception as exc:
        logger.debug("winreg printer enumeration failed: %s", exc)

    # 2. win32print fallback
    if not printers:
        try:
            import win32print
            flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
            for printer_info in win32print.EnumPrinters(flags):
                name = printer_info[2]
                if name and name not in printers:
                    printers.append(name.strip())
        except Exception:
            pass

    # 3. PowerShell fallback
    if not printers:
        try:
            cmd = ["powershell", "-NoProfile", "-Command", "Get-Printer | Select-Object -ExpandProperty Name"]
            creationflags = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
            out = subprocess.check_output(cmd, text=True, creationflags=creationflags, timeout=5)
            for line in out.splitlines():
                clean = line.strip()
                if clean and clean not in printers:
                    printers.append(clean)
        except Exception:
            pass

    # Fallback placeholder if no printers configured on system
    if not printers:
        printers = ["System Default Printer", "Microsoft Print to PDF"]

    # Put default printer first in the list
    if def_printer and def_printer in printers:
        printers.remove(def_printer)
        printers.insert(0, def_printer)

    _cached_printers = printers
    return _cached_printers


# ─────────────────────────────────────────────────────────────
# 2. Settings Persistence
# ─────────────────────────────────────────────────────────────
def load_printer_settings() -> Dict[str, Any]:
    """Load printer settings from JSON file or return sensible system defaults."""
    sys_def = get_default_printer()
    default_settings = {
        "pos_receipt_printer": sys_def,
        "barcode_printer": sys_def,
        "auto_print_bill": False,
        "receipt_paper_size": "80mm Thermal (Standard)",
        "copies": 1,
    }

    if os.path.exists(PRINTER_SETTINGS_FILE):
        try:
            with open(PRINTER_SETTINGS_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                default_settings.update(saved)
        except Exception as exc:
            logger.warning("Could not read %s: %s", PRINTER_SETTINGS_FILE, exc)

    # Validate that selected printers still exist on the system
    avail = get_available_printers()
    if default_settings["pos_receipt_printer"] not in avail and avail:
        default_settings["pos_receipt_printer"] = avail[0]
    if default_settings["barcode_printer"] not in avail and avail:
        default_settings["barcode_printer"] = avail[0]

    return default_settings


def save_printer_settings(settings: Dict[str, Any]) -> bool:
    """Save printer settings to JSON file."""
    try:
        os.makedirs(os.path.dirname(PRINTER_SETTINGS_FILE), exist_ok=True)
        with open(PRINTER_SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)

        # Also sync barcode_printer into barcode_settings.json for Barcode Print frame
        barcode_cfg_file = "pos_billing/assets/barcode_settings.json"
        b_settings = {}
        if os.path.exists(barcode_cfg_file):
            try:
                with open(barcode_cfg_file, "r", encoding="utf-8") as bf:
                    b_settings = json.load(bf)
            except Exception:
                pass
        b_settings["selected_printer"] = settings.get("barcode_printer", get_default_printer())
        try:
            with open(barcode_cfg_file, "w", encoding="utf-8") as bf:
                json.dump(b_settings, bf, indent=2)
        except Exception:
            pass

        return True
    except Exception as exc:
        logger.error("Failed saving printer settings: %s", exc)
        return False


# ─────────────────────────────────────────────────────────────
# 3. Receipt Image Rendering (Ready for Thermal & Laser)
# ─────────────────────────────────────────────────────────────
def render_receipt_image(
    bill: Bill,
    paid: Optional[float] = None,
    change: float = 0.0,
    width_px: int = 576
) -> Image.Image:
    """
    Render a crisp, high-resolution thermal/standard receipt image for physical printing.
    Standard 80mm thermal printers = 576px at 203 DPI.
    """
    if Image is None or ImageDraw is None:
        raise ImportError("PIL (Pillow) is required for receipt rendering.")

    if paid is None:
        paid = bill.paid_amount or bill.total_amount

    # Font setup with graceful fallbacks
    def _font(size: int, bold: bool = False):
        try:
            name = "segoeuib.ttf" if bold else "segoeui.ttf"
            return ImageFont.truetype(name, size)
        except Exception:
            try:
                name = "arialbd.ttf" if bold else "arial.ttf"
                return ImageFont.truetype(name, size)
            except Exception:
                return ImageFont.load_default()

    f_title = _font(24, bold=True)
    f_sub = _font(13)
    f_bold = _font(15, bold=True)
    f_norm = _font(14)
    f_small = _font(12)
    f_tot = _font(20, bold=True)

    # Initial height estimation, can expand
    lines_count = len(bill.bill_items)
    est_height = 800 + (lines_count * 36) + 260

    img = Image.new("RGB", (width_px, est_height), "white")
    draw = ImageDraw.Draw(img)

    y = 20

    def draw_text_center(text: str, font, fill="black") -> None:
        nonlocal y
        bbox = draw.textbbox((0, 0), text, font=font)
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        draw.text(((width_px - w) // 2, y), text, font=font, fill=fill)
        y += int(h + 6)

    def draw_line(char="=", count=42) -> None:
        draw_text_center(char * count, f_small, fill="#64748B")

    # Header
    draw_text_center("BEREEZE FOOTWEAR FANCY", f_title, fill="#0F172A")
    draw_text_center("Anar Complex, Naya Bazar, Melparamba", f_sub, fill="#475569")
    draw_text_center("Kasaragod, Kerala, India - 671317", f_sub, fill="#475569")
    draw_text_center("Mob: +91 8086790086 | GSTIN: UNREGISTERED", f_sub, fill="#475569")
    draw_line("-")

    # Bill Info
    date_str = bill.bill_date.strftime("%d-%b-%Y  %I:%M %p") if hasattr(bill.bill_date, "strftime") else str(bill.bill_date)
    draw.text((20, y), f"Invoice No : {bill.bill_number}", font=f_bold, fill="#0F172A")
    y += 24
    draw.text((20, y), f"Date/Time  : {date_str}", font=f_norm, fill="#334155")
    y += 22
    draw.text((20, y), f"Customer   : {bill.customer_name or 'Cash Customer'}", font=f_norm, fill="#334155")
    y += 22

    pmode = bill.payment_mode or "CASH"
    draw.text((20, y), f"Pay Method : {pmode}", font=f_bold, fill="#0D9488")
    y += 28

    draw_line("=")

    # Table Header
    draw.text((20, y), "ITEM", font=f_bold, fill="#0F172A")
    draw.text((310, y), "QTY", font=f_bold, fill="#0F172A")
    draw.text((380, y), "RATE", font=f_bold, fill="#0F172A")
    draw.text((475, y), "TOTAL", font=f_bold, fill="#0F172A")
    y += 24
    draw_line("-")

    # Items
    for item in bill.bill_items:
        name = item.item_name[:24]
        draw.text((20, y), name, font=f_norm, fill="#1E293B")
        draw.text((320, y), str(item.quantity), font=f_norm, fill="#1E293B")
        draw.text((380, y), f"{item.unit_price:.1f}", font=f_norm, fill="#1E293B")
        draw.text((475, y), f"{item.total_amount:.2f}", font=f_bold, fill="#1E293B")
        y += 26

    draw_line("-")

    # Totals Section
    def draw_total_row(label: str, val_str: str, font, fill="#0F172A"):
        nonlocal y
        draw.text((120, y), label, font=font, fill=fill)
        bbox = draw.textbbox((0, 0), val_str, font=font)
        val_w = bbox[2] - bbox[0]
        draw.text((width_px - 35 - val_w, y), val_str, font=font, fill=fill)
        y += 26

    draw_total_row("Subtotal:", f"Rs. {bill.subtotal:,.2f}", f_norm)
    if bill.total_discount > 0:
        draw_total_row("Discount:", f"- Rs. {bill.total_discount:,.2f}", f_norm, fill="#16A34A")

    draw_line("=")
    draw_total_row("GRAND TOTAL:", f"Rs. {bill.total_amount:,.2f}", f_tot, fill="#0F766E")
    draw_line("-")

    draw_total_row("Amount Paid:", f"Rs. {paid:,.2f}", f_bold)
    if change > 0:
        draw_total_row("Change Return:", f"Rs. {change:,.2f}", f_bold, fill="#D97706")

    draw_line("-")

    # Official Store UPI QR Code
    try:
        from .qr_generator import get_receipt_qr_image
        qr_img, _, _ = get_receipt_qr_image(bill.payment_mode, bill.total_amount, bill.bill_number, size=(160, 160))
        img.paste(qr_img, ((width_px - 160) // 2, y))
        y += 168
        draw_text_center("Scan with any UPI app (GPay/PhonePe/Paytm)", f_small, fill="#475569")
        draw_text_center("IndusInd Bank | UPI: Pos.11400001@indus", f_small, fill="#0F766E")
        draw_line("-")
    except Exception as exc:
        logger.debug("QR pasting skipped in receipt: %s", exc)

    # Store Footer
    draw_text_center("Thank You For Shopping With Us!", f_bold, fill="#0F172A")
    draw_text_center("Goods once sold can be exchanged within 7 days", f_small, fill="#64748B")
    draw_text_center("*** Powered by Bereeze Footwear POS ***", f_small, fill="#94A3B8")
    y += 20

    # Crop to exact rendered height
    final_img = img.crop((0, 0, width_px, y))
    return final_img


# ─────────────────────────────────────────────────────────────
# 4. Spooling to System Printer
# ─────────────────────────────────────────────────────────────
def print_receipt_to_system_printer(
    bill: Bill,
    printer_name: Optional[str] = None,
    paid: Optional[float] = None,
    change: float = 0.0,
    copies: int = 1
) -> Tuple[bool, str]:
    """
    Render receipt and spool it directly to the designated Windows system printer.
    """
    if not printer_name:
        settings = load_printer_settings()
        printer_name = settings.get("pos_receipt_printer") or get_default_printer()

    clean_printer = printer_name.strip()

    try:
        receipt_img = render_receipt_image(bill, paid, change)
    except Exception as exc:
        return False, f"Receipt image rendering failed: {exc}"

    temp_dir = tempfile.gettempdir()
    pdf_path = os.path.join(temp_dir, f"pos_bill_{bill.bill_number}_{os.getpid()}.pdf")

    try:
        receipt_img.save(pdf_path, format="PDF", resolution=203.0)
    except Exception:
        png_path = os.path.join(temp_dir, f"pos_bill_{bill.bill_number}_{os.getpid()}.png")
        receipt_img.save(png_path, format="PNG")
        pdf_path = png_path

    # Method 1: Windows ShellExecute printto
    try:
        import win32api
        for _ in range(max(1, copies)):
            win32api.ShellExecute(0, "printto", pdf_path, f'"{clean_printer}"', ".", 0)
        return True, f"Spooling bill {bill.bill_number} to printer '{clean_printer}'."
    except Exception as exc:
        logger.debug("win32api printto skipped: %s", exc)

    # Method 2: PowerShell Start-Process PrintTo
    try:
        cmd = [
            "powershell", "-NoProfile", "-Command",
            f"Start-Process -FilePath '{pdf_path}' -Verb PrintTo -ArgumentList '\"{clean_printer}\"' -PassThru | Out-Null"
        ]
        creationflags = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        for _ in range(max(1, copies)):
            subprocess.run(cmd, creationflags=creationflags, timeout=8)
        return True, f"Sent receipt for Bill {bill.bill_number} to '{clean_printer}'."
    except Exception as exc:
        logger.debug("PowerShell PrintTo failed: %s", exc)

    # Method 3: os.startfile print
    try:
        if hasattr(os, "startfile"):
            for _ in range(max(1, copies)):
                os.startfile(pdf_path, "print")
            return True, f"Sent receipt for Bill {bill.bill_number} to default printer ({clean_printer})."
    except Exception as exc:
        logger.debug("os.startfile failed: %s", exc)

    return False, f"Could not print to '{clean_printer}'. Please check printer connection."


# ─────────────────────────────────────────────────────────────
# 5. Interactive Printer Settings Dialog
# ─────────────────────────────────────────────────────────────
def open_printer_settings_dialog(parent: Any, on_save_cb: Any = None, on_save_callback: Any = None) -> None:
    """Open a unified Printer Configuration dialog."""
    callback = on_save_cb or on_save_callback
    top_parent = parent.winfo_toplevel() if hasattr(parent, "winfo_toplevel") else parent
    dlg = tk.Toplevel(top_parent)
    dlg.title("⚙️ Optical & System Printer Settings")
    dlg.geometry("520x460")
    dlg.configure(bg="#F8FAFC")
    dlg.resizable(False, False)
    dlg.transient(top_parent)
    dlg.grab_set()

    # Center window
    dlg.update_idletasks()
    try:
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        x = max(0, px + (pw - 520) // 2)
        y = max(0, py + (ph - 460) // 2)
        dlg.geometry(f"520x460+{x}+{y}")
    except Exception:
        pass

    # Header
    top = tk.Frame(dlg, bg="#0D9488", padx=20, pady=14)
    top.pack(fill=tk.X)
    tk.Label(
        top, text="⚙️ SYSTEM PRINTER SETTINGS", font=("Segoe UI", 14, "bold"), fg="white", bg="#0D9488"
    ).pack(anchor="w")
    tk.Label(
        top, text="Configure connected thermal receipt & barcode label printers",
        font=("Segoe UI", 9), fg="#CCFBF1", bg="#0D9488"
    ).pack(anchor="w", pady=(2, 0))

    body = tk.Frame(dlg, bg="#F8FAFC", padx=24, pady=18)
    body.pack(fill=tk.BOTH, expand=True)

    settings = load_printer_settings()
    printers = get_available_printers(force_refresh=True)

    # 1. POS Sale Receipt Printer
    tk.Label(body, text="🛒 POS Sale Receipt Printer:", font=("Segoe UI", 10, "bold"), bg="#F8FAFC", fg="#1E293B").pack(anchor="w", pady=(4, 2))
    pos_printer_var = tk.StringVar(value=settings.get("pos_receipt_printer", ""))
    cb_pos = ttk.Combobox(body, textvariable=pos_printer_var, values=printers, state="readonly", font=("Segoe UI", 10))
    cb_pos.pack(fill=tk.X, pady=(0, 10))
    if pos_printer_var.get() not in printers and printers:
        pos_printer_var.set(printers[0])

    # 2. Barcode Label Printer
    tk.Label(body, text="🏷️ Barcode Print Label Printer:", font=("Segoe UI", 10, "bold"), bg="#F8FAFC", fg="#1E293B").pack(anchor="w", pady=(4, 2))
    barcode_printer_var = tk.StringVar(value=settings.get("barcode_printer", ""))
    cb_barcode = ttk.Combobox(body, textvariable=barcode_printer_var, values=printers, state="readonly", font=("Segoe UI", 10))
    cb_barcode.pack(fill=tk.X, pady=(0, 10))
    if barcode_printer_var.get() not in printers and printers:
        barcode_printer_var.set(printers[0])

    # 3. Receipt Paper Format
    tk.Label(body, text="📄 Receipt Paper Width / Format:", font=("Segoe UI", 10, "bold"), bg="#F8FAFC", fg="#1E293B").pack(anchor="w", pady=(4, 2))
    paper_var = tk.StringVar(value=settings.get("receipt_paper_size", "80mm Thermal (Standard)"))
    cb_paper = ttk.Combobox(
        body, textvariable=paper_var,
        values=["80mm Thermal (Standard)", "58mm Thermal (Compact)", "A4 Laser / Desktop"],
        state="readonly", font=("Segoe UI", 10)
    )
    cb_paper.pack(fill=tk.X, pady=(0, 10))

    # 4. Auto Print on Completion Toggle
    auto_print_var = tk.BooleanVar(value=settings.get("auto_print_bill", False))
    chk_auto = tk.Checkbutton(
        body, text="⚡ Automatically print receipt immediately when bill is completed",
        variable=auto_print_var, font=("Segoe UI", 9), bg="#F8FAFC", fg="#334155", activebackground="#F8FAFC"
    )
    chk_auto.pack(anchor="w", pady=(6, 14))

    # Test Print Buttons
    test_frame = tk.Frame(body, bg="#F8FAFC")
    test_frame.pack(fill=tk.X, pady=(0, 16))

    def _test_pos_print():
        pr = pos_printer_var.get()
        if not pr:
            messagebox.showwarning("Select Printer", "Please select a POS Receipt printer first.", parent=dlg)
            return
        from ..database.models import Bill, BillItem
        from datetime import datetime
        dummy = Bill("TEST-INV-001", "SALES", 1, "Test Customer", total_amount=1200.0, subtotal=1200.0)
        dummy.bill_date = datetime.now()
        dummy.add_bill_item(BillItem(1, "TEST01", "Sample Running Shoes", 1, 1200.0))
        dummy.payment_mode = "CASH"
        success, msg = print_receipt_to_system_printer(dummy, printer_name=pr, paid=1200.0, change=0.0)
        if success:
            messagebox.showinfo("Test Print Sent", f"Successfully sent test receipt to '{pr}'.", parent=dlg)
        else:
            messagebox.showerror("Test Print Error", msg, parent=dlg)

    def _test_barcode_print():
        pr = barcode_printer_var.get()
        if not pr:
            messagebox.showwarning("Select Printer", "Please select a Barcode printer first.", parent=dlg)
            return
        from .barcode_printer import render_print_sheet, print_to_system_printer
        dummy_items = [{"item_code": "SHOE001", "item_name": "Test Running Shoes", "selling_price": 1999.0, "size": "9", "barcode": "8901234567890", "label_qty": 1}]
        pages = render_print_sheet(dummy_items)
        success, msg = print_to_system_printer(pages, pr, copies=1)
        if success:
            messagebox.showinfo("Test Print Sent", f"Successfully sent test barcode label to '{pr}'.", parent=dlg)
        else:
            messagebox.showerror("Test Print Error", msg, parent=dlg)

    tk.Button(
        test_frame, text="🧪 Test POS Receipt Print", font=("Segoe UI", 9), bg="#E2E8F0", fg="#1E293B",
        relief=tk.FLAT, cursor="hand2", padx=10, pady=5, command=_test_pos_print
    ).pack(side=tk.LEFT, padx=(0, 6))

    tk.Button(
        test_frame, text="🧪 Test Barcode Label Print", font=("Segoe UI", 9), bg="#E2E8F0", fg="#1E293B",
        relief=tk.FLAT, cursor="hand2", padx=10, pady=5, command=_test_barcode_print
    ).pack(side=tk.LEFT)

    # Footer Buttons
    footer = tk.Frame(dlg, bg="#F1F5F9", padx=16, pady=12, bd=1)
    footer.pack(fill=tk.X, side=tk.BOTTOM)

    def _save():
        new_s = {
            "pos_receipt_printer": pos_printer_var.get(),
            "barcode_printer": barcode_printer_var.get(),
            "auto_print_bill": auto_print_var.get(),
            "receipt_paper_size": paper_var.get(),
        }
        if save_printer_settings(new_s):
            messagebox.showinfo("Settings Saved", f"Printer Configuration Saved Successfully!\n\n• POS Receipt: {new_s['pos_receipt_printer']}\n• Barcode Labels: {new_s['barcode_printer']}", parent=dlg)
            if callback:
                try:
                    callback()
                except Exception:
                    pass
            dlg.destroy()
        else:
            messagebox.showerror("Error", "Could not save printer settings.", parent=dlg)

    tk.Button(
        footer, text="💾 Save Configuration", font=("Segoe UI", 10, "bold"),
        bg="#0D9488", fg="white", activebackground="#0F766E", activeforeground="white",
        relief=tk.FLAT, cursor="hand2", padx=16, pady=6, command=_save
    ).pack(side=tk.RIGHT, padx=(6, 0))

    tk.Button(
        footer, text="Cancel", font=("Segoe UI", 10),
        bg="#94A3B8", fg="white", activebackground="#64748B", activeforeground="white",
        relief=tk.FLAT, cursor="hand2", padx=14, pady=6, command=dlg.destroy
    ).pack(side=tk.RIGHT)
