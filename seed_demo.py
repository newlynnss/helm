# -*- coding: utf-8 -*-
"""
seed_demo.py -- Populate Helm with Auckland Regatta 2026 demo data.

Run from the project root with the venv active:
    python seed_demo.py

Idempotent -- safe to re-run; skips if the event already exists.
"""

import sys
import os
import io

# Force UTF-8 stdout so emoji print on Windows without codec errors
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
from datetime import date, timedelta

# Ensure the app package is importable from project root
sys.path.insert(0, os.path.dirname(__file__))

from sqlalchemy import inspect, text
from app.database import SessionLocal, engine, Base
from app.models import (
    User, Group, Crew, Participant, Event, EventAssignment,
    Race, RaceClass, Entry, Result, RaceAssignment,
)
from app.auth import hash_password, generate_access_code

# ── Helpers ───────────────────────────────────────────────────────────────────

def _code(db):
    """Generate a unique access code."""
    while True:
        c = generate_access_code()
        if not db.query(User).filter(User.access_code == c).first():
            return c


def _user(db, username, full_name, role, password="demo1234", email=None, group_id=None):
    existing = db.query(User).filter(User.username == username).first()
    if existing:
        return existing
    code = _code(db) if role in ("volunteer", "group_leader", "staff") else None
    u = User(
        username=username,
        email=email or f"{username}@helm.demo",
        full_name=full_name,
        password_hash=hash_password(password),
        role=role,
        access_code=code,
        group_id=group_id,
    )
    db.add(u)
    db.flush()
    return u


def _group(db, name, district, contact_name, contact_email):
    existing = db.query(Group).filter(Group.name == name).first()
    if existing:
        return existing
    g = Group(name=name, district=district, region="Auckland",
              contact_name=contact_name, contact_email=contact_email)
    db.add(g)
    db.flush()
    return g


def _crew(db, name, group_id):
    existing = db.query(Crew).filter(Crew.name == name, Crew.group_id == group_id).first()
    if existing:
        return existing
    c = Crew(name=name, group_id=group_id)
    db.add(c)
    db.flush()
    return c


def _participant(db, full_name, group_id, crew_id=None):
    existing = db.query(Participant).filter(
        Participant.full_name == full_name, Participant.group_id == group_id
    ).first()
    if existing:
        return existing
    p = Participant(full_name=full_name, group_id=group_id, crew_id=crew_id)
    db.add(p)
    db.flush()
    return p


def _entry(db, race_id, class_id, entry_type, bib, status="confirmed", **kwargs):
    e = Entry(race_id=race_id, class_id=class_id, entry_type=entry_type,
              bib_number=str(bib), status=status, **kwargs)
    db.add(e)
    db.flush()
    return e


def _result(db, entry_id, place=None, time_seconds=None, dnf=False, dns=False, dsq=False):
    r = Result(entry_id=entry_id, place=place, time_seconds=time_seconds,
               dnf=dnf, dns=dns, dsq=dsq)
    db.add(r)
    db.flush()
    return r


# ── Main seed ─────────────────────────────────────────────────────────────────

def _run_migrations():
    """Apply any pending column additions (mirrors app/main.py _migrate_db)."""
    Base.metadata.create_all(bind=engine)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        if "races" in tables:
            cols = {c["name"] for c in inspector.get_columns("races")}
            if "started_at" not in cols:
                conn.execute(text("ALTER TABLE races ADD COLUMN started_at DATETIME"))
        if "broadcast_messages" in tables:
            cols = {c["name"] for c in inspector.get_columns("broadcast_messages")}
            if "target_role" not in cols:
                conn.execute(text("ALTER TABLE broadcast_messages ADD COLUMN target_role VARCHAR(20)"))


def seed():
    _run_migrations()
    db = SessionLocal()
    try:
        # Guard — skip if already seeded
        if db.query(Event).filter(Event.name == "Auckland Regatta 2026").first():
            print("✓ Demo data already present — nothing to do.")
            return

        print("🌱 Seeding Auckland Regatta 2026 demo data…")

        # ── Users ─────────────────────────────────────────────────────────────

        # Ensure admin exists
        admin = _user(db, "admin", "Admin User", "admin", password="admin")

        organiser = _user(db, "sarah.mitchell", "Sarah Mitchell", "organiser",
                          email="sarah@aucklandseascouts.nz")
        staff_tom  = _user(db, "tom.rawiri",    "Tom Rawiri",     "staff")
        staff_kiri = _user(db, "kiri.anderson", "Kiri Anderson",  "staff")

        vol_jamie  = _user(db, "jamie.lee",     "Jamie Lee",      "volunteer")
        vol_alex   = _user(db, "alex.chen",     "Alex Chen",      "volunteer")
        vol_pat    = _user(db, "pat.williams",  "Pat Williams",   "volunteer")
        vol_nina   = _user(db, "nina.tane",     "Nina Tane",      "volunteer")
        vol_marcus = _user(db, "marcus.patel",  "Marcus Patel",   "volunteer")

        db.flush()

        # ── Groups ────────────────────────────────────────────────────────────

        groups_data = [
            ("1st Auckland Sea Scouts",    "Tāmaki",       "Dan Hōhaia",       "dan@1stauckland.nz"),
            ("North Shore Sea Scouts",     "North Harbour","Lisa Brennan",      "lisa@northshore.nz"),
            ("Waitemata Sea Scouts",       "Waitematā",    "Reuben Ngata",     "reuben@waitemata.nz"),
            ("Devonport Sea Scouts",       "North Harbour","Fiona McLeod",      "fiona@devonport.nz"),
            ("Manukau Sea Scouts",         "Manukau",      "Joseph Tuilagi",   "joseph@manukau.nz"),
            ("Hibiscus Coast Sea Scouts",  "Rodney",       "Aimee Sutherland", "aimee@hibiscus.nz"),
        ]
        groups = [_group(db, *d) for d in groups_data]

        # ── Crews + Participants ───────────────────────────────────────────────

        crew_members = {
            # group_idx: [ (crew_name, [participant names]) ]
            0: [
                ("Tāmaki Voyagers",   ["Ethan Hōhaia", "Mia Ngāwhakamahana", "Caleb Frost", "Isla Park"]),
                ("Manawa Iti",        ["Luca Romano",  "Aroha Te Koha",       "Sam Wilson",  "Zoe Fletcher"]),
            ],
            1: [
                ("Northie Navigators",["Harry Brennan","Sophie Liu",          "Jake Taufa",  "Emma Walsh"]),
                ("Kaipātiki Crew",    ["Noah Slade",   "Grace Ngata",         "Finn O'Brien","Lily Marsh"]),
            ],
            2: [
                ("Waitematā Wahine",  ["Ava Ngata",    "Ruby Chen",           "Mia Sinclair","Olivia Cook"]),
                ("Hauraki Racers",    ["James Hira",   "Leo Tane",            "Tom Sutton",  "Ben Howard"]),
            ],
            3: [
                ("Devonport Dolphins",["Charlotte McLeod","Oscar Brown",      "Ella Grant",  "Lucas Yee"]),
                ("Torpedo Bay Crew",  ["Amelia Patel", "Henry Ākuhata",       "Grace Kim",   "Max Bell"]),
            ],
            4: [
                ("Manukau Mavericks", ["Caleb Tuilagi","Sofia Leota",         "Tyler Nguyen","Mia Fono"]),
                ("Wairoa Warriors",   ["Jack Munn",    "Isla Taufa",          "Liam Park",   "Eva Sione"]),
            ],
            5: [
                ("Hibiscus Hackers",  ["Aria Sutherland","Blake Cooper",      "Zara Ellis",  "Ryan Marsh"]),
                ("Mahurangi Mariners",["Finn Davies",  "Chloe Hira",          "Owen Taylor", "Piper Scott"]),
            ],
        }

        all_crews = {}
        all_participants = {}

        for g_idx, group in enumerate(groups):
            all_crews[g_idx] = []
            all_participants[g_idx] = []
            for crew_name, member_names in crew_members[g_idx]:
                crew = _crew(db, crew_name, group.id)
                all_crews[g_idx].append(crew)
                for name in member_names:
                    p = _participant(db, name, group.id, crew.id)
                    all_participants[g_idx].append(p)

        db.flush()

        # Group leaders — one per group
        gl_names = [
            ("dan.hohaia",       "Dan Hōhaia",       0),
            ("lisa.brennan",     "Lisa Brennan",      1),
            ("reuben.ngata",     "Reuben Ngata",     2),
            ("fiona.mcleod",     "Fiona McLeod",      3),
            ("joseph.tuilagi",   "Joseph Tuilagi",   4),
            ("aimee.sutherland", "Aimee Sutherland", 5),
        ]
        group_leaders = []
        for uname, fname, g_idx in gl_names:
            gl = _user(db, uname, fname, "group_leader", group_id=groups[g_idx].id)
            group_leaders.append(gl)
        db.flush()

        # ── Event ─────────────────────────────────────────────────────────────

        event = Event(
            name="Auckland Regatta 2026",
            description=(
                "The annual Auckland Sea Scout Regatta held at Okahu Bay. "
                "Two days of racing, paddling and navigation challenges across all age groups. "
                "Open to all Auckland district Sea Scout groups."
            ),
            location="Okahu Bay, Tāmaki Makaurau / Auckland",
            start_date=date(2026, 3, 14),
            end_date=date(2026, 3, 15),
            organiser_id=organiser.id,
            status="active",
            registration_code="HELM-AKLD",
        )
        db.add(event)
        db.flush()

        # Assign staff & volunteers to event
        for u, role in [
            (staff_tom,  "staff"),
            (staff_kiri, "staff"),
            (vol_jamie,  "volunteer"),
            (vol_alex,   "volunteer"),
            (vol_pat,    "volunteer"),
            (vol_nina,   "volunteer"),
            (vol_marcus, "volunteer"),
        ]:
            db.add(EventAssignment(event_id=event.id, user_id=u.id, assignment_role=role))
        db.flush()

        # ── Races ─────────────────────────────────────────────────────────────
        # Day 1: 14 Mar — races 1-3 completed
        # Day 2: 15 Mar — race 4 active, 5-6 scheduled

        race_defs = [
            # (name, description, date, time, type, status, sort)
            ("Kayak Sprint",       "500m sprint kayak race around the bay course.",
             date(2026, 3, 14), "09:00", "race",     "completed", 0),
            ("Canoe Slalom",       "Technical slalom course through 12 gates.",
             date(2026, 3, 14), "11:00", "race",     "completed", 1),
            ("Navigation Challenge","Orienteering-style navigation activity on land and water.",
             date(2026, 3, 14), "14:00", "activity", "completed", 2),
            ("Waka Ama",           "Traditional waka ama (outrigger canoe) race, 1km course.",
             date(2026, 3, 15), "09:00", "race",     "active",    3),
            ("Sailing — P-Class",  "P-Class dinghy racing, 3 laps of the triangle course.",
             date(2026, 3, 15), "11:00", "race",     "scheduled", 4),
            ("Rowing Sprint",      "400m single-scull rowing sprint.",
             date(2026, 3, 15), "14:00", "race",     "scheduled", 5),
        ]

        races = []
        for name, desc, rdate, rtime, atype, status, sort in race_defs:
            r = Race(
                event_id=event.id, name=name, description=desc,
                race_date=rdate, race_time=rtime, activity_type=atype,
                status=status, sort_order=sort,
            )
            db.add(r)
            db.flush()
            races.append(r)

        # Pin volunteers to specific races
        vol_race_pins = [
            (vol_jamie,  0),  # Kayak Sprint
            (vol_jamie,  1),  # Canoe Slalom
            (vol_alex,   3),  # Waka Ama
            (vol_alex,   4),  # Sailing
            (vol_pat,    2),  # Navigation Challenge
            (vol_nina,   3),  # Waka Ama
            (vol_marcus, 5),  # Rowing Sprint
        ]
        for vol, r_idx in vol_race_pins:
            db.add(RaceAssignment(race_id=races[r_idx].id, user_id=vol.id))
        db.flush()

        # ── Race Classes ──────────────────────────────────────────────────────

        # For each race: Junior / Intermediate / Senior (activities get Open too)
        std_classes   = ["Junior", "Intermediate", "Senior"]
        act_classes   = ["Open"]

        race_classes = {}
        for i, race in enumerate(races):
            cls_names = act_classes if race.activity_type == "activity" else std_classes
            race_classes[i] = []
            for j, cname in enumerate(cls_names):
                rc = RaceClass(race_id=race.id, name=cname, sort_order=j)
                db.add(rc)
                db.flush()
                race_classes[i].append(rc)

        db.flush()

        # ── Entries ───────────────────────────────────────────────────────────
        # Crew entries for crew races; individual entries for individual races.
        # Rows: (race_idx, class_idx, entry_type, group_idx, crew_idx_within_group or None, participant_idx_within_group or None, bib)

        def add_crew_entries(race_idx, class_idx, bib_start):
            """Add one crew entry per group (alternating crew A/B by class index)."""
            entries = []
            for g_idx, group in enumerate(groups):
                crew = all_crews[g_idx][class_idx % len(all_crews[g_idx])]
                e = _entry(db, races[race_idx].id, race_classes[race_idx][class_idx].id,
                           "crew", bib_start + g_idx, crew_id=crew.id)
                entries.append((g_idx, e))
            return entries

        def add_individual_entries(race_idx, class_idx, bib_start):
            """Add 2 individual entries per group (first 2 participants of that class slot)."""
            entries = []
            bib = bib_start
            for g_idx, group in enumerate(groups):
                # pick participants from crew matching class_idx
                crew_participants = [p for p in all_participants[g_idx]
                                     if p.crew_id == all_crews[g_idx][class_idx % 2].id]
                for p in crew_participants[:2]:
                    e = _entry(db, races[race_idx].id, race_classes[race_idx][class_idx].id,
                               "individual", bib, participant_id=p.id)
                    entries.append((g_idx, e))
                    bib += 1
            return entries

        # Race 0 — Kayak Sprint — crew entries per class
        ks_junior  = add_crew_entries(0, 0, bib_start=101)
        ks_inter   = add_crew_entries(0, 1, bib_start=201)
        ks_senior  = add_crew_entries(0, 2, bib_start=301)

        # Race 1 — Canoe Slalom — individual entries per class
        cs_junior  = add_individual_entries(1, 0, bib_start=101)
        cs_inter   = add_individual_entries(1, 1, bib_start=201)
        cs_senior  = add_individual_entries(1, 2, bib_start=301)

        # Race 2 — Navigation Challenge — group entries (one per group, Open class)
        nav_entries = []
        for g_idx, group in enumerate(groups):
            e = _entry(db, races[2].id, race_classes[2][0].id,
                       "group", g_idx + 1, group_id=group.id)
            nav_entries.append((g_idx, e))

        # Race 3 — Waka Ama — crew entries per class
        wa_junior  = add_crew_entries(3, 0, bib_start=101)
        wa_inter   = add_crew_entries(3, 1, bib_start=201)
        wa_senior  = add_crew_entries(3, 2, bib_start=301)

        # Race 4 — Sailing — individual entries
        sail_junior = add_individual_entries(4, 0, bib_start=101)
        sail_inter  = add_individual_entries(4, 1, bib_start=201)
        sail_senior = add_individual_entries(4, 2, bib_start=301)

        # Race 5 — Rowing — individual entries
        row_junior  = add_individual_entries(5, 0, bib_start=101)
        row_inter   = add_individual_entries(5, 1, bib_start=201)
        row_senior  = add_individual_entries(5, 2, bib_start=301)

        db.flush()

        # ── Results ───────────────────────────────────────────────────────────
        # Realistic kayak/canoe/waka times for NZ youth. All in seconds.

        def fill_results(entries_list, base_times, dnf_idxs=None, dns_idxs=None):
            """
            entries_list: [(g_idx, entry)] sorted by intended finish order.
            base_times: list of time_seconds for each place (same length as entries_list).
            """
            dnf_idxs = dnf_idxs or set()
            dns_idxs = dns_idxs or set()
            place = 1
            for i, (g_idx, e) in enumerate(entries_list):
                if i in dns_idxs:
                    _result(db, e.id, dns=True)
                elif i in dnf_idxs:
                    _result(db, e.id, dnf=True)
                else:
                    _result(db, e.id, place=place, time_seconds=base_times[i])
                    place += 1

        # ── Race 0: Kayak Sprint (completed) ──────────────────────────────────
        # Junior crews — 500m, ~2:40 to 3:30
        fill_results(ks_junior, [160.4, 163.8, 167.2, 171.5, 175.1, 182.3], dnf_idxs={5})
        # Intermediate crews
        fill_results(ks_inter,  [148.2, 151.7, 154.3, 158.8, 162.4, 169.0])
        # Senior crews
        fill_results(ks_senior, [138.5, 141.9, 144.6, 147.3, 152.1, 158.7], dns_idxs={4})

        # ── Race 1: Canoe Slalom (completed) ──────────────────────────────────
        # Individual, 12 gates ~3:10–4:30 + penalty seconds for gate touches
        fill_results(cs_junior, [
            192.0, 195.5, 198.3, 202.7, 205.1, 208.4,
            211.2, 215.0, 219.8, 224.3, 228.1, 235.6,
        ], dnf_idxs={10, 11})
        fill_results(cs_inter, [
            178.4, 181.2, 184.7, 187.3, 190.1, 193.5,
            197.8, 201.2, 205.4, 209.7, 213.2, 218.0,
        ])
        fill_results(cs_senior, [
            165.3, 168.1, 170.9, 173.5, 176.2, 179.8,
            183.4, 187.1, 191.5, 195.2, 199.7, 204.3,
        ], dnf_idxs={11})

        # ── Race 2: Navigation Challenge (completed, scored by points) ─────────
        # Points out of 100; store as time_seconds=None, points via direct model
        nav_scores = [94, 87, 83, 79, 71, 65]  # g_idx order happens to be finish order
        nav_sorted = sorted(enumerate(nav_entries), key=lambda x: -nav_scores[x[0]])
        for place_1, (orig_idx, (g_idx, e)) in enumerate(nav_sorted, start=1):
            r = Result(entry_id=e.id, place=place_1, points=float(nav_scores[orig_idx]))
            db.add(r)
        db.flush()

        # ── Race 3: Waka Ama (active — partial results) ───────────────────────
        # Junior — 4 of 6 have finished
        wa_j_times = [312.4, 318.7, 323.1, 328.5, None, None]
        for i, (g_idx, e) in enumerate(wa_junior):
            if wa_j_times[i] is not None:
                _result(db, e.id, place=i+1, time_seconds=wa_j_times[i])
        # Intermediate — not started yet (all pending, no results)
        # Senior — 2 finished, 1 DNF
        wa_s_times = [284.2, 291.6, None, None, None, None]
        wa_s_dnf   = {2}
        for i, (g_idx, e) in enumerate(wa_senior):
            if i in wa_s_dnf:
                _result(db, e.id, dnf=True)
            elif wa_s_times[i] is not None:
                _result(db, e.id, place=i+1, time_seconds=wa_s_times[i])

        db.commit()

        # ── Summary ───────────────────────────────────────────────────────────
        print()
        print("✅ Demo data created successfully!")
        print()
        print("  Event:         Auckland Regatta 2026")
        print("  Reg code:      HELM-AKLD")
        print("  Public page:   http://localhost:8500/event/HELM-AKLD")
        print()
        print("  Login accounts (password: demo1234)")
        print(f"    admin          admin         admin")
        print(f"    sarah.mitchell Sarah Mitchell organiser")
        print(f"    tom.rawiri     Tom Rawiri     staff    (access code: {staff_tom.access_code})")
        print(f"    kiri.anderson  Kiri Anderson  staff    (access code: {staff_kiri.access_code})")
        print()
        print("  Volunteer access codes:")
        for v in [vol_jamie, vol_alex, vol_pat, vol_nina, vol_marcus]:
            print(f"    {v.full_name:<18} {v.access_code}")
        print()
        print("  Group leader access codes:")
        for gl in group_leaders:
            print(f"    {gl.full_name:<22} {gl.access_code}")
        print()
        print("  Groups:        6 Sea Scout groups, 12 crews, 48 participants")
        print("  Races:         6 (3 completed, 1 active, 2 scheduled)")
        print("  Entries:       crew + individual across all classes")
        print("  Results:       races 1–2 fully complete, race 3 (nav) complete,")
        print("                 race 4 (waka ama) in-progress")

    except Exception as e:
        db.rollback()
        raise e
    finally:
        db.close()


if __name__ == "__main__":
    seed()
