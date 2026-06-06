from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from .database import get_db
from .auth import get_current_user
from .models import User


def require_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=302, headers={"Location": "/auth/login"})
    return user


def require_admin(request: Request, db: Session = Depends(get_db)) -> User:
    user = require_user(request, db)
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def require_organiser_or_admin(request: Request, db: Session = Depends(get_db)) -> User:
    user = require_user(request, db)
    if user.role not in ("admin", "organiser"):
        raise HTTPException(status_code=403, detail="Organiser or admin access required")
    return user


def get_user_event_ids(user, db) -> list[int] | None:
    """
    Return the event IDs the user can access.
    Returns None only for admin (unrestricted).
    Organiser gets events they created + events they're assigned to.
    Staff/volunteer/group_leader get their assigned event IDs.
    """
    if user.role == "admin":
        return None  # admin is unrestricted
    if user.role == "organiser":
        from .models import Event
        organised = [row[0] for row in db.query(Event.id).filter(Event.organiser_id == user.id).all()]
        assigned = [a.event_id for a in user.event_assignments]
        return list(set(organised + assigned))
    return [a.event_id for a in user.event_assignments]


def get_event_group_ids(event_ids: list[int], db) -> set[int]:
    """
    Return the set of group IDs that have at least one entry in any of the given events.
    Resolves group membership through direct group entries, crew entries, and individual entries.
    """
    if not event_ids:
        return set()

    from .models import Entry, Race, Crew, Participant

    direct = db.query(Entry.group_id).join(Race).filter(
        Race.event_id.in_(event_ids), Entry.group_id.isnot(None)
    ).all()

    via_crew = db.query(Crew.group_id).join(
        Entry, Entry.crew_id == Crew.id
    ).join(Race, Entry.race_id == Race.id).filter(
        Race.event_id.in_(event_ids)
    ).all()

    via_participant = db.query(Participant.group_id).join(
        Entry, Entry.participant_id == Participant.id
    ).join(Race, Entry.race_id == Race.id).filter(
        Race.event_id.in_(event_ids)
    ).all()

    return {row[0] for row in direct + via_crew + via_participant if row[0]}


def flash_url(base: str, msg: str, msg_type: str = "success") -> str:
    from urllib.parse import quote
    return f"{base}?msg={quote(msg)}&msg_type={msg_type}"


def parse_time_seconds(raw: str) -> float | None:
    """Parse 'M:SS.xx' or plain seconds string into float seconds. Returns None if blank/unparseable."""
    raw = raw.strip()
    if not raw:
        return None
    try:
        if ":" in raw:
            parts = raw.split(":", 1)
            return int(parts[0]) * 60 + float(parts[1])
        return float(raw)
    except (ValueError, IndexError):
        return None


def get_flash(request: Request) -> dict:
    return {
        "msg": request.query_params.get("msg", ""),
        "msg_type": request.query_params.get("msg_type", "info"),
    }
