"""
Public event page — accessible via the event's registration code, no login required.
Shows a live runsheet/schedule with results as they come in.
"""
from fastapi import APIRouter, Depends, Request, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..models import Event, Race, RaceClass, Entry, Result, Crew, Participant
from ..templates import templates

router = APIRouter(tags=["public"])


@router.get("/event/{code}", response_class=HTMLResponse)
def public_event_page(code: str, request: Request, db: Session = Depends(get_db)):
    event = db.query(Event).options(
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.result),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.group),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.participant).joinedload(Participant.group),
    ).filter(Event.registration_code == code.upper()).first()

    if not event:
        raise HTTPException(404, "Event not found")

    races = sorted(event.races, key=lambda r: (r.sort_order, r.race_date or "", r.race_time or ""))

    return templates.TemplateResponse(
        "public/event.html",
        {
            "request": request,
            "event": event,
            "races": races,
        },
    )
