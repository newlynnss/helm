import asyncio
import logging
import secrets
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import os

from .database import engine, Base, SessionLocal
from .models import User
from .auth import hash_password, get_current_user
from .templates import templates
from .dependencies import get_flash
from .sse import register_loop, subscribe as sse_subscribe
from .routers import auth, events, races, entries, results, groups, admin, volunteer, group_leader, participants, crews, registration, public_event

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
app.include_router(volunteer.router)
app.include_router(group_leader.router)
app.include_router(participants.router)
app.include_router(crews.router)
app.include_router(registration.router)
app.include_router(public_event.router)


@app.on_event("startup")
async def startup():
    # Register the running event loop for the SSE broadcaster
    register_loop(asyncio.get_event_loop())
    Base.metadata.create_all(bind=engine)
    _migrate_db()
    _ensure_admin()


def _migrate_db():
    """Add new columns to existing databases without Alembic."""
    from sqlalchemy import inspect, text
    inspector = inspect(engine)
    with engine.connect() as conn:
        tables = inspector.get_table_names()

        if "users" in tables:
            cols = {c["name"] for c in inspector.get_columns("users")}
            if "access_code" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN access_code VARCHAR(20)"))
                logger.info("Migrated: added users.access_code")
            if "group_id" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN group_id INTEGER"))
                logger.info("Migrated: added users.group_id")

        if "events" in tables:
            cols = {c["name"] for c in inspector.get_columns("events")}
            if "registration_code" not in cols:
                conn.execute(text("ALTER TABLE events ADD COLUMN registration_code VARCHAR(20)"))
                logger.info("Migrated: added events.registration_code")

        if "races" in tables:
            cols = {c["name"] for c in inspector.get_columns("races")}
            if "started_at" not in cols:
                conn.execute(text("ALTER TABLE races ADD COLUMN started_at DATETIME"))
                logger.info("Migrated: added races.started_at")
            if "session_label" not in cols:
                conn.execute(text("ALTER TABLE races ADD COLUMN session_label VARCHAR(50)"))
                logger.info("Migrated: added races.session_label")

        if "race_classes" in tables:
            cols = {c["name"] for c in inspector.get_columns("race_classes")}
            if "class_date" not in cols:
                conn.execute(text("ALTER TABLE race_classes ADD COLUMN class_date DATE"))
                logger.info("Migrated: added race_classes.class_date")
            if "class_time" not in cols:
                conn.execute(text("ALTER TABLE race_classes ADD COLUMN class_time VARCHAR(10)"))
                logger.info("Migrated: added race_classes.class_time")
            if "session_label" not in cols:
                conn.execute(text("ALTER TABLE race_classes ADD COLUMN session_label VARCHAR(50)"))
                logger.info("Migrated: added race_classes.session_label")

        if "entries" in tables:
            cols = {c["name"] for c in inspector.get_columns("entries")}
            if "heat_id" not in cols:
                conn.execute(text("ALTER TABLE entries ADD COLUMN heat_id INTEGER REFERENCES heats(id)"))
                logger.info("Migrated: added entries.heat_id")

        if "broadcast_messages" in tables:
            cols = {c["name"] for c in inspector.get_columns("broadcast_messages")}
            if "target_role" not in cols:
                conn.execute(text("ALTER TABLE broadcast_messages ADD COLUMN target_role VARCHAR(20)"))
                logger.info("Migrated: added broadcast_messages.target_role")

        conn.commit()

    # Create new tables (crew_memberships, heats, race_assignments, etc.)
    Base.metadata.create_all(bind=engine)

    # Migrate existing participant.crew_id → crew_memberships (run once, idempotent)
    _migrate_crew_memberships()


def _migrate_crew_memberships():
    """One-time migration: copy participant.crew_id → crew_memberships junction table."""
    db = SessionLocal()
    try:
        from sqlalchemy import text
        with engine.connect() as conn:
            tables = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()}
            if "crew_memberships" not in tables:
                return
            # Only migrate if crew_memberships is empty (first run)
            count = conn.execute(text("SELECT COUNT(*) FROM crew_memberships")).scalar()
            if count > 0:
                return
            rows = conn.execute(text("SELECT id, crew_id FROM participants WHERE crew_id IS NOT NULL")).fetchall()
            for pid, cid in rows:
                conn.execute(text(
                    "INSERT OR IGNORE INTO crew_memberships (crew_id, participant_id, is_skipper) VALUES (:cid, :pid, 0)"
                ), {"cid": cid, "pid": pid})
            conn.commit()
            if rows:
                logger.info(f"Migrated {len(rows)} crew_id values to crew_memberships")
    finally:
        db.close()


def _ensure_admin():
    db = SessionLocal()
    try:
        if db.query(User).count() == 0:
            pw = secrets.token_urlsafe(12)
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
        if not user:
            return RedirectResponse("/auth/login", status_code=302)

        # Redirect simplified roles to their purpose-built pages
        if user.role == "volunteer":
            return RedirectResponse("/my-races", status_code=302)
        if user.role == "group_leader":
            return RedirectResponse("/my-group", status_code=302)

        from .models import Event, Entry, Result, Group, BroadcastMessage
        from sqlalchemy.orm import joinedload
        from datetime import datetime

        today = datetime.now()
        today_date = today.date()

        if user.role == "admin":
            upcoming = db.query(Event).filter(Event.end_date >= today_date).order_by(Event.start_date).limit(6).all()
            recent_events = db.query(Event).order_by(Event.start_date.desc()).limit(6).all()
        elif user.role == "organiser":
            upcoming = db.query(Event).filter(
                Event.organiser_id == user.id, Event.end_date >= today_date
            ).order_by(Event.start_date).limit(6).all()
            recent_events = db.query(Event).filter(Event.organiser_id == user.id).order_by(Event.start_date.desc()).limit(6).all()
        else:  # staff
            assigned_ids = [a.event_id for a in user.event_assignments]
            upcoming = db.query(Event).filter(
                Event.id.in_(assigned_ids), Event.end_date >= today_date
            ).order_by(Event.start_date).limit(6).all()
            recent_events = db.query(Event).filter(
                Event.id.in_(assigned_ids)
            ).order_by(Event.start_date.desc()).limit(6).all()

        stats = {
            "events": db.query(Event).count() if user.role == "admin" else len(recent_events),
            "groups": db.query(Group).count(),
            "entries": db.query(Entry).count() if user.role == "admin" else 0,
            "results": db.query(Result).count() if user.role == "admin" else 0,
        }

        return templates.TemplateResponse(
            "dashboard.html",
            {
                "request": request,
                "current_user": user,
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
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/help", response_class=HTMLResponse)
def help_page(request: Request):
    db = SessionLocal()
    try:
        user = get_current_user(request, db)
        if not user:
            return RedirectResponse("/auth/login", status_code=302)
        return templates.TemplateResponse(
            "help.html",
            {"request": request, "current_user": user, **get_flash(request)},
        )
    finally:
        db.close()


@app.get("/health")
def health():
    return {"status": "ok", "app": "Helm"}


@app.exception_handler(403)
def forbidden_handler(request: Request, exc):
    db = SessionLocal()
    try:
        user = get_current_user(request, db)
        return templates.TemplateResponse(
            "error.html",
            {"request": request, "current_user": user, "code": 403, "message": "Access denied"},
            status_code=403,
        )
    finally:
        db.close()


@app.exception_handler(404)
def not_found_handler(request: Request, exc):
    db = SessionLocal()
    try:
        user = get_current_user(request, db)
        return templates.TemplateResponse(
            "error.html",
            {"request": request, "current_user": user, "code": 404, "message": "Page not found"},
            status_code=404,
        )
    finally:
        db.close()
