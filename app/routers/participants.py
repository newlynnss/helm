from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from sqlalchemy.orm import Session, joinedload
from datetime import date

from ..database import get_db
from ..auth import get_current_user
from ..models import Group, Crew, Participant
from ..dependencies import get_flash, flash_url, get_user_event_ids, get_event_group_ids
from ..templates import templates

router = APIRouter(prefix="/participants", tags=["participants"])


def _can_edit(user):
    return user and user.role in ("admin", "organiser", "staff", "group_leader")


def _accessible_group_ids(user, db) -> set[int] | None:
    """None = unrestricted (admin/organiser). Set = only those group IDs."""
    if user.role in ("admin", "organiser"):
        return None  # organiser manages participants across their events
    if user.role == "group_leader":
        return {user.group_id} if user.group_id else set()
    # staff / volunteer — only groups with entries in their events
    event_ids = get_user_event_ids(user, db)
    if event_ids is None:
        return None
    return get_event_group_ids(event_ids, db)


@router.get("", response_class=HTMLResponse)
def list_participants(
    request: Request,
    q: str = "",
    group_id: str = "",
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    accessible = _accessible_group_ids(user, db)

    query = db.query(Participant).options(
        joinedload(Participant.group),
        joinedload(Participant.crew),
    )
    # Scope to accessible groups
    if accessible is not None:
        query = query.filter(Participant.group_id.in_(accessible))
    if q:
        query = query.filter(Participant.full_name.ilike(f"%{q}%"))
    if group_id:
        try:
            gid = int(group_id)
            # Only allow filtering to a group the user can see
            if accessible is None or gid in accessible:
                query = query.filter(Participant.group_id == gid)
        except ValueError:
            pass

    participants = query.order_by(Participant.full_name).all()
    # Groups list also scoped
    groups_query = db.query(Group).order_by(Group.name)
    if accessible is not None:
        groups_query = groups_query.filter(Group.id.in_(accessible))
    groups = groups_query.all()
    all_crews = db.query(Crew).order_by(Crew.name).all()

    return templates.TemplateResponse(
        "participants/list.html",
        {
            "request": request,
            "current_user": user,
            "participants": participants,
            "groups": groups,
            "all_crews": all_crews,
            "q": q,
            "filter_group_id": group_id,
            "can_edit": _can_edit(user),
            **get_flash(request),
        },
    )


@router.get("/crews-for-group", response_class=JSONResponse)
def crews_for_group(group_id: int, db: Session = Depends(get_db)):
    crews = db.query(Crew).filter(Crew.group_id == group_id).order_by(Crew.name).all()
    return [{"id": c.id, "name": c.name} for c in crews]


@router.post("/add")
def add_participant(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(""),
    date_of_birth: str = Form(""),
    group_id: str = Form(...),
    crew_id: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse("/participants", status_code=302)
    dob = date.fromisoformat(date_of_birth) if date_of_birth else None
    cid = int(crew_id) if crew_id.strip() else None
    db.add(Participant(
        full_name=full_name,
        email=email,
        date_of_birth=dob,
        group_id=int(group_id),
        crew_id=cid,
    ))
    db.commit()
    return RedirectResponse(flash_url("/participants", f"{full_name} added"), status_code=303)


@router.get("/{participant_id}/edit", response_class=HTMLResponse)
def edit_participant_page(participant_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse("/participants", status_code=302)
    p = db.query(Participant).options(
        joinedload(Participant.group),
        joinedload(Participant.crew),
    ).filter(Participant.id == participant_id).first()
    if not p:
        raise HTTPException(404)
    accessible = _accessible_group_ids(user, db)
    if accessible is not None and p.group_id not in accessible:
        raise HTTPException(403)
    groups_q = db.query(Group).order_by(Group.name)
    if accessible is not None:
        groups_q = groups_q.filter(Group.id.in_(accessible))
    groups = groups_q.all()
    crews = db.query(Crew).filter(Crew.group_id == p.group_id).order_by(Crew.name).all()
    return templates.TemplateResponse(
        "participants/edit.html",
        {
            "request": request,
            "current_user": user,
            "p": p,
            "groups": groups,
            "crews": crews,
            **get_flash(request),
        },
    )


@router.post("/{participant_id}/edit")
def edit_participant(
    participant_id: int,
    request: Request,
    full_name: str = Form(...),
    email: str = Form(""),
    date_of_birth: str = Form(""),
    group_id: str = Form(...),
    crew_id: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse("/participants", status_code=302)
    p = db.query(Participant).filter(Participant.id == participant_id).first()
    if not p:
        raise HTTPException(404)
    accessible = _accessible_group_ids(user, db)
    if accessible is not None and p.group_id not in accessible:
        raise HTTPException(403)
    p.full_name = full_name
    p.email = email
    p.date_of_birth = date.fromisoformat(date_of_birth) if date_of_birth else None
    p.group_id = int(group_id)
    p.crew_id = int(crew_id) if crew_id.strip() else None
    db.commit()
    return RedirectResponse(flash_url("/participants", f"{full_name} updated"), status_code=303)


@router.post("/{participant_id}/delete")
def delete_participant(participant_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse("/participants", status_code=302)
    p = db.query(Participant).filter(Participant.id == participant_id).first()
    if p:
        accessible = _accessible_group_ids(user, db)
        if accessible is not None and p.group_id not in accessible:
            raise HTTPException(403)
        name = p.full_name
        db.delete(p)
        db.commit()
        return RedirectResponse(flash_url("/participants", f"{name} removed"), status_code=303)
    return RedirectResponse("/participants", status_code=302)
