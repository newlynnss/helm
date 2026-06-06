from datetime import date
from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_user, hash_password
from ..models import Event, EventAssignment, Race, User, Entry, Result, BroadcastMessage
from ..auth import generate_access_code
from ..dependencies import get_flash, flash_url
from ..templates import templates
from ..sse import broadcast as sse_broadcast

router = APIRouter(prefix="/events", tags=["events"])


def _base(request, db, **kw):
    return {"request": request, "current_user": get_current_user(request, db), **kw}


def _can_manage_event(user: User, event: Event) -> bool:
    if user.role == "admin":
        return True
    if user.role == "organiser" and event.organiser_id == user.id:
        return True
    return False


def _is_event_staff(user: User, event: Event) -> bool:
    for a in event.assignments:
        if a.user_id == user.id:
            return True
    return False


@router.get("", response_class=HTMLResponse)
def list_events(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    q = db.query(Event).options(joinedload(Event.organiser))
    if user.role == "staff":
        assigned_ids = [a.event_id for a in user.event_assignments]
        q = q.filter(Event.id.in_(assigned_ids))
    elif user.role == "volunteer":
        assigned_ids = [a.event_id for a in user.event_assignments]
        published = q.filter(Event.status.in_(["published", "active", "completed"]))
        q = published.filter(Event.id.in_(assigned_ids))
    events = q.order_by(Event.start_date.desc()).all()

    return templates.TemplateResponse(
        "events/list.html",
        {**_base(request, db), "events": events, **get_flash(request)},
    )


@router.get("/create", response_class=HTMLResponse)
def create_event_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or user.role not in ("admin", "organiser"):
        return RedirectResponse("/events", status_code=302)
    return templates.TemplateResponse("events/create.html", {**_base(request, db), **get_flash(request)})


@router.post("/create")
def create_event(
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    location: str = Form(""),
    start_date: str = Form(...),
    end_date: str = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user or user.role not in ("admin", "organiser"):
        return RedirectResponse("/auth/login", status_code=302)

    try:
        sd = date.fromisoformat(start_date)
        ed = date.fromisoformat(end_date)
    except ValueError:
        return templates.TemplateResponse(
            "events/create.html",
            {**_base(request, db), "msg": "Invalid dates", "msg_type": "error"},
        )

    event = Event(
        name=name,
        description=description,
        location=location,
        start_date=sd,
        end_date=ed,
        organiser_id=user.id,
        status="draft",
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return RedirectResponse(
        flash_url(f"/events/{event.id}", "Event created successfully"), status_code=303
    )


@router.get("/{event_id}", response_class=HTMLResponse)
def event_detail(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    event = db.query(Event).options(
        joinedload(Event.organiser),
        joinedload(Event.races).joinedload(Race.classes),
        joinedload(Event.assignments).joinedload(EventAssignment.user),
    ).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(404, "Event not found")

    can_manage = _can_manage_event(user, event)
    is_staff = _is_event_staff(user, event)

    # entry/result counts per race
    race_stats = {}
    for race in event.races:
        entries = db.query(Entry).filter(Entry.race_id == race.id).count()
        results = db.query(Result).join(Entry).filter(Entry.race_id == race.id).count()
        race_stats[race.id] = {"entries": entries, "results": results}

    return templates.TemplateResponse(
        "events/detail.html",
        {
            **_base(request, db),
            "event": event,
            "can_manage": can_manage,
            "is_staff": is_staff,
            "race_stats": race_stats,
            **get_flash(request),
        },
    )


@router.get("/{event_id}/edit", response_class=HTMLResponse)
def edit_event_page(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)
    return templates.TemplateResponse(
        "events/edit.html", {**_base(request, db), "event": event, **get_flash(request)}
    )


@router.post("/{event_id}/edit")
def edit_event(
    event_id: int,
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    location: str = Form(""),
    start_date: str = Form(...),
    end_date: str = Form(...),
    status: str = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse("/events", status_code=302)

    event.name = name
    event.description = description
    event.location = location
    event.start_date = date.fromisoformat(start_date)
    event.end_date = date.fromisoformat(end_date)
    event.status = status
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}", "Event updated"), status_code=303
    )


@router.post("/{event_id}/delete")
def delete_event(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse("/events", status_code=302)
    db.delete(event)
    db.commit()
    return RedirectResponse(flash_url("/events", "Event deleted"), status_code=303)


@router.get("/{event_id}/staff", response_class=HTMLResponse)
def event_staff_page(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).options(
        joinedload(Event.assignments).joinedload(EventAssignment.user)
    ).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)

    all_users = db.query(User).filter(User.is_active == True).order_by(User.full_name).all()
    assigned_ids = {a.user_id for a in event.assignments}
    available_users = [u for u in all_users if u.id not in assigned_ids]

    return templates.TemplateResponse(
        "events/staff.html",
        {
            **_base(request, db),
            "event": event,
            "available_users": available_users,
            **get_flash(request),
        },
    )


@router.post("/{event_id}/staff/add")
def add_staff(
    event_id: int,
    request: Request,
    user_id: int = Form(...),
    assignment_role: str = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)

    existing = db.query(EventAssignment).filter(
        EventAssignment.event_id == event_id, EventAssignment.user_id == user_id
    ).first()
    if not existing:
        db.add(EventAssignment(event_id=event_id, user_id=user_id, assignment_role=assignment_role))
        db.commit()

    return RedirectResponse(
        flash_url(f"/events/{event_id}/staff", "User assigned"), status_code=303
    )


@router.post("/{event_id}/staff/create-volunteer")
def create_volunteer(
    event_id: int,
    request: Request,
    full_name: str = Form(...),
    assignment_role: str = Form("volunteer"),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)

    # Generate a unique username from the name
    base = full_name.lower().replace(" ", ".")[:20]
    username = base
    counter = 1
    while db.query(User).filter(User.username == username).first():
        username = f"{base}{counter}"
        counter += 1

    # Generate unique access code
    code = generate_access_code()
    while db.query(User).filter(User.access_code == code).first():
        code = generate_access_code()

    new_user = User(
        username=username,
        email=f"{username}@helm.local",
        full_name=full_name,
        password_hash=hash_password(generate_access_code()),  # unusable password
        role=assignment_role,
        access_code=code,
    )
    db.add(new_user)
    db.flush()

    db.add(EventAssignment(event_id=event_id, user_id=new_user.id, assignment_role=assignment_role))
    db.commit()

    return RedirectResponse(
        flash_url(f"/events/{event_id}/staff", f"{full_name} created — access code: {code}"),
        status_code=303,
    )


@router.post("/{event_id}/staff/{assignment_id}/remove")
def remove_staff(
    event_id: int,
    assignment_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)

    a = db.query(EventAssignment).filter(
        EventAssignment.id == assignment_id, EventAssignment.event_id == event_id
    ).first()
    if a:
        db.delete(a)
        db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/staff", "User removed"), status_code=303
    )


# ── Broadcast messages ─────────────────────────────────────────────────────

@router.post("/{event_id}/broadcast")
def send_broadcast(
    event_id: int,
    request: Request,
    message: str = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).options(joinedload(Event.assignments)).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)

    msg = BroadcastMessage(
        event_id=event_id,
        message=message.strip(),
        sent_by=user.id,
    )
    db.add(msg)
    db.commit()

    sse_broadcast("broadcast", {
        "event_id": event_id,
        "event_name": event.name,
        "message": message.strip(),
        "from": user.full_name or user.username,
    })

    return RedirectResponse(
        flash_url(f"/events/{event_id}", "Message broadcast to all connected users"),
        status_code=303,
    )


@router.get("/{event_id}/messages")
def event_messages(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)
    msgs = db.query(BroadcastMessage).filter(
        BroadcastMessage.event_id == event_id
    ).order_by(BroadcastMessage.created_at.desc()).limit(50).all()
    from fastapi.responses import JSONResponse
    return JSONResponse([
        {
            "id": m.id,
            "message": m.message,
            "from": m.sender.full_name or m.sender.username if m.sender else "?",
            "at": m.created_at.isoformat() if m.created_at else "",
        }
        for m in msgs
    ])
