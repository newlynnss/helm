from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload
from datetime import date

from ..database import get_db
from ..auth import get_current_user
from ..models import Group, Crew, Participant
from ..dependencies import get_flash, flash_url
from ..templates import templates

router = APIRouter(prefix="/groups", tags=["groups"])


def _base(request, db, **kw):
    return {"request": request, "current_user": get_current_user(request, db), **kw}


def _can_edit(user):
    return user and user.role in ("admin", "organiser", "staff")


@router.get("", response_class=HTMLResponse)
def list_groups(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)
    groups = db.query(Group).order_by(Group.name).all()
    return templates.TemplateResponse(
        "groups/list.html", {**_base(request, db), "groups": groups, **get_flash(request)}
    )


@router.post("/create")
def create_group(
    request: Request,
    name: str = Form(...),
    district: str = Form(""),
    region: str = Form(""),
    contact_name: str = Form(""),
    contact_email: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse("/groups", status_code=302)
    g = Group(
        name=name,
        district=district,
        region=region,
        contact_name=contact_name,
        contact_email=contact_email,
    )
    db.add(g)
    db.commit()
    db.refresh(g)
    return RedirectResponse(flash_url(f"/groups/{g.id}", "Group created"), status_code=303)


@router.get("/{group_id}", response_class=HTMLResponse)
def group_detail(group_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)
    group = db.query(Group).options(
        joinedload(Group.crews),
        joinedload(Group.participants).joinedload(Participant.crew),
    ).filter(Group.id == group_id).first()
    if not group:
        raise HTTPException(404)
    can_edit = _can_edit(user)
    return templates.TemplateResponse(
        "groups/detail.html",
        {**_base(request, db), "group": group, "can_edit": can_edit, **get_flash(request)},
    )


@router.post("/{group_id}/edit")
def edit_group(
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
    group = db.query(Group).filter(Group.id == group_id).first()
    if not group or not _can_edit(user):
        return RedirectResponse(f"/groups/{group_id}", status_code=302)
    group.name = name
    group.district = district
    group.region = region
    group.contact_name = contact_name
    group.contact_email = contact_email
    db.commit()
    return RedirectResponse(flash_url(f"/groups/{group_id}", "Group updated"), status_code=303)


@router.post("/{group_id}/delete")
def delete_group(group_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return RedirectResponse(f"/groups/{group_id}", status_code=302)
    group = db.query(Group).filter(Group.id == group_id).first()
    if group:
        db.delete(group)
        db.commit()
    return RedirectResponse(flash_url("/groups", "Group deleted"), status_code=303)


@router.post("/{group_id}/crews/add")
def add_crew(
    group_id: int,
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse(f"/groups/{group_id}", status_code=302)
    db.add(Crew(name=name, group_id=group_id, description=description))
    db.commit()
    return RedirectResponse(flash_url(f"/groups/{group_id}", f"Crew '{name}' added"), status_code=303)


@router.post("/{group_id}/crews/{crew_id}/delete")
def delete_crew(group_id: int, crew_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse(f"/groups/{group_id}", status_code=302)
    crew = db.query(Crew).filter(Crew.id == crew_id, Crew.group_id == group_id).first()
    if crew:
        db.delete(crew)
        db.commit()
    return RedirectResponse(flash_url(f"/groups/{group_id}", "Crew deleted"), status_code=303)


@router.post("/{group_id}/participants/add")
def add_participant(
    group_id: int,
    request: Request,
    full_name: str = Form(...),
    email: str = Form(""),
    date_of_birth: str = Form(""),
    crew_id: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse(f"/groups/{group_id}", status_code=302)
    dob = date.fromisoformat(date_of_birth) if date_of_birth else None
    cid = int(crew_id) if crew_id.strip() else None
    db.add(Participant(
        full_name=full_name,
        email=email,
        date_of_birth=dob,
        group_id=group_id,
        crew_id=cid,
    ))
    db.commit()
    return RedirectResponse(
        flash_url(f"/groups/{group_id}", f"{full_name} added"), status_code=303
    )


@router.post("/{group_id}/participants/{participant_id}/set-crew")
def set_participant_crew(
    group_id: int,
    participant_id: int,
    request: Request,
    crew_id: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse(f"/groups/{group_id}", status_code=302)
    p = db.query(Participant).filter(
        Participant.id == participant_id, Participant.group_id == group_id
    ).first()
    if p:
        p.crew_id = int(crew_id) if crew_id.strip() else None
        db.commit()
    return RedirectResponse(f"/groups/{group_id}", status_code=303)


@router.post("/{group_id}/participants/{participant_id}/delete")
def delete_participant(
    group_id: int,
    participant_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse(f"/groups/{group_id}", status_code=302)
    p = db.query(Participant).filter(
        Participant.id == participant_id, Participant.group_id == group_id
    ).first()
    if p:
        db.delete(p)
        db.commit()
    return RedirectResponse(flash_url(f"/groups/{group_id}", "Participant removed"), status_code=303)
