from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..auth import get_current_user, hash_password, generate_access_code, get_session_context
from ..models import User, Event, Group, Entry, Result
from ..dependencies import get_flash, flash_url
from ..templates import templates

router = APIRouter(prefix="/admin", tags=["admin"])


def _base(request, db, **kw):
    return {"request": request, **get_session_context(request, db), **kw}


def _require_admin(request, db):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        raise HTTPException(403, "Admin required")
    return user


@router.get("", response_class=HTMLResponse)
def admin_home(request: Request, db: Session = Depends(get_db)):
    user = _require_admin(request, db)
    stats = {
        "users": db.query(User).count(),
        "events": db.query(Event).count(),
        "groups": db.query(Group).count(),
        "entries": db.query(Entry).count(),
        "results": db.query(Result).count(),
    }
    return templates.TemplateResponse(
        "admin/dashboard.html", {**_base(request, db), "stats": stats, **get_flash(request)}
    )


@router.get("/users", response_class=HTMLResponse)
def users_page(request: Request, db: Session = Depends(get_db)):
    _require_admin(request, db)  # admin only
    user = get_current_user(request, db)
    users = db.query(User).order_by(User.full_name).all()
    return templates.TemplateResponse(
        "admin/users.html",
        {**_base(request, db), "users": users, **get_flash(request)},
    )


@router.post("/users/create")
def create_user(
    request: Request,
    username: str = Form(...),
    email: str = Form(...),
    full_name: str = Form(""),
    password: str = Form(...),
    role: str = Form("race_marshal"),
    db: Session = Depends(get_db),
):
    _require_admin(request, db)
    if db.query(User).filter((User.username == username) | (User.email == email)).first():
        return RedirectResponse(
            flash_url("/admin/users", "Username or email already exists", "error"),
            status_code=303,
        )
    db.add(User(
        username=username,
        email=email,
        full_name=full_name,
        password_hash=hash_password(password),
        role=role,
    ))
    db.commit()
    return RedirectResponse(flash_url("/admin/users", f"User '{username}' created"), status_code=303)


@router.post("/users/{user_id}/role")
def update_role(
    user_id: int,
    request: Request,
    role: str = Form(...),
    db: Session = Depends(get_db),
):
    _require_admin(request, db)
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(404)
    if role not in ("admin", "organiser", "event_manager", "race_marshal"):
        raise HTTPException(400, "Invalid role")
    u.role = role
    db.commit()
    return RedirectResponse(flash_url("/admin/users", f"Role updated for {u.username}"), status_code=303)


@router.post("/users/{user_id}/toggle")
def toggle_user(user_id: int, request: Request, db: Session = Depends(get_db)):
    _require_admin(request, db)
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(404)
    u.is_active = not u.is_active
    db.commit()
    state = "enabled" if u.is_active else "disabled"
    return RedirectResponse(flash_url("/admin/users", f"User {u.username} {state}"), status_code=303)


@router.post("/users/{user_id}/reset-password")
def reset_password(
    user_id: int,
    request: Request,
    new_password: str = Form(...),
    db: Session = Depends(get_db),
):
    _require_admin(request, db)
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(404)
    if len(new_password) < 8:
        return RedirectResponse(
            flash_url("/admin/users", "Password must be at least 8 characters", "error"),
            status_code=303,
        )
    u.password_hash = hash_password(new_password)
    db.commit()
    return RedirectResponse(flash_url("/admin/users", f"Password reset for {u.username}"), status_code=303)


@router.post("/users/{user_id}/generate-code")
def generate_code(user_id: int, request: Request, db: Session = Depends(get_db)):
    _require_admin(request, db)
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(404)
    code = generate_access_code(db)
    u.access_code = code
    db.commit()
    return RedirectResponse(
        flash_url("/admin/users", f"Access code for {u.username}: {u.access_code}"),
        status_code=303,
    )


@router.post("/users/{user_id}/clear-code")
def clear_code(user_id: int, request: Request, db: Session = Depends(get_db)):
    _require_admin(request, db)
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(404)
    u.access_code = None
    db.commit()
    return RedirectResponse(
        flash_url("/admin/users", f"Access code removed for {u.username}"), status_code=303
    )
