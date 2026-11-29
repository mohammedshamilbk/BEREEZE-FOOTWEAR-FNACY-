# ============================================================
# pos_billing/utils/qr_generator.py
# ============================================================
"""
Dynamic UPI Payment QR Code Generator.

Decodes merchant VPA (UPI ID) from existing static QR assets (`store_qr.jpg` / `.png`)
or configuration files, and dynamically generates high-resolution UPI QR codes with
the exact bill amount (`&am=...`) embedded. When customers scan these dynamic QR codes
using Google Pay, PhonePe, Paytm, or BHIM, the exact bill amount is pre-filled automatically.
"""

from __future__ import annotations

import logging
import os
import urllib.parse
import tkinter as tk
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from PIL import Image
    from ..database.models import Bill

logger = logging.getLogger(__name__)

_MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
_ASSETS_DIR = os.path.normpath(os.path.join(_MODULE_DIR, "..", "assets"))


def get_store_upi_id() -> tuple[str, str]:
    """
    Retrieve the store's VPA (UPI ID) and Payee Name.
    Default: `Pos.11400001@indus` and `Bereeze Footwear Fancy`.
    """
    default_upi = "Pos.11400001@indus"
    default_name = "Bereeze Footwear Fancy"

    # 1. Check text file override
    txt_path = os.path.join(_ASSETS_DIR, "store_upi_id.txt")
    if os.path.exists(txt_path):
        try:
            with open(txt_path, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if content:
                    parts = content.split("||")
                    upi_id = parts[0].strip()
                    payee_name = parts[1].strip() if len(parts) > 1 else default_name
                    return upi_id, payee_name
        except Exception as exc:
            logger.warning("Failed reading %s: %s", txt_path, exc)

    # 2. Try decoding from static image assets
    for img_name in ("official_indusind_qr.jpg", "store_qr.jpg", "store_qr.png"):
        img_path = os.path.join(_ASSETS_DIR, img_name)
        if os.path.exists(img_path):
            decoded_uri = ""
            # Try pyzbar first
            try:
                import pyzbar.pyzbar as pyzbar
                from PIL import Image
                img = Image.open(img_path)
                decoded = pyzbar.decode(img)
                if decoded:
                    decoded_uri = decoded[0].data.decode("utf-8", errors="ignore")
            except Exception:
                pass

            # Try OpenCV detector if pyzbar didn't yield result
            if not decoded_uri:
                try:
                    import cv2
                    cv_img = cv2.imread(img_path)
                    if cv_img is not None:
                        detector = cv2.QRCodeDetector()
                        data, _, _ = detector.detectAndDecode(cv_img)
                        if data:
                            decoded_uri = data
                except Exception:
                    pass

            if decoded_uri and "pa=" in decoded_uri:
                try:
                    parsed = urllib.parse.urlparse(decoded_uri)
                    qs = urllib.parse.parse_qs(parsed.query)
                    pa = qs.get("pa", [default_upi])[0]
                    pn = qs.get("pn", [default_name])[0]
                    return pa, pn
                except Exception as exc:
                    logger.warning("Failed parsing decoded QR URI %s: %s", decoded_uri, exc)

    return default_upi, default_name


def generate_upi_qr(
    amount: float,
    bill_number: str = "",
    size: tuple[int, int] = (160, 160),
    show_center_badge: bool = True,
) -> tuple[Image.Image, str, str]:
    """
    Generate a dynamic UPI QR Code PIL Image with the exact bill amount (`am`) pre-set.

    Args:
        amount: The exact amount due for UPI payment.
        bill_number: Optional invoice / bill reference number for transaction note.
        size: Target (width, height) tuple to resize the generated PIL image.
        show_center_badge: Draw clean amount pill badge in center of QR code.

    Returns:
        (pil_image, upi_uri, upi_id)
    """
    import qrcode
    from PIL import Image, ImageDraw, ImageFont

    upi_id, payee_name = get_store_upi_id()
    amount_clean = max(0.0, float(amount))

    query_params = {
        "pa": upi_id,
        "pn": payee_name,
        "am": f"{amount_clean:.2f}",
        "cu": "INR",
    }
    if bill_number:
        query_params["tn"] = f"Invoice {bill_number}"
        query_params["tr"] = bill_number

    upi_uri = f"upi://pay?{urllib.parse.urlencode(query_params)}"

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H if show_center_badge else qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=2,
    )
    qr.add_data(upi_uri)
    qr.make(fit=True)

    img = qr.make_image(fill_color="#0F172A", back_color="white").convert("RGB")

    # Draw centered amount badge onto the QR code image
    if show_center_badge and amount_clean > 0:
        w, h = img.size
        draw = ImageDraw.Draw(img)
        amt_str = f"₹ {amount_clean:,.0f}" if amount_clean == int(amount_clean) else f"₹ {amount_clean:,.2f}"
        font: Any
        try:
            font = ImageFont.truetype("segoeui.ttf", max(18, int(w * 0.075)))
        except Exception:
            font = ImageFont.load_default()

        bbox = draw.textbbox((0, 0), amt_str, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        bw = tw + 26
        bh = th + 14
        bx = (w - bw) // 2
        by = (h - bh) // 2

        draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=8, fill="white", outline="#0D9488", width=3)
        draw.text((bx + (bw - tw) // 2, by + (bh - th) // 2), amt_str, fill="#0F766E", font=font)

    img = img.resize(size, Image.Resampling.LANCZOS)
    return img, upi_uri, upi_id


def generate_upi_qr_data_url(vpa: str, payee_name: str, amount: float) -> str:
    """Generate base64 PNG data URL string for dynamic UPI QR Code."""
    import base64
    import io
    import qrcode

    query_params = {
        "pa": vpa,
        "pn": payee_name,
        "am": f"{max(0.0, float(amount)):.2f}",
        "cu": "INR",
    }
    upi_uri = f"upi://pay?{urllib.parse.urlencode(query_params)}"
    qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=6, border=2)
    qr.add_data(upi_uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0F172A", back_color="white")
    
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64_str = base64.b64encode(buf.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{b64_str}"



def get_official_store_qr_image(size: tuple[int, int] = (250, 250)) -> Optional[Image.Image]:
    """Load the store's official IndusInd QR code image uploaded by the merchant."""
    from PIL import Image
    for fname in ("official_indusind_qr.jpg", "store_qr.jpg", "store_qr.png"):
        fpath = os.path.join(_ASSETS_DIR, fname)
        if os.path.exists(fpath):
            try:
                img = Image.open(fpath).convert("RGB")
                return img.resize(size, Image.Resampling.LANCZOS)
            except Exception as exc:
                logger.warning("Failed loading %s: %s", fpath, exc)
    return None


def get_receipt_qr_image(
    payment_mode: str,
    amount: float,
    bill_number: str = "",
    size: tuple[int, int] = (160, 160)
) -> tuple[Image.Image, str, str]:
    """
    Return QR Code image and label text based on payment mode for receipt preview and printing:
    For UPI or Split payments, returns dynamic QR with exact UPI amount locked in.
    """
    upi_id, _ = get_store_upi_id()
    pm_upper = str(payment_mode or "").strip().upper()

    # Calculate exact UPI portion
    upi_amount = amount
    if "SPLIT" in pm_upper:
        from .payment_helper import parse_payment_breakdown
        bd = parse_payment_breakdown(payment_mode, amount)
        upi_amount = bd.get("UPI", amount)

    if "UPI" in pm_upper or pm_upper in ("ONLINE", "GPAY", "PHONEPE", "PAYTM"):
        img, upi_uri, _ = generate_upi_qr(
            amount=upi_amount,
            bill_number=bill_number,
            size=size,
            show_center_badge=True
        )
        return img, upi_uri, f"⚡ UPI Locked: ₹ {upi_amount:,.2f} | {upi_id}"

    # Cash mode / fallback: official store standee QR
    official_img = get_official_store_qr_image(size)
    if official_img is not None:
        return official_img, f"upi://pay?pa={upi_id}&cu=INR", f"📱 Store UPI: {upi_id}"

    return generate_upi_qr(amount=amount, bill_number=bill_number, size=size, show_center_badge=False)


def show_live_upi_dialog(
    parent: Any,
    bill: Bill,
    custom_amount: Optional[float] = None,
    note: str = "",
    on_complete_callback=None
) -> None:
    """
    Display an interactive modal popup with the merchant's official IndusInd QR code
    and pre-filled bill amount for instant customer scanning.
    """
    from PIL import ImageTk

    target_amount = custom_amount if custom_amount is not None else bill.total_amount
    upi_id, payee_name = get_store_upi_id()

    dlg = tk.Toplevel(parent)
    dlg.title(f"📱 UPI Payment – Bill {bill.bill_number}")
    dlg.configure(bg="#F8FAFC")
    dlg.geometry("460x640")
    dlg.minsize(420, 580)
    dlg.resizable(False, False)

    # Center dialog on parent window
    dlg.update_idletasks()
    try:
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        x = max(0, px + (pw - 460) // 2)
        y = max(0, py + (ph - 640) // 2)
        dlg.geometry(f"460x640+{x}+{y}")
    except Exception:
        pass

    # Header
    top = tk.Frame(dlg, bg="#0D9488", padx=20, pady=14)
    top.pack(fill=tk.X)

    top_title = "📱 Scan & Pay via UPI" if custom_amount is None else "📱 Scan & Pay UPI Portion"
    tk.Label(
        top,
        text=top_title,
        font=("Segoe UI", 15, "bold"),
        fg="white",
        bg="#0D9488",
    ).pack(anchor="center")
    sub_title = "IndusInd Bank • Google Pay • PhonePe • Paytm • BHIM" if not note else f"{note}\nIndusInd Bank • Google Pay • PhonePe • Paytm • BHIM"
    tk.Label(
        top,
        text=sub_title,
        font=("Segoe UI", 8),
        fg="#E0F2F1",
        bg="#0D9488",
    ).pack(anchor="center", pady=(2, 0))

    body = tk.Frame(dlg, bg="#F8FAFC", padx=20, pady=10)
    body.pack(fill=tk.BOTH, expand=True)

    # Load both QR codes: Pre-filled Amount image & Official Standee image
    dyn_raw, upi_uri, _ = generate_upi_qr(
        amount=target_amount,
        bill_number=bill.bill_number,
        size=(250, 250),
        show_center_badge=True
    )
    official_raw = get_official_store_qr_image((250, 250))
    if official_raw is None:
        official_raw = dyn_raw

    photo_dyn = ImageTk.PhotoImage(dyn_raw)
    photo_official = ImageTk.PhotoImage(official_raw)

    dlg._photo_dyn = photo_dyn            # type: ignore[attr-defined]
    dlg._photo_official = photo_official  # type: ignore[attr-defined]

    # Mode Selector Tabs
    tab_frame = tk.Frame(body, bg="#E2E8F0", padx=3, pady=3)
    tab_frame.pack(pady=(2, 8))

    current_mode = ["dynamic"]

    # QR Card Canvas (Default to Dynamic Pre-filled Amount QR)
    qr_card = tk.Frame(body, bg="white", bd=1, relief=tk.SOLID, padx=10, pady=10)
    qr_card.config(highlightbackground="#CBD5E1", highlightthickness=1, bd=0)
    qr_card.pack(pady=4)

    canvas = tk.Canvas(qr_card, width=250, height=250, bg="white", bd=0, highlightthickness=0)
    canvas.pack()
    canvas_img = canvas.create_image(125, 125, image=photo_dyn)

    def _set_mode(mode: str):
        current_mode[0] = mode
        if mode == "dynamic":
            canvas.itemconfig(canvas_img, image=photo_dyn)
            btn_tab_dyn.config(bg="#0D9488", fg="white")
            btn_tab_off.config(bg="#E2E8F0", fg="#334155")
            lbl_mode_desc.config(text=f"⚡ Pre-filled Scanner – Exact ₹ {target_amount:,.2f} locked in QR!")
        else:
            canvas.itemconfig(canvas_img, image=photo_official)
            btn_tab_off.config(bg="#0D9488", fg="white")
            btn_tab_dyn.config(bg="#E2E8F0", fg="#334155")
            lbl_mode_desc.config(text="🏬 Static Standee QR (Customer manually enters amount)")

    btn_tab_dyn = tk.Button(
        tab_frame, text="⚡ Pre-filled Amount Scanner", font=("Segoe UI", 9, "bold"),
        bg="#0D9488", fg="white", relief=tk.FLAT, cursor="hand2", padx=10, pady=4,
        command=lambda: _set_mode("dynamic")
    )
    btn_tab_dyn.pack(side=tk.LEFT)

    btn_tab_off = tk.Button(
        tab_frame, text="🏬 Static Standee QR", font=("Segoe UI", 9, "bold"),
        bg="#E2E8F0", fg="#334155", relief=tk.FLAT, cursor="hand2", padx=10, pady=4,
        command=lambda: _set_mode("official")
    )
    btn_tab_off.pack(side=tk.LEFT)

    lbl_mode_desc = tk.Label(
        body, text=f"⚡ Pre-filled Scanner – Exact ₹ {target_amount:,.2f} locked in QR!",
        font=("Segoe UI", 8, "italic"), fg="#0D9488", bg="#F8FAFC"
    )
    lbl_mode_desc.pack(pady=(2, 6))

    # Amount Pill
    badge = tk.Frame(body, bg="#DCFCE7", padx=16, pady=6, bd=1)
    badge.config(highlightbackground="#86EFAC", highlightthickness=1, bd=0)
    badge.pack(fill=tk.X, pady=(0, 6))

    badge_label = "⚡ AMOUNT TO PAY" if custom_amount is None else "⚡ UPI PORTION AMOUNT"
    tk.Label(
        badge,
        text=badge_label,
        font=("Segoe UI", 8, "bold"),
        fg="#166534",
        bg="#DCFCE7",
    ).pack(anchor="center")
    tk.Label(
        badge,
        text=f"₹ {target_amount:,.2f}",
        font=("Segoe UI", 17, "bold"),
        fg="#15803D",
        bg="#DCFCE7",
    ).pack(anchor="center")

    tk.Label(
        body,
        text=f"Merchant: {payee_name}  |  UPI ID: {upi_id}",
        font=("Segoe UI", 8, "bold"),
        fg="#334155",
        bg="#F8FAFC",
        justify=tk.CENTER,
    ).pack(pady=(2, 10))

    # Action Buttons
    action_box = tk.Frame(body, bg="#F8FAFC")
    action_box.pack(fill=tk.X, pady=(0, 4))

    def _on_confirm():
        dlg.destroy()
        if on_complete_callback:
            on_complete_callback()

    if on_complete_callback:
        btn_complete = tk.Button(
            action_box,
            text="✅ Payment Received & Complete Bill",
            font=("Segoe UI", 10, "bold"),
            bg="#16A34A",
            fg="white",
            activebackground="#15803D",
            activeforeground="white",
            relief=tk.FLAT,
            cursor="hand2",
            pady=8,
            command=_on_confirm,
        )
        btn_complete.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

    btn_close = tk.Button(
        action_box,
        text="✖ Close",
        font=("Segoe UI", 9, "bold"),
        bg="#64748B",
        fg="white",
        activebackground="#475569",
        activeforeground="white",
        relief=tk.FLAT,
        cursor="hand2",
        pady=8,
        command=dlg.destroy,
    )
    btn_close.pack(side=tk.RIGHT if on_complete_callback else tk.TOP, fill=tk.X, expand=not on_complete_callback)

    dlg.grab_set()
    dlg.transient(parent.winfo_toplevel() if hasattr(parent, "winfo_toplevel") else parent)
    dlg.focus_set()
