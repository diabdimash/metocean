"""
main.py — MetOcean app entry point.
"""

import logging
import os
import sys


# Ensure project root is on sys.path in all contexts
# (needed when NiceGUI spawns child processes on Windows)
_root = os.path.dirname(os.path.abspath(__file__))
if _root not in sys.path:
    sys.path.insert(0, _root)

logging.basicConfig(
    level   = logging.INFO,
    format  = "%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt = "%Y-%m-%d %H:%M:%S",
)

logging.getLogger("apscheduler").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

if __name__ in {"__main__", "__mp_main__"}:

    from nicegui import app, ui
    from database  import init_db
    from core.scheduler import start_scheduler, stop_scheduler
    from ui.pages import dashboard, vessels, review, wells, login
    from ui.pages import vessel_detail
    from ui.pages import settings as settings_page
    from ui.pages import audit as audit_page
    from ui.pages import admin_scheduler as admin_scheduler_page
    from ui.pages import health as health_page

    # ─── Environment resolution ──────────────────────────────────
    _env = (os.environ.get("METOCEAN_ENV") or "development").strip().lower()
    _is_production = (_env == "production")
    _DEV_PLACEHOLDER_SECRET = "CHANGE-ME-ON-FIRST-DEPLOY"
    _secret = os.environ.get("NICEGUI_STORAGE_SECRET") or ""

    if _is_production:
        if not _secret or _secret == _DEV_PLACEHOLDER_SECRET:
            logger.error(
                "Refusing to start in production: "
                "NICEGUI_STORAGE_SECRET is unset or still the dev "
                "placeholder. Generate a random secret (e.g. "
                "`python -c \"import secrets; print(secrets.token_urlsafe(64))\"`) "
                "and set it via the NICEGUI_STORAGE_SECRET env var "
                "before launch. Sessions are signed with this key — "
                "if it leaks or stays the default, anyone can forge "
                "logins."
            )
            sys.exit(1)
        if len(_secret) < 32:
            logger.error(
                "Refusing to start in production: "
                "NICEGUI_STORAGE_SECRET is too short (%d chars; "
                "minimum 32). Generate one with `python -c \"import "
                "secrets; print(secrets.token_urlsafe(64))\"`.",
                len(_secret),
            )
            sys.exit(1)
    else:
        if not _secret or _secret == _DEV_PLACEHOLDER_SECRET:
            logger.warning(
                "NICEGUI_STORAGE_SECRET not set (or still the dev "
                "placeholder). Sessions in this run use a weak key. "
                "This is fine for development. Before deploying, "
                "set NICEGUI_STORAGE_SECRET to a random value AND "
                "set METOCEAN_ENV=production so the app refuses to "
                "start without it."
            )
            _secret = _DEV_PLACEHOLDER_SECRET
    try:
        _port = int(os.environ.get("METOCEAN_PORT", "8040"))
    except ValueError:
        logger.warning(
            "METOCEAN_PORT=%r is not an integer; falling back to 8040",
            os.environ.get("METOCEAN_PORT"),
        )
        _port = 8040
    _reload = not _is_production

    @app.on_startup
    async def on_startup():
        init_db()
        start_scheduler()
        logger.info("MetOcean ready (env=%s, port=%d).", _env, _port)

    @app.on_shutdown
    async def on_shutdown():
        stop_scheduler()

    dashboard.register(app)
    vessels.register(app)
    vessel_detail.register(app)
    review.register(app)
    wells.register(app)
    settings_page.register(app)
    login.register(app)
    audit_page.register(app)
    admin_scheduler_page.register(app)
    health_page.register(app)

    from ui.middleware.auth import AuthMiddleware
    app.add_middleware(AuthMiddleware)

    ui.run(
        title          = "MetOcean Dashboard",
        host           = "0.0.0.0",
        port           = _port,
        reload         = _reload,
        show           = False,
        favicon        = "⚓",
        dark           = False,
        reconnect_timeout = 60.0,
        storage_secret = _secret,
        uvicorn_reload_excludes = (
            "metocean.db,metocean.db-journal,"
            "metocean.db-wal,metocean.db-shm,"
            ".nicegui/*,*.log"
        ),
    )