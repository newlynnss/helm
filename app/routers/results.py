import csv
import io
from fastapi import APIRouter, Depends, Form, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse, Response
from sqlalchemy.orm import Session, joinedload
from collections import defaultdict

from ..database import get_db
from ..auth import get_current_user
from ..models import Event, Race, RaceClass, Entry, Result, Crew, Participant, Group
from ..dependencies import get_flash, flash_url, parse_time_seconds
from ..templates import templates
from ..sse import broadcast as sse_broadcast

router = APIRouter(tags=["results"])


def _base(request, db, **kw):
    return {"request": request, "current_user": get_current_user(request, db), **kw}


def _can_enter_results(user, event):
    if not user:
        return False
    if user.role in ("admin",):
        return True
    if user.role == "organiser" and event.organiser_id == user.id:
        return True
    for a in event.assignments:
        if a.user_id == user.id:
            return True
    return False


@router.get("/races/{race_id}/results", response_class=HTMLResponse)
def race_results(race_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.result),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.participant).joinedload(Participant.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.participant).joinedload(Participant.crew),
    ).filter(Race.id == race_id).first()
    if not race:
        raise HTTPException(404, "Race not found")

    can_enter = _can_enter_results(user, race.event)

    # Build group leaderboard (points/place rollup)
    group_points: dict[int, dict] = defaultdict(lambda: {"name": "", "total_points": 0, "entries": 0})
    for rc in race.classes:
        for entry in rc.entries:
            if entry.status == "scratched":
                continue
            gid = entry.resolved_group_id
            if gid and entry.group:
                group_points[gid]["name"] = entry.group_name
                if entry.result and entry.result.points:
                    group_points[gid]["total_points"] += entry.result.points
                group_points[gid]["entries"] += 1

    group_leaderboard = sorted(group_points.values(), key=lambda x: -x["total_points"])

    return templates.TemplateResponse(
        "results/leaderboard.html",
        {
            **_base(request, db),
            "race": race,
            "can_enter": can_enter,
            "group_leaderboard": group_leaderboard,
            **get_flash(request),
        },
    )


@router.get("/races/{race_id}/classes/{class_id}/results/enter", response_class=HTMLResponse)
def enter_results_page(
    race_id: int, class_id: int, request: Request, db: Session = Depends(get_db)
):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_enter_results(user, race.event):
        return RedirectResponse(f"/races/{race_id}/results", status_code=302)

    rc = db.query(RaceClass).filter(RaceClass.id == class_id, RaceClass.race_id == race_id).first()
    if not rc:
        raise HTTPException(404)

    entries = db.query(Entry).options(
        joinedload(Entry.group),
        joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Entry.participant).joinedload(Participant.group),
        joinedload(Entry.participant).joinedload(Participant.crew),
        joinedload(Entry.result),
    ).filter(
        Entry.race_id == race_id,
        Entry.class_id == class_id,
        Entry.status != "scratched",
    ).order_by(Entry.bib_number).all()

    return templates.TemplateResponse(
        "results/enter.html",
        {
            **_base(request, db),
            "race": race,
            "race_class": rc,
            "entries": entries,
            **get_flash(request),
        },
    )


@router.post("/races/{race_id}/classes/{class_id}/results/enter")
async def save_results(
    race_id: int,
    class_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    race = db.query(Race).options(
        joinedload(Race.event).joinedload(Event.assignments)
    ).filter(Race.id == race_id).first()
    if not race or not user or not _can_enter_results(user, race.event):
        return RedirectResponse(f"/races/{race_id}/results", status_code=302)

    form = await request.form()

    entries = db.query(Entry).filter(
        Entry.race_id == race_id,
        Entry.class_id == class_id,
        Entry.status != "scratched",
    ).all()

    for entry in entries:
        prefix = f"entry_{entry.id}_"
        place_raw = form.get(f"{prefix}place", "").strip()
        time_raw = form.get(f"{prefix}time", "").strip()
        points_raw = form.get(f"{prefix}points", "").strip()
        dnf = form.get(f"{prefix}dnf") == "on"
        dns = form.get(f"{prefix}dns") == "on"
        dsq = form.get(f"{prefix}dsq") == "on"
        notes = form.get(f"{prefix}notes", "").strip()

        place = int(place_raw) if place_raw.isdigit() else None
        time_seconds = parse_time_seconds(time_raw)
        points = float(points_raw) if points_raw else None

        # Mutually exclusive: DNF/DNS/DSQ clear place and time
        if dnf or dns or dsq:
            place = None
            time_seconds = None

        result = entry.result
        if result is None:
            result = Result(entry_id=entry.id, recorded_by=user.id)
            db.add(result)

        result.place = place
        result.time_seconds = time_seconds
        result.points = points
        result.dnf = dnf
        result.dns = dns
        result.dsq = dsq
        result.notes = notes
        result.recorded_by = user.id

    db.commit()

    # Auto-assign places by time if no explicit places set
    results_with_time = [
        (e.result, e.result.time_seconds)
        for e in entries
        if e.result and e.result.time_seconds and not e.result.dnf
        and not e.result.dns and not e.result.dsq
        and not e.result.place
    ]
    if results_with_time:
        sorted_results = sorted(results_with_time, key=lambda x: x[1])
        for idx, (res, _) in enumerate(sorted_results, 1):
            res.place = idx
        db.commit()

    # Broadcast results update via SSE so live watchers refresh
    sse_broadcast("results_updated", {
        "race_id": race_id,
        "class_id": class_id,
        "race_name": race.name,
        "event_id": race.event_id,
    })

    return RedirectResponse(
        flash_url(f"/races/{race_id}/results", "Results saved"),
        status_code=303,
    )


@router.get("/events/{event_id}/results", response_class=HTMLResponse)
def event_results(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    event = db.query(Event).options(
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.result),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.group),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.participant).joinedload(Participant.group),
    ).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(404)

    # Aggregate points across all races — by group and by crew
    group_totals: dict[int, dict] = defaultdict(lambda: {"name": "", "points": 0, "races": 0})
    crew_totals: dict[int, dict] = defaultdict(lambda: {"name": "", "group": "", "points": 0, "races": 0})
    for race in event.races:
        for rc in race.classes:
            for entry in rc.entries:
                if entry.status == "scratched":
                    continue
                gid = entry.resolved_group_id
                if gid:
                    group_totals[gid]["name"] = entry.group_name
                    if entry.result and entry.result.points:
                        group_totals[gid]["points"] += entry.result.points
                    group_totals[gid]["races"] += 1
                if entry.entry_type == "crew" and entry.crew_id and entry.crew:
                    cid = entry.crew_id
                    crew_totals[cid]["name"] = entry.crew.name
                    crew_totals[cid]["group"] = entry.group_name
                    if entry.result and entry.result.points:
                        crew_totals[cid]["points"] += entry.result.points
                    crew_totals[cid]["races"] += 1

    leaderboard = sorted(group_totals.values(), key=lambda x: -x["points"])
    crew_leaderboard = sorted(crew_totals.values(), key=lambda x: -x["points"])

    return templates.TemplateResponse(
        "results/event_leaderboard.html",
        {
            **_base(request, db),
            "event": event,
            "leaderboard": leaderboard,
            "crew_leaderboard": crew_leaderboard,
            **get_flash(request),
        },
    )


# ── Export ─────────────────────────────────────────────────────────────────

@router.get("/races/{race_id}/results/export/csv")
def export_race_csv(race_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    race = db.query(Race).options(
        joinedload(Race.event),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.result),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.participant).joinedload(Participant.group),
    ).filter(Race.id == race_id).first()
    if not race:
        raise HTTPException(404)

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Class", "Place", "Bib", "Entry", "Group", "Type", "Time", "Points", "Status", "Notes"])
    for rc in sorted(race.classes, key=lambda c: c.sort_order):
        for entry in sorted(rc.entries, key=lambda e: (e.result.place or 999) if e.result else 999):
            r = entry.result
            w.writerow([
                rc.name,
                r.place if r else "",
                entry.bib_number or "",
                entry.display_name,
                entry.group_name,
                entry.entry_type,
                r.time_display if r else "",
                r.points if r else "",
                r.status_label if r else "No result",
                r.notes if r else "",
            ])

    fname = f"results_{race.event.name}_{race.name}.csv".replace(" ", "_")
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/races/{race_id}/results/export/pdf")
def export_race_pdf(race_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    race = db.query(Race).options(
        joinedload(Race.event),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.result),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.participant).joinedload(Participant.group),
    ).filter(Race.id == race_id).first()
    if not race:
        raise HTTPException(404)

    pdf_bytes = _generate_race_pdf(race)
    fname = f"results_{race.event.name}_{race.name}.pdf".replace(" ", "_")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/races/{race_id}/startlist/export/pdf")
def export_startlist_pdf(race_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    race = db.query(Race).options(
        joinedload(Race.event),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.participant).joinedload(Participant.group),
    ).filter(Race.id == race_id).first()
    if not race:
        raise HTTPException(404)

    pdf_bytes = _generate_startlist_pdf(race)
    fname = f"startlist_{race.event.name}_{race.name}.pdf".replace(" ", "_")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/events/{event_id}/results/export/pdf")
def export_event_pdf(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    event = db.query(Event).options(
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.result),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.group),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.participant).joinedload(Participant.group),
    ).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(404)

    pdf_bytes = _generate_event_pdf(event)
    fname = f"results_{event.name}.pdf".replace(" ", "_")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/events/{event_id}/results/export/csv")
def export_event_csv(event_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/auth/login", status_code=302)

    event = db.query(Event).options(
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.result),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.group),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.crew).joinedload(Crew.group),
        joinedload(Event.races).joinedload(Race.classes).joinedload(RaceClass.entries).joinedload(Entry.participant).joinedload(Participant.group),
    ).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(404)

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Race", "Class", "Place", "Bib", "Entry", "Group", "Type", "Time", "Points", "Status"])
    for race in sorted(event.races, key=lambda r: r.sort_order):
        for rc in sorted(race.classes, key=lambda c: c.sort_order):
            for entry in sorted(rc.entries, key=lambda e: (e.result.place or 999) if e.result else 999):
                r = entry.result
                w.writerow([
                    race.name,
                    rc.name,
                    r.place if r else "",
                    entry.bib_number or "",
                    entry.display_name,
                    entry.group_name,
                    entry.entry_type,
                    r.time_display if r else "",
                    r.points if r else "",
                    r.status_label if r else "No result",
                ])

    fname = f"results_{event.name}.csv".replace(" ", "_")
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ── PDF generation helpers ─────────────────────────────────────────────────

def _generate_race_pdf(race) -> bytes:
    from fpdf import FPDF

    class PDF(FPDF):
        def header(self):
            self.set_font("Helvetica", "B", 14)
            self.set_text_color(12, 27, 51)  # navy
            self.cell(0, 8, f"Helm – Sea Scout Event Manager", ln=True, align="C")
            self.set_font("Helvetica", "", 10)
            self.cell(0, 6, f"{race.event.name}  |  {race.name}", ln=True, align="C")
            if race.race_date:
                self.cell(0, 5, race.race_date.strftime("%d %B %Y"), ln=True, align="C")
            self.ln(4)
            self.set_draw_color(12, 27, 51)
            self.line(10, self.get_y(), 200, self.get_y())
            self.ln(4)

        def footer(self):
            self.set_y(-15)
            self.set_font("Helvetica", "I", 8)
            self.set_text_color(128)
            self.cell(0, 10, f"Page {self.page_no()}", align="C")

    pdf = PDF(orientation="L", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    for rc in sorted(race.classes, key=lambda c: c.sort_order):
        active = [e for e in rc.entries if e.status != "scratched"]
        if not active:
            continue

        # Class heading
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_fill_color(12, 27, 51)
        pdf.set_text_color(255, 255, 255)
        pdf.cell(0, 7, f"  {rc.name}", ln=True, fill=True)
        pdf.set_text_color(0, 0, 0)
        pdf.ln(1)

        # Table header
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_fill_color(220, 230, 242)
        for hdr, w in [("Place", 18), ("Bib", 15), ("Entry", 75), ("Group", 55), ("Time", 28), ("Points", 22), ("Status", 22), ("Notes", 45)]:
            pdf.cell(w, 6, hdr, border=1, fill=True)
        pdf.ln()

        # Rows
        pdf.set_font("Helvetica", "", 9)
        sorted_entries = sorted(active, key=lambda e: (e.result.place or 999) if e.result else 999)
        for i, entry in enumerate(sorted_entries):
            r = entry.result
            fill = i % 2 == 0
            if fill:
                pdf.set_fill_color(245, 248, 252)
            for val, w in [
                (r.status_label if r else "—", 18),
                (entry.bib_number or "—", 15),
                (entry.display_name[:35], 75),
                (entry.group_name[:28], 55),
                (r.time_display if r else "—", 28),
                (str(r.points or "—") if r else "—", 22),
                ("" if not r or r.status_label == "—" else "", 22),
                ((r.notes or "")[:25] if r else "", 45),
            ]:
                pdf.cell(w, 6, str(val), border=1, fill=fill)
            pdf.ln()
        pdf.ln(4)

    return bytes(pdf.output())


def _generate_event_pdf(event) -> bytes:
    from fpdf import FPDF
    from collections import defaultdict

    class PDF(FPDF):
        def header(self):
            self.set_font("Helvetica", "B", 14)
            self.set_text_color(12, 27, 51)
            self.cell(0, 8, "Helm – Overall Event Results", ln=True, align="C")
            self.set_font("Helvetica", "", 10)
            self.cell(0, 6, event.name, ln=True, align="C")
            if event.start_date:
                self.cell(0, 5, event.start_date.strftime("%d %B %Y"), ln=True, align="C")
            self.ln(4)
            self.set_draw_color(12, 27, 51)
            self.line(10, self.get_y(), 200, self.get_y())
            self.ln(4)

        def footer(self):
            self.set_y(-15)
            self.set_font("Helvetica", "I", 8)
            self.set_text_color(128)
            self.cell(0, 10, f"Page {self.page_no()}", align="C")

    pdf = PDF(orientation="L", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    # Group standings
    group_totals: dict = defaultdict(lambda: {"name": "", "points": 0.0})
    crew_totals: dict = defaultdict(lambda: {"name": "", "group": "", "points": 0.0})
    for race in event.races:
        for rc in race.classes:
            for entry in rc.entries:
                if entry.status == "scratched":
                    continue
                gid = entry.resolved_group_id
                if gid:
                    group_totals[gid]["name"] = entry.group_name
                    if entry.result and entry.result.points:
                        group_totals[gid]["points"] += entry.result.points
                if entry.entry_type == "crew" and entry.crew_id and entry.crew:
                    crew_totals[entry.crew_id]["name"] = entry.crew.name
                    crew_totals[entry.crew_id]["group"] = entry.group_name
                    if entry.result and entry.result.points:
                        crew_totals[entry.crew_id]["points"] += entry.result.points

    group_lb = sorted(group_totals.values(), key=lambda x: -x["points"])
    crew_lb = sorted(crew_totals.values(), key=lambda x: -x["points"])

    def _standings_table(title, rows, cols):
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_fill_color(12, 27, 51)
        pdf.set_text_color(255, 255, 255)
        pdf.cell(0, 7, f"  {title}", ln=True, fill=True)
        pdf.set_text_color(0, 0, 0)
        pdf.ln(1)
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_fill_color(220, 230, 242)
        for hdr, w in cols:
            pdf.cell(w, 6, hdr, border=1, fill=True)
        pdf.ln()
        pdf.set_font("Helvetica", "", 9)
        for i, row in enumerate(rows):
            fill = i % 2 == 0
            if fill:
                pdf.set_fill_color(245, 248, 252)
            for val, w in zip(row, [c[1] for c in cols]):
                pdf.cell(w, 6, str(val), border=1, fill=fill)
            pdf.ln()
        pdf.ln(5)

    if group_lb:
        _standings_table(
            "Group Standings",
            [(i + 1, g["name"], f"{g['points']:.1f}") for i, g in enumerate(group_lb)],
            [("Pos", 18), ("Group", 120), ("Points", 30)],
        )

    if crew_lb:
        _standings_table(
            "Crew Standings",
            [(i + 1, g["name"], g["group"], f"{g['points']:.1f}") for i, g in enumerate(crew_lb)],
            [("Pos", 18), ("Crew", 80), ("Group", 70), ("Points", 30)],
        )

    # Race-by-race breakdown
    for race in sorted(event.races, key=lambda r: r.sort_order):
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(12, 27, 51)
        pdf.cell(0, 8, race.name, ln=True)
        pdf.set_text_color(0, 0, 0)
        pdf.ln(2)

        for rc in sorted(race.classes, key=lambda c: c.sort_order):
            active = [e for e in rc.entries if e.status != "scratched"]
            if not active:
                continue
            pdf.set_font("Helvetica", "B", 10)
            pdf.set_fill_color(12, 27, 51)
            pdf.set_text_color(255, 255, 255)
            pdf.cell(0, 6, f"  {rc.name}", ln=True, fill=True)
            pdf.set_text_color(0, 0, 0)
            pdf.set_font("Helvetica", "B", 9)
            pdf.set_fill_color(220, 230, 242)
            for hdr, w in [("Pos", 16), ("Bib", 14), ("Entry", 72), ("Group", 52), ("Time", 26), ("Points", 20)]:
                pdf.cell(w, 6, hdr, border=1, fill=True)
            pdf.ln()
            pdf.set_font("Helvetica", "", 9)
            sorted_entries = sorted(active, key=lambda e: (e.result.place or 999) if e.result else 999)
            for i, entry in enumerate(sorted_entries):
                r = entry.result
                fill = i % 2 == 0
                if fill:
                    pdf.set_fill_color(245, 248, 252)
                for val, w in [
                    (r.status_label if r else "—", 16),
                    (entry.bib_number or "—", 14),
                    (entry.display_name[:36], 72),
                    (entry.group_name[:26], 52),
                    (r.time_display if r else "—", 26),
                    (str(r.points or "—") if r else "—", 20),
                ]:
                    pdf.cell(w, 6, str(val), border=1, fill=fill)
                pdf.ln()
            pdf.ln(3)

    return bytes(pdf.output())


def _generate_startlist_pdf(race) -> bytes:
    from fpdf import FPDF

    class PDF(FPDF):
        def header(self):
            self.set_font("Helvetica", "B", 14)
            self.set_text_color(12, 27, 51)
            self.cell(0, 8, f"Helm – Start List", ln=True, align="C")
            self.set_font("Helvetica", "", 10)
            self.cell(0, 6, f"{race.event.name}  |  {race.name}", ln=True, align="C")
            if race.race_date:
                dt = race.race_date.strftime("%d %B %Y")
                if race.race_time:
                    dt += f"  {race.race_time}"
                self.cell(0, 5, dt, ln=True, align="C")
            self.ln(4)
            self.line(10, self.get_y(), 200, self.get_y())
            self.ln(4)

        def footer(self):
            self.set_y(-15)
            self.set_font("Helvetica", "I", 8)
            self.set_text_color(128)
            self.cell(0, 10, f"Page {self.page_no()}", align="C")

    pdf = PDF(orientation="L", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    for rc in sorted(race.classes, key=lambda c: c.sort_order):
        active = [e for e in rc.entries if e.status != "scratched"]
        if not active:
            continue

        pdf.set_font("Helvetica", "B", 11)
        pdf.set_fill_color(12, 27, 51)
        pdf.set_text_color(255, 255, 255)
        pdf.cell(0, 7, f"  {rc.name}  ({len(active)} entries)", ln=True, fill=True)
        pdf.set_text_color(0, 0, 0)
        pdf.ln(1)

        pdf.set_font("Helvetica", "B", 9)
        pdf.set_fill_color(220, 230, 242)
        for hdr, w in [("Bib", 20), ("Entry Name", 90), ("Group", 70), ("Type", 30), ("Status", 30), ("Notes", 50)]:
            pdf.cell(w, 6, hdr, border=1, fill=True)
        pdf.ln()

        pdf.set_font("Helvetica", "", 9)
        sorted_entries = sorted(active, key=lambda e: e.bib_number or "")
        for i, entry in enumerate(sorted_entries):
            fill = i % 2 == 0
            if fill:
                pdf.set_fill_color(245, 248, 252)
            for val, w in [
                (entry.bib_number or "—", 20),
                (entry.display_name[:45], 90),
                (entry.group_name[:35], 70),
                (entry.entry_type, 30),
                (entry.status, 30),
                ("", 50),
            ]:
                pdf.cell(w, 6, str(val), border=1, fill=fill)
            pdf.ln()
        pdf.ln(4)

    return bytes(pdf.output())
