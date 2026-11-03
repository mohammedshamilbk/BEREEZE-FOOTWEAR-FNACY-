# ============================================================
# pos_billing/utils/payment_helper.py
# ============================================================
"""
Payment helper utilities for single and split payments (Dual payment methods).
Supports combinations like Cash + UPI (GPay/PhonePe/Paytm), Cash + Card, etc.
"""

import re
from typing import Dict


def parse_payment_breakdown(payment_mode: str, total_amount: float = 0.0) -> Dict[str, float]:
    """
    Parses any payment mode string (including split payments) into exact
    amounts for CASH, UPI, CARD, CHEQUE, and OTHER.

    Examples:
        - "CASH" -> {"CASH": 1000.0, "UPI": 0.0, "CARD": 0.0, "CHEQUE": 0.0, "OTHER": 0.0}
        - "UPI" -> {"CASH": 0.0, "UPI": 1000.0, ...}
        - "SPLIT (Cash: ₹500.00 + UPI: ₹500.00)" -> {"CASH": 500.0, "UPI": 500.0, ...}
        - "SPLIT (Cash: ₹400.00 + Card: ₹600.00)" -> {"CASH": 400.0, "CARD": 600.0, ...}
    """
    mode = str(payment_mode or "").strip()
    upper_mode = mode.upper()
    breakdown = {"CASH": 0.0, "UPI": 0.0, "CARD": 0.0, "CHEQUE": 0.0, "OTHER": 0.0}

    if "SPLIT" in upper_mode:
        # Matches patterns like Cash: ₹500.00 or UPI: 500 or Card: 500
        matches = re.findall(r"([A-Za-z]+)\s*[:=]\s*(?:₹|Rs\.?)?\s*([\d,]+(?:\.\d+)?)", mode, re.IGNORECASE)
        if matches:
            found_any = False
            for m_name, m_amt_str in matches:
                try:
                    amt = float(m_amt_str.replace(",", ""))
                    name_up = m_name.upper()
                    if "CASH" in name_up:
                        breakdown["CASH"] += amt
                        found_any = True
                    elif any(k in name_up for k in ("UPI", "GPAY", "ONLINE", "PHONEPE", "PAYTM")):
                        breakdown["UPI"] += amt
                        found_any = True
                    elif "CARD" in name_up:
                        breakdown["CARD"] += amt
                        found_any = True
                    elif "CHEQUE" in name_up:
                        breakdown["CHEQUE"] += amt
                        found_any = True
                    else:
                        breakdown["OTHER"] += amt
                        found_any = True
                except ValueError:
                    pass
            if found_any:
                return breakdown

    if upper_mode in ("CASH", ""):
        breakdown["CASH"] = total_amount
    elif upper_mode in ("UPI", "ONLINE", "GPAY", "PHONEPE", "PAYTM"):
        breakdown["UPI"] = total_amount
    elif upper_mode in ("CARD", "DEBIT", "CREDIT"):
        breakdown["CARD"] = total_amount
    elif upper_mode == "CHEQUE":
        breakdown["CHEQUE"] = total_amount
    else:
        breakdown["OTHER"] = total_amount

    return breakdown


def format_split_payment_mode(cash_amt: float, other_amt: float, other_name: str = "UPI") -> str:
    """Format dual payment method string for saving in DB and displaying on bills."""
    return f"SPLIT (Cash: ₹{cash_amt:,.2f} + {other_name}: ₹{other_amt:,.2f})"
