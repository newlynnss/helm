from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload
from datetime import date as _date

from ..database import get_db
from ..auth import get_current_user
from ..models import Event, Race, RaceClass, Entry, Result, Group, Crew, Participant, Heat
from ..dependencies import get_flash, flash_url, parse_time_seconds
from ..templates import templates
from ..sse import broadcast as sse_broadcast

router = APIRouter(tags=["entries"])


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


def _can_enter(user, event):
    """Volunteers and above can enter results."""
    if not user:
        return False
    if user.role == "admin":
        return True
    if user.role == "organiser" and event.organiser_id == user.id:
        return True
    for a in event.assignments:
        if a.user_id == user.id:  # both staff and volunteer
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
        joinedload(Entry.participant).joinedload(Participant.group),
        joinedload(Entry.participant).joinedload(Participant.crew),
        joinedload(Entry.result),
    ).filter(Entry.race_id == race_id, Entry.class_id == class_id).all()

    from ..dependencies import get_event_group_ids
    event_gids = get_event_group_ids([race.event_id], db)
    groups = db.query(Group).order_by(Group.name).all()
    crew_q = db.query(Crew).options(joinedload(Crew.group)).order_by(Crew.name)
    part_q = db.query(Participant).options(joinedload(Participant.group), joinedload(Participant.crew)).order_by(Participant.full_name)
    if event_gids:
        crew_q = crew_q.filter(Crew.group_id.in_(event_gids))
        part_q = part_q.filter(Participant.group_id.in_(event_gids))
    crews = crew_q.all()
    participants = part_q.all()

    return templates.TemplateResponse(
        "entries/manage.html",
        {
            **_base(request, db),
            "race": race,
            "race_class": rc,
            "entries": entries,
            "groups": groups,
            "crews": crews,
            "participants": participants,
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
    participant_id: str = Form(""),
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
    pid = int(participant_id) if participant_id.strip() else None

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
            flash_url(f"/races/{race_id}/classes/{class_id}/entries", "Select a participant", "error"),
            status_code=303,
        )

    # Prevent duplicate entries
    q = db.query(Entry).filter(Entry.race_id == race_id, Entry.class_id == class_id)
    if entry_type == "group":
        dup = q.filter(Entry.entry_type == "group", Entry.group_id == gid).first()
    elif entry_type == "crew":
        dup = q.filter(Entry.entry_type == "crew", Entry.crew_id == cid).first()
    else:
        dup = q.filter(Entry.entry_type == "individual", Entry.participant_id == pid).first()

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
        participant = db.query(Participant).filter(Participant.id == pid).first()
        if participant:
            gid = participant.group_id
            cid = participant.crew_id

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
        participant_id=pid,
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
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user:
        return RedirectResponse("/auth/login", status_code=302)
    if not _can_manage(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    rc = db.query(RaceClass).filter(RaceClass.id == class_id, RaceClass.race_id == race_id).first()
    if not rc:
        raise HTTPException(404)

    entries = db.query(Entry).options(
        joinedload(Entry.group),
        joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Entry.participant).joinedload(Participant.group),
        joinedload(Entry.participant).joinedload(Participant.crew),
        joinedload(Entry.result),
    ).filter(Entry.race_id == race_id, Entry.class_id == class_id).order_by(Entry.bib_number).all()

    # Scope pickers to groups already in this event
    from ..dependencies import get_event_group_ids
    event_gids = get_event_group_ids([race.event_id], db)
    groups = db.query(Group).order_by(Group.name).all()  # full list kept for "New" tab
    crew_q = db.query(Crew).options(joinedload(Crew.group)).order_by(Crew.name)
    part_q = db.query(Participant).options(
        joinedload(Participant.group), joinedload(Participant.crew)
    ).order_by(Participant.full_name)
    if event_gids:
        crew_q = crew_q.filter(Crew.group_id.in_(event_gids))
        part_q = part_q.filter(Participant.group_id.in_(event_gids))
    crews = crew_q.all()
    participants = part_q.all()

    entered_pids = {e.participant_id for e in entries if e.participant_id}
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
            "participants": participants,
            "entered_pids": entered_pids,
            "entered_cids": entered_cids,
            "heats": heats,
            **get_flash(request),
        },
    )


@router.get("/races/{race_id}/classes/{class_id}/tap", response_class=HTMLResponse)
def tap_results_page(race_id: int, class_id: int, request: Request, db: Session = Depends(get_db)):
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
        joinedload(Entry.crew),
        joinedload(Entry.participant),
        joinedload(Entry.result),
    ).filter(
        Entry.race_id == race_id,
        Entry.class_id == class_id,
        Entry.status != "scratched",
    ).order_by(Entry.bib_number).all()

    return templates.TemplateResponse(
        "entries/tap_results.html",
        {
            **_base(request, db),
            "race": race,
            "race_class": rc,
            "entries": entries,
            **get_flash(request),
        },
    )


@router.post("/races/{race_id}/classes/{class_id}/tap")
async def save_tap_results(race_id: int, class_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_enter(user, race.event):
        return RedirectResponse(f"/races/{race_id}", status_code=302)

    form = await request.form()
    # finish_order is a comma-separated list of entry IDs in finishing order
    # dnf_ids and dns_ids are comma-separated lists
    finish_order_raw = form.get("finish_order", "").strip()
    dnf_ids_raw = form.get("dnf_ids", "").strip()
    dns_ids_raw = form.get("dns_ids", "").strip()
    entry_times_raw = form.get("entry_times", "").strip()

    finish_order = [int(x) for x in finish_order_raw.split(",") if x.strip().isdigit()]
    dnf_ids = {int(x) for x in dnf_ids_raw.split(",") if x.strip().isdigit()}
    dns_ids = {int(x) for x in dns_ids_raw.split(",") if x.strip().isdigit()}

    # entry_times: "entry_id:seconds,..." — captured from live race timer
    entry_times: dict[int, float] = {}
    for part in entry_times_raw.split(","):
        if ":" in part:
            try:
                eid_s, secs_s = part.split(":", 1)
                entry_times[int(eid_s)] = float(secs_s)
            except (ValueError, TypeError):
                pass

    entries = db.query(Entry).filter(
        Entry.race_id == race_id,
        Entry.class_id == class_id,
        Entry.status != "scratched",
    ).all()
    entry_map = {e.id: e for e in entries}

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
        r.dnf = False
        r.dns = False
        r.dsq = False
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
        r.dns = False
        r.dsq = False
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

    db.commit()
    sse_broadcast("results_updated", {"race_id": race_id, "class_id": class_id, "race_name": race.name, "event_id": race.event_id})
    return RedirectResponse(
        flash_url(f"/races/{race_id}/results", "Results saved"),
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
    if not race or not user or not _can_manage(user, race.event):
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
        p = Participant(full_name=full_name, group_id=int(group_id_raw), date_of_birth=dob)
        db.add(p)
        db.flush()
        pid, gid, cid = p.id, int(group_id_raw), None
    else:
        pid_raw = form.get("participant_id", "").strip()
        if not pid_raw:
            return RedirectResponse(flash_url(redirect_url, "Select a participant", "error"), status_code=303)
        p = db.query(Participant).filter(Participant.id == int(pid_raw)).first()
        if not p:
            return RedirectResponse(flash_url(redirect_url, "Participant not found", "error"), status_code=303)
        pid, gid, cid = p.id, p.group_id, p.crew_id

    dup = db.query(Entry).filter(
        Entry.race_id == race_id, Entry.class_id == class_id,
        Entry.entry_type == "individual", Entry.participant_id == pid,
    ).first()
    if dup:
        return RedirectResponse(flash_url(redirect_url, f"{p.full_name} is already entered", "error"), status_code=303)
    if bib and db.query(Entry).filter(Entry.race_id == race_id, Entry.class_id == class_id, Entry.bib_number == bib).first():
        return RedirectResponse(flash_url(redirect_url, f"Bib '{bib}' is already in use", "error"), status_code=303)

    db.add(Entry(
        race_id=race_id, class_id=class_id, entry_type="individual",
        participant_id=pid, group_id=gid, crew_id=cid,
        bib_number=bib or None, registered_by=user.id,
    ))
    db.commit()
    return RedirectResponse(flash_url(redirect_url, f"{p.full_name} added"), status_code=303)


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
    return RedirectResponse(flash_url(f"/races/{race_id}/classes/{class_id}/manage", "Results saved"), status_code=303)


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
            f"/races/{entry.race_id}/classes/{entry.class_id}/entries",
            f"Entry status set to {status}",
        ),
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
        flash_url(f"/races/{race_id}/classes/{class_id}/entries", "Entry removed"),
        status_code=303,
    )
