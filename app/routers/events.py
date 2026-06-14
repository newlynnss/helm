from datetime import date
from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_user, hash_password, generate_access_code, get_session_context
from ..models import Event, EventAssignment, Race, User, Entry, Result, BroadcastMessage, Group
from ..dependencies import get_flash, flash_url, get_user_event_ids
from ..templates import templates
from ..sse import broadcast as sse_broadcast

router = APIRouter(prefix="/events", tags=["events"])


def _base(request, db, **kw):
    return {"request": request, **get_session_context(request, db), **kw}


def _notify_user(user_id: int, notif_type: str, event_name: str, message: str):
    sse_broadcast("assignment_notification", {
        "target_user_id": user_id,
        "type": notif_type,
        "event_name": event_name,
        "message": message,
    })


def _can_manage_event(user: User, event: Event) -> bool:
    if user.role == "admin":
        return True
    if user.role == "organiser" and event.organiser_id == user.id:
        return True
    return False


def _can_staff_event(user: User, event: Event) -> bool:
    """event_manager can manage groups/entries/results but not the schedule."""
    if _can_manage_event(user, event):
        return True
    for a in event.assignments:
        if a.user_id == user.id and a.assignment_role in ("event_manager", "race_marshal"):
            return True
    return False


def _is_event_manager(user: User, event: Event) -> bool:
    for a in event.assignments:
        if a.user_id == user.id and a.assignment_role == "event_manager":
            return True
    return False


@router.get("", response_class=HTMLResponse)
def list_events(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    q = db.query(Event).options(joinedload(Event.organiser))
    if user.role == "organiser":
        q = q.filter(Event.id.in_(get_user_event_ids(user, db)))
    elif user.role in ("event_manager", "race_marshal"):
        assigned_ids = [a.event_id for a in user.event_assignments]
        q = q.filter(Event.id.in_(assigned_ids))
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
    event_code: str = Form(""),
    group_self_registration_enabled: str = Form(""),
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

    # Validate event code if provided
    code = event_code.strip().upper() or None
    if code:
        if len(code) > 25 or not code.replace("-", "").isalnum():
            return templates.TemplateResponse(
                "events/create.html",
                {**_base(request, db), "msg": "Event code must be alphanumeric, max 25 characters", "msg_type": "error"},
            )
        if db.query(Event).filter(Event.event_code == code).first():
            return templates.TemplateResponse(
                "events/create.html",
                {**_base(request, db), "msg": f"Event code '{code}' is already in use", "msg_type": "error"},
            )

    event = Event(
        name=name,
        description=description,
        location=location,
        start_date=sd,
        end_date=ed,
        organiser_id=user.id,
        status="draft",
        event_code=code,
        group_self_registration_enabled=bool(group_self_registration_enabled),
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
    is_manager = _is_event_manager(user, event)

    race_stats = {}
    for race in event.races:
        entries = db.query(Entry).filter(Entry.race_id == race.id).count()
        results = db.query(Result).join(Entry).filter(Entry.race_id == race.id).count()
        race_stats[race.id] = {"entries": entries, "results": results}

    group_count = db.query(Group).filter(Group.event_id == event_id).count()

    return templates.TemplateResponse(
        "events/detail.html",
        {
            **_base(request, db),
            "event": event,
            "can_manage": can_manage,
            "is_manager": is_manager,
            "race_stats": race_stats,
            "group_count": group_count,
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
    event_code: str = Form(""),
    group_self_registration_enabled: str = Form(""),
    allow_custom_group_codes: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse("/events", status_code=302)

    code = event_code.strip().upper() or None
    if code and code != event.event_code:
        if len(code) > 25 or not code.replace("-", "").isalnum():
            return RedirectResponse(
                flash_url(f"/events/{event_id}/edit", "Event code must be alphanumeric, max 25 characters", "error"),
                status_code=303,
            )
        if db.query(Event).filter(Event.event_code == code, Event.id != event_id).first():
            return RedirectResponse(
                flash_url(f"/events/{event_id}/edit", f"Event code '{code}' is already in use", "error"),
                status_code=303,
            )

    event.name = name
    event.description = description
    event.location = location
    event.start_date = date.fromisoformat(start_date)
    event.end_date = date.fromisoformat(end_date)
    event.status = status
    event.event_code = code
    event.group_self_registration_enabled = bool(group_self_registration_enabled)
    event.allow_custom_group_codes = bool(allow_custom_group_codes)
    db.commit()
    return RedirectResponse(flash_url(f"/events/{event_id}", "Event updated"), status_code=303)


@router.post("/{event_id}/delete")
def delete_event(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse("/events", status_code=302)
    db.delete(event)
    db.commit()
    return RedirectResponse(flash_url("/events", "Event deleted"), status_code=303)


# ── Team / Staff management ─────────────────────────────────────────────────

@router.get("/{event_id}/team", response_class=HTMLResponse)
def event_team_page(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).options(
        joinedload(Event.assignments).joinedload(EventAssignment.user)
    ).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)

    return templates.TemplateResponse(
        "events/team.html",
        {
            **_base(request, db),
            "event": event,
            **get_flash(request),
        },
    )


@router.post("/{event_id}/team/add")
def add_team_member(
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
        if user_id != user.id:
            _notify_user(user_id, "assigned", event.name,
                         f"You've been assigned to {event.name} as {assignment_role.replace('_', ' ')}.")

    return RedirectResponse(flash_url(f"/events/{event_id}/team", "User assigned"), status_code=303)


@router.post("/{event_id}/team/create")
def create_team_member(
    event_id: int,
    request: Request,
    full_name: str = Form(...),
    assignment_role: str = Form("race_marshal"),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)

    base = full_name.lower().replace(" ", ".")[:20]
    username = base
    counter = 1
    while db.query(User).filter(User.username == username).first():
        username = f"{base}{counter}"
        counter += 1

    code = generate_access_code(db)

    new_user = User(
        username=username,
        email=f"{username}@helm.local",
        full_name=full_name,
        password_hash=hash_password(generate_access_code()),
        role=assignment_role,
        access_code=code,
    )
    db.add(new_user)
    db.flush()

    db.add(EventAssignment(event_id=event_id, user_id=new_user.id, assignment_role=assignment_role))
    db.commit()

    label = "Event Manager" if assignment_role == "event_manager" else "Race Marshal"
    return RedirectResponse(
        flash_url(f"/events/{event_id}/team",
                  f"{full_name} created as {label} — access code: {code}"),
        status_code=303,
    )


@router.post("/{event_id}/team/{assignment_id}/remove")
def remove_team_member(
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
        removed_user_id = a.user_id
        db.delete(a)
        db.commit()
        if removed_user_id != user.id:
            _notify_user(removed_user_id, "removed", event.name,
                         f"You've been removed from {event.name}.")
    return RedirectResponse(flash_url(f"/events/{event_id}/team", "User removed"), status_code=303)


# ── Organiser invite ────────────────────────────────────────────────────────

@router.post("/{event_id}/invite-organiser")
def invite_organiser(
    event_id: int,
    request: Request,
    email: str = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)

    invitee = db.query(User).filter(User.email == email.strip(), User.role == "organiser").first()
    if not invitee:
        return RedirectResponse(
            flash_url(f"/events/{event_id}/team",
                      f"No organiser found with email '{email}'", "error"),
            status_code=303,
        )

    existing = db.query(EventAssignment).filter(
        EventAssignment.event_id == event_id, EventAssignment.user_id == invitee.id
    ).first()
    if not existing:
        db.add(EventAssignment(event_id=event_id, user_id=invitee.id, assignment_role="organiser"))
        db.commit()
        _notify_user(invitee.id, "assigned", event.name,
                     f"You've been invited to collaborate on {event.name}.")

    return RedirectResponse(
        flash_url(f"/events/{event_id}/team", f"Invited {invitee.full_name or invitee.email}"),
        status_code=303,
    )


# ── Groups within event ─────────────────────────────────────────────────────

@router.get("/{event_id}/groups", response_class=HTMLResponse)
def event_groups(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(404)

    if user.role not in ("admin", "organiser", "event_manager") and not _can_staff_event(user, event):
        raise HTTPException(403)

    groups = db.query(Group).options(
        joinedload(Group.scouts),
        joinedload(Group.crews),
    ).filter(Group.event_id == event_id).order_by(Group.name).all()

    return templates.TemplateResponse(
        "groups/list.html",
        {**_base(request, db), "event": event, "groups": groups, **get_flash(request)},
    )


@router.post("/{event_id}/groups/create")
def create_group(
    event_id: int,
    request: Request,
    name: str = Form(...),
    district: str = Form(""),
    region: str = Form(""),
    contact_name: str = Form(""),
    contact_email: str = Form(""),
    generate_code: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user:
        return RedirectResponse(f"/events/{event_id}/groups", status_code=302)
    if user.role not in ("admin", "organiser") and not _can_staff_event(user, event):
        raise HTTPException(403)

    from ..auth import generate_group_access_code
    code = generate_group_access_code(event_id, db) if generate_code else None

    g = Group(
        event_id=event_id,
        name=name.strip(),
        district=district.strip(),
        region=region.strip(),
        contact_name=contact_name.strip(),
        contact_email=contact_email.strip(),
        group_access_code=code,
    )
    db.add(g)
    db.commit()
    db.refresh(g)

    msg = f"Group '{name}' created"
    if code:
        msg += f" — access code: {code}"
    return RedirectResponse(
        flash_url(f"/events/{event_id}/groups/{g.id}", msg), status_code=303
    )


# ── Broadcast ───────────────────────────────────────────────────────────────

@router.post("/{event_id}/broadcast")
def send_broadcast(
    event_id: int,
    request: Request,
    message: str = Form(...),
    target_role: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).options(joinedload(Event.assignments)).filter(Event.id == event_id).first()
    if not event or not user or not _can_manage_event(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)

    role = target_role.strip() or None
    msg = BroadcastMessage(
        event_id=event_id,
        message=message.strip(),
        sent_by=user.id,
        target_role=role,
    )
    db.add(msg)
    db.commit()

    sse_broadcast("broadcast", {
        "event_id": event_id,
        "event_name": event.name,
        "message": message.strip(),
        "from": user.full_name or user.username,
        "target_role": role,
    })

    audience = f"all {role.replace('_', ' ')}s" if role else "all connected users"
    return RedirectResponse(
        flash_url(f"/events/{event_id}", f"Message sent to {audience}"), status_code=303,
    )
