"""
Group leader routes.
Group leaders see results and standings for their own group across all events.
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload
from collections import defaultdict

from ..database import get_db
from ..auth import get_current_user
from ..models import Event, Race, RaceClass, Entry, Result, Group, Crew, Participant
from ..dependencies import get_flash
from ..templates import templates

router = APIRouter(tags=["group_leader"])


def _base(request, db, **kw):
    return {"request": request, "current_user": get_current_user(request, db), **kw}


@router.get("/my-group", response_class=HTMLResponse)
def my_group(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/join", status_code=302)

    if not user.group_id:
        return templates.TemplateResponse(
            "group_leader/no_group.html",
            {**_base(request, db), **get_flash(request)},
        )

    group = db.query(Group).options(
        joinedload(Group.crews),
        joinedload(Group.participants).joinedload(Participant.crew),
    ).filter(Group.id == user.group_id).first()

    if not group:
        return templates.TemplateResponse(
            "group_leader/no_group.html",
            {**_base(request, db), **get_flash(request)},
        )

    # Find all entries for this group across all events
    # An entry belongs to this group if:
    #   - entry_type = 'group' and group_id = group.id
    #   - entry_type = 'crew' and crew.group_id = group.id
    #   - entry_type = 'individual' and participant.group_id = group.id

    # Simple: find all entries where resolved group_id = this group
    from sqlalchemy import or_
    entries = db.query(Entry).options(
        joinedload(Entry.race).joinedload(Race.event),
        joinedload(Entry.race_class),
        joinedload(Entry.result),
        joinedload(Entry.crew),
        joinedload(Entry.participant),
    ).filter(
        or_(
            Entry.group_id == group.id,
        )
    ).all()

    # Group by event
    event_results: dict[int, dict] = {}
    for entry in entries:
        if entry.status == "scratched":
            continue
        eid = entry.race.event_id
        if eid not in event_results:
            event_results[eid] = {
                "event": entry.race.event,
                "total_points": 0,
                "entries": [],
                "race_ids_seen": set(),
            }
        event_results[eid]["entries"].append(entry)
        if entry.result and entry.result.points:
            event_results[eid]["total_points"] += entry.result.points

    events_data = sorted(event_results.values(), key=lambda x: x["event"].start_date, reverse=True)

    return templates.TemplateResponse(
        "group_leader/my_group.html",
        {
            **_base(request, db),
            "group": group,
            "events_data": events_data,
            **get_flash(request),
        },
    )
