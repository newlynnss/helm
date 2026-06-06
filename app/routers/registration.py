from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload
from datetime import date as _date
import secrets

from ..database import get_db
from ..auth import get_current_user
from ..models import Event, Race, RaceClass, Entry, Group, Participant, Crew
from ..dependencies import get_flash, flash_url
from ..templates import templates

router = APIRouter(tags=["registration"])


def _gen_reg_code() -> str:
    """Generate a short readable event registration code e.g. HELM-4X2R"""
    import random, string
    chars = string.ascii_uppercase + string.digits
    chars = chars.translate(str.maketrans("", "", "0O1IL"))
    raw = "".join(random.choices(chars, k=4))
    return f"HELM-{raw}"


# ── Organiser: generate / revoke code ────────────────────────────────────────

@router.post("/events/{event_id}/registration/enable")
def enable_registration(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or user.role not in ("admin", "organiser"):
        return RedirectResponse(f"/events/{event_id}", status_code=302)

    code = _gen_reg_code()
    while db.query(Event).filter(Event.registration_code == code).first():
        code = _gen_reg_code()
    event.registration_code = code
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}", f"Registration enabled — code: {code}"),
        status_code=303,
    )


@router.post("/events/{event_id}/registration/disable")
def disable_registration(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event or not user or user.role not in ("admin", "organiser"):
        return RedirectResponse(f"/events/{event_id}", status_code=302)
    event.registration_code = None
    db.commit()
    return RedirectResponse(
        flash_url(f"/events/{event_id}", "Public registration disabled"),
        status_code=303,
    )


# ── Public registration ───────────────────────────────────────────────────────

@router.get("/register/{code}", response_class=HTMLResponse)
def registration_page(code: str, request: Request, db: Session = Depends(get_db)):
    event = db.query(Event).options(
        joinedload(Event.races).joinedload(Race.classes),
    ).filter(Event.registration_code == code.upper()).first()
    if not event:
        raise HTTPException(404, "Event not found or registration is closed")

    # If logged-in group leader, redirect to their in-app registration form
    current_user = get_current_user(request, db)
    if current_user and current_user.role == "group_leader" and current_user.group_id:
        return RedirectResponse(f"/my-group/register/{event.id}", status_code=302)

    groups = db.query(Group).order_by(Group.name).all()
    open_races = [r for r in sorted(event.races, key=lambda r: (r.race_date or _date.min, r.sort_order))
                  if r.status != "cancelled" and r.classes]

    return templates.TemplateResponse(
        "registration/public.html",
        {
            "request": request,
            "current_user": current_user,
            "event": event,
            "groups": groups,
            "open_races": open_races,
            "code": code.upper(),
        },
    )


@router.post("/register/{code}")
async def submit_registration(code: str, request: Request, db: Session = Depends(get_db)):
    event = db.query(Event).options(
        joinedload(Event.races).joinedload(Race.classes),
    ).filter(Event.registration_code == code.upper()).first()
    if not event:
        raise HTTPException(404)

    form = await request.form()
    full_name = form.get("full_name", "").strip()
    group_id_raw = form.get("group_id", "").strip()
    dob_raw = form.get("date_of_birth", "").strip()
    email = form.get("email", "").strip()

    groups = db.query(Group).order_by(Group.name).all()
    open_races = [r for r in sorted(event.races, key=lambda r: (r.race_date or _date.min, r.sort_order))
                  if r.status != "cancelled" and r.classes]

    def _err(msg):
        return templates.TemplateResponse(
            "registration/public.html",
            {
                "request": request,
                "current_user": get_current_user(request, db),
                "event": event,
                "groups": groups,
                "open_races": open_races,
                "code": code.upper(),
                "msg": msg,
                "msg_type": "error",
                "form": dict(form),
            },
            status_code=422,
        )

    if not full_name:
        return _err("Please enter a full name.")
    if not group_id_raw:
        return _err("Please select your group.")

    # Collect selected class IDs
    selected_class_ids = []
    for key in form.keys():
        if key.startswith("class_"):
            try:
                selected_class_ids.append(int(key.removeprefix("class_")))
            except ValueError:
                pass

    if not selected_class_ids:
        return _err("Please select at least one race / class to enter.")

    gid = int(group_id_raw)
    dob = _date.fromisoformat(dob_raw) if dob_raw else None

    # Re-use existing participant with same name in same group rather than creating a duplicate
    participant = db.query(Participant).filter(
        Participant.full_name == full_name,
        Participant.group_id == gid,
    ).first()
    if participant:
        # Update any new details supplied
        if email:
            participant.email = email
        if dob and not participant.date_of_birth:
            participant.date_of_birth = dob
    else:
        participant = Participant(
            full_name=full_name,
            email=email or None,
            date_of_birth=dob,
            group_id=gid,
        )
        db.add(participant)
        db.flush()

    # Create entries for each selected class
    entered = []
    for class_id in selected_class_ids:
        rc = db.query(RaceClass).filter(RaceClass.id == class_id).first()
        if not rc:
            continue
        dup = db.query(Entry).filter(
            Entry.race_id == rc.race_id,
            Entry.class_id == class_id,
            Entry.entry_type == "individual",
            Entry.participant_id == participant.id,
        ).first()
        if dup:
            entered.append(rc)  # already entered — still show in confirmation
            continue
        db.add(Entry(
            race_id=rc.race_id,
            class_id=class_id,
            entry_type="individual",
            participant_id=participant.id,
            group_id=gid,
        ))
        entered.append(rc)

    db.commit()

    return templates.TemplateResponse(
        "registration/confirmed.html",
        {
            "request": request,
            "current_user": get_current_user(request, db),
            "event": event,
            "participant": participant,
            "group": db.query(Group).filter(Group.id == gid).first(),
            "entered": entered,
            "code": code.upper(),
        },
    )
