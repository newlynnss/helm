# Helm — Sea Scout Event Manager
## CLAUDE.md — Cross-PC Context File

This file gives Claude full context to continue development on any PC without re-explaining the project.

---

## Project Overview

**Helm** is a FastAPI + SQLite Progressive Web App for managing Sea Scout regattas and events.

- **Stack**: FastAPI · SQLAlchemy ORM · SQLite · Jinja2 templates · Tailwind CSS (CDN) · Vanilla JS
- **Auth**: JWT in httponly cookies (7-day expiry). bcrypt used **directly** (NOT passlib) — `bcrypt.hashpw()` / `bcrypt.checkpw()` with `[:72]` truncation
- **DB migrations**: Done on startup via `_migrate_db()` in `app/main.py` — ALTER TABLE ADD COLUMN if missing. No Alembic.
- **PWA**: Service worker in `app/static/sw.js`. Current cache version: `scout-events-v3`. **Bump the version when changing static JS/CSS to force cache invalidation.**

---

## Directory Structure

```
ScoutEventManager/
├── app/
│   ├── main.py              # FastAPI app, startup, dashboard, SSE endpoint
│   ├── models.py            # SQLAlchemy ORM models
│   ├── auth.py              # JWT, bcrypt, access codes
│   ├── database.py          # SQLite engine, SessionLocal, Base
│   ├── dependencies.py      # get_flash() helper
│   ├── templates.py         # Jinja2 templates instance
│   ├── sse.py               # Server-Sent Events broadcaster (thread-safe)
│   ├── routers/
│   │   ├── auth.py          # Login/logout
│   │   ├── events.py        # Events CRUD + staff management + volunteer creation
│   │   ├── races.py         # Races + classes CRUD
│   │   ├── entries.py       # Entries + manage class page + tap-to-finish
│   │   ├── results.py       # Results display / leaderboard
│   │   ├── groups.py        # Groups CRUD + crew assignment
│   │   ├── participants.py  # Participants CRUD + search
│   │   ├── crews.py         # Crews CRUD
│   │   ├── registration.py  # Public self-registration (no login)
│   │   ├── volunteer.py     # My Races page for volunteer role
│   │   ├── group_leader.py  # My Group page for group_leader role
│   │   └── admin.py         # Admin panel (users)
│   ├── static/
│   │   ├── app.js           # PWA registration, SSE listener
│   │   ├── sw.js            # Service worker (cache: scout-events-v3)
│   │   └── manifest.json    # PWA manifest
│   └── templates/
│       ├── base.html        # Main layout, nav, Tailwind CDN
│       ├── dashboard.html
│       ├── events/          # list, detail, staff, create/edit
│       ├── races/           # list, detail, results
│       ├── entries/
│       │   ├── manage_class.html   # Combined entry + results manager
│       │   └── tap_results.html   # Tap-to-finish mobile UX
│       ├── groups/          # list, detail
│       ├── participants/    # list, edit
│       ├── crews/           # list, edit
│       ├── volunteer/
│       │   └── races.html   # My Races with countdown badges
│       ├── registration/
│       │   ├── public.html  # Standalone (no base.html) self-registration form
│       │   └── confirmed.html
│       └── admin/
├── data/                    # SQLite DB lives here (helm.db)
├── requirements.txt
├── run.bat                  # Windows launcher (default port 8500)
├── run.sh                   # Linux/Mac launcher
└── CLAUDE.md                # This file
```

---

## Running the App

### Windows
```bat
run.bat          # starts on port 8500
run.bat 9000     # custom port
```

### Linux / Mac
```bash
./run.sh
./run.sh 9000
```

Both scripts:
1. Create `.venv` if missing
2. `pip install -r requirements.txt`
3. Generate a temporary `SECRET_KEY` if not set in environment
4. Launch uvicorn with `--reload`

**For persistent sessions across restarts**, set `SECRET_KEY` as a real environment variable.

### Manual (already have venv)
```bash
.venv/Scripts/activate   # Windows
source .venv/bin/activate # Linux/Mac
uvicorn app.main:app --host 127.0.0.1 --port 8500 --reload
```

> **Note**: On Windows, binding to `0.0.0.0` may fail (WinError 10013 firewall). Use `127.0.0.1` instead.

---

## Data Model Summary

```
User          → role: admin | organiser | staff | volunteer | group_leader
               access_code: XXX-XXX format (for volunteers/group_leaders — no password needed)
               group_id: FK to Group (for group_leader role)

Group         → has many Crews, Participants

Crew          → belongs to Group, has many Participants

Participant   → belongs to Group + optionally Crew

Event         → has many Races, EventAssignments
               registration_code: HELM-XXXX (public self-reg)
               organiser_id: FK to User

EventAssignment → User ↔ Event link with assignment_role: staff | volunteer

Race          → belongs to Event, has many RaceClasses + Entries
               activity_type: race | activity
               status: scheduled | active | completed | cancelled

RaceClass     → belongs to Race, has many Entries

Entry         → belongs to Race + RaceClass
               entry_type: individual | crew | group
               has one Result (optional)

Result        → place, time_seconds, points, dnf, dns, dsq flags
```

---

## User Roles & Flow

| Role | Landing page | Can do |
|---|---|---|
| `admin` | `/dashboard` | Everything |
| `organiser` | `/dashboard` | Manage own events |
| `staff` | `/dashboard` | Manage assigned events |
| `volunteer` | `/my-races` | Enter results for assigned races only |
| `group_leader` | `/my-group` | Manage own group's participants/crews |

- **Volunteers** log in with an **access code** (XXX-XXX), no password needed
- **Group leaders** use access code OR password
- Access codes are generated automatically when creating a volunteer from the staff page

---

## Key Routes

### Auth
- `GET/POST /auth/login`
- `POST /auth/logout`

### Dashboard
- `GET /dashboard` — redirects volunteers → `/my-races`, group_leaders → `/my-group`

### Events
- `GET /events` — list
- `GET /events/create` + `POST /events/create`
- `GET /events/{id}` — detail with sidebar Public Registration card
- `POST /events/{id}/registration/enable` — generate HELM-XXXX code
- `POST /events/{id}/registration/disable`
- `GET /events/{id}/staff` — staff management
- `POST /events/{id}/staff/add` — assign existing user
- `POST /events/{id}/staff/create-volunteer` — create new User + assign (**must be declared BEFORE `/{assignment_id}/remove`**)
- `POST /events/{id}/staff/{assignment_id}/remove`

### Races & Classes
- `GET /races/{race_id}` — race detail
- `GET /races/{race_id}/classes/{class_id}/manage` — combined entry + results manager
- `POST /races/{race_id}/classes/{class_id}/quick-add` — add entry (mode=existing or mode=new)
- `POST /races/{race_id}/classes/{class_id}/manage/save-results` — save inline results
- `GET /races/{race_id}/classes/{class_id}/tap` — tap-to-finish page
- `POST /races/{race_id}/classes/{class_id}/tap` — save tap finish order

### Groups, Participants, Crews
- `GET /groups` / `GET /groups/{id}`
- `POST /groups/{group_id}/participants/{participant_id}/set-crew` — inline crew assignment
- `GET /participants` — list with search + group filter
- `GET /participants/crews-for-group?group_id=N` — JSON endpoint (for JS crew dropdowns)
- `POST /participants/add`
- `GET/POST /participants/{id}/edit`
- `POST /participants/{id}/delete`
- `GET /crews` / `POST /crews/add` / `GET/POST /crews/{id}/edit` / `POST /crews/{id}/delete`

### Volunteer
- `GET /my-races` — races assigned to current volunteer with countdown badges

### Public Registration (no login)
- `GET /register/{code}` — public self-reg form (standalone template, no base.html)
- `POST /register/{code}` — creates Participant + Entry records

---

## Critical Technical Notes

### Tailwind CDN + `@apply` — DOES NOT WORK
The CDN version of Tailwind does not support `@apply` in `<style>` blocks with custom color opacity modifiers like `ring-navy/30` or `border-navy`. **Always use raw CSS instead.**

The `.input` and `.card` classes are defined as raw CSS in `base.html`:
```css
.input { display:block; width:100%; padding:0.75rem 1rem; border:1px solid #cbd5e1;
         border-radius:0.75rem; font-size:0.875rem; background:#fff; color:#1e293b;
         transition:border-color .15s, box-shadow .15s; outline:none; }
.input:focus { border-color:#0c1b33; box-shadow:0 0 0 3px rgba(12,27,51,0.15); }
.card { background:#fff; border-radius:1rem; box-shadow:0 1px 3px rgba(0,0,0,.06);
        border:1px solid rgba(203,213,225,.6); }
```

### Mobile Touch — NEVER call `e.preventDefault()` on touchend
Doing so cancels the browser's synthetic click event, breaking ALL mobile navigation.  
Fixed with CSS: `a, button { touch-action: manipulation; }` in `base.html`.

### Service Worker Cache
Old JS is aggressively cached. After any change to `app/static/app.js`, bump `CACHE_NAME` in `app/static/sw.js` (currently `scout-events-v3` → `scout-events-v4`, etc.).

### FastAPI Route Ordering
Literal path segments MUST be declared **before** wildcard segments. Example in `events.py`:
```python
# CORRECT ORDER:
router.add_api_route("/staff/add", ...)
router.add_api_route("/staff/create-volunteer", ...)   # literal BEFORE wildcard
router.add_api_route("/staff/{assignment_id}/remove", ...)  # wildcard AFTER
```

### `date` vs `datetime`
`date.today()` has no `.hour` attribute. Dashboard uses `datetime.now()` with `today.date()` for DB comparisons.

### SSE Broadcast
Thread-safe broadcast in `app/sse.py` via `asyncio.run_coroutine_threadsafe`. Used to push live results to leaderboard watchers.

### Access Codes
Format: `XXX-XXX` (6 chars, no ambiguous 0/O/1/I/L). Generated by `generate_access_code()` in `app/auth.py`.

### Public Registration Codes
Format: `HELM-XXXX`. Stored as `registration_code` on the `Event` model. Generated by `POST /events/{id}/registration/enable`.

---

## Templates: Standalone vs Base

Most templates extend `base.html`. Exceptions that are **fully standalone** (used without login):
- `app/templates/registration/public.html` — inline CSS, no sidebar/nav
- `app/templates/registration/confirmed.html`

---

## DB File Location

SQLite DB is at `data/helm.db` (relative to project root). The `data/` directory is created automatically on first run.

To reset admin password directly:
```python
# run from project root with venv active
from app.database import SessionLocal
from app.auth import hash_password
from app.models import User
db = SessionLocal()
u = db.query(User).filter_by(username='admin').first()
u.password_hash = hash_password('newpassword')
db.commit()
```

---

## Tap-to-Finish UX (`tap_results.html`)

Client-side JS state machine:
- **`ENTRIES`** — server-injected array of all entries in the class
- **`finished[]`** — ordered array of entry objects (finish order)
- **`dnf` / `dns`** — Sets of entry IDs
- **`pending[]`** — IDs not yet assigned a status

On submit, hidden inputs `finish_order`, `dnf_ids`, `dns_ids` are populated as comma-separated entry IDs. The POST handler in `entries.py` upserts Result records.

Prior results are restored on page load — the page can be re-opened mid-race to correct mistakes.

---

## Dependencies (requirements.txt)

```
fastapi==0.115.0
uvicorn[standard]==0.30.6
sqlalchemy==2.0.35
jinja2==3.1.4
python-multipart==0.0.12
python-jose[cryptography]==3.3.0
bcrypt==4.2.1
aiofiles==24.1.0
pillow==10.4.0
fpdf2==2.8.1
```

Python 3.11+ required.
