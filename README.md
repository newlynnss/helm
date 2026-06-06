# Scout Event Manager

A full-stack web application for managing Scout competition events, regattas, races, and results. Mobile-optimised PWA built with Python/FastAPI + SQLite.

## Quick Start

### Docker (recommended)
```bash
docker-compose up --build
```
App runs at http://localhost:8000

### Local development
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

## First Login

On first startup an admin account is auto-created. The credentials are printed to the server log:
```
INITIAL ADMIN CREATED
  Username: admin
  Password: <random>
```
**Change this password immediately** via Admin → Users → Reset Password.

Alternatively, register at `/auth/register` — the first registered user becomes admin.

## Roles

| Role | Capabilities |
|------|-------------|
| **Admin** | Full access: all events, users, groups, results |
| **Event Organiser** | Create & manage their own events, races, entries, staff |
| **Event Staff** | Manage entries for assigned events |
| **Volunteer** | Enter race results for assigned events |

## Features

- **Events** — Multi-day events with status lifecycle (draft → published → active → completed)
- **Races & Activities** — Multiple per event, with date/time scheduling
- **Classes** — Per-race classes (Junior, Intermediate, Senior, Open, etc.) with optional entry limits
- **Entries** — Group (scout pack), Crew (subset of group), or Individual entries
- **Results** — Place, time (m:ss.xx), points, DNF/DNS/DSQ per entry; auto-assigns places from times
- **Leaderboards** — Per-race class results + group points rollup; overall event standings
- **Groups** — Scout packs with crews and participants; individual/crew results roll up to group
- **Staff management** — Assign users as staff or volunteers per event
- **PWA** — Installable on mobile/desktop, offline fallback page, service worker caching

## Project Structure

```
app/
  main.py          # FastAPI app, startup, error handlers
  models.py        # SQLAlchemy models
  auth.py          # bcrypt password hashing, JWT tokens
  database.py      # SQLite connection (DATA_DIR env var)
  routers/
    auth.py        # Login, logout, register
    events.py      # Event CRUD + staff management
    races.py       # Race/activity CRUD + class management
    entries.py     # Entry management
    results.py     # Results entry + leaderboards
    groups.py      # Group/crew/participant management
    admin.py       # User management
  templates/       # Jinja2 templates (Tailwind CSS)
  static/          # manifest.json, sw.js, app.js, icons/
```

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `SECRET_KEY` | `change-me-in-production` | JWT signing key — **change in production** |
| `DATA_DIR` | `./data` | Directory for SQLite database |
| `PORT` | `8000` | HTTP port |

## Docker Volumes

SQLite database is stored in the `scout_data` Docker volume, persisted across restarts.
