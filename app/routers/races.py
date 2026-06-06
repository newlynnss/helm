from datetime import date, datetime
from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_user
from ..models import Event, Race, RaceClass, Entry, Result, RaceAssignment, EventAssignment, User, Heat
from ..dependencies import get_flash, flash_url
from ..templates import templates
from ..sse import broadcast as sse_broadcast

router = APIRouter(tags=["races"])


def _base(request, db, **kw):
    return {"request": request, "current_user": get_current_user(request, db), **kw}


def _notify_user(user_id: int, notif_type: str, event_name: str, message: str):
    """Send a personal assignment notification to a specific connected user."""
    sse_broadcast("assignment_notification", {
        "target_user_id": user_id,
        "type": notif_type,       # "assigned" | "removed" | "updated"
        "event_name": event_name,
        "message": message,
    })


def _can_manage(user, event):
    if not user:
        return False
    if user.role == "admin":
        return True
    if user.role == "organiser" and event.organiser_id == user.id:
        return True
    for a in event.assignments:
        if a.user_id == user.id and a.assignment_role == "staff":
            return True
    return False


@router.get("/events/{event_id}/races/create", response_class=HTMLResponse)
def create_race_page(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).options(joinedload(Event.assignments)).filter(Event.id == event_id).first()
    if not event or not _can_manage(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)
    return templates.TemplateResponse(
        "races/create.html", {**_base(request, db), "event": event, **get_flash(request)}
    )


@router.post("/events/{event_id}/races/create")
def create_race(
    event_id: int,
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    race_date: str = Form(""),
    race_time: str = Form(""),
    session_label: str = Form(""),
    activity_type: str = Form("race"),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).options(joinedload(Event.assignments)).filter(Event.id == event_id).first()
    if not event or not _can_manage(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)

    rd = date.fromisoformat(race_date) if race_date else None
    count = db.query(Race).filter(Race.event_id == event_id).count()
    race = Race(
        event_id=event_id,
        name=name,
        description=description,
        race_date=rd,
        race_time=race_time or None,
        session_label=session_label.strip() or None,
        activity_type=activity_type,
        sort_order=count,
    )
    db.add(race)
    db.commit()
    db.refresh(race)
    return RedirectResponse(
        flash_url(f"/races/{race.id}", "Race/activity created"), status_code=303
    )


@router.get("/races/{race_id}", response_class=HTMLResponse)
def race_detail(race_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments).joinedload(EventAssignment.user),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.result),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.crew),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.participant),
        joinedload(Race.volunteer_assignments).joinedload(RaceAssignment.user),
    ).filter(Race.id == race_id).first()
    if not race:
        raise HTTPException(404, "Race not found")

    can_manage = _can_manage(user, race.event)
    can_enter_results = can_manage or any(
        a.user_id == user.id for a in race.event.assignments
    )

    # Volunteers from the parent event not yet assigned to this race
    assigned_uids = {ra.user_id for ra in race.volunteer_assignments}
    assignable = [
        a for a in race.event.assignments
        if a.user_id not in assigned_uids
    ]

    return templates.TemplateResponse(
        "races/detail.html",
        {
            **_base(request, db),
            "race": race,
            "can_manage": can_manage,
            "can_enter_results": can_enter_results,
            "assignable": assignable,
            **get_flash(request),
        },
    )


@router.get("/races/{race_id}/edit", response_class=HTMLResponse)
def edit_race_page(race_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    race = db.query(Race).options(joinedload(Race.event).joinedload(Event.assignments)).filter(Race.id == race_id).first()
    if not race or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)
    return templates.TemplateResponse(
        "races/create.html",
        {**_base(request, db), "event": race.event, "race": race, **get_flash(request)},
    )


@router.post("/races/{race_id}/edit")
def edit_race(
    race_id: int,
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    race_date: str = Form(""),
    race_time: str = Form(""),
    session_label: str = Form(""),
    activity_type: str = Form("race"),
    status: str = Form("scheduled"),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments),
        joinedload(Race.volunteer_assignments).joinedload(RaceAssignment.user),
    ).filter(Race.id == race_id).first()
    if not race or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)
    race.name = name
    race.description = description
    race.race_date = date.fromisoformat(race_date) if race_date else None
    race.race_time = race_time or None
    race.session_label = session_label.strip() or None
    race.activity_type = activity_type
    race.status = status
    db.commit()
    # Notify all volunteers assigned to this race
    time_str = f" at {race_time}" if race_time else ""
    date_str = f" on {race_date}" if race_date else ""
    msg = f"{race.name} ({race.event.name}) has been updated{date_str}{time_str}."
    for va in race.volunteer_assignments:
        if va.user_id != user.id:
            _notify_user(va.user_id, "updated", race.event.name, msg)
    return RedirectResponse(flash_url(f"/races/{race_id}", "Updated"), status_code=303)


@router.post("/races/{race_id}/delete")
def delete_race(race_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    race = db.query(Race).options(joinedload(Race.event).joinedload(Event.assignments)).filter(Race.id == race_id).first()
    if not race or not _can_manage(user, race.event):
        return RedirectResponse("/events", status_code=302)
    event_id = race.event_id
    db.delete(race)
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}", "Race deleted"), status_code=303
    )


@router.post("/races/{race_id}/classes/add")
def add_class(
    race_id: int,
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    max_entries: str = Form(""),
    class_date: str = Form(""),
    class_time: str = Form(""),
    session_label: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(joinedload(Race.event).joinedload(Event.assignments)).filter(Race.id == race_id).first()
    if not race or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)
    count = db.query(RaceClass).filter(RaceClass.race_id == race_id).count()
    rc = RaceClass(
        race_id=race_id,
        name=name,
        description=description,
        max_entries=int(max_entries) if max_entries.strip() else None,
        sort_order=count,
        class_date=date.fromisoformat(class_date) if class_date else None,
        class_time=class_time.strip() or None,
        session_label=session_label.strip() or None,
    )
    db.add(rc)
    db.commit()
    return RedirectResponse(flash_url(f"/races/{race_id}", f"Class '{name}' added"), status_code=303)


@router.post("/races/{race_id}/classes/{class_id}/heats/add")
def add_heat(
    race_id: int,
    class_id: int,
    request: Request,
    name: str = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(joinedload(Race.event).joinedload(Event.assignments)).filter(Race.id == race_id).first()
    if not race or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)
    count = db.query(Heat).filter(Heat.race_id == race_id, Heat.class_id == class_id).count()
    db.add(Heat(race_id=race_id, class_id=class_id, heat_number=count + 1, name=name.strip() or f"Heat {count + 1}"))
    db.commit()
    return RedirectResponse(flash_url(f"/races/{race_id}", f"Heat added"), status_code=303)


@router.post("/races/{race_id}/heats/{heat_id}/delete")
def delete_heat(race_id: int, heat_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    race = db.query(Race).options(joinedload(Race.event).joinedload(Event.assignments)).filter(Race.id == race_id).first()
    if not race or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)
    heat = db.query(Heat).filter(Heat.id == heat_id, Heat.race_id == race_id).first()
    if heat:
        db.delete(heat)
        db.commit()
    return RedirectResponse(flash_url(f"/races/{race_id}", "Heat deleted"), status_code=303)


@router.post("/races/{race_id}/start")
def start_race(race_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_manage(user, race.event):
        raise HTTPException(403)
    race.started_at = datetime.now()
    race.status = "active"
    db.commit()
    sse_broadcast("race_started", {
        "race_id": race_id,
        "race_name": race.name,
        "event_id": race.event_id,
        "started_at_ms": int(race.started_at.timestamp() * 1000),
    })
    referer = request.headers.get("referer") or f"/races/{race_id}"
    return RedirectResponse(referer, status_code=303)


@router.post("/races/{race_id}/complete")
def complete_race(race_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_manage(user, race.event):
        raise HTTPException(403)
    race.status = "completed"
    db.commit()
    return RedirectResponse(
        flash_url(f"/races/{race_id}", "Race marked as completed"), status_code=303
    )


@router.post("/races/{race_id}/volunteer-assign")
def assign_volunteer_to_race(
    race_id: int,
    request: Request,
    user_id: int = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_manage(user, race.event):
        raise HTTPException(403)
    # Prevent duplicate
    existing = db.query(RaceAssignment).filter(
        RaceAssignment.race_id == race_id, RaceAssignment.user_id == user_id
    ).first()
    if not existing:
        db.add(RaceAssignment(race_id=race_id, user_id=user_id))
        db.commit()
        # Notify the assigned volunteer
        time_str = f" at {race.race_time}" if race.race_time else ""
        date_str = f" on {race.race_date.strftime('%d %b')}" if race.race_date else ""
        _notify_user(
            user_id, "assigned", race.event.name,
            f"You've been assigned to {race.name} ({race.event.name}){date_str}{time_str}."
        )
    return RedirectResponse(
        flash_url(f"/races/{race_id}", "Volunteer assigned to race"), status_code=303
    )


@router.post("/races/{race_id}/volunteer-assign/{va_id}/remove")
def remove_volunteer_from_race(
    race_id: int,
    va_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_manage(user, race.event):
        raise HTTPException(403)
    va = db.query(RaceAssignment).filter(
        RaceAssignment.id == va_id, RaceAssignment.race_id == race_id
    ).first()
    if va:
        removed_user_id = va.user_id
        db.delete(va)
        db.commit()
        _notify_user(
            removed_user_id, "removed", race.event.name,
            f"You've been removed from {race.name} ({race.event.name})."
        )
    return RedirectResponse(
        flash_url(f"/races/{race_id}", "Removed from race"), status_code=303
    )


@router.post("/races/{race_id}/classes/{class_id}/delete")
def delete_class(
    race_id: int,
    class_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(joinedload(Race.event).joinedload(Event.assignments)).filter(Race.id == race_id).first()
    if not race or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)
    rc = db.query(RaceClass).filter(RaceClass.id == class_id, RaceClass.race_id == race_id).first()
    if rc:
        db.delete(rc)
        db.commit()
    return RedirectResponse(flash_url(f"/races/{race_id}", "Class deleted"), status_code=303)
