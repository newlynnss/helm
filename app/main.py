import asyncio
import logging
import secrets
from fastapi import Depends, FastAPI, Request
from sqlalchemy.orm import Session
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import os

from .database import engine, Base, SessionLocal, get_db
from .models import User
from .auth import hash_password, get_current_user, get_current_group
from .templates import templates
from .dependencies import get_flash
from .sse import register_loop, subscribe as sse_subscribe
from .routers import auth, events, races, entries, results, groups, admin, marshal, my_group, public_event, safety, structure

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Helm – Sea Scout Event Manager", docs_url=None, redoc_url=None)

_static_dir = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(_static_dir, exist_ok=True)
app.mount("/static", StaticFiles(directory=_static_dir), name="static")

app.include_router(auth.router)
app.include_router(events.router)
app.include_router(races.router)
app.include_router(entries.router)
app.include_router(results.router)
app.include_router(groups.router)
app.include_router(admin.router)
app.include_router(marshal.router)
app.include_router(my_group.router)
app.include_router(public_event.router)
app.include_router(safety.router)
app.include_router(structure.router)


@app.on_event("startup")
async def startup():
    register_loop(asyncio.get_event_loop())
    # Create any missing tables (persistent DB — never drop)
    Base.metadata.create_all(bind=engine)
    _migrate_schema()
    _ensure_admin()


def _migrate_schema():
    """Add missing columns to existing tables without losing data."""
    from sqlalchemy import text
    with engine.connect() as conn:
        def _cols(table):
            return {r[1] for r in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()}

        def _tables():
            return {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()}

        existing = _tables()

        # New tables (handled by create_all, but double-check)
        for tbl in ("event_slots", "scout_loans"):
            if tbl not in existing:
                Base.metadata.create_all(bind=engine)

        # races — new columns
        rc = _cols("races")
        if "slot_id" not in rc:
            conn.execute(text("ALTER TABLE races ADD COLUMN slot_id INTEGER REFERENCES event_slots(id)"))
        if "location" not in rc:
            conn.execute(text("ALTER TABLE races ADD COLUMN location VARCHAR(200)"))

        # events — new columns
        ec = _cols("events")
        if "group_self_registration_enabled" not in ec:
            conn.execute(text("ALTER TABLE events ADD COLUMN group_self_registration_enabled BOOLEAN DEFAULT 0"))
        if "structure_enabled" not in ec:
            conn.execute(text("ALTER TABLE events ADD COLUMN structure_enabled BOOLEAN DEFAULT 0"))
        if "event_code" not in ec and "registration_code" in ec:
            conn.execute(text("ALTER TABLE events ADD COLUMN event_code VARCHAR(25)"))
        elif "event_code" not in ec:
            conn.execute(text("ALTER TABLE events ADD COLUMN event_code VARCHAR(25)"))

        # race_classes — remove session_label if present (can't drop in SQLite, just ignore)
        # Add slot_id to race_classes
        rcc = _cols("race_classes")
        if "slot_id" not in rcc:
            conn.execute(text("ALTER TABLE race_classes ADD COLUMN slot_id INTEGER REFERENCES event_slots(id)"))
        if "participation_type" not in rcc:
            conn.execute(text("ALTER TABLE race_classes ADD COLUMN participation_type VARCHAR(20) DEFAULT 'individual'"))

        # entries — renamed participant_id -> scout_id
        ent = _cols("entries")
        if "scout_id" not in ent and "participant_id" in ent:
            conn.execute(text("ALTER TABLE entries ADD COLUMN scout_id INTEGER REFERENCES scouts(id)"))
            conn.execute(text("UPDATE entries SET scout_id = participant_id"))
        elif "scout_id" not in ent:
            conn.execute(text("ALTER TABLE entries ADD COLUMN scout_id INTEGER REFERENCES scouts(id)"))
        if "is_locked" not in ent:
            conn.execute(text("ALTER TABLE entries ADD COLUMN is_locked BOOLEAN DEFAULT 0"))

        # results
        res = _cols("results")
        if "is_final" not in res:
            conn.execute(text("ALTER TABLE results ADD COLUMN is_final BOOLEAN DEFAULT 0"))

        # groups — event_id was added when groups became event-scoped
        gc = _cols("groups")
        if "event_id" not in gc:
            conn.execute(text("ALTER TABLE groups ADD COLUMN event_id INTEGER REFERENCES events(id)"))
        if "district" not in gc:
            conn.execute(text("ALTER TABLE groups ADD COLUMN district VARCHAR(100)"))
        if "region" not in gc:
            conn.execute(text("ALTER TABLE groups ADD COLUMN region VARCHAR(100)"))
        if "contact_name" not in gc:
            conn.execute(text("ALTER TABLE groups ADD COLUMN contact_name VARCHAR(100)"))
        if "contact_email" not in gc:
            conn.execute(text("ALTER TABLE groups ADD COLUMN contact_email VARCHAR(100)"))
        if "group_access_code" not in gc:
            conn.execute(text("ALTER TABLE groups ADD COLUMN group_access_code VARCHAR(20)"))

        # crew_memberships — renamed participant_id -> scout_id
        cm = _cols("crew_memberships")
        if "scout_id" not in cm and "participant_id" in cm:
            conn.execute(text("ALTER TABLE crew_memberships ADD COLUMN scout_id INTEGER REFERENCES scouts(id)"))
            conn.execute(text("UPDATE crew_memberships SET scout_id = participant_id"))
        elif "scout_id" not in cm:
            conn.execute(text("ALTER TABLE crew_memberships ADD COLUMN scout_id INTEGER REFERENCES scouts(id)"))

        # heats — new scheduling columns + round type
        hc = _cols("heats")
        if "heat_time" not in hc:
            conn.execute(text("ALTER TABLE heats ADD COLUMN heat_time VARCHAR(10)"))
        if "location" not in hc:
            conn.execute(text("ALTER TABLE heats ADD COLUMN location VARCHAR(200)"))
        if "round_type" not in hc:
            conn.execute(text("ALTER TABLE heats ADD COLUMN round_type VARCHAR(20) DEFAULT 'heat'"))

        # users — self-registration may need no extra columns, but ensure is_active exists
        uc = _cols("users")
        if "is_active" not in uc:
            conn.execute(text("ALTER TABLE users ADD COLUMN is_active BOOLEAN DEFAULT 1"))

        # scouts — event-level bib numbers
        sc = _cols("scouts")
        if "bib_number" not in sc:
            conn.execute(text("ALTER TABLE scouts ADD COLUMN bib_number VARCHAR(20)"))

        # events — allow groups to choose their own access code
        evc = _cols("events")
        if "allow_custom_group_codes" not in evc:
            conn.execute(text("ALTER TABLE events ADD COLUMN allow_custom_group_codes BOOLEAN DEFAULT 0"))

        conn.commit()


def _ensure_admin():
    import os
    db = SessionLocal()
    try:
        if db.query(User).count() == 0:
            prod = os.environ.get("ENVIRONMENT", "").lower() == "prod"
            pw = secrets.token_urlsafe(12) if prod else "admin"
            db.add(User(
                username="admin",
                email="admin@helm.local",
                full_name="System Administrator",
                password_hash=hash_password(pw),
                role="admin",
            ))
            db.commit()
            logger.info("=" * 60)
            logger.info("HELM — INITIAL ADMIN CREATED")
            logger.info(f"  Username: admin")
            logger.info(f"  Password: {pw}")
            if prod:
                logger.info("Change this password after first login!")
            logger.info("=" * 60)
    finally:
        db.close()


@app.get("/", response_class=HTMLResponse)
def root(request: Request):
    return RedirectResponse("/dashboard", status_code=302)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request):
    db = SessionLocal()
    try:
        user = get_current_user(request, db)
        current_group = get_current_group(request, db)

        if not user and not current_group:
            return RedirectResponse("/auth/login", status_code=302)

        if current_group:
            return RedirectResponse("/my-group", status_code=302)

        if user.role == "race_marshal":
            return RedirectResponse("/my-races", status_code=302)

        from .models import Event, Entry, Result, Group
        from datetime import datetime

        today = datetime.now()
        today_date = today.date()

        if user.role == "admin":
            upcoming = db.query(Event).filter(Event.end_date >= today_date).order_by(Event.start_date).limit(6).all()
            recent_events = db.query(Event).order_by(Event.start_date.desc()).limit(6).all()
        elif user.role == "organiser":
            from .dependencies import get_user_event_ids
            event_ids = get_user_event_ids(user, db)
            upcoming = db.query(Event).filter(
                Event.id.in_(event_ids), Event.end_date >= today_date
            ).order_by(Event.start_date).limit(6).all()
            recent_events = db.query(Event).filter(
                Event.id.in_(event_ids)
            ).order_by(Event.start_date.desc()).limit(6).all()
        else:  # event_manager
            assigned_ids = [a.event_id for a in user.event_assignments]
            upcoming = db.query(Event).filter(
                Event.id.in_(assigned_ids), Event.end_date >= today_date
            ).order_by(Event.start_date).limit(6).all()
            recent_events = db.query(Event).filter(
                Event.id.in_(assigned_ids)
            ).order_by(Event.start_date.desc()).limit(6).all()

        stats = {
            "events": db.query(Event).count() if user.role == "admin" else len(recent_events),
            "groups": db.query(Group).count() if user.role == "admin" else 0,
            "entries": db.query(Entry).count() if user.role == "admin" else 0,
            "results": db.query(Result).count() if user.role == "admin" else 0,
        }

        return templates.TemplateResponse(
            "dashboard.html",
            {
                "request": request,
                "current_user": user,
                "current_group": None,
                "upcoming": upcoming,
                "recent_events": recent_events,
                "stats": stats,
                "today": today,
                **get_flash(request),
            },
        )
    finally:
        db.close()


@app.get("/sse/updates")
async def sse_updates(request: Request):
    async def generate():
        async for chunk in sse_subscribe():
            if await request.is_disconnected():
                break
            yield chunk

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/help", response_class=HTMLResponse)
def help_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    current_group = get_current_group(request, db)
    if not user and not current_group:
        return RedirectResponse("/auth/login", status_code=302)
    return templates.TemplateResponse(
        "help.html",
        {"request": request, "current_user": user, "current_group": current_group, **get_flash(request)},
    )


@app.get("/health")
def health():
    return {"status": "ok", "app": "Helm"}


@app.exception_handler(403)
def forbidden_handler(request: Request, exc):
    db = SessionLocal()
    try:
        user = get_current_user(request, db)
        current_group = get_current_group(request, db)
        return templates.TemplateResponse(
            "error.html",
            {"request": request, "current_user": user, "current_group": current_group,
             "code": 403, "message": "Access denied"},
            status_code=403,
        )
    finally:
        db.close()


@app.exception_handler(404)
def not_found_handler(request: Request, exc):
    db = SessionLocal()
    try:
        user = get_current_user(request, db)
        current_group = get_current_group(request, db)
        return templates.TemplateResponse(
            "error.html",
            {"request": request, "current_user": user, "current_group": current_group,
             "code": 404, "message": "Page not found"},
            status_code=404,
        )
    finally:
        db.close()
