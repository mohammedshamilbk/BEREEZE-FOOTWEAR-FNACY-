"""
run.py  -  Bereeze Footwear Fancy Web POS
=========================================
Run:  python run.py
Options:
  python run.py --port 8080
  python run.py --no-browser
  python run.py --desktop     (legacy Tkinter desktop UI)
"""
import os
import sys

# Add project root to path so 'pos_billing' package is always found
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from pos_billing.main import main

if __name__ == "__main__":
    main()
