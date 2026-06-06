from datetime import date
from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_user
from ..models import Event, Race, RaceClass, Entry, Result
from ..dependencies import get_flash, flash_url
from ..templates import templates

router = APIRouter(tags=["races"])


def _base(request, db, **kw):
    return {"request": request, "current_user": get_current_user(request, db), **kw}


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
        joinedload(Race.event).joinedload(Event.assignments),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.result),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.crew),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.participant),
    ).filter(Race.id == race_id).first()
    if not race:
        raise HTTPException(404, "Race not found")

    can_manage = _can_manage(user, race.event)
    can_enter_results = can_manage or any(
        a.user_id == user.id for a in race.event.assignments
    )

    return templates.TemplateResponse(
        "races/detail.html",
        {
            **_base(request, db),
            "race": race,
            "can_manage": can_manage,
            "can_enter_results": can_enter_results,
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
    activity_type: str = Form("race"),
    status: str = Form("scheduled"),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(joinedload(Race.event).joinedload(Event.assignments)).filter(Race.id == race_id).first()
    if not race or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)
    race.name = name
    race.description = description
    race.race_date = date.fromisoformat(race_date) if race_date else None
    race.race_time = race_time or None
    race.activity_type = activity_type
    race.status = status
    db.commit()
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
    )
    db.add(rc)
    db.commit()
    return RedirectResponse(flash_url(f"/races/{race_id}", f"Class '{name}' added"), status_code=303)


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
