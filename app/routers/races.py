from datetime import date, datetime
from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_user, get_session_context
from ..models import Event, Race, RaceClass, Entry, Result, RaceAssignment, EventAssignment, User, Heat
from ..dependencies import get_flash, flash_url
from ..templates import templates
from ..sse import broadcast as sse_broadcast

router = APIRouter(tags=["races"])


def _base(request, db, **kw):
    return {"request": request, **get_session_context(request, db), **kw}


def _notify_user(user_id: int, notif_type: str, event_name: str, message: str):
    sse_broadcast("assignment_notification", {
        "target_user_id": user_id,
        "type": notif_type,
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
        if a.user_id == user.id and a.assignment_role == "event_manager":
            return True
    return False


@router.get("/events/{event_id}/races/create", response_class=HTMLResponse)
def create_race_page(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).options(
        joinedload(Event.assignments),
        joinedload(Event.slots),
    ).filter(Event.id == event_id).first()
    if not event or not _can_manage(user, event):
        return RedirectResponse(f"/events/{event_id}", status_code=302)
    slots = sorted(event.slots, key=lambda s: (s.day, s.slot_number))
    return templates.TemplateResponse(
        "races/create.html", {**_base(request, db), "event": event, "slots": slots, **get_flash(request)}
    )


@router.post("/events/{event_id}/races/create")
def create_race(
    event_id: int,
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    race_date: str = Form(""),
    race_time: str = Form(""),
    slot_id: str = Form(""),
    location: str = Form(""),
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
        slot_id=int(slot_id) if slot_id.strip() else None,
        location=location.strip() or None,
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
        joinedload(Race.event).joinedload(Event.slots),
        joinedload(Race.slot),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.result),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.crew),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.scout),
        joinedload(Race.classes).joinedload(RaceClass.heats),
        joinedload(Race.classes).joinedload(RaceClass.slot),
        joinedload(Race.marshal_assignments).joinedload(RaceAssignment.user),
    ).filter(Race.id == race_id).first()
    if not race:
        raise HTTPException(404, "Race not found")

    can_manage = _can_manage(user, race.event)

    # For race marshals: check they're assigned to this event, and restrict to pinned races
    if user.role == "race_marshal":
        in_event = any(a.user_id == user.id for a in race.event.assignments)
        if not in_event:
            raise HTTPException(403)
        # If marshal has any pinned races for this event, only allow those
        pinned_to_this = any(ra.user_id == user.id for ra in race.marshal_assignments)
        any_pinned = db.query(RaceAssignment).join(Race).filter(
            Race.event_id == race.event_id, RaceAssignment.user_id == user.id
        ).count() > 0
        can_enter_results = pinned_to_this or not any_pinned
    else:
        can_enter_results = can_manage or any(
            a.user_id == user.id for a in race.event.assignments
        )

    # Marshals from the parent event not yet assigned to this race
    assigned_uids = {ra.user_id for ra in race.marshal_assignments}
    assignable = [
        a for a in race.event.assignments
        if a.user_id not in assigned_uids
    ] if can_manage else []

    slots = sorted(race.event.slots, key=lambda s: (s.day, s.slot_number))

    return templates.TemplateResponse(
        "races/detail.html",
        {
            **_base(request, db),
            "race": race,
            "can_manage": can_manage,
            "can_enter_results": can_enter_results,
            "assignable": assignable,
            "slots": slots,
            "event": race.event,
            **get_flash(request),
        },
    )


@router.get("/races/{race_id}/edit", response_class=HTMLResponse)
def edit_race_page(race_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments),
        joinedload(Race.event).joinedload(Event.slots),
    ).filter(Race.id == race_id).first()
    if not race or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)
    slots = sorted(race.event.slots, key=lambda s: (s.day, s.slot_number))
    return templates.TemplateResponse(
        "races/create.html",
        {**_base(request, db), "event": race.event, "race": race, "slots": slots, **get_flash(request)},
    )


@router.post("/races/{race_id}/edit")
def edit_race(
    race_id: int,
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    race_date: str = Form(""),
    race_time: str = Form(""),
    slot_id: str = Form(""),
    location: str = Form(""),
    activity_type: str = Form("race"),
    status: str = Form("scheduled"),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments),
        joinedload(Race.marshal_assignments).joinedload(RaceAssignment.user),
    ).filter(Race.id == race_id).first()
    if not race or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)
    race.name = name
    race.description = description
    race.race_date = date.fromisoformat(race_date) if race_date else None
    race.race_time = race_time or None
    race.slot_id = int(slot_id) if slot_id.strip() else None
    race.location = location.strip() or None
    race.activity_type = activity_type
    race.status = status
    db.commit()
    # Notify all volunteers assigned to this race
    time_str = f" at {race_time}" if race_time else ""
    date_str = f" on {race_date}" if race_date else ""
    msg = f"{race.name} ({race.event.name}) has been updated{date_str}{time_str}."
    for va in race.marshal_assignments:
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
    slot_id: str = Form(""),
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
        slot_id=int(slot_id) if slot_id.strip() else None,
    )
    db.add(rc)
    db.commit()
    return RedirectResponse(flash_url(f"/races/{race_id}", f"Class '{name}' added"), status_code=303)


def _can_enter_results(user, event):
    """Any assigned staff can enter results / manage heats."""
    if not user:
        return False
    if user.role in ("admin",):
        return True
    if user.role == "organiser" and event.organiser_id == user.id:
        return True
    for a in event.assignments:
        if a.user_id == user.id:
            return True
    return False


@router.post("/races/{race_id}/classes/{class_id}/heats/add")
def add_heat(
    race_id: int,
    class_id: int,
    request: Request,
    name: str = Form(""),
    heat_time: str = Form(""),
    location: str = Form(""),
    round_type: str = Form("heat"),
    db: Session = Depends(get_db),
):
    _ROUND_LABELS = {
        "heat": "Heat", "quarter_final": "Quarter-Final",
        "semi_final": "Semi-Final", "final": "Final",
    }
    rt = round_type if round_type in _ROUND_LABELS else "heat"
    user = get_current_user(request, db)
    race = db.query(Race).options(joinedload(Race.event).joinedload(Event.assignments)).filter(Race.id == race_id).first()
    if not race or not _can_enter_results(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)
    count = db.query(Heat).filter(Heat.race_id == race_id, Heat.class_id == class_id, Heat.round_type == rt).count()
    default_name = f"{_ROUND_LABELS[rt]} {count + 1}" if count else _ROUND_LABELS[rt]
    db.add(Heat(
        race_id=race_id,
        class_id=class_id,
        heat_number=count + 1,
        round_type=rt,
        name=name.strip() or default_name,
        heat_time=heat_time.strip() or None,
        location=location.strip() or None,
    ))
    db.commit()
    return RedirectResponse(
        flash_url(f"/races/{race_id}/classes/{class_id}/manage", f"{_ROUND_LABELS[rt]} added ✓"), status_code=303
    )


@router.post("/races/{race_id}/heats/{heat_id}/start")
def start_heat(race_id: int, heat_id: int, request: Request, db: Session = Depends(get_db)):
    """Start a specific heat: activates it, activates parent race if needed, redirects to tap-to-finish."""
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_enter_results(user, race.event):
        raise HTTPException(403)

    heat = db.query(Heat).filter(Heat.id == heat_id, Heat.race_id == race_id).first()
    if not heat:
        raise HTTPException(404, "Heat not found")

    heat.status = "active"
    heat.started_at = datetime.now()

    # Activate parent race if not already active
    if race.status == "scheduled":
        race.status = "active"
        race.started_at = datetime.now()

    db.commit()

    sse_broadcast("race_started", {
        "race_id": race_id,
        "race_name": race.name,
        "event_id": race.event_id,
        "started_at_ms": int(heat.started_at.timestamp() * 1000),
    })

    return RedirectResponse(
        f"/races/{race_id}/classes/{heat.class_id}/tap?heat_id={heat_id}",
        status_code=303,
    )


@router.post("/races/{race_id}/heats/{heat_id}/delete")
def delete_heat(race_id: int, heat_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    race = db.query(Race).options(joinedload(Race.event).joinedload(Event.assignments)).filter(Race.id == race_id).first()
    if not race or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)
    heat = db.query(Heat).filter(Heat.id == heat_id, Heat.race_id == race_id).first()
    if heat:
        class_id = heat.class_id
        db.delete(heat)
        db.commit()
        return RedirectResponse(
            flash_url(f"/races/{race_id}/classes/{class_id}/run", "Heat deleted"), status_code=303
        )
    return RedirectResponse(f"/races/{race_id}", status_code=302)


@router.post("/races/{race_id}/start")
def start_race(race_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_manage(user, race.event):
        raise HTTPException(403)
    # Capture values before commit (commit expires all attributes)
    race_name = race.name
    event_id = race.event_id
    started_at = datetime.now()
    race.started_at = started_at
    race.status = "active"
    db.commit()
    sse_broadcast("race_started", {
        "race_id": race_id,
        "race_name": race_name,
        "event_id": event_id,
        "started_at_ms": int(started_at.timestamp() * 1000),
    })
    return RedirectResponse(flash_url(f"/races/{race_id}", "Race started — good luck! 🚦"), status_code=303)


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


@router.post("/races/{race_id}/marshal-assign")
def assign_marshal_to_race(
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
    existing = db.query(RaceAssignment).filter(
        RaceAssignment.race_id == race_id, RaceAssignment.user_id == user_id
    ).first()
    if not existing:
        db.add(RaceAssignment(race_id=race_id, user_id=user_id))
        db.commit()
        time_str = f" at {race.race_time}" if race.race_time else ""
        date_str = f" on {race.race_date.strftime('%d %b')}" if race.race_date else ""
        _notify_user(
            user_id, "assigned", race.event.name,
            f"You've been assigned to {race.name} ({race.event.name}){date_str}{time_str}."
        )
    return RedirectResponse(
        flash_url(f"/races/{race_id}", "Race Marshal assigned to race"), status_code=303
    )


@router.post("/races/{race_id}/marshal-assign/{va_id}/remove")
def remove_marshal_from_race(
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
        flash_url(f"/races/{race_id}", "Marshal removed from race"), status_code=303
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


# ── Run Class page ──────────────────────────────────────────────────────────

@router.get("/races/{race_id}/classes/{class_id}/run", response_class=HTMLResponse)
def run_class_page(race_id: int, class_id: int, request: Request, db: Session = Depends(get_db)):
    """Class run page — marshal-facing: heats with start/record buttons, finalise CTA."""
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments),
        joinedload(Race.marshal_assignments),
    ).filter(Race.id == race_id).first()
    if not race:
        raise HTTPException(404, "Race not found")
    if not _can_enter_results(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    rc = db.query(RaceClass).filter(
        RaceClass.id == class_id, RaceClass.race_id == race_id
    ).first()
    if not rc:
        raise HTTPException(404, "Class not found")

    heats = (
        db.query(Heat)
        .filter(Heat.race_id == race_id, Heat.class_id == class_id)
        .order_by(Heat.heat_number)
        .all()
    )

    entries = (
        db.query(Entry)
        .options(
            joinedload(Entry.group),
            joinedload(Entry.crew),
            joinedload(Entry.scout),
            joinedload(Entry.result),
        )
        .filter(
            Entry.race_id == race_id,
            Entry.class_id == class_id,
            Entry.status != "scratched",
        )
        .order_by(Entry.bib_number)
        .all()
    )

    # Group entries by heat_id for the template
    entries_by_heat = {}
    unheated_entries = []
    for entry in entries:
        if entry.heat_id:
            entries_by_heat.setdefault(entry.heat_id, []).append(entry)
        else:
            unheated_entries.append(entry)

    # Finalised if all results (that exist) have is_final=True
    results_with_data = [e for e in entries if e.result]
    already_finalised = bool(results_with_data) and all(e.result.is_final for e in results_with_data)

    return templates.TemplateResponse(
        "races/run_class.html",
        {
            **_base(request, db),
            "race": race,
            "race_class": rc,
            "heats": heats,
            "entries": entries,
            "entries_by_heat": entries_by_heat,
            "unheated_entries": unheated_entries,
            "can_manage": _can_manage(user, race.event),
            "can_enter_results": True,
            "already_finalised": already_finalised,
            **get_flash(request),
        },
    )


# ── Finalise Class page ─────────────────────────────────────────────────────

@router.get("/races/{race_id}/classes/{class_id}/finalise", response_class=HTMLResponse)
def finalise_class_page(race_id: int, class_id: int, request: Request, db: Session = Depends(get_db)):
    """Review & lock results for a class."""
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments),
    ).filter(Race.id == race_id).first()
    if not race:
        raise HTTPException(404)
    if not _can_enter_results(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    rc = db.query(RaceClass).filter(
        RaceClass.id == class_id, RaceClass.race_id == race_id
    ).first()
    if not rc:
        raise HTTPException(404, "Class not found")

    entries = (
        db.query(Entry)
        .options(
            joinedload(Entry.group),
            joinedload(Entry.crew),
            joinedload(Entry.scout),
            joinedload(Entry.result),
            joinedload(Entry.heat),
        )
        .filter(
            Entry.race_id == race_id,
            Entry.class_id == class_id,
            Entry.status != "scratched",
        )
        .order_by(Entry.bib_number)
        .all()
    )

    pending_count = sum(1 for e in entries if not e.result)
    results_with_data = [e for e in entries if e.result]
    already_finalised = bool(results_with_data) and all(e.result.is_final for e in results_with_data)

    return templates.TemplateResponse(
        "races/finalise_class.html",
        {
            **_base(request, db),
            "race": race,
            "race_class": rc,
            "entries": entries,
            "pending_count": pending_count,
            "already_finalised": already_finalised,
            "can_manage": _can_manage(user, race.event),
            **get_flash(request),
        },
    )


@router.post("/races/{race_id}/classes/{class_id}/finalise")
async def finalise_class(race_id: int, class_id: int, request: Request, db: Session = Depends(get_db)):
    """Lock all results for this class (set is_final=True)."""
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments),
    ).filter(Race.id == race_id).first()
    if not race:
        raise HTTPException(404)
    if not _can_enter_results(user, race.event):
        return RedirectResponse(
            flash_url(f"/races/{race_id}/classes/{class_id}/finalise", "Access denied", "error"),
            status_code=303,
        )

    form = await request.form()
    if form.get("confirmed") != "yes":
        return RedirectResponse(
            flash_url(
                f"/races/{race_id}/classes/{class_id}/finalise",
                "Please tick the confirmation checkbox first",
                "error",
            ),
            status_code=303,
        )

    entries = db.query(Entry).filter(
        Entry.race_id == race_id,
        Entry.class_id == class_id,
        Entry.status != "scratched",
    ).all()

    locked = 0
    for entry in entries:
        if entry.result:
            entry.result.is_final = True
            locked += 1
    db.commit()

    return RedirectResponse(
        flash_url(
            f"/races/{race_id}/classes/{class_id}/finalise",
            f"🔒 Results locked — {locked} result{'s' if locked != 1 else ''} finalised",
        ),
        status_code=303,
    )
