"""
Group leader portal — accessible via group_token cookie.
Shows the group's scouts, crews and race entries for their event.
"""
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_group, get_session_context
from ..models import Group, Crew, Scout, CrewMembership, Event, Race, RaceClass, Entry, Result, ScoutLoan
from ..dependencies import get_flash, flash_url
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


# ── Scout management (redirects back to /my-group) ────────────────────────────

@router.post("/my-group/scouts/add")
def add_scout_mygroup(
    request: Request,
    full_name: str = Form(...),
    date_of_birth: str = Form(""),
    bib_number: str = Form(""),
    db: Session = Depends(get_db),
):
    from datetime import date
    current_group = get_current_group(request, db)
    if not current_group:
        return RedirectResponse("/auth/join", status_code=302)
    dob = date.fromisoformat(date_of_birth) if date_of_birth.strip() else None
    db.add(Scout(full_name=full_name.strip(), date_of_birth=dob, group_id=current_group.id, bib_number=bib_number.strip() or None))
    db.commit()
    return RedirectResponse(flash_url("/my-group", f"{full_name.strip()} added"), status_code=303)


@router.post("/my-group/scouts/bulk-add")
async def bulk_add_scouts(request: Request, db: Session = Depends(get_db)):
    from datetime import date as date_type
    current_group = get_current_group(request, db)
    if not current_group:
        return RedirectResponse("/auth/join", status_code=302)
    form = await request.form()
    names = form.getlist("name")
    dobs = form.getlist("dob")
    added = 0
    for i, raw_name in enumerate(names):
        name = raw_name.strip()
        if not name:
            continue
        dob_str = dobs[i].strip() if i < len(dobs) else ""
        dob = None
        if dob_str:
            try:
                dob = date_type.fromisoformat(dob_str)
            except ValueError:
                pass
        db.add(Scout(full_name=name, date_of_birth=dob, group_id=current_group.id))
        added += 1
    if added:
        db.commit()
    msg = f"{added} scout{'s' if added != 1 else ''} added" if added else "No names entered"
    return RedirectResponse(flash_url("/my-group", msg), status_code=303)


@router.post("/my-group/enter-bulk")
async def enter_bulk(request: Request, db: Session = Depends(get_db)):
    """Enter multiple scouts/crews/whole-group into a single class at once."""
    current_group = get_current_group(request, db)
    if not current_group:
        return RedirectResponse("/auth/join", status_code=302)

    form = await request.form()
    race_id_str = form.get("race_id", "").strip()
    class_id_str = form.get("class_id", "").strip()
    if not race_id_str.isdigit() or not class_id_str.isdigit():
        return RedirectResponse(flash_url("/my-group", "Invalid selection", "error"), status_code=303)

    race_id = int(race_id_str)
    class_id = int(class_id_str)

    rc = db.query(RaceClass).filter(RaceClass.id == class_id, RaceClass.race_id == race_id).first()
    race = db.query(Race).filter(Race.id == race_id).first()
    if not rc or not race or race.status not in ("scheduled", "active"):
        return RedirectResponse(flash_url("/my-group", "Race is not open for entry", "error"), status_code=303)

    existing_locked = db.query(Entry).filter(
        Entry.class_id == class_id,
        Entry.group_id == current_group.id,
        Entry.is_locked == True,
    ).first()
    if existing_locked:
        return RedirectResponse(flash_url("/my-group", "Entries for this class are locked", "error"), status_code=303)

    selections = form.getlist("entry")  # ["group", "individual:3", "crew:7", ...]
    gid = current_group.id
    added = 0

    for sel in selections:
        if sel == "group":
            dup = db.query(Entry).filter(
                Entry.class_id == class_id, Entry.group_id == gid, Entry.entry_type == "group"
            ).first()
            if not dup:
                db.add(Entry(race_id=race_id, class_id=class_id, entry_type="group", group_id=gid))
                added += 1

        elif sel.startswith("individual:") and sel[11:].isdigit():
            sid = int(sel[11:])
            scout = db.query(Scout).filter(Scout.id == sid).first()
            if not scout:
                continue
            is_own = scout.group_id == gid
            from ..models import ScoutLoan
            is_loaned = db.query(ScoutLoan).filter(
                ScoutLoan.scout_id == sid,
                ScoutLoan.to_group_id == gid,
                ScoutLoan.status == "active",
            ).first() is not None
            if not is_own and not is_loaned:
                continue
            dup = db.query(Entry).filter(
                Entry.class_id == class_id, Entry.scout_id == sid, Entry.entry_type == "individual"
            ).first()
            if not dup:
                db.add(Entry(race_id=race_id, class_id=class_id, entry_type="individual", scout_id=sid, group_id=gid))
                added += 1

        elif sel.startswith("crew:") and sel[5:].isdigit():
            cid = int(sel[5:])
            crew = db.query(Crew).filter(Crew.id == cid, Crew.group_id == gid).first()
            if not crew:
                continue
            dup = db.query(Entry).filter(
                Entry.class_id == class_id, Entry.crew_id == cid, Entry.entry_type == "crew"
            ).first()
            if not dup:
                db.add(Entry(race_id=race_id, class_id=class_id, entry_type="crew", crew_id=cid, group_id=gid))
                added += 1

    if added:
        db.commit()
    msg = (f"{added} entr{'ies' if added != 1 else 'y'} added to {rc.name}"
           if added else "Nothing new to enter — selections already registered")
    return RedirectResponse(flash_url("/my-group", msg, "" if added else "error"), status_code=303)


# ── Crew management (redirects back to /my-group) ─────────────────────────────

@router.post("/my-group/crews/add")
def add_crew_mygroup(
    request: Request,
    name: str = Form(...),
    db: Session = Depends(get_db),
):
    current_group = get_current_group(request, db)
    if not current_group:
        return RedirectResponse("/auth/join", status_code=302)
    db.add(Crew(name=name.strip(), group_id=current_group.id))
    db.commit()
    return RedirectResponse(flash_url("/my-group", f"Crew '{name.strip()}' created"), status_code=303)


@router.post("/my-group/crews/{crew_id}/members/set")
async def set_crew_members(crew_id: int, request: Request, db: Session = Depends(get_db)):
    """Replace all crew memberships in one shot."""
    current_group = get_current_group(request, db)
    if not current_group:
        return RedirectResponse("/auth/join", status_code=302)
    crew = db.query(Crew).filter(Crew.id == crew_id, Crew.group_id == current_group.id).first()
    if not crew:
        return RedirectResponse(flash_url("/my-group", "Crew not found", "error"), status_code=303)

    form = await request.form()
    scout_id_strs = form.getlist("scout_ids")
    skipper_id_str = form.get("skipper_id", "").strip()
    skipper_id = int(skipper_id_str) if skipper_id_str.isdigit() else None
    scout_ids = [int(s) for s in scout_id_strs if s.strip().isdigit()]

    # Validate all scout_ids belong to this group (own scouts + active loans in)
    active_loan_scout_ids = {
        l.scout_id for l in db.query(ScoutLoan).filter(
            ScoutLoan.to_group_id == current_group.id,
            ScoutLoan.event_id == current_group.event_id,
            ScoutLoan.status == "active",
        ).all()
    }
    own_scout_ids = {s.id for s in db.query(Scout.id).filter(Scout.group_id == current_group.id).all()}
    allowed = own_scout_ids | active_loan_scout_ids
    scout_ids = [sid for sid in scout_ids if sid in allowed]

    db.query(CrewMembership).filter(CrewMembership.crew_id == crew_id).delete()
    for sid in scout_ids:
        db.add(CrewMembership(
            crew_id=crew_id,
            scout_id=sid,
            is_skipper=(sid == skipper_id),
        ))
    db.commit()
    return RedirectResponse(flash_url("/my-group", f"{crew.name} updated — {len(scout_ids)} member{'s' if len(scout_ids) != 1 else ''}"), status_code=303)
