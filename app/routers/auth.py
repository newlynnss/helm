from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..auth import (
    verify_password, hash_password, create_access_token, create_group_token,
    get_current_user, get_current_group, get_user_by_access_code,
    get_group_by_access_code, generate_group_access_code,
)
from ..models import User, Event, Group
from ..dependencies import get_flash, flash_url
from ..templates import templates

router = APIRouter(prefix="/auth", tags=["auth"])


def _base(request, db, **kw):
    from ..auth import get_session_context
    return {"request": request, **get_session_context(request, db), **kw}


# ── Standard username/password login ──────────────────────────────────────────

@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user:
        return RedirectResponse("/dashboard", status_code=302)
    return templates.TemplateResponse(
        "login.html", {"request": request, "current_user": None, "current_group": None, **get_flash(request)}
    )


@router.post("/login")
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(
        (User.username == username) | (User.email == username)
    ).first()
    if not user or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "current_user": None, "current_group": None,
             "msg": "Invalid username or password", "msg_type": "error"},
            status_code=401,
        )
    if not user.is_active:
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "current_user": None, "current_group": None,
             "msg": "Account is disabled", "msg_type": "error"},
            status_code=403,
        )
    token = create_access_token(user.id, user.username, user.role)
    dest = "/my-races" if user.role == "race_marshal" else "/dashboard"
    response = RedirectResponse(dest, status_code=303)
    response.set_cookie("access_token", token, httponly=True, max_age=60 * 60 * 24 * 365, samesite="lax")
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse("/auth/login", status_code=303)
    response.delete_cookie("access_token")
    response.delete_cookie("group_token")
    return response


# ── Organiser self-registration ────────────────────────────────────────────────

@router.get("/register", response_class=HTMLResponse)
def register_page(request: Request, db: Session = Depends(get_db)):
    if get_current_user(request, db):
        return RedirectResponse("/dashboard", status_code=302)
    return templates.TemplateResponse(
        "auth/register.html",
        {"request": request, "current_user": None, "current_group": None, **get_flash(request)},
    )


@router.post("/register")
def register(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    username: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    db: Session = Depends(get_db),
):
    if get_current_user(request, db):
        return RedirectResponse("/dashboard", status_code=302)

    errors = []
    if len(password) < 8:
        errors.append("Password must be at least 8 characters.")
    if password != confirm_password:
        errors.append("Passwords do not match.")
    if db.query(User).filter(User.username == username.strip()).first():
        errors.append(f"Username '{username}' is already taken.")
    if db.query(User).filter(User.email == email.strip().lower()).first():
        errors.append(f"An account with that email already exists.")

    if errors:
        return templates.TemplateResponse(
            "auth/register.html",
            {
                "request": request,
                "current_user": None,
                "current_group": None,
                "errors": errors,
                "entered": {"full_name": full_name, "email": email, "username": username},
            },
        )

    user = User(
        username=username.strip(),
        email=email.strip().lower(),
        full_name=full_name.strip(),
        password_hash=hash_password(password),
        role="organiser",
        is_active=True,
    )
    db.add(user)
    db.commit()

    token = create_access_token(user.id, user.username, user.role)
    response = RedirectResponse("/dashboard", status_code=303)
    response.set_cookie("access_token", token, httponly=True, max_age=60 * 60 * 24 * 365, samesite="lax")
    return response


# ── Access-code login (event_manager / race_marshal) ───────────────────────────

@router.get("/code-login", response_class=HTMLResponse)
def code_login_page(request: Request, db: Session = Depends(get_db)):
    if get_current_user(request, db):
        return RedirectResponse("/dashboard", status_code=302)
    if get_current_group(request, db):
        return RedirectResponse("/my-group", status_code=302)
    return templates.TemplateResponse(
        "code_login.html", {"request": request, "current_user": None, "current_group": None, **get_flash(request)}
    )


@router.post("/code-login")
def code_login(
    request: Request,
    event_code: str = Form(...),
    access_code: str = Form(...),
    db: Session = Depends(get_db),
):
    import json, base64

    # 1. Try staff user (event_manager / race_marshal)
    user = get_user_by_access_code(event_code, access_code, db)
    if user:
        token = create_access_token(user.id, user.username, user.role)
        dest = "/my-races" if user.role == "race_marshal" else "/dashboard"
        response = RedirectResponse("/auth/save-credentials", status_code=303)
        response.set_cookie("access_token", token, httponly=True, max_age=60 * 60 * 24 * 365, samesite="lax")
        cred_data = base64.urlsafe_b64encode(
            json.dumps({"event_code": event_code.strip().upper(), "access_code": user.access_code, "dest": dest}).encode()
        ).decode()
        response.set_cookie("pending_credentials", cred_data, httponly=False, max_age=120, samesite="lax")
        return response

    # 2. Try group leader
    group, event = get_group_by_access_code(event_code, access_code, db)
    if group:
        token = create_group_token(group.id, event.id)
        response = RedirectResponse("/my-group", status_code=303)
        response.set_cookie("group_token", token, httponly=True, max_age=60 * 60 * 24 * 365, samesite="lax")
        return response

    return templates.TemplateResponse(
        "code_login.html",
        {
            "request": request,
            "current_user": None,
            "current_group": None,
            "msg": "Event code or access code not recognised.",
            "msg_type": "error",
            "entered_event_code": event_code,
            "entered_code": access_code,
        },
    )


@router.get("/save-credentials", response_class=HTMLResponse)
def save_credentials_page(request: Request, db: Session = Depends(get_db)):
    """One-time interstitial shown after code login — prompts user to save their codes."""
    import json, base64
    raw = request.cookies.get("pending_credentials", "")
    if not raw:
        # No pending credentials — either already dismissed or direct nav; redirect home
        from ..auth import get_current_user
        user = get_current_user(request, db)
        if user:
            return RedirectResponse("/my-races" if user.role == "race_marshal" else "/dashboard", status_code=302)
        return RedirectResponse("/auth/code-login", status_code=302)
    try:
        data = json.loads(base64.urlsafe_b64decode(raw.encode()).decode())
    except Exception:
        return RedirectResponse("/dashboard", status_code=302)

    return templates.TemplateResponse(
        "auth/save_credentials.html",
        {
            "request": request,
            "current_user": None,
            "current_group": None,
            "event_code": data.get("event_code", ""),
            "access_code": data.get("access_code", ""),
            "dest": data.get("dest", "/dashboard"),
        },
    )


# ── Group join / self-registration ─────────────────────────────────────────────

@router.get("/join", response_class=HTMLResponse)
@router.get("/join/{event_code}", response_class=HTMLResponse)
def join_page(
    request: Request,
    db: Session = Depends(get_db),
    event_code: str = "",
):
    group = get_current_group(request, db)
    if group:
        return RedirectResponse("/my-group", status_code=302)

    event = None
    if event_code:
        event = db.query(Event).filter(
            Event.event_code == event_code.strip().upper()
        ).first()

    return templates.TemplateResponse(
        "join.html",
        {
            "request": request,
            "current_user": None,
            "current_group": None,
            "prefill_event_code": event_code.upper() if event_code else "",
            "event": event,
            **get_flash(request),
        },
    )


@router.post("/join")
def join_group(
    request: Request,
    event_code: str = Form(...),
    group_code: str = Form(""),
    action: str = Form("login"),  # "login" or "register"
    group_name: str = Form(""),
    contact_name: str = Form(""),
    contact_email: str = Form(""),
    district: str = Form(""),
    custom_group_code: str = Form(""),
    db: Session = Depends(get_db),
):
    event_code = event_code.strip().upper()
    event = db.query(Event).filter(Event.event_code == event_code).first()

    def _render_error(msg, **extra):
        return templates.TemplateResponse(
            "join.html",
            {
                "request": request,
                "current_user": None,
                "current_group": None,
                "prefill_event_code": event_code,
                "event": event,
                "msg": msg,
                "msg_type": "error",
                **extra,
            },
        )

    if not event:
        return _render_error("Event code not recognised. Check the code and try again.")

    if action == "register":
        if not event.group_self_registration_enabled:
            return _render_error("Self-registration is not enabled for this event.")
        if not group_name.strip():
            return _render_error("Please enter your group name.")

        custom = custom_group_code.strip().upper()
        if custom and event.allow_custom_group_codes:
            # Validate: alphanumeric/hyphen only, reasonable length
            import re
            if not re.match(r'^[A-Z0-9\-]{3,20}$', custom):
                return _render_error("Access code must be 3–20 characters (letters, numbers, hyphens only).")
            # Check uniqueness within this event
            taken = db.query(Group).filter(
                Group.event_id == event.id,
                Group.group_access_code == custom,
            ).first()
            if taken:
                return _render_error("That access code is already in use — please choose another.")
            code = custom
        else:
            code = generate_group_access_code(event.id, db)

        group = Group(
            event_id=event.id,
            name=group_name.strip(),
            contact_name=contact_name.strip(),
            contact_email=contact_email.strip(),
            district=district.strip(),
            group_access_code=code,
        )
        db.add(group)
        db.commit()
        db.refresh(group)

        token = create_group_token(group.id, event.id)
        response = RedirectResponse("/my-group", status_code=303)
        response.set_cookie("group_token", token, httponly=True, max_age=60 * 60 * 24 * 365, samesite="lax")
        return response

    # Default: login with existing group code
    group, evt = get_group_by_access_code(event_code, group_code, db)
    if not group:
        return _render_error("Group code not recognised for this event.")

    token = create_group_token(group.id, evt.id)
    response = RedirectResponse("/my-group", status_code=303)
    response.set_cookie("group_token", token, httponly=True, max_age=60 * 60 * 24 * 365, samesite="lax")
    return response
