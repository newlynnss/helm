"""
Group leader portal — accessible via group_token cookie.
Shows the group's scouts, crews and race entries for their event.
"""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_group, get_session_context
from fastapi import Form
from ..models import Group, Crew, Scout, CrewMembership, Event, Race, RaceClass, Entry, Result, ScoutLoan
from ..dependencies import get_flash
from ..templates import templates

router = APIRouter(tags=["my_group"])


def _base(request, db, **kw):
    return {"request": request, **get_session_context(request, db), **kw}


def _scout_status(scout: Scout, event_id: int):
    """
    Returns (status_key, current_entry_or_None, next_entry_or_None).
    status_key: 'out' | 'next' | 'ashore'

    OUT only while in an active race with no result. Any result means ashore.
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
                continue  # Has a result — back ashore
            return "out", entry, None

    next_e = next((e for e in all_entries if e.race.status == "scheduled"), None)
    if next_e:
        return "next", None, next_e

    return "ashore", None, None


@router.get("/my-group", response_class=HTMLResponse)
def my_group(request: Request, db: Session = Depends(get_db)):
    current_group = get_current_group(request, db)
    if not current_group:
        return RedirectResponse("/auth/join", status_code=302)

    group = db.query(Group).options(
        joinedload(Group.crews).joinedload(Crew.memberships).joinedload(CrewMembership.scout),
        joinedload(Group.scouts).joinedload(Scout.crew_memberships).joinedload(CrewMembership.crew).joinedload(Crew.entries).joinedload(Entry.race),
        joinedload(Group.scouts).joinedload(Scout.crew_memberships).joinedload(CrewMembership.crew).joinedload(Crew.entries).joinedload(Entry.result),
        joinedload(Group.scouts).joinedload(Scout.entries).joinedload(Entry.race),
        joinedload(Group.scouts).joinedload(Scout.entries).joinedload(Entry.result),
        joinedload(Group.loans_in).joinedload(ScoutLoan.scout).joinedload(Scout.crew_memberships).joinedload(CrewMembership.crew).joinedload(Crew.entries).joinedload(Entry.race),
        joinedload(Group.loans_in).joinedload(ScoutLoan.scout).joinedload(Scout.crew_memberships).joinedload(CrewMembership.crew).joinedload(Crew.entries).joinedload(Entry.result),
        joinedload(Group.loans_in).joinedload(ScoutLoan.scout).joinedload(Scout.entries).joinedload(Entry.race),
        joinedload(Group.loans_in).joinedload(ScoutLoan.scout).joinedload(Scout.entries).joinedload(Entry.result),
        joinedload(Group.loans_in).joinedload(ScoutLoan.from_group),
        joinedload(Group.loans_out).joinedload(ScoutLoan.scout),
        joinedload(Group.loans_out).joinedload(ScoutLoan.to_group),
    ).filter(Group.id == current_group.id).first()

    event = db.query(Event).options(
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries),
        joinedload(Event.slots),
    ).filter(Event.id == current_group.event_id).first()

    # Entries this group has in this event
    entries = db.query(Entry).join(Race).filter(
        Race.event_id == current_group.event_id,
        Entry.group_id == current_group.id,
    ).options(
        joinedload(Entry.race_class),
        joinedload(Entry.race),
        joinedload(Entry.crew),
        joinedload(Entry.scout),
    ).all()

    # Active loans
    active_loans_in = [l for l in group.loans_in if l.status == "active"]
    active_loans_out = [l for l in group.loans_out if l.status == "active"]
    loaned_in_scouts = [l.scout for l in active_loans_in]

    # Scout statuses
    all_scouts = list(group.scouts) + loaned_in_scouts
    scout_statuses = {s.id: _scout_status(s, current_group.event_id) for s in all_scouts}

    # Build available races/classes for entry registration
    available_races = []
    if event:
        for race in sorted(event.races, key=lambda r: r.sort_order):
            if race.status in ("scheduled", "active"):
                classes = []
                for rc in sorted(race.classes, key=lambda c: c.sort_order):
                    already_entered = any(
                        e.group_id == current_group.id
                        for e in rc.entries
                    )
                    is_locked = any(e.is_locked for e in rc.entries if e.group_id == current_group.id)
                    if not is_locked:
                        classes.append({"class": rc, "already_entered": already_entered})
                if classes:
                    available_races.append({"race": race, "classes": classes})

    all_scouts_for_entry = list(group.scouts) + loaned_in_scouts

    return templates.TemplateResponse(
        "my_group/home.html",
        {
            **_base(request, db),
            "group": group,
            "event": event,
            "entries": entries,
            "active_loans_in": active_loans_in,
            "active_loans_out": active_loans_out,
            "loaned_in_scouts": loaned_in_scouts,
            "scout_statuses": scout_statuses,
            "available_races": available_races,
            "all_scouts_for_entry": all_scouts_for_entry,
            **get_flash(request),
        },
    )


@router.post("/my-group/enter")
def enter_race(
    request: Request,
    race_id: int = Form(...),
    class_id: int = Form(...),
    entry_type: str = Form(...),  # individual | crew | group
    scout_id: str = Form(""),
    crew_id: str = Form(""),
    db: Session = Depends(get_db),
):
    from ..dependencies import flash_url
    current_group = get_current_group(request, db)
    if not current_group:
        return RedirectResponse("/auth/join", status_code=302)

    redirect = flash_url("/my-group", "")

    rc = db.query(RaceClass).filter(RaceClass.id == class_id, RaceClass.race_id == race_id).first()
    race = db.query(Race).filter(Race.id == race_id).first()
    if not rc or not race or race.status not in ("scheduled", "active"):
        return RedirectResponse(flash_url("/my-group", "Race is not open for entry", "error"), status_code=303)

    # Check not locked
    existing_locked = db.query(Entry).filter(
        Entry.class_id == class_id, Entry.group_id == current_group.id, Entry.is_locked == True
    ).first()
    if existing_locked:
        return RedirectResponse(flash_url("/my-group", "Entries for this class are locked", "error"), status_code=303)

    # Resolve IDs and validate ownership
    sid = int(scout_id) if scout_id.strip() else None
    cid = int(crew_id) if crew_id.strip() else None
    gid = current_group.id

    if entry_type == "individual":
        if not sid:
            return RedirectResponse(flash_url("/my-group", "Select a scout", "error"), status_code=303)
        scout = db.query(Scout).filter(Scout.id == sid).first()
        if not scout:
            return RedirectResponse(flash_url("/my-group", "Scout not found", "error"), status_code=303)
        # Allow own scouts + loaned-in
        from ..models import ScoutLoan
        is_own = scout.group_id == current_group.id
        is_loaned = db.query(ScoutLoan).filter(
            ScoutLoan.scout_id == sid,
            ScoutLoan.to_group_id == current_group.id,
            ScoutLoan.status == "active",
        ).first() is not None
        if not is_own and not is_loaned:
            return RedirectResponse(flash_url("/my-group", "That scout doesn't belong to your group", "error"), status_code=303)
        dup = db.query(Entry).filter(Entry.class_id == class_id, Entry.scout_id == sid, Entry.entry_type == "individual").first()
        if dup:
            return RedirectResponse(flash_url("/my-group", "That scout is already entered", "error"), status_code=303)
        db.add(Entry(race_id=race_id, class_id=class_id, entry_type="individual", scout_id=sid, group_id=gid))

    elif entry_type == "crew":
        if not cid:
            return RedirectResponse(flash_url("/my-group", "Select a crew", "error"), status_code=303)
        crew = db.query(Crew).filter(Crew.id == cid, Crew.group_id == current_group.id).first()
        if not crew:
            return RedirectResponse(flash_url("/my-group", "Crew not found or not yours", "error"), status_code=303)
        dup = db.query(Entry).filter(Entry.class_id == class_id, Entry.crew_id == cid, Entry.entry_type == "crew").first()
        if dup:
            return RedirectResponse(flash_url("/my-group", "That crew is already entered", "error"), status_code=303)
        db.add(Entry(race_id=race_id, class_id=class_id, entry_type="crew", crew_id=cid, group_id=gid))

    elif entry_type == "group":
        dup = db.query(Entry).filter(Entry.class_id == class_id, Entry.group_id == gid, Entry.entry_type == "group").first()
        if dup:
            return RedirectResponse(flash_url("/my-group", "Your group is already entered", "error"), status_code=303)
        db.add(Entry(race_id=race_id, class_id=class_id, entry_type="group", group_id=gid))

    db.commit()
    return RedirectResponse(flash_url("/my-group", f"Entered {rc.name} — {race.name} ✓"), status_code=303)


@router.post("/my-group/entries/{entry_id}/withdraw")
def withdraw_entry(entry_id: int, request: Request, db: Session = Depends(get_db)):
    from ..dependencies import flash_url
    current_group = get_current_group(request, db)
    if not current_group:
        return RedirectResponse("/auth/join", status_code=302)
    entry = db.query(Entry).filter(Entry.id == entry_id, Entry.group_id == current_group.id).first()
    if not entry:
        return RedirectResponse(flash_url("/my-group", "Entry not found", "error"), status_code=303)
    if entry.is_locked:
        return RedirectResponse(flash_url("/my-group", "This entry is locked and cannot be withdrawn", "error"), status_code=303)
    db.delete(entry)
    db.commit()
    return RedirectResponse(flash_url("/my-group", "Entry withdrawn"), status_code=303)
