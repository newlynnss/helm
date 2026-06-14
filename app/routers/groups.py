from datetime import date
from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_user, get_current_group, get_session_context, generate_group_access_code
from ..models import Group, Crew, Scout, CrewMembership, Event, ScoutLoan, Entry, Race
from ..dependencies import get_flash, flash_url
from ..templates import templates

router = APIRouter(prefix="/events/{event_id}/groups", tags=["groups"])


def _base(request, db, **kw):
    return {"request": request, **get_session_context(request, db), **kw}


def _can_manage(user, event: Event) -> bool:
    if not user:
        return False
    if user.role in ("admin", "organiser"):
        return True
    for a in event.assignments:
        if a.user_id == user.id and a.assignment_role == "event_manager":
            return True
    return False


def _get_event_or_404(event_id: int, db: Session) -> Event:
    event = db.query(Event).options(joinedload(Event.assignments)).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(404, "Event not found")
    return event


def _require_access(user, current_group, event: Event, group: Group | None = None):
    """Raise 403 if the session can't access this event/group."""
    if user and (user.role == "admin" or _can_manage(user, event)):
        return
    if user and user.role == "race_marshal":
        for a in event.assignments:
            if a.user_id == user.id:
                return
        raise HTTPException(403)
    if current_group and current_group.event_id == event.id:
        if group is None or current_group.id == group.id:
            return
        raise HTTPException(403)
    if user:
        for a in event.assignments:
            if a.user_id == user.id:
                return
    raise HTTPException(403)


def _scout_status(scout: Scout, event_id: int):
    """
    Returns (status_key, current_entry_or_None, next_entry_or_None).
    status_key: 'out' | 'next' | 'ashore'

    Safety logic: a scout is OUT only while in an active race with no result yet.
    Once they have any result (place, DNF, DSQ) or the race completes, they are
    considered Ashore — they have returned to land.
    """
    all_entries = []
    for entry in scout.entries:
        if entry.race.event_id == event_id and entry.status != "scratched":
            all_entries.append(entry)
    for m in scout.crew_memberships:
        for entry in m.crew.entries:
            if entry.race.event_id == event_id and entry.status != "scratched":
                all_entries.append(entry)

    # OUT: in an active race with no result yet (and didn't DNS)
    for entry in all_entries:
        if entry.race.status == "active":
            if entry.result and entry.result.dns:
                continue  # Did not start — never left shore
            if entry.result:
                continue  # Has a result — back ashore
            return "out", entry, None

    # Next scheduled
    next_e = next((e for e in all_entries if e.race.status == "scheduled"), None)
    if next_e:
        return "next", None, next_e

    return "ashore", None, None


@router.get("/{group_id}", response_class=HTMLResponse)
def group_detail(event_id: int, group_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    current_group_session = get_current_group(request, db)
    event = _get_event_or_404(event_id, db)
    _require_access(user, current_group_session, event)

    group = db.query(Group).options(
        joinedload(Group.crews).joinedload(Crew.memberships).joinedload(CrewMembership.scout),
        joinedload(Group.scouts).joinedload(Scout.crew_memberships).joinedload(CrewMembership.crew).joinedload(Crew.entries).joinedload(Entry.race),
        joinedload(Group.scouts).joinedload(Scout.crew_memberships).joinedload(CrewMembership.crew).joinedload(Crew.entries).joinedload(Entry.result),
        joinedload(Group.scouts).joinedload(Scout.entries).joinedload(Entry.race),
        joinedload(Group.scouts).joinedload(Scout.entries).joinedload(Entry.result),
        joinedload(Group.loans_in).joinedload(ScoutLoan.scout).joinedload(Scout.entries).joinedload(Entry.race),
        joinedload(Group.loans_in).joinedload(ScoutLoan.scout).joinedload(Scout.entries).joinedload(Entry.result),
        joinedload(Group.loans_in).joinedload(ScoutLoan.scout).joinedload(Scout.crew_memberships).joinedload(CrewMembership.crew).joinedload(Crew.entries).joinedload(Entry.race),
        joinedload(Group.loans_in).joinedload(ScoutLoan.scout).joinedload(Scout.crew_memberships).joinedload(CrewMembership.crew).joinedload(Crew.entries).joinedload(Entry.result),
        joinedload(Group.loans_in).joinedload(ScoutLoan.from_group),
        joinedload(Group.loans_out).joinedload(ScoutLoan.to_group),
    ).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)

    # Group sessions can only see their own group
    if current_group_session and current_group_session.id != group_id:
        raise HTTPException(403)

    can_edit = bool(user and _can_manage(user, event)) or (
        current_group_session is not None and current_group_session.id == group_id
    )
    can_manage_loans = bool(user and _can_manage(user, event))

    # Active loans in
    active_loans_in = [l for l in group.loans_in if l.status == "active"]
    active_loans_out = [l for l in group.loans_out if l.status == "active"]

    # All scouts available for crew assignment (own + loaned in)
    loaned_in_scouts = [l.scout for l in active_loans_in]

    # Scout statuses — own scouts + loaned-in
    all_group_scouts = list(group.scouts) + loaned_in_scouts
    scout_statuses = {s.id: _scout_status(s, event_id) for s in all_group_scouts}

    # Other groups in this event for loan target selection
    other_groups = []
    if can_manage_loans:
        other_groups = db.query(Group).filter(
            Group.event_id == event_id, Group.id != group_id
        ).order_by(Group.name).all()

    return templates.TemplateResponse(
        "groups/detail.html",
        {
            **_base(request, db),
            "event": event,
            "group": group,
            "can_edit": can_edit,
            "can_manage_loans": can_manage_loans,
            "active_loans_in": active_loans_in,
            "active_loans_out": active_loans_out,
            "loaned_in_scouts": loaned_in_scouts,
            "scout_statuses": scout_statuses,
            "other_groups": other_groups,
            **get_flash(request),
        },
    )


@router.post("/{group_id}/edit")
def edit_group(
    event_id: int,
    group_id: int,
    request: Request,
    name: str = Form(...),
    district: str = Form(""),
    region: str = Form(""),
    contact_name: str = Form(""),
    contact_email: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    current_group_session = get_current_group(request, db)
    event = _get_event_or_404(event_id, db)
    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)

    can_edit = _can_manage(user, event) or (
        current_group_session is not None and current_group_session.id == group_id
    )
    if not can_edit:
        raise HTTPException(403)

    group.name = name.strip()
    group.district = district.strip()
    group.region = region.strip()
    group.contact_name = contact_name.strip()
    group.contact_email = contact_email.strip()
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/groups/{group_id}", "Group updated"), status_code=303
    )


@router.post("/{group_id}/regenerate-code")
def regenerate_group_code(
    event_id: int,
    group_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = _get_event_or_404(event_id, db)
    if not _can_manage(user, event):
        raise HTTPException(403)

    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)

    code = generate_group_access_code(event_id, db)
    group.group_access_code = code
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/groups/{group_id}", f"New access code: {code}"),
        status_code=303,
    )


@router.post("/{group_id}/delete")
def delete_group(event_id: int, group_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = _get_event_or_404(event_id, db)
    if not user or user.role not in ("admin", "organiser") and not _can_manage(user, event):
        raise HTTPException(403)
    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if group:
        db.delete(group)
        db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/groups", "Group deleted"), status_code=303
    )


# ── Scouts ──────────────────────────────────────────────────────────────────

@router.post("/{group_id}/scouts/add")
def add_scout(
    event_id: int,
    group_id: int,
    request: Request,
    full_name: str = Form(...),
    date_of_birth: str = Form(""),
    bib_number: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    current_group_session = get_current_group(request, db)
    event = _get_event_or_404(event_id, db)
    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)
    _require_access(user, current_group_session, event, group)

    dob = date.fromisoformat(date_of_birth) if date_of_birth.strip() else None
    db.add(Scout(
        full_name=full_name.strip(),
        date_of_birth=dob,
        group_id=group_id,
        bib_number=bib_number.strip() or None,
    ))
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/groups/{group_id}", f"{full_name} added"),
        status_code=303,
    )


@router.post("/{group_id}/scouts/{scout_id}/edit")
def edit_scout(
    event_id: int,
    group_id: int,
    scout_id: int,
    request: Request,
    full_name: str = Form(...),
    date_of_birth: str = Form(""),
    bib_number: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    current_group_session = get_current_group(request, db)
    event = _get_event_or_404(event_id, db)
    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)
    _require_access(user, current_group_session, event, group)

    s = db.query(Scout).filter(Scout.id == scout_id, Scout.group_id == group_id).first()
    if not s:
        raise HTTPException(404)

    s.full_name = full_name.strip()
    s.date_of_birth = date.fromisoformat(date_of_birth) if date_of_birth.strip() else None
    s.bib_number = bib_number.strip() or None
    db.commit()
    return RedirectResponse(f"/events/{event_id}/groups/{group_id}", status_code=303)


@router.post("/{group_id}/scouts/{scout_id}/delete")
def delete_scout(
    event_id: int,
    group_id: int,
    scout_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    current_group_session = get_current_group(request, db)
    event = _get_event_or_404(event_id, db)
    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)
    _require_access(user, current_group_session, event, group)

    s = db.query(Scout).filter(Scout.id == scout_id, Scout.group_id == group_id).first()
    if s:
        db.delete(s)
        db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/groups/{group_id}", "Scout removed"),
        status_code=303,
    )


# ── Scout Loans ──────────────────────────────────────────────────────────────
# Only organiser / event_manager can create/return loans.

@router.post("/{group_id}/scouts/{scout_id}/loan")
def loan_scout(
    event_id: int,
    group_id: int,
    scout_id: int,
    request: Request,
    to_group_id: int = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = _get_event_or_404(event_id, db)
    if not _can_manage(user, event):
        raise HTTPException(403)

    scout = db.query(Scout).filter(Scout.id == scout_id, Scout.group_id == group_id).first()
    if not scout:
        raise HTTPException(404)
    to_group = db.query(Group).filter(Group.id == to_group_id, Group.event_id == event_id).first()
    if not to_group:
        raise HTTPException(404, "Target group not found")

    # Check no active loan already exists for this scout in this event
    existing = db.query(ScoutLoan).filter(
        ScoutLoan.scout_id == scout_id,
        ScoutLoan.event_id == event_id,
        ScoutLoan.status == "active",
    ).first()
    if existing:
        return RedirectResponse(
            flash_url(
                f"/events/{event_id}/groups/{group_id}",
                f"{scout.full_name} is already on loan to {existing.to_group.name}",
                "error",
            ),
            status_code=303,
        )

    db.add(ScoutLoan(
        event_id=event_id,
        scout_id=scout_id,
        from_group_id=group_id,
        to_group_id=to_group_id,
        status="active",
    ))
    db.commit()
    return RedirectResponse(
        flash_url(
            f"/events/{event_id}/groups/{group_id}",
            f"{scout.full_name} loaned to {to_group.name}",
        ),
        status_code=303,
    )


@router.post("/loans/{loan_id}/return")
def return_scout(
    event_id: int,
    loan_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    event = _get_event_or_404(event_id, db)
    if not _can_manage(user, event):
        raise HTTPException(403)

    loan = db.query(ScoutLoan).filter(
        ScoutLoan.id == loan_id, ScoutLoan.event_id == event_id
    ).first()
    if not loan:
        raise HTTPException(404)

    scout_name = loan.scout.full_name
    from_group_id = loan.from_group_id
    loan.status = "returned"
    db.commit()
    return RedirectResponse(
        flash_url(
            f"/events/{event_id}/groups/{from_group_id}",
            f"{scout_name} returned",
        ),
        status_code=303,
    )


# ── Crews ────────────────────────────────────────────────────────────────────

@router.post("/{group_id}/crews/add")
def add_crew(
    event_id: int,
    group_id: int,
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    current_group_session = get_current_group(request, db)
    event = _get_event_or_404(event_id, db)
    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)
    _require_access(user, current_group_session, event, group)

    db.add(Crew(name=name.strip(), group_id=group_id, description=description.strip()))
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/groups/{group_id}", f"Crew '{name}' added"),
        status_code=303,
    )


@router.post("/{group_id}/crews/{crew_id}/edit")
def edit_crew(
    event_id: int,
    group_id: int,
    crew_id: int,
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    current_group_session = get_current_group(request, db)
    event = _get_event_or_404(event_id, db)
    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)
    _require_access(user, current_group_session, event, group)

    crew = db.query(Crew).filter(Crew.id == crew_id, Crew.group_id == group_id).first()
    if not crew:
        raise HTTPException(404)
    crew.name = name.strip()
    crew.description = description.strip()
    db.commit()
    return RedirectResponse(f"/events/{event_id}/groups/{group_id}", status_code=303)


@router.post("/{group_id}/crews/{crew_id}/delete")
def delete_crew(
    event_id: int,
    group_id: int,
    crew_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    current_group_session = get_current_group(request, db)
    event = _get_event_or_404(event_id, db)
    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)
    _require_access(user, current_group_session, event, group)

    crew = db.query(Crew).filter(Crew.id == crew_id, Crew.group_id == group_id).first()
    if crew:
        db.delete(crew)
        db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/groups/{group_id}", "Crew deleted"),
        status_code=303,
    )


@router.post("/{group_id}/crews/{crew_id}/members/add")
def add_crew_member(
    event_id: int,
    group_id: int,
    crew_id: int,
    request: Request,
    scout_id: int = Form(...),
    is_skipper: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    current_group_session = get_current_group(request, db)
    event = _get_event_or_404(event_id, db)
    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)
    _require_access(user, current_group_session, event, group)

    existing = db.query(CrewMembership).filter(
        CrewMembership.crew_id == crew_id, CrewMembership.scout_id == scout_id
    ).first()
    if not existing:
        db.add(CrewMembership(
            crew_id=crew_id, scout_id=scout_id, is_skipper=bool(is_skipper)
        ))
    else:
        existing.is_skipper = bool(is_skipper)
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/groups/{group_id}", "Member added to crew"),
        status_code=303,
    )


@router.post("/{group_id}/crews/{crew_id}/members/{membership_id}/remove")
def remove_crew_member(
    event_id: int,
    group_id: int,
    crew_id: int,
    membership_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    current_group_session = get_current_group(request, db)
    event = _get_event_or_404(event_id, db)
    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)
    _require_access(user, current_group_session, event, group)

    m = db.query(CrewMembership).filter(
        CrewMembership.id == membership_id, CrewMembership.crew_id == crew_id
    ).first()
    if m:
        db.delete(m)
        db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}/groups/{group_id}", "Member removed"),
        status_code=303,
    )


@router.post("/{group_id}/crews/{crew_id}/members/{membership_id}/toggle-skipper")
def toggle_skipper(
    event_id: int,
    group_id: int,
    crew_id: int,
    membership_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    current_group_session = get_current_group(request, db)
    event = _get_event_or_404(event_id, db)
    group = db.query(Group).filter(Group.id == group_id, Group.event_id == event_id).first()
    if not group:
        raise HTTPException(404)
    _require_access(user, current_group_session, event, group)

    m = db.query(CrewMembership).filter(
        CrewMembership.id == membership_id, CrewMembership.crew_id == crew_id
    ).first()
    if m:
        db.query(CrewMembership).filter(
            CrewMembership.crew_id == crew_id, CrewMembership.id != membership_id
        ).update({"is_skipper": False})
        m.is_skipper = not m.is_skipper
        db.commit()
    return RedirectResponse(f"/events/{event_id}/groups/{group_id}", status_code=303)
