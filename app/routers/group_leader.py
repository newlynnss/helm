"""
Group leader routes.
Group leaders see results and standings for their own group across all events.
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload
from collections import defaultdict

from datetime import date as _date

from ..database import get_db
from ..auth import get_current_user
from ..models import Event, Race, RaceClass, Entry, Result, Group, Crew, Participant
from ..dependencies import get_flash, flash_url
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

    from ..models import CrewMembership
    group = db.query(Group).options(
        joinedload(Group.crews).joinedload(Crew.memberships),
        joinedload(Group.participants).joinedload(Participant.crew),
        joinedload(Group.participants).joinedload(Participant.crew_memberships),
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

    # Find entries for this group across all three entry types:
    # group entries (group_id direct), crew entries (crew.group_id), individual entries (participant.group_id)
    from sqlalchemy import or_
    from sqlalchemy.orm import aliased
    crew_alias = aliased(Crew)
    participant_alias = aliased(Participant)
    entries = db.query(Entry).outerjoin(
        crew_alias, Entry.crew_id == crew_alias.id
    ).outerjoin(
        participant_alias, Entry.participant_id == participant_alias.id
    ).options(
        joinedload(Entry.race).joinedload(Race.event),
        joinedload(Entry.race_class),
        joinedload(Entry.result),
        joinedload(Entry.crew),
        joinedload(Entry.participant),
    ).filter(
        or_(
            Entry.group_id == group.id,
            crew_alias.group_id == group.id,
            participant_alias.group_id == group.id,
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

    # Events open for (new) registration — have a code and are published/active
    registerable = db.query(Event).filter(
        Event.registration_code.isnot(None),
        Event.status.in_(["published", "active"]),
    ).order_by(Event.start_date).all()
    # Filter to events the group is NOT already fully in, or can still add entries to
    registered_event_ids = {ed["event"].id for ed in events_data}

    return templates.TemplateResponse(
        "group_leader/my_group.html",
        {
            **_base(request, db),
            "group": group,
            "events_data": events_data,
            "registerable": registerable,
            "registered_event_ids": registered_event_ids,
            **get_flash(request),
        },
    )


@router.get("/my-group/register/{event_id}", response_class=HTMLResponse)
def register_event_form(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or not user.group_id:
        return RedirectResponse("/my-group", status_code=302)

    event = db.query(Event).options(
        joinedload(Event.races).joinedload(Race.classes),
    ).filter(
        Event.id == event_id,
        Event.status.in_(["published", "active"]),
    ).first()
    if not event:
        return RedirectResponse(flash_url("/my-group", "Event not found or not open", "error"), status_code=302)

    group = db.query(Group).options(
        joinedload(Group.crews),
        joinedload(Group.participants).joinedload(Participant.crew),
    ).filter(Group.id == user.group_id).first()

    open_races = [
        r for r in sorted(event.races, key=lambda r: (r.race_date or _date.min, r.sort_order))
        if r.status != "cancelled" and r.classes
    ]

    # Build existing-entry lookup: (entry_type, subject_id, class_id) → entry
    existing_entries = db.query(Entry).join(Race).filter(
        Race.event_id == event_id
    ).filter(
        (Entry.group_id == group.id) |
        Entry.participant_id.in_([p.id for p in group.participants]) |
        Entry.crew_id.in_([c.id for c in group.crews])
    ).all()

    # Sets for quick lookup in template
    entered_p = {(e.participant_id, e.class_id) for e in existing_entries if e.participant_id}
    entered_cr = {(e.crew_id, e.class_id) for e in existing_entries if e.crew_id}

    return templates.TemplateResponse(
        "group_leader/register_event.html",
        {
            **_base(request, db),
            "event": event,
            "group": group,
            "open_races": open_races,
            "entered_p": entered_p,
            "entered_cr": entered_cr,
            **get_flash(request),
        },
    )


@router.post("/my-group/register/{event_id}")
async def submit_group_registration(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or not user.group_id:
        return RedirectResponse("/my-group", status_code=302)

    event = db.query(Event).filter(
        Event.id == event_id, Event.status.in_(["published", "active"])
    ).first()
    if not event:
        return RedirectResponse(flash_url("/my-group", "Event not found", "error"), status_code=302)

    group = db.query(Group).options(
        joinedload(Group.crews),
        joinedload(Group.participants),
    ).filter(Group.id == user.group_id).first()

    form = await request.form()
    created = 0

    # Process checked participant×class boxes: field name = p_{pid}_{class_id}
    for key in form.keys():
        if key.startswith("p_"):
            parts = key.split("_")
            if len(parts) != 3:
                continue
            try:
                pid, class_id = int(parts[1]), int(parts[2])
            except ValueError:
                continue
            # Verify participant belongs to this group
            p = next((x for x in group.participants if x.id == pid), None)
            if not p:
                continue
            rc = db.query(RaceClass).filter(RaceClass.id == class_id).first()
            if not rc:
                continue
            dup = db.query(Entry).filter(
                Entry.race_id == rc.race_id,
                Entry.class_id == class_id,
                Entry.entry_type == "individual",
                Entry.participant_id == pid,
            ).first()
            if not dup:
                db.add(Entry(
                    race_id=rc.race_id,
                    class_id=class_id,
                    entry_type="individual",
                    participant_id=pid,
                    group_id=group.id,
                ))
                created += 1

    # Process checked crew×class boxes: field name = cr_{crew_id}_{class_id}
    for key in form.keys():
        if key.startswith("cr_"):
            parts = key.split("_")
            if len(parts) != 3:
                continue
            try:
                crew_id, class_id = int(parts[1]), int(parts[2])
            except ValueError:
                continue
            crew = next((c for c in group.crews if c.id == crew_id), None)
            if not crew:
                continue
            rc = db.query(RaceClass).filter(RaceClass.id == class_id).first()
            if not rc:
                continue
            dup = db.query(Entry).filter(
                Entry.race_id == rc.race_id,
                Entry.class_id == class_id,
                Entry.entry_type == "crew",
                Entry.crew_id == crew_id,
            ).first()
            if not dup:
                db.add(Entry(
                    race_id=rc.race_id,
                    class_id=class_id,
                    entry_type="crew",
                    crew_id=crew_id,
                    group_id=group.id,
                ))
                created += 1

    # Handle new participant quick-add
    new_name = form.get("new_name", "").strip()
    if new_name:
        new_dob_raw = form.get("new_dob", "").strip()
        new_crew_raw = form.get("new_crew_id", "").strip()
        new_dob = _date.fromisoformat(new_dob_raw) if new_dob_raw else None
        new_crew_id = int(new_crew_raw) if new_crew_raw else None

        p = Participant(
            full_name=new_name,
            date_of_birth=new_dob,
            group_id=group.id,
            crew_id=new_crew_id,
        )
        db.add(p)
        db.flush()

        for key in form.keys():
            if key.startswith("new_class_"):
                try:
                    class_id = int(key.removeprefix("new_class_"))
                except ValueError:
                    continue
                rc = db.query(RaceClass).filter(RaceClass.id == class_id).first()
                if rc:
                    db.add(Entry(
                        race_id=rc.race_id,
                        class_id=class_id,
                        entry_type="individual",
                        participant_id=p.id,
                        group_id=group.id,
                    ))
                    created += 1

    db.commit()

    msg = f"{created} entr{'ies' if created != 1 else 'y'} registered for {event.name}." if created else "No new entries — all already registered."
    return RedirectResponse(flash_url("/my-group", msg), status_code=303)
