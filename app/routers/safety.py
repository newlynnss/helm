"""
Safety / Attendance tracking — master list of all scouts at an event with live status.
Accessible to organisers, event managers and race marshals.
"""
from fastapi import APIRouter, Depends, Request, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_user, get_session_context
from ..models import Event, Group, Scout, CrewMembership, Crew, Entry, Race, ScoutLoan
from ..dependencies import get_flash
from ..templates import templates

router = APIRouter(tags=["safety"])


def _base(request, db, **kw):
    return {"request": request, **get_session_context(request, db), **kw}


def _can_view(user, event: Event) -> bool:
    if not user:
        return False
    if user.role in ("admin", "organiser"):
        return True
    for a in event.assignments:
        if a.user_id == user.id:
            return True
    return False


def _scout_status(scout: Scout, event_id: int):
    """
    Returns (status_key, current_entry, next_entry).
    status_key: 'out' | 'next' | 'ashore'

    OUT only while in an active race with no result. Any result = back ashore.
    """
    all_entries = []
    for entry in scout.entries:
        if entry.race.event_id == event_id and entry.status != "scratched":
            all_entries.append(entry)
    for m in scout.crew_memberships:
        for entry in m.crew.entries:
            if entry.race.event_id == event_id and entry.status != "scratched":
                all_entries.append(entry)

    for entry in all_entries:
        if entry.race.status == "active":
            if entry.result and entry.result.dns:
                continue  # DNS — never left shore
            if entry.result:
                continue  # Has any result — back ashore
            return "out", entry, None

    next_e = next((e for e in all_entries if e.race.status == "scheduled"), None)
    if next_e:
        return "next", None, next_e

    return "ashore", None, None


@router.get("/events/{event_id}/scouts", response_class=HTMLResponse)
def safety_list(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).options(
        joinedload(Event.assignments)
    ).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(404)
    if not _can_view(user, event):
        raise HTTPException(403)

    groups = db.query(Group).options(
        joinedload(Group.scouts).joinedload(Scout.entries).joinedload(Entry.race),
        joinedload(Group.scouts).joinedload(Scout.entries).joinedload(Entry.result),
        joinedload(Group.scouts).joinedload(Scout.crew_memberships).joinedload(
            CrewMembership.crew
        ).joinedload(Crew.entries).joinedload(Entry.race),
        joinedload(Group.scouts).joinedload(Scout.crew_memberships).joinedload(
            CrewMembership.crew
        ).joinedload(Crew.entries).joinedload(Entry.result),
    ).filter(Group.event_id == event_id).order_by(Group.name).all()

    # Active loans — loaned scouts appear under borrowing group
    active_loans = db.query(ScoutLoan).options(
        joinedload(ScoutLoan.scout).joinedload(Scout.entries).joinedload(Entry.race),
        joinedload(ScoutLoan.scout).joinedload(Scout.crew_memberships).joinedload(
            CrewMembership.crew
        ).joinedload(Crew.entries).joinedload(Entry.race),
        joinedload(ScoutLoan.from_group),
        joinedload(ScoutLoan.to_group),
    ).filter(ScoutLoan.event_id == event_id, ScoutLoan.status == "active").all()

    loan_map: dict[int, list] = {}  # to_group_id -> list of (scout, from_group)
    for loan in active_loans:
        loan_map.setdefault(loan.to_group_id, []).append((loan.scout, loan.from_group))

    # Build per-group status data
    group_data = []
    total_out = 0
    for group in groups:
        scouts_data = []
        for scout in sorted(group.scouts, key=lambda s: s.full_name):
            status_key, cur_entry, next_entry = _scout_status(scout, event_id)
            if status_key == "out":
                total_out += 1
            scouts_data.append({
                "scout": scout,
                "status": status_key,
                "current_entry": cur_entry,
                "next_entry": next_entry,
                "loaned_to": None,
            })
        # Add loaned-in scouts
        for scout, from_group in loan_map.get(group.id, []):
            status_key, cur_entry, next_entry = _scout_status(scout, event_id)
            if status_key == "out":
                total_out += 1
            scouts_data.append({
                "scout": scout,
                "status": status_key,
                "current_entry": cur_entry,
                "next_entry": next_entry,
                "loaned_from": from_group,
            })
        if scouts_data:
            group_data.append({"group": group, "scouts": scouts_data})

    return templates.TemplateResponse(
        "events/scouts.html",
        {
            **_base(request, db),
            "event": event,
            "group_data": group_data,
            "total_out": total_out,
            **get_flash(request),
        },
    )
