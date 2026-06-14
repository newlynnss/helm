from fastapi import APIRouter, Depends, Form, Query, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload
from datetime import date as _date
from typing import Optional

from ..database import get_db
from ..auth import get_current_user, get_session_context
from ..models import Event, Race, RaceClass, Entry, Result, Group, Crew, Scout, Heat, RaceAssignment
from ..dependencies import get_flash, flash_url, parse_time_seconds
from ..templates import templates
from ..sse import broadcast as sse_broadcast

router = APIRouter(tags=["entries"])


def _base(request, db, **kw):
    return {"request": request, **get_session_context(request, db), **kw}


def _can_manage(user, event):
    """Organisers and event managers only — used for race/class-level management."""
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


def _can_manage_entries(user, race, db=None):
    """Organisers, event managers, AND assigned race marshals can manage entries."""
    if _can_manage(user, race.event):
        return True
    if not user or user.role != "race_marshal":
        return False
    # Must be assigned to this event
    if not any(a.user_id == user.id for a in race.event.assignments):
        return False
    # If pinned to specific races, only allow those
    if db:
        any_pinned = db.query(RaceAssignment).join(Race).filter(
            Race.event_id == race.event_id,
            RaceAssignment.user_id == user.id,
        ).count() > 0
        if any_pinned:
            return any(ra.user_id == user.id for ra in race.marshal_assignments)
    return True


def _can_enter(user, event):
    """Race marshals and above can enter results."""
    if not user:
        return False
    if user.role == "admin":
        return True
    if user.role == "organiser" and event.organiser_id == user.id:
        return True
    for a in event.assignments:
        if a.user_id == user.id:
            return True
    return False


@router.get("/races/{race_id}/classes/{class_id}/entries", response_class=HTMLResponse)
def manage_entries(race_id: int, class_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user:
        return RedirectResponse("/auth/login", status_code=302)
    if not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    rc = db.query(RaceClass).filter(RaceClass.id == class_id, RaceClass.race_id == race_id).first()
    if not rc:
        raise HTTPException(404, "Class not found")

    entries = db.query(Entry).options(
        joinedload(Entry.group),
        joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Entry.scout).joinedload(Scout.group),
        joinedload(Entry.scout).joinedload(Scout.crew_memberships),
        joinedload(Entry.result),
    ).filter(Entry.race_id == race_id, Entry.class_id == class_id).all()

    groups = db.query(Group).filter(Group.event_id == race.event_id).order_by(Group.name).all()
    crews = db.query(Crew).options(joinedload(Crew.group)).join(Group).filter(
        Group.event_id == race.event_id
    ).order_by(Crew.name).all()
    scouts = db.query(Scout).options(
        joinedload(Scout.group), joinedload(Scout.crew_memberships)
    ).join(Group).filter(Group.event_id == race.event_id).order_by(Scout.full_name).all()

    return templates.TemplateResponse(
        "entries/manage.html",
        {
            **_base(request, db),
            "race": race,
            "race_class": rc,
            "entries": entries,
            "groups": groups,
            "crews": crews,
            "scouts": scouts,
            **get_flash(request),
        },
    )


@router.post("/races/{race_id}/classes/{class_id}/entries/add")
def add_entry(
    race_id: int,
    class_id: int,
    request: Request,
    entry_type: str = Form(...),
    group_id: str = Form(""),
    crew_id: str = Form(""),
    scout_id: str = Form(""),
    bib_number: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    rc = db.query(RaceClass).filter(RaceClass.id == class_id).first()
    if not rc:
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    # Validate based on type
    gid = int(group_id) if group_id.strip() else None
    cid = int(crew_id) if crew_id.strip() else None
    pid = int(scout_id) if scout_id.strip() else None

    if entry_type == "group" and not gid:
        return RedirectResponse(
            flash_url(f"/races/{race_id}/classes/{class_id}/entries", "Select a group", "error"),
            status_code=303,
        )
    if entry_type == "crew" and not cid:
        return RedirectResponse(
            flash_url(f"/races/{race_id}/classes/{class_id}/entries", "Select a crew", "error"),
            status_code=303,
        )
    if entry_type == "individual" and not pid:
        return RedirectResponse(
            flash_url(f"/races/{race_id}/classes/{class_id}/entries", "Select a scout", "error"),
            status_code=303,
        )

    # Prevent duplicate entries
    q = db.query(Entry).filter(Entry.race_id == race_id, Entry.class_id == class_id)
    if entry_type == "group":
        dup = q.filter(Entry.entry_type == "group", Entry.group_id == gid).first()
    elif entry_type == "crew":
        dup = q.filter(Entry.entry_type == "crew", Entry.crew_id == cid).first()
    else:
        dup = q.filter(Entry.entry_type == "individual", Entry.scout_id == pid).first()

    if dup:
        return RedirectResponse(
            flash_url(
                f"/races/{race_id}/classes/{class_id}/entries",
                "This entry already exists",
                "error",
            ),
            status_code=303,
        )

    # Derive group_id for crew/individual entries for rollup convenience
    if entry_type == "crew" and cid:
        crew = db.query(Crew).filter(Crew.id == cid).first()
        if crew:
            gid = crew.group_id
    if entry_type == "individual" and pid:
        scout = db.query(Scout).filter(Scout.id == pid).first()
        if scout:
            gid = scout.group_id

    bib = bib_number.strip() or None
    if bib:
        bib_conflict = db.query(Entry).filter(
            Entry.race_id == race_id, Entry.class_id == class_id, Entry.bib_number == bib
        ).first()
        if bib_conflict:
            return RedirectResponse(
                flash_url(f"/races/{race_id}/classes/{class_id}/entries", f"Bib '{bib}' is already in use", "error"),
                status_code=303,
            )

    entry = Entry(
        race_id=race_id,
        class_id=class_id,
        entry_type=entry_type,
        group_id=gid,
        crew_id=cid,
        scout_id=pid,
        bib_number=bib,
        registered_by=user.id,
    )
    db.add(entry)
    db.commit()
    return RedirectResponse(
        flash_url(f"/races/{race_id}/classes/{class_id}/entries", "Entry added"),
        status_code=303,
    )


@router.get("/races/{race_id}/classes/{class_id}/manage", response_class=HTMLResponse)
def manage_class(race_id: int, class_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments),
        joinedload(Race.marshal_assignments),
    ).filter(Race.id == race_id).first()
    if not race or not user:
        return RedirectResponse("/auth/login", status_code=302)
    if not _can_manage_entries(user, race, db):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    rc = db.query(RaceClass).filter(RaceClass.id == class_id, RaceClass.race_id == race_id).first()
    if not rc:
        raise HTTPException(404)

    entries = db.query(Entry).options(
        joinedload(Entry.group),
        joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Entry.scout).joinedload(Scout.group),
        joinedload(Entry.scout).joinedload(Scout.crew_memberships),
        joinedload(Entry.result),
    ).filter(Entry.race_id == race_id, Entry.class_id == class_id).order_by(Entry.bib_number).all()

    groups = db.query(Group).filter(Group.event_id == race.event_id).order_by(Group.name).all()
    crews = db.query(Crew).options(joinedload(Crew.group)).join(Group).filter(
        Group.event_id == race.event_id
    ).order_by(Crew.name).all()
    scouts = db.query(Scout).options(
        joinedload(Scout.group), joinedload(Scout.crew_memberships)
    ).join(Group).filter(Group.event_id == race.event_id).order_by(Scout.full_name).all()

    entered_sids = {e.scout_id for e in entries if e.scout_id}
    entered_cids = {e.crew_id for e in entries if e.crew_id and e.entry_type == "crew"}
    heats = db.query(Heat).filter(Heat.race_id == race_id, Heat.class_id == class_id).order_by(Heat.heat_number).all()

    return templates.TemplateResponse(
        "entries/manage_class.html",
        {
            **_base(request, db),
            "race": race,
            "race_class": rc,
            "entries": entries,
            "groups": groups,
            "crews": crews,
            "scouts": scouts,
            "entered_sids": entered_sids,
            "entered_cids": entered_cids,
            "heats": heats,
            "can_manage": True,
            **get_flash(request),
        },
    )


@router.get("/races/{race_id}/classes/{class_id}/record", response_class=HTMLResponse)
def record_results(race_id: int, class_id: int, request: Request, db: Session = Depends(get_db)):
    """Results recording page — separate from entry management."""
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user:
        return RedirectResponse("/auth/login", status_code=302)
    if not _can_enter(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    rc = db.query(RaceClass).filter(RaceClass.id == class_id, RaceClass.race_id == race_id).first()
    if not rc:
        raise HTTPException(404)

    entries = db.query(Entry).options(
        joinedload(Entry.group),
        joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Entry.scout).joinedload(Scout.group),
        joinedload(Entry.result),
    ).filter(Entry.race_id == race_id, Entry.class_id == class_id).order_by(Entry.bib_number).all()

    heats = db.query(Heat).filter(Heat.race_id == race_id, Heat.class_id == class_id).order_by(Heat.heat_number).all()

    return templates.TemplateResponse(
        "entries/record_results.html",
        {
            **_base(request, db),
            "race": race,
            "race_class": rc,
            "entries": entries,
            "heats": heats,
            "can_manage": _can_manage(user, race.event),
            **get_flash(request),
        },
    )


@router.get("/races/{race_id}/classes/{class_id}/tap", response_class=HTMLResponse)
def tap_results_page(
    race_id: int,
    class_id: int,
    request: Request,
    heat_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user:
        return RedirectResponse("/auth/login", status_code=302)
    if not _can_enter(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    rc = db.query(RaceClass).filter(RaceClass.id == class_id, RaceClass.race_id == race_id).first()
    if not rc:
        raise HTTPException(404)

    entries_q = db.query(Entry).options(
        joinedload(Entry.group),
        joinedload(Entry.crew),
        joinedload(Entry.scout),
        joinedload(Entry.result),
    ).filter(
        Entry.race_id == race_id,
        Entry.class_id == class_id,
        Entry.status != "scratched",
    )
    if heat_id:
        entries_q = entries_q.filter(Entry.heat_id == heat_id)
    entries = entries_q.order_by(Entry.bib_number).all()

    heat = db.query(Heat).filter(Heat.id == heat_id, Heat.race_id == race_id).first() if heat_id else None

    return templates.TemplateResponse(
        "entries/tap_results.html",
        {
            **_base(request, db),
            "race": race,
            "race_class": rc,
            "entries": entries,
            "heat": heat,
            **get_flash(request),
        },
    )


@router.post("/races/{race_id}/classes/{class_id}/tap")
async def save_tap_results(race_id: int, class_id: int, request: Request, db: Session = Depends(get_db)):
    from datetime import datetime
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_enter(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    # Block non-managers from overwriting finalised results
    finalised = db.query(Result).join(Entry).filter(
        Entry.race_id == race_id,
        Entry.class_id == class_id,
        Result.is_final == True,
    ).first()
    if finalised and not _can_manage(user, race.event):
        return RedirectResponse(
            flash_url(
                f"/races/{race_id}/classes/{class_id}/run",
                "Results are finalised — only an organiser can edit",
                "error",
            ),
            status_code=303,
        )

    form = await request.form()
    heat_id_raw = form.get("heat_id", "").strip()
    heat_id = int(heat_id_raw) if heat_id_raw.isdigit() else None

    finish_order = [int(x) for x in form.get("finish_order", "").split(",") if x.strip().isdigit()]
    dnf_ids = {int(x) for x in form.get("dnf_ids", "").split(",") if x.strip().isdigit()}
    dns_ids = {int(x) for x in form.get("dns_ids", "").split(",") if x.strip().isdigit()}

    entry_times: dict[int, float] = {}
    for part in form.get("entry_times", "").split(","):
        if ":" in part:
            try:
                eid_s, secs_s = part.split(":", 1)
                entry_times[int(eid_s)] = float(secs_s)
            except (ValueError, TypeError):
                pass

    # Load only entries that belong to this heat (if heat-specific) or all entries
    entries_q = db.query(Entry).filter(
        Entry.race_id == race_id,
        Entry.class_id == class_id,
        Entry.status != "scratched",
    )
    if heat_id:
        entries_q = entries_q.filter(Entry.heat_id == heat_id)
    entry_map = {e.id: e for e in entries_q.all()}

    place = 1
    for entry_id in finish_order:
        entry = entry_map.get(entry_id)
        if not entry:
            continue
        r = entry.result
        if r is None:
            r = Result(entry_id=entry_id, recorded_by=user.id)
            db.add(r)
        r.place = place
        r.dnf = r.dns = r.dsq = False
        r.recorded_by = user.id
        if entry_id in entry_times:
            r.time_seconds = round(entry_times[entry_id], 2)
        place += 1

    for entry_id in dnf_ids:
        entry = entry_map.get(entry_id)
        if not entry:
            continue
        r = entry.result
        if r is None:
            r = Result(entry_id=entry_id, recorded_by=user.id)
            db.add(r)
        r.place = None
        r.dnf = True
        r.dns = r.dsq = False
        r.recorded_by = user.id

    for entry_id in dns_ids:
        entry = entry_map.get(entry_id)
        if not entry:
            continue
        r = entry.result
        if r is None:
            r = Result(entry_id=entry_id, recorded_by=user.id)
            db.add(r)
        r.place = None
        r.dnf = False
        r.dns = True
        r.dsq = False
        r.recorded_by = user.id

    # Mark heat complete if this was a heat-specific session
    if heat_id:
        heat = db.query(Heat).filter(Heat.id == heat_id, Heat.race_id == race_id).first()
        if heat:
            heat.status = "completed"

    db.commit()
    sse_broadcast("results_updated", {"race_id": race_id, "class_id": class_id, "race_name": race.name, "event_id": race.event_id})
    # Return to the class run page so marshal can start the next heat
    return RedirectResponse(
        flash_url(f"/races/{race_id}/classes/{class_id}/run", "Results saved ✓"),
        status_code=303,
    )


@router.post("/races/{race_id}/classes/{class_id}/quick-add")
async def quick_add_entry(
    race_id: int,
    class_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_manage_entries(user, race, db):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    form = await request.form()
    bib = form.get("bib_number", "").strip()
    mode = form.get("mode", "existing")  # "existing" | "new" | "crew"
    redirect_url = f"/races/{race_id}/classes/{class_id}/manage"

    if mode == "crew":
        crew_id_raw = form.get("crew_id", "").strip()
        if not crew_id_raw:
            return RedirectResponse(flash_url(redirect_url, "Select a crew", "error"), status_code=303)
        crew = db.query(Crew).filter(Crew.id == int(crew_id_raw)).first()
        if not crew:
            return RedirectResponse(flash_url(redirect_url, "Crew not found", "error"), status_code=303)
        dup = db.query(Entry).filter(
            Entry.race_id == race_id, Entry.class_id == class_id,
            Entry.entry_type == "crew", Entry.crew_id == crew.id,
        ).first()
        if dup:
            return RedirectResponse(flash_url(redirect_url, f"{crew.name} is already entered", "error"), status_code=303)
        if bib and db.query(Entry).filter(Entry.race_id == race_id, Entry.class_id == class_id, Entry.bib_number == bib).first():
            return RedirectResponse(flash_url(redirect_url, f"Bib '{bib}' is already in use", "error"), status_code=303)
        db.add(Entry(
            race_id=race_id, class_id=class_id, entry_type="crew",
            crew_id=crew.id, group_id=crew.group_id,
            bib_number=bib or None, registered_by=user.id,
        ))
        db.commit()
        return RedirectResponse(flash_url(redirect_url, f"{crew.name} added"), status_code=303)

    if mode == "new":
        full_name = form.get("full_name", "").strip()
        group_id_raw = form.get("group_id", "").strip()
        dob_raw = form.get("date_of_birth", "").strip()
        if not full_name or not group_id_raw:
            return RedirectResponse(flash_url(redirect_url, "Name and group are required", "error"), status_code=303)
        dob = _date.fromisoformat(dob_raw) if dob_raw else None
        s = Scout(full_name=full_name, group_id=int(group_id_raw), date_of_birth=dob)
        db.add(s)
        db.flush()
        sid, gid = s.id, int(group_id_raw)
    else:
        sid_raw = form.get("scout_id", "").strip()
        if not sid_raw:
            return RedirectResponse(flash_url(redirect_url, "Select a scout", "error"), status_code=303)
        s = db.query(Scout).filter(Scout.id == int(sid_raw)).first()
        if not s:
            return RedirectResponse(flash_url(redirect_url, "Scout not found", "error"), status_code=303)
        sid, gid = s.id, s.group_id
        # Default bib from the scout's event-level bib if not overridden
        if not bib and s.bib_number:
            bib = s.bib_number

    dup = db.query(Entry).filter(
        Entry.race_id == race_id, Entry.class_id == class_id,
        Entry.entry_type == "individual", Entry.scout_id == sid,
    ).first()
    if dup:
        return RedirectResponse(flash_url(redirect_url, f"{s.full_name} is already entered", "error"), status_code=303)
    if bib and db.query(Entry).filter(Entry.race_id == race_id, Entry.class_id == class_id, Entry.bib_number == bib).first():
        return RedirectResponse(flash_url(redirect_url, f"Bib '{bib}' is already in use", "error"), status_code=303)

    db.add(Entry(
        race_id=race_id, class_id=class_id, entry_type="individual",
        scout_id=sid, group_id=gid,
        bib_number=bib or None, registered_by=user.id,
    ))
    db.commit()
    return RedirectResponse(flash_url(redirect_url, f"{s.full_name} added"), status_code=303)


@router.post("/races/{race_id}/classes/{class_id}/manage/save-bibs")
async def save_bibs_only(
    race_id: int,
    class_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    """Update bib numbers only — does NOT touch Result rows."""
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_manage_entries(user, race, db):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    form = await request.form()
    entries = db.query(Entry).filter(
        Entry.race_id == race_id, Entry.class_id == class_id
    ).all()

    bib_to_entry: dict[str, int] = {}
    for entry in entries:
        bib = form.get(f"entry_{entry.id}_bib", "").strip()
        if bib:
            if bib in bib_to_entry and bib_to_entry[bib] != entry.id:
                bib = None  # duplicate — silently clear
            else:
                bib_to_entry[bib] = entry.id
        entry.bib_number = bib or None
        # Also save heat assignment
        heat_raw = form.get(f"entry_{entry.id}_heat", "").strip()
        entry.heat_id = int(heat_raw) if heat_raw.isdigit() else None

    db.commit()
    return RedirectResponse(
        flash_url(f"/races/{race_id}/classes/{class_id}/manage", "Saved"),
        status_code=303,
    )


@router.post("/races/{race_id}/classes/{class_id}/manage/save-results")
async def save_results_inline(
    race_id: int,
    class_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    # Only organisers/managers can edit finalised results
    finalised = db.query(Result).join(Entry).filter(
        Entry.race_id == race_id,
        Entry.class_id == class_id,
        Result.is_final == True,
    ).first()
    if finalised and not _can_manage(user, race.event):
        return RedirectResponse(
            flash_url(
                f"/races/{race_id}/classes/{class_id}/record",
                "Results are finalised — only an organiser can edit",
                "error",
            ),
            status_code=303,
        )

    form = await request.form()
    entries = db.query(Entry).filter(
        Entry.race_id == race_id, Entry.class_id == class_id, Entry.status != "scratched"
    ).all()

    # Build bib lookup for uniqueness checking within this class
    bib_to_entry: dict[str, int] = {}

    for entry in entries:
        prefix = f"entry_{entry.id}_"
        heat_raw = form.get(f"{prefix}heat", "").strip()
        entry.heat_id = int(heat_raw) if heat_raw else None
        bib = form.get(f"{prefix}bib", "").strip()
        place_raw = form.get(f"{prefix}place", "").strip()
        time_raw  = form.get(f"{prefix}time", "").strip()
        points_raw = form.get(f"{prefix}points", "").strip()
        dnf = form.get(f"{prefix}dnf") == "on"
        dns = form.get(f"{prefix}dns") == "on"
        dsq = form.get(f"{prefix}dsq") == "on"
        notes = form.get(f"{prefix}notes", "").strip()

        # Bib uniqueness: skip if another entry already claimed this bib in this save pass
        if bib:
            if bib in bib_to_entry and bib_to_entry[bib] != entry.id:
                bib = None  # silently clear duplicate; user will see blank bib
            else:
                bib_to_entry[bib] = entry.id
        entry.bib_number = bib or None

        place = int(place_raw) if place_raw.isdigit() else None
        time_seconds = parse_time_seconds(time_raw)
        points = float(points_raw) if points_raw else None

        # Ensure DNF/DNS/DSQ are mutually exclusive and clear conflicting fields
        if dnf or dns or dsq:
            place = None
            time_seconds = None

        r = entry.result
        if r is None:
            r = Result(entry_id=entry.id, recorded_by=user.id)
            db.add(r)
        r.place = place
        r.time_seconds = time_seconds
        r.points = points
        r.dnf = dnf
        r.dns = dns
        r.dsq = dsq
        r.notes = notes or None
        r.recorded_by = user.id

    # Auto-assign places from times if no places set
    rc = db.query(RaceClass).filter(RaceClass.id == class_id).first()
    timed = [(e, e.result) for e in entries if e.result and e.result.time_seconds and not e.result.place and not e.result.dnf and not e.result.dns and not e.result.dsq]
    if timed:
        timed.sort(key=lambda x: x[1].time_seconds)
        for i, (e, r) in enumerate(timed, 1):
            r.place = i

    db.commit()
    sse_broadcast("results_updated", {"race_id": race_id, "class_id": class_id, "race_name": race.name, "event_id": race.event_id})
    return RedirectResponse(flash_url(f"/races/{race_id}/classes/{class_id}/record", "Results saved ✓"), status_code=303)


@router.post("/entries/{entry_id}/status")
def update_entry_status(
    entry_id: int,
    request: Request,
    status: str = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    entry = db.query(Entry).options(
        joinedload(Entry.race).joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Entry.id == entry_id).first()
    if not entry or not user or not _can_manage(user, entry.race.event):
        raise HTTPException(403)
    entry.status = status
    db.commit()
    return RedirectResponse(
        flash_url(
            f"/races/{entry.race_id}/classes/{entry.class_id}/manage",
            f"Entry status set to {status}",
        ),
        status_code=303,
    )


_ROUND_SEQUENCE = ["heat", "quarter_final", "semi_final", "final"]
_ROUND_LABELS = {
    "heat": "Heat", "quarter_final": "Quarter-Final",
    "semi_final": "Semi-Final", "final": "Final",
}


@router.post("/races/{race_id}/classes/{class_id}/heats/{heat_id}/advance")
async def advance_to_next_round(
    race_id: int,
    class_id: int,
    heat_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    """Advance top-N entries from a heat into a new next-round heat."""
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_manage(user, race.event):
        raise HTTPException(403)

    heat = db.query(Heat).filter(Heat.id == heat_id, Heat.race_id == race_id, Heat.class_id == class_id).first()
    if not heat:
        raise HTTPException(404)

    form = await request.form()
    top_n_raw = form.get("top_n", "").strip()
    new_round_type = form.get("round_type", "").strip()
    if not new_round_type or new_round_type not in _ROUND_SEQUENCE:
        return RedirectResponse(
            flash_url(f"/races/{race_id}/classes/{class_id}/manage", "Invalid round type", "error"),
            status_code=303,
        )

    # Get entries from this heat ordered by result place
    heat_entries = db.query(Entry).options(joinedload(Entry.result)).filter(
        Entry.heat_id == heat_id, Entry.class_id == class_id, Entry.status != "scratched"
    ).all()

    # Sort: placed first (by place), then unplaced
    placed = sorted([e for e in heat_entries if e.result and e.result.place], key=lambda e: e.result.place)
    unplaced = [e for e in heat_entries if not (e.result and e.result.place)]
    ordered = placed + unplaced

    if top_n_raw.isdigit():
        ordered = ordered[:int(top_n_raw)]

    if not ordered:
        return RedirectResponse(
            flash_url(f"/races/{race_id}/classes/{class_id}/manage", "No entries to advance", "error"),
            status_code=303,
        )

    # Create the new heat
    existing_of_type = db.query(Heat).filter(
        Heat.race_id == race_id, Heat.class_id == class_id, Heat.round_type == new_round_type
    ).count()
    new_heat = Heat(
        race_id=race_id,
        class_id=class_id,
        heat_number=existing_of_type + 1,
        round_type=new_round_type,
        name=f"{_ROUND_LABELS[new_round_type]} {existing_of_type + 1}" if existing_of_type else _ROUND_LABELS[new_round_type],
        status="scheduled",
    )
    db.add(new_heat)
    db.flush()

    # Assign entries to the new heat
    for entry in ordered:
        db.add(Entry(
            race_id=race_id,
            class_id=class_id,
            entry_type=entry.entry_type,
            group_id=entry.group_id,
            crew_id=entry.crew_id,
            scout_id=entry.scout_id,
            bib_number=entry.bib_number,
            heat_id=new_heat.id,
            registered_by=user.id,
        ))

    db.commit()
    label = _ROUND_LABELS[new_round_type]
    return RedirectResponse(
        flash_url(f"/races/{race_id}/classes/{class_id}/manage", f"{len(ordered)} entries advanced to {label} ✓"),
        status_code=303,
    )


@router.post("/entries/{entry_id}/delete")
def delete_entry(entry_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    entry = db.query(Entry).options(
        joinedload(Entry.race).joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Entry.id == entry_id).first()
    if not entry or not user or not _can_manage(user, entry.race.event):
        raise HTTPException(403)
    race_id = entry.race_id
    class_id = entry.class_id
    db.delete(entry)
    db.commit()
    return RedirectResponse(
        flash_url(f"/races/{race_id}/classes/{class_id}/manage", "Entry removed"),
        status_code=303,
    )
