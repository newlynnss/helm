# Helm — Sea Scout Event Manager
## CLAUDE.md — Cross-PC Context File

This file gives Claude full context to continue development on any PC without re-explaining the project.

---

## Project Overview

**Helm** is a FastAPI + SQLite Progressive Web App for managing Sea Scout regattas and events.

- **Stack**: FastAPI · SQLAlchemy ORM · SQLite · Jinja2 templates · Tailwind CSS (CDN) · Vanilla JS
- **Auth**: JWT in httponly cookies (7-day expiry). bcrypt used **directly** (NOT passlib) — `bcrypt.hashpw()` / `bcrypt.checkpw()` with `[:72]` truncation
- **DB**: Fresh schema on startup (`drop_all` + `create_all`). No Alembic. No migration code.
- **PWA**: Service worker in `app/static/sw.js`. Current cache version: `scout-events-v3`. **Bump when changing static JS/CSS.**

---

## Directory Structure

```
ScoutEventManager/
├── app/
│   ├── main.py              # FastAPI app, startup (drops+recreates DB), dashboard, SSE
│   ├── models.py            # SQLAlchemy ORM models
│   ├── auth.py              # JWT, bcrypt, group session tokens, access code generation
│   ├── database.py          # SQLite engine, SessionLocal, Base
│   ├── dependencies.py      # get_flash(), flash_url(), get_user_event_ids()
│   ├── templates.py         # Jinja2 + Starlette 1.x compat wrapper (_CompatTemplates)
│   ├── sse.py               # Server-Sent Events broadcaster (thread-safe)
│   ├── routers/
│   │   ├── auth.py          # Login/logout + /auth/join (group join) + /auth/code-login
│   │   ├── events.py        # Events CRUD + team management + groups-within-event
│   │   ├── races.py         # Races + classes CRUD
│   │   ├── entries.py       # Entries + manage class page + tap-to-finish
│   │   ├── results.py       # Results display / leaderboard / PDF/CSV export
│   │   ├── groups.py        # Groups CRUD (event-scoped) + crews + participants
│   │   ├── marshal.py       # My Races page for race_marshal role
│   │   ├── my_group.py      # My Group page for group sessions (group_token cookie)
│   │   ├── admin.py         # Admin panel (users)
│   │   └── public_event.py  # Public event page (no login, uses event_code)
│   ├── static/
│   │   ├── app.js           # PWA registration, SSE listener
│   │   ├── sw.js            # Service worker (cache: scout-events-v3)
│   │   └── manifest.json    # PWA manifest
│   └── templates/
│       ├── base.html        # Main layout, nav, Tailwind CDN — context-sensitive nav
│       ├── login.html       # Organiser/admin password login
│       ├── code_login.html  # Event Manager / Race Marshal (event code + access code)
│       ├── join.html        # Group join / self-registration
│       ├── dashboard.html
│       ├── events/          # list, detail, create/edit, team
│       ├── races/           # create, detail
│       ├── entries/         # manage_class, tap_results
│       ├── results/         # leaderboard, enter, event_leaderboard
│       ├── groups/          # list (event-scoped), detail (crews + participants)
│       ├── marshal/         # races.html — My Races for race marshals
│       ├── my_group/        # home.html — Group Leader portal
│       ├── admin/           # dashboard, users
│       └── public/          # event.html — public live schedule
├── data/                    # SQLite DB lives here (scout_events.db)
├── requirements.txt
├── run.bat                  # Windows launcher (default port 8500)
└── run.sh                   # Linux/Mac launcher
```

**Dead files (not imported, kept for reference):**
- `app/routers/crews.py`, `participants.py`, `registration.py`, `group_leader.py`, `volunteer.py`
- `app/templates/events/staff.html`, `group_leader/`, `volunteer/`, `registration/`

---

## Running the App

### Windows
```bat
run.bat          # starts on port 8500
run.bat 9000     # custom port
```

### Manual
```powershell
.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8500 --reload
```

> **Python version**: This machine uses Python 3.14 at `C:\Users\alexs\AppData\Local\Python\bin\python.exe`.
> The Windows Store Python 3.12 stub is broken. Rebuild venv with: `python.exe -m venv .venv --clear`

---

## Data Model Summary

```
User          → role: admin | organiser | event_manager | race_marshal
               access_code: XXX-XXX (for event_manager/race_marshal — no password)
               Login: username+password (admin/organiser) | event_code+access_code (manager/marshal)

Group         → event_id FK  ← event-scoped; new group created per event even for returning clubs
               group_access_code: XXX-XXX (group leader uses this + event_code to log in)
               Groups do NOT have User accounts — they use a group_token JWT cookie

Participant   → group_id FK, full_name, date_of_birth (no email field)

Crew          → group_id FK; participants belong via CrewMembership (many-to-many)

Event         → event_code: alphanumeric max 25 chars, unique across all events (customisable)
               group_self_registration_enabled: bool
               Status: draft | published | active | completed | cancelled

EventAssignment → User ↔ Event; assignment_role: event_manager | race_marshal

Race          → belongs to Event; status: scheduled | active | completed | cancelled

RaceClass     → belongs to Race; participation_type: individual | crew

Entry         → entry_type: individual | crew | group
               is_locked: bool — groups blocked; staff/org/marshals see warning
               registered_by: FK User (null when a group created the entry)

Result        → one per Entry; place / time_seconds / points / dnf / dns / dsq flags
               is_final: bool — only organiser can edit after finalised

RaceAssignment → pins a race_marshal to a specific race
CrewMembership → Crew ↔ Participant junction; is_skipper flag
```

---

## User Roles & Auth Flow

| Role | Login | Landing | Permissions |
|---|---|---|---|
| `admin` | username + password | `/dashboard` | Everything |
| `organiser` | username + password | `/dashboard` | Own + invited events; create/manage all event content |
| `event_manager` | event_code + access_code | `/dashboard` | Groups/entries/results for assigned events; cannot edit event schedule |
| `race_marshal` | event_code + access_code | `/my-races` | Assigned races (or all if unpinned); record results |
| Group (no role) | event_code + group_code | `/my-group` | Own group's participants/crews/entries in that event |

### Two auth cookies
- `access_token` — User JWT (`{"sub": "42", "role": "event_manager", ...}`)
- `group_token` — Group JWT (`{"role": "group", "group_id": 7, "event_id": 3, ...}`)

`get_session_context(request, db)` returns `{"current_user": ..., "current_group": ...}` for templates.
Every `_base(request, db)` helper in routers calls this, so all templates get both.

---

## Key Routes

### Auth
- `GET/POST /auth/login` — organiser/admin password login
- `GET/POST /auth/code-login` — event_manager/race_marshal access code login
- `GET/POST /auth/join` + `GET /auth/join/{event_code}` — group join / self-register
- `POST /auth/logout`

### Events
- `GET /events` · `GET/POST /events/create` · `GET /events/{id}` · `GET/POST /events/{id}/edit`
- `GET /events/{id}/team` — team management (create/assign event managers + marshals + invite organiser)
- `POST /events/{id}/team/add` · `/team/create` · `/team/{aid}/remove` · `/invite-organiser`
- `GET /events/{id}/groups` — list event groups
- `POST /events/{id}/groups/create`

### Groups (event-scoped, prefix `/events/{event_id}/groups/`)
- `GET /{group_id}` · `POST /{group_id}/edit` · `/{group_id}/regenerate-code` · `/{group_id}/delete`
- `POST /{group_id}/participants/add` · `/participants/{pid}/edit` · `/participants/{pid}/delete`
- `POST /{group_id}/crews/add` · `/crews/{cid}/edit` · `/crews/{cid}/delete`
- `POST /{group_id}/crews/{cid}/members/add` · `/members/{mid}/remove` · `/members/{mid}/toggle-skipper`

### Races & Entries
- `GET /races/{id}` — detail with Race Marshals panel
- `GET /races/{id}/classes/{class_id}/manage` — combined entry + inline results editor
- `GET /races/{id}/classes/{class_id}/tap` — tap-to-finish
- `POST /races/{id}/marshal-assign` · `/marshal-assign/{va_id}/remove`

### My Pages
- `GET /my-races` — race marshal race list with countdown badges
- `GET /my-group` — group leader portal (participants, crews, entries)

### Public
- `GET /event/{event_code}` — public live schedule (no login)

---

## Critical Technical Notes

### Starlette 1.x TemplateResponse compatibility
Old form: `TemplateResponse("name.html", {"request": req, ...})` is broken in Starlette 1.x.
**Fix**: `app/templates.py` wraps `Jinja2Templates` in `_CompatTemplates` which detects the old form and converts to `TemplateResponse(request=req, name=name, context={...})`. All routers use the old form — do not change this.

### Tailwind CDN + `@apply` — DOES NOT WORK
The CDN build doesn't support `@apply`. Use raw CSS in `base.html` `<style>` block for `.input`, `.card`, `.btn-primary`, `.btn-brass`.

### Mobile Touch — NEVER `e.preventDefault()` on touchend
CSS fix in base.html: `a, button { touch-action: manipulation; }`

### Context-sensitive nav
`base.html` extracts `_nav_event_id` from `request.url.path.split('/')`. Groups link only shows when inside `/events/{id}/...`. No global Groups/Crews/Participants nav.

### SQLAlchemy 2.0.50 broken on Python 3.14
The sqlite dialect entry_points bug. Must use SQLAlchemy==2.0.36.

### Service Worker Cache
Bump `CACHE_NAME` in `app/static/sw.js` after any static JS/CSS change.

### FastAPI Route Ordering
Literal path segments before wildcard segments:
```python
router.add_api_route("/team/create", ...)   # literal BEFORE
router.add_api_route("/team/{aid}/remove", ...)  # wildcard AFTER
```

---

## DB File Location

SQLite at `data/scout_events.db`. **Dropped and recreated on every startup** — no persistence across restarts by design. Set `SECRET_KEY` env var for stable JWT signing across restarts.

---

## Dependencies (requirements.txt)

```
fastapi==0.136.3
uvicorn[standard]==0.49.0
sqlalchemy==2.0.36
jinja2==3.1.6
python-multipart==0.0.32
python-jose[cryptography]==3.5.0
bcrypt==5.0.0
aiofiles==25.1.0
fpdf2==2.8.7
```
