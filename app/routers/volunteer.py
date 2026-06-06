"""
Volunteer-specific routes.
Volunteers log in with an access code and see only races they are assigned to,
with a simple result-entry interface.
"""
from datetime import date, datetime
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_user
from ..models import Event, EventAssignment, Race, RaceClass, Entry, Result, Crew, Participant, RaceAssignment
from ..dependencies import get_flash
from ..templates import templates

router = APIRouter(tags=["volunteer"])


def _base(request, db, **kw):
    return {"request": request, "current_user": get_current_user(request, db), **kw}


@router.get("/my-races", response_class=HTMLResponse)
def my_races(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/join", status_code=302)

    assigned_event_ids = [a.event_id for a in user.event_assignments]

    # Race-level assignments take priority — if set, only show those races
    race_assignments = db.query(RaceAssignment).options(
        joinedload(RaceAssignment.race)
    ).filter(
        RaceAssignment.user_id == user.id
    ).all()
    pinned_race_ids = {ra.race_id for ra in race_assignments}

    events = db.query(Event).options(
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries),
    ).filter(
        Event.id.in_(assigned_event_ids),
        Event.status.in_(["published", "active"]),
    ).order_by(Event.start_date).all()

    today = date.today()
    now = datetime.now()

    race_list = []
    for event in events:
        for race in sorted(event.races, key=lambda r: (r.race_date or date.max, r.race_time or "")):
            # Skip races not in pinned list (if pinned list is non-empty for this event)
            event_pinned = {ra.race_id for ra in race_assignments if ra.race.event_id == event.id}
            if event_pinned and race.id not in event_pinned:
                continue

            entry_count = sum(
                1 for rc in race.classes
                for e in rc.entries if e.status != "scratched"
            )
            result_count = sum(
                1 for rc in race.classes
                for e in rc.entries if e.result is not None
            )
            countdown_mins = None
            if race.race_date and race.race_time:
                try:
                    race_dt = datetime.combine(race.race_date, datetime.strptime(race.race_time, "%H:%M").time())
                    diff = (race_dt - now).total_seconds() / 60
                    countdown_mins = round(diff)
                except ValueError:
                    pass

            race_list.append({
                "race": race,
                "event": event,
                "entry_count": entry_count,
                "result_count": result_count,
                "countdown_mins": countdown_mins,
                "is_today": race.race_date == today if race.race_date else False,
                "pinned": bool(pinned_race_ids),
            })

    return templates.TemplateResponse(
        "volunteer/races.html",
        {
            **_base(request, db),
            "race_list": race_list,
            "today": today,
            **get_flash(request),
        },
    )
