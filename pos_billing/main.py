# ============================================================
# pos_billing/main.py  (Web Mode Entry Point)
# ============================================================
"""
Application entry point.

Default mode launches the FastAPI + Web UI server (Bereeze Footwear Fancy Web POS)
and opens it in the default web browser.
Pass ``--desktop`` to launch the legacy Tkinter desktop UI instead.
"""

import argparse
import logging
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

# Ensure project root directory is in sys.path so 'pos_billing' package imports resolve correctly
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# ── Logging setup ──────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s – %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("pos_billing.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger(__name__)


def _open_browser_later(url: str, delay: float = 1.2) -> None:
    """Open the web POS in the user's browser shortly after server boot."""
    def _worker() -> None:
        time.sleep(delay)
        try:
            webbrowser.open(url)
        except Exception as exc:
            logger.debug("Could not auto-open browser: %s", exc)

    threading.Thread(target=_worker, daemon=True).start()


def launch_web(host: str = "0.0.0.0", port: int = 8000, open_browser: bool = True, reload: bool = False) -> None:
    """Initialise the database and start the FastAPI web POS server."""
    import uvicorn

    try:
        from pos_billing.utils.path_manager import ensure_directories_exist
        ensure_directories_exist()
    except Exception as exc:
        logger.warning("Directory check skipped: %s", exc)

    try:
        from pos_billing.database.db_init import initialize_database
        initialize_database()
        logger.info("Database ready.")
    except Exception as exc:
        logger.error("Database initialisation failed: %s", exc)

    display_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{display_host}:{port}"
    logger.info("Launching Bereeze Footwear Fancy Web POS at %s", url)

    if open_browser:
        _open_browser_later(url)

    uvicorn.run(
        "pos_billing.backend.app:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
    )


def launch_desktop() -> None:
    """Launch the legacy Tkinter desktop UI."""
    try:
        from pos_billing.database.db_init import initialize_database
        initialize_database()
    except Exception as exc:
        logger.error("Database initialisation failed: %s", exc)

    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("bereeze.footwear.pos.1.0")
    except Exception:
        pass

    from pos_billing.ui.login_frame import LoginFrame
    app = LoginFrame()
    app.mainloop()


def main(argv: list[str] | None = None) -> None:
    """Parse CLI options and launch Bereeze POS (Web mode by default)."""
    parser = argparse.ArgumentParser(description="Bereeze Footwear Fancy POS System")
    parser.add_argument("--host", default=os.getenv("HOST", "0.0.0.0"), help="Web server bind host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")), help="Web server port (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open the web browser")
    parser.add_argument("--reload", action="store_true", help="Enable Uvicorn auto-reload for development")
    parser.add_argument("--desktop", action="store_true", help="Launch legacy Tkinter desktop UI instead of Web UI")
    args = parser.parse_args(argv)

    logger.info("Starting Bereeze Footwear POS Billing System…")

    if args.desktop:
        launch_desktop()
    else:
        launch_web(
            host=args.host,
            port=args.port,
            open_browser=not args.no_browser,
            reload=args.reload,
        )


if __name__ == "__main__":
    main()
