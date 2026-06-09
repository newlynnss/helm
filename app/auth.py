import os
import random
import string
from datetime import datetime, timedelta
from typing import Optional

import bcrypt
from jose import JWTError, jwt
from fastapi import Request
from sqlalchemy.orm import Session

from .models import User

SECRET_KEY = os.getenv("SECRET_KEY", "change-me-in-production")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24 * 365  # 1 year — staff/groups stay logged in across events

_BCRYPT_ROUNDS = 12
_CODE_CHARS = (string.ascii_uppercase + string.digits).translate(
    str.maketrans("", "", "0O1IL")
)


def hash_password(password: str) -> str:
    pw_bytes = password.encode("utf-8")[:72]
    return bcrypt.hashpw(pw_bytes, bcrypt.gensalt(_BCRYPT_ROUNDS)).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8")[:72], hashed.encode("utf-8"))
    except Exception:
        return False


def create_access_token(user_id: int, username: str, role: str) -> str:
    expire = datetime.utcnow() + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    data = {"sub": str(user_id), "username": username, "role": role, "exp": expire}
    return jwt.encode(data, SECRET_KEY, algorithm=ALGORITHM)


def create_group_token(group_id: int, event_id: int) -> str:
    expire = datetime.utcnow() + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    data = {
        "sub": f"group:{group_id}",
        "group_id": group_id,
        "event_id": event_id,
        "role": "group",
        "exp": expire,
    }
    return jwt.encode(data, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except JWTError:
        return None


def get_current_user(request: Request, db: Session) -> Optional[User]:
    token = request.cookies.get("access_token")
    if not token:
        return None
    payload = decode_token(token)
    if not payload or payload.get("role") == "group":
        return None
    user_id = int(payload.get("sub", 0))
    user = db.query(User).filter(User.id == user_id, User.is_active == True).first()
    return user


def get_current_group(request: Request, db: Session):
    """Return the Group object for the current group session, or None."""
    token = request.cookies.get("group_token")
    if not token:
        return None
    payload = decode_token(token)
    if not payload or payload.get("role") != "group":
        return None
    group_id = payload.get("group_id")
    event_id = payload.get("event_id")
    if not group_id or not event_id:
        return None
    from .models import Group
    return db.query(Group).filter(
        Group.id == group_id, Group.event_id == event_id
    ).first()


def get_session_context(request: Request, db: Session) -> dict:
    """Returns current_user and current_group for template context."""
    return {
        "current_user": get_current_user(request, db),
        "current_group": get_current_group(request, db),
    }


def get_user_by_access_code(event_code: str, personal_code: str, db: Session) -> Optional[User]:
    """Find a user by event_code + personal access_code combination."""
    from .models import Event, EventAssignment
    event = db.query(Event).filter(Event.event_code == event_code.strip().upper()).first()
    if not event:
        return None
    normalised = personal_code.strip().upper().replace(" ", "-")
    user = db.query(User).filter(
        User.access_code == normalised, User.is_active == True
    ).first()
    if not user:
        return None
    # Verify the user is actually assigned to this event
    assigned = db.query(EventAssignment).filter(
        EventAssignment.event_id == event.id,
        EventAssignment.user_id == user.id,
    ).first()
    return user if assigned else None


def get_group_by_access_code(event_code: str, group_code: str, db: Session):
    """Find a group by event_code + group_access_code."""
    from .models import Event, Group
    event = db.query(Event).filter(Event.event_code == event_code.strip().upper()).first()
    if not event:
        return None, None
    normalised = group_code.strip().upper().replace(" ", "-")
    group = db.query(Group).filter(
        Group.event_id == event.id,
        Group.group_access_code == normalised,
    ).first()
    return group, event


def generate_access_code(db=None) -> str:
    """Generate a unique XXX-XXX access code."""
    for _ in range(50):
        raw = "".join(random.choices(_CODE_CHARS, k=6))
        code = f"{raw[:3]}-{raw[3:]}"
        if db is None:
            return code
        if not db.query(User).filter(User.access_code == code).first():
            return code
    raise RuntimeError("Could not generate unique access code after 50 attempts")


def generate_group_access_code(event_id: int, db: Session) -> str:
    """Generate a unique group access code within an event."""
    from .models import Group
    for _ in range(50):
        raw = "".join(random.choices(_CODE_CHARS, k=6))
        code = f"{raw[:3]}-{raw[3:]}"
        if not db.query(Group).filter(
            Group.event_id == event_id, Group.group_access_code == code
        ).first():
            return code
    raise RuntimeError("Could not generate unique group access code")


def generate_event_code() -> str:
    """Generate a random candidate event code (caller must check uniqueness)."""
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=8))
