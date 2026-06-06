from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..auth import verify_password, hash_password, create_access_token, get_current_user, get_user_by_access_code
from ..models import User
from ..dependencies import get_flash
from ..templates import templates

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user:
        return RedirectResponse("/dashboard", status_code=302)
    return templates.TemplateResponse(
        "login.html", {"request": request, "current_user": None, **get_flash(request)}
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
            {
                "request": request,
                "current_user": None,
                "msg": "Invalid username or password",
                "msg_type": "error",
            },
            status_code=401,
        )
    if not user.is_active:
        return templates.TemplateResponse(
            "login.html",
            {
                "request": request,
                "current_user": None,
                "msg": "Account is disabled",
                "msg_type": "error",
            },
            status_code=403,
        )
    token = create_access_token(user.id, user.username, user.role)
    response = RedirectResponse("/dashboard", status_code=303)
    response.set_cookie(
        "access_token",
        token,
        httponly=True,
        max_age=60 * 60 * 24 * 7,
        samesite="lax",
    )
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse("/auth/login", status_code=303)
    response.delete_cookie("access_token")
    return response


@router.get("/register", response_class=HTMLResponse)
def register_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user:
        return RedirectResponse("/dashboard", status_code=302)
    return templates.TemplateResponse(
        "register.html", {"request": request, "current_user": None, **get_flash(request)}
    )


@router.post("/register")
def register(
    request: Request,
    username: str = Form(...),
    email: str = Form(...),
    full_name: str = Form(""),
    password: str = Form(...),
    password2: str = Form(...),
    db: Session = Depends(get_db),
):
    errors = []
    if password != password2:
        errors.append("Passwords do not match")
    if len(password) < 8:
        errors.append("Password must be at least 8 characters")
    if db.query(User).filter(User.username == username).first():
        errors.append("Username already taken")
    if db.query(User).filter(User.email == email).first():
        errors.append("Email already registered")

    if errors:
        return templates.TemplateResponse(
            "register.html",
            {
                "request": request,
                "current_user": None,
                "msg": " | ".join(errors),
                "msg_type": "error",
                "form": {"username": username, "email": email, "full_name": full_name},
            },
        )

    # First user becomes admin
    is_first = db.query(User).count() == 0
    user = User(
        username=username,
        email=email,
        full_name=full_name,
        password_hash=hash_password(password),
        role="admin" if is_first else "volunteer",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(user.id, user.username, user.role)
    response = RedirectResponse("/dashboard", status_code=303)
    response.set_cookie(
        "access_token",
        token,
        httponly=True,
        max_age=60 * 60 * 24 * 7,
        samesite="lax",
    )
    return response


# ── Access-code (PIN) login ────────────────────────────────────────────────

@router.get("/join", response_class=HTMLResponse)
def join_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user:
        return RedirectResponse("/dashboard", status_code=302)
    return templates.TemplateResponse(
        "pin_login.html", {"request": request, "current_user": None, **get_flash(request)}
    )


@router.post("/join")
def join(
    request: Request,
    access_code: str = Form(...),
    db: Session = Depends(get_db),
):
    user = get_user_by_access_code(access_code, db)
    if not user:
        return templates.TemplateResponse(
            "pin_login.html",
            {
                "request": request,
                "current_user": None,
                "msg": "Access code not recognised. Check the code and try again.",
                "msg_type": "error",
                "entered_code": access_code,
            },
        )
    token = create_access_token(user.id, user.username, user.role)
    dest = "/my-races" if user.role == "volunteer" else "/my-group" if user.role == "group_leader" else "/dashboard"
    response = RedirectResponse(dest, status_code=303)
    response.set_cookie(
        "access_token",
        token,
        httponly=True,
        max_age=60 * 60 * 24 * 2,
        samesite="lax",
    )
    return response
