"""
Event structure — organisers define days/slots for scheduling races.
"""
from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_user, get_session_context
from ..models import Event, EventSlot, Race, EventAssignment
from ..dependencies import get_flash, flash_url
from ..templates import templates

router = APIRouter(tags=["structure"])


def _base(request, db, **kw):
    return {"request": request, **get_session_context(request, db), **kw}


def _can_manage(user, event: Event) -> bool:
    if not user:
        return False
    if user.role == "admin":
        return True
    if user.role == "organiser" and event.organiser_id == user.id:
        return True
    return False


def _get_event_or_404(event_id: int, db: Session) -> Event:
    event = db.query(Event).options(
        joinedload(Event.slots).joinedload(EventSlot.races),
    ).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(404)
    return event


@router.get("/events/{event_id}/structure", response_class=HTMLResponse)
def structure_page(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = _get_event_or_404(event_id, db)
    if not _can_manage(user, event):
        raise HTTPException(403)

    # Unassigned races
    unassigned = db.query(Race).filter(
        Race.event_id == event_id, Race.slot_id == None
    ).order_by(Race.sort_order, Race.name).all()

    return templates.TemplateResponse(
        "events/structure.html",
        {
            **_base(request, db),
            "event": event,
            "unassigned_races": unassigned,
            **get_flash(request),
        },
    )


@router.post("/events/{event_id}/structure/toggle")
def toggle_structure(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not _can_manage(user, event):
        raise HTTPException(403)
    event.structure_enabled = not event.structure_enabled
    db.commit()
    state = "enabled" if event.structure_enabled else "disabled"
    return RedirectResponse(
        flash_url(f"/events/{event_id}/structure", f"Event structure {state}"),
        status_code=303,
    )


@router.post("/events/{event_id}/structure/slots/add")
def add_slot(
    event_id: int,
    request: Request,
    day: int = Form(...),
    slot_number: int = Form(...),
    slot_name: str = Form(""),
    estimated_start: str = Form(""),
    location: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not _can_manage(user, event):
        raise HTTPException(403)

    db.add(EventSlot(
        event_id=event_id,
        day=day,
        slot_number=slot_number,
        slot_name=slot_name.strip() or None,
        estimated_start=estimated_start.strip() or None,
        location=location.strip() or None,
    ))
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/structure", "Slot added"),
        status_code=303,
    )


@router.post("/events/{event_id}/structure/slots/{slot_id}/edit")
def edit_slot(
    event_id: int,
    slot_id: int,
    request: Request,
    day: int = Form(...),
    slot_number: int = Form(...),
    slot_name: str = Form(""),
    estimated_start: str = Form(""),
    location: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not _can_manage(user, event):
        raise HTTPException(403)

    slot = db.query(EventSlot).filter(EventSlot.id == slot_id, EventSlot.event_id == event_id).first()
    if not slot:
        raise HTTPException(404)

    slot.day = day
    slot.slot_number = slot_number
    slot.slot_name = slot_name.strip() or None
    slot.estimated_start = estimated_start.strip() or None
    slot.location = location.strip() or None
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/structure", "Slot updated"),
        status_code=303,
    )


@router.post("/events/{event_id}/structure/slots/{slot_id}/delete")
def delete_slot(event_id: int, slot_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not _can_manage(user, event):
        raise HTTPException(403)

    slot = db.query(EventSlot).filter(EventSlot.id == slot_id, EventSlot.event_id == event_id).first()
    if slot:
        # Unassign any races in this slot
        db.query(Race).filter(Race.slot_id == slot_id).update({"slot_id": None})
        db.delete(slot)
        db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/structure", "Slot deleted"),
        status_code=303,
    )


@router.post("/events/{event_id}/structure/slots/{slot_id}/assign-race")
def assign_race_to_slot(
    event_id: int,
    slot_id: int,
    request: Request,
    race_id: int = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not _can_manage(user, event):
        raise HTTPException(403)

    slot = db.query(EventSlot).filter(EventSlot.id == slot_id, EventSlot.event_id == event_id).first()
    if not slot:
        raise HTTPException(404)

    race = db.query(Race).filter(Race.id == race_id, Race.event_id == event_id).first()
    if not race:
        raise HTTPException(404)

    race.slot_id = slot_id
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/structure", f"Race assigned to {slot.short_label}"),
        status_code=303,
    )


@router.post("/events/{event_id}/structure/races/{race_id}/unassign")
def unassign_race(
    event_id: int,
    race_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not _can_manage(user, event):
        raise HTTPException(403)

    race = db.query(Race).filter(Race.id == race_id, Race.event_id == event_id).first()
    if race:
        race.slot_id = None
        db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/structure", "Race unassigned"),
        status_code=303,
    )
