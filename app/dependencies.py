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


def flash_url(base: str, msg: str, msg_type: str = "success") -> str:
    from urllib.parse import quote
    return f"{base}?msg={quote(msg)}&msg_type={msg_type}"


def get_flash(request: Request) -> dict:
    return {
        "msg": request.query_params.get("msg", ""),
        "msg_type": request.query_params.get("msg_type", "info"),
    }
