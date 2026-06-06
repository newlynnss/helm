from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..auth import get_current_user
from ..models import Group, Crew, Participant
from ..dependencies import get_flash, flash_url
from ..templates import templates

router = APIRouter(prefix="/crews", tags=["crews"])


def _can_edit(user):
    return user and user.role in ("admin", "organiser", "staff")


@router.get("", response_class=HTMLResponse)
def list_crews(
    request: Request,
    q: str = "",
    group_id: str = "",
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    query = db.query(Crew).options(
        joinedload(Crew.group),
        joinedload(Crew.participants),
    )
    if q:
        query = query.filter(Crew.name.ilike(f"%{q}%"))
    if group_id:
        try:
            query = query.filter(Crew.group_id == int(group_id))
        except ValueError:
            pass

    crews = query.order_by(Crew.name).all()
    groups = db.query(Group).order_by(Group.name).all()

    return templates.TemplateResponse(
        "crews/list.html",
        {
            "request": request,
            "current_user": user,
            "crews": crews,
            "groups": groups,
            "q": q,
            "filter_group_id": group_id,
            "can_edit": _can_edit(user),
            **get_flash(request),
        },
    )


@router.post("/add")
def add_crew(
    request: Request,
    name: str = Form(...),
    group_id: str = Form(...),
    description: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse("/crews", status_code=302)
    db.add(Crew(name=name, group_id=int(group_id), description=description))
    db.commit()
    return RedirectResponse(flash_url("/crews", f"Crew '{name}' added"), status_code=303)


@router.get("/{crew_id}/edit", response_class=HTMLResponse)
def edit_crew_page(crew_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse("/crews", status_code=302)
    crew = db.query(Crew).options(
        joinedload(Crew.group),
        joinedload(Crew.participants),
    ).filter(Crew.id == crew_id).first()
    if not crew:
        raise HTTPException(404)
    groups = db.query(Group).order_by(Group.name).all()
    return templates.TemplateResponse(
        "crews/edit.html",
        {
            "request": request,
            "current_user": user,
            "crew": crew,
            "groups": groups,
            **get_flash(request),
        },
    )


@router.post("/{crew_id}/edit")
def edit_crew(
    crew_id: int,
    request: Request,
    name: str = Form(...),
    group_id: str = Form(...),
    description: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse("/crews", status_code=302)
    crew = db.query(Crew).filter(Crew.id == crew_id).first()
    if not crew:
        raise HTTPException(404)
    crew.name = name
    crew.group_id = int(group_id)
    crew.description = description
    db.commit()
    return RedirectResponse(flash_url("/crews", f"Crew '{name}' updated"), status_code=303)


@router.post("/{crew_id}/delete")
def delete_crew(crew_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not _can_edit(user):
        return RedirectResponse("/crews", status_code=302)
    crew = db.query(Crew).filter(Crew.id == crew_id).first()
    if crew:
        name = crew.name
        db.delete(crew)
        db.commit()
        return RedirectResponse(flash_url("/crews", f"Crew '{name}' deleted"), status_code=303)
    return RedirectResponse("/crews", status_code=302)
