from fastapi import Depends, HTTPException, Request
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
    Return event IDs the user can access. None = admin (unrestricted).
    Organisers get events they created + events they're assigned to.
    event_manager / race_marshal get their assigned event IDs.
    """
    if user.role == "admin":
        return None
    if user.role == "organiser":
        from .models import Event
        organised = [row[0] for row in db.query(Event.id).filter(Event.organiser_id == user.id).all()]
        assigned = [a.event_id for a in user.event_assignments]
        return list(set(organised + assigned))
    return [a.event_id for a in user.event_assignments]


def flash_url(base: str, msg: str, msg_type: str = "success") -> str:
    from urllib.parse import quote
    return f"{base}?msg={quote(msg)}&msg_type={msg_type}"


def parse_time_seconds(raw: str) -> float | None:
    """Parse 'M:SS.xx' or plain seconds into float. Returns None if blank."""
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
