from sqlalchemy import (
    Column, Integer, String, DateTime, ForeignKey, Text, Boolean, Float, Date
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, nullable=False, index=True)
    email = Column(String(100), unique=True, nullable=False)
    full_name = Column(String(100))
    password_hash = Column(String(200), nullable=False)
    # admin | organiser | event_manager | race_marshal
    role = Column(String(20), default="race_marshal", nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, server_default=func.now())
    # Access code for event_manager / race_marshal logins (XXX-XXX format)
    access_code = Column(String(20), unique=True, nullable=True, index=True)

    organised_events = relationship(
        "Event", back_populates="organiser", foreign_keys="Event.organiser_id"
    )
    event_assignments = relationship("EventAssignment", back_populates="user")
    recorded_results = relationship(
        "Result", back_populates="recorded_by_user", foreign_keys="Result.recorded_by"
    )


class Event(Base):
    __tablename__ = "events"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text)
    location = Column(String(200))
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    organiser_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # draft | published | active | completed | cancelled
    status = Column(String(20), default="draft", nullable=False)
    # Customisable event code (alphanumeric, max 25, unique) — used for login
    event_code = Column(String(25), unique=True, nullable=True, index=True)
    # Whether groups can self-register via the /join flow
    group_self_registration_enabled = Column(Boolean, default=False)
    # Whether the event uses a defined slot structure for scheduling
    structure_enabled = Column(Boolean, default=False)
    # Whether groups can choose their own access code during self-registration
    allow_custom_group_codes = Column(Boolean, default=False)
    created_at = Column(DateTime, server_default=func.now())

    organiser = relationship(
        "User", back_populates="organised_events", foreign_keys=[organiser_id]
    )
    races = relationship("Race", back_populates="event", cascade="all, delete-orphan")
    assignments = relationship(
        "EventAssignment", back_populates="event", cascade="all, delete-orphan"
    )
    groups = relationship("Group", back_populates="event", cascade="all, delete-orphan")
    slots = relationship(
        "EventSlot", back_populates="event", cascade="all, delete-orphan"
    )


class EventSlot(Base):
    """An organisational slot in the event schedule (day + slot number + optional label)."""
    __tablename__ = "event_slots"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    day = Column(Integer, nullable=False, default=1)       # Day 1, 2, 3 …
    slot_number = Column(Integer, nullable=False)          # Slot 1, 2, 3 within day
    slot_name = Column(String(100), nullable=True)         # Optional label, e.g. "Morning Sprint"
    estimated_start = Column(String(10), nullable=True)    # HH:MM
    location = Column(String(200), nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    event = relationship("Event", back_populates="slots")
    races = relationship("Race", back_populates="slot")

    @property
    def label(self) -> str:
        base = f"Day {self.day} · Slot {self.slot_number}"
        if self.slot_name:
            base += f" — {self.slot_name}"
        if self.estimated_start:
            base += f" ({self.estimated_start})"
        return base

    @property
    def short_label(self) -> str:
        if self.slot_name:
            return self.slot_name
        return f"D{self.day}S{self.slot_number}"


class EventAssignment(Base):
    __tablename__ = "event_assignments"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # event_manager | race_marshal
    assignment_role = Column(String(20), nullable=False)

    event = relationship("Event", back_populates="assignments")
    user = relationship("User", back_populates="event_assignments")


class Group(Base):
    __tablename__ = "groups"

    id = Column(Integer, primary_key=True, index=True)
    # Groups are event-scoped — created fresh for each event
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    name = Column(String(100), nullable=False)
    district = Column(String(100))
    region = Column(String(100))
    contact_name = Column(String(100))
    contact_email = Column(String(100))
    # XXX-XXX access code used by the group leader to log in
    group_access_code = Column(String(20), nullable=True, index=True)
    created_at = Column(DateTime, server_default=func.now())

    event = relationship("Event", back_populates="groups")
    crews = relationship("Crew", back_populates="group", cascade="all, delete-orphan")
    scouts = relationship("Scout", back_populates="group", cascade="all, delete-orphan")
    entries = relationship("Entry", back_populates="group", foreign_keys="Entry.group_id")
    # Loans where this group is lending a scout
    loans_out = relationship(
        "ScoutLoan", foreign_keys="[ScoutLoan.from_group_id]", back_populates="from_group"
    )
    # Loans where this group is borrowing a scout
    loans_in = relationship(
        "ScoutLoan", foreign_keys="[ScoutLoan.to_group_id]", back_populates="to_group"
    )


class Crew(Base):
    __tablename__ = "crews"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    description = Column(Text)
    created_at = Column(DateTime, server_default=func.now())

    group = relationship("Group", back_populates="crews")
    memberships = relationship("CrewMembership", back_populates="crew", cascade="all, delete-orphan")
    entries = relationship("Entry", back_populates="crew", foreign_keys="Entry.crew_id")


class Scout(Base):
    """A scout (participant) — belongs to a group for this event."""
    __tablename__ = "scouts"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(100), nullable=False)
    date_of_birth = Column(Date)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    bib_number = Column(String(20), nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    group = relationship("Group", back_populates="scouts")
    crew_memberships = relationship(
        "CrewMembership", back_populates="scout", cascade="all, delete-orphan"
    )
    entries = relationship(
        "Entry", back_populates="scout", foreign_keys="[Entry.scout_id]"
    )
    loans = relationship("ScoutLoan", back_populates="scout")

    @property
    def all_crews(self):
        return [m.crew for m in self.crew_memberships]

    @property
    def skipper_of(self):
        return [m.crew for m in self.crew_memberships if m.is_skipper]


class ScoutLoan(Base):
    """Loans a scout from one group to another within the same event."""
    __tablename__ = "scout_loans"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    scout_id = Column(Integer, ForeignKey("scouts.id"), nullable=False)
    from_group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    to_group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    # active | returned
    status = Column(String(20), default="active", nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    scout = relationship("Scout", back_populates="loans")
    from_group = relationship("Group", foreign_keys=[from_group_id], back_populates="loans_out")
    to_group = relationship("Group", foreign_keys=[to_group_id], back_populates="loans_in")
    event = relationship("Event")


class Race(Base):
    __tablename__ = "races"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    name = Column(String(200), nullable=False)
    description = Column(Text)
    race_date = Column(Date)
    race_time = Column(String(10))  # HH:MM
    # race | activity
    activity_type = Column(String(20), default="race", nullable=False)
    # scheduled | active | completed | cancelled
    status = Column(String(20), default="scheduled", nullable=False)
    sort_order = Column(Integer, default=0)
    started_at = Column(DateTime, nullable=True)
    # Slot assignment (when event structure is enabled)
    slot_id = Column(Integer, ForeignKey("event_slots.id"), nullable=True)
    # Physical location for this race (overrides slot location if set)
    location = Column(String(200), nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    event = relationship("Event", back_populates="races")
    classes = relationship(
        "RaceClass", back_populates="race", cascade="all, delete-orphan"
    )
    entries = relationship("Entry", back_populates="race")
    marshal_assignments = relationship(
        "RaceAssignment", back_populates="race", cascade="all, delete-orphan"
    )
    heats = relationship("Heat", back_populates="race", cascade="all, delete-orphan")
    slot = relationship("EventSlot", back_populates="races")

    @property
    def effective_location(self) -> str | None:
        if self.location:
            return self.location
        if self.slot and self.slot.location:
            return self.slot.location
        return None


class RaceClass(Base):
    __tablename__ = "race_classes"

    id = Column(Integer, primary_key=True, index=True)
    race_id = Column(Integer, ForeignKey("races.id"), nullable=False)
    name = Column(String(100), nullable=False)
    description = Column(Text)
    max_entries = Column(Integer)
    sort_order = Column(Integer, default=0)
    # individual | crew
    participation_type = Column(String(20), default="individual", nullable=False)
    class_date = Column(Date, nullable=True)
    class_time = Column(String(10), nullable=True)
    # Optional slot override (if different from the parent race's slot)
    slot_id = Column(Integer, ForeignKey("event_slots.id"), nullable=True)

    race = relationship("Race", back_populates="classes")
    slot = relationship("EventSlot")
    entries = relationship("Entry", back_populates="race_class")
    heats = relationship("Heat", back_populates="race_class", cascade="all, delete-orphan")


class Entry(Base):
    __tablename__ = "entries"

    id = Column(Integer, primary_key=True, index=True)
    race_id = Column(Integer, ForeignKey("races.id"), nullable=False)
    class_id = Column(Integer, ForeignKey("race_classes.id"), nullable=False)
    # group | crew | individual
    entry_type = Column(String(20), nullable=False)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=True)
    crew_id = Column(Integer, ForeignKey("crews.id"), nullable=True)
    scout_id = Column(Integer, ForeignKey("scouts.id"), nullable=True)
    bib_number = Column(String(20))
    heat_id = Column(Integer, ForeignKey("heats.id"), nullable=True)
    # registered | confirmed | scratched
    status = Column(String(20), default="registered", nullable=False)
    registered_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    # When locked, groups cannot edit their registration
    is_locked = Column(Boolean, default=False)
    created_at = Column(DateTime, server_default=func.now())

    race = relationship("Race", back_populates="entries")
    race_class = relationship("RaceClass", back_populates="entries")
    group = relationship("Group", back_populates="entries", foreign_keys=[group_id])
    crew = relationship("Crew", back_populates="entries", foreign_keys=[crew_id])
    scout = relationship("Scout", back_populates="entries", foreign_keys=[scout_id])
    heat = relationship("Heat", back_populates="entries")
    result = relationship("Result", back_populates="entry", uselist=False)

    @property
    def display_name(self) -> str:
        if self.entry_type == "individual" and self.scout:
            s = self.scout
            group_name = s.group.name if s.group else ""
            return f"{s.full_name} ({group_name})" if group_name else s.full_name
        if self.entry_type == "crew" and self.crew:
            return f"{self.crew.name} ({self.crew.group.name})"
        if self.entry_type == "group" and self.group:
            return self.group.name
        return "Unknown"

    @property
    def group_name(self) -> str:
        if self.entry_type == "individual" and self.scout and self.scout.group:
            return self.scout.group.name
        if self.entry_type == "crew" and self.crew and self.crew.group:
            return self.crew.group.name
        if self.entry_type == "group" and self.group:
            return self.group.name
        return "—"

    @property
    def resolved_group_id(self) -> int | None:
        if self.entry_type == "individual" and self.scout:
            return self.scout.group_id
        if self.entry_type == "crew" and self.crew:
            return self.crew.group_id
        return self.group_id


class Result(Base):
    __tablename__ = "results"

    id = Column(Integer, primary_key=True, index=True)
    entry_id = Column(Integer, ForeignKey("entries.id"), nullable=False, unique=True)
    place = Column(Integer)
    time_seconds = Column(Float)
    points = Column(Float)
    dnf = Column(Boolean, default=False)
    dns = Column(Boolean, default=False)
    dsq = Column(Boolean, default=False)
    notes = Column(Text)
    recorded_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    recorded_at = Column(DateTime, server_default=func.now())
    # Once marked final, only organisers can edit
    is_final = Column(Boolean, default=False)

    entry = relationship("Entry", back_populates="result")
    recorded_by_user = relationship(
        "User", back_populates="recorded_results", foreign_keys=[recorded_by]
    )

    @property
    def status_label(self) -> str:
        if self.dnf:
            return "DNF"
        if self.dns:
            return "DNS"
        if self.dsq:
            return "DSQ"
        if self.place:
            return f"#{self.place}"
        return "—"

    @property
    def time_display(self) -> str:
        if not self.time_seconds:
            return "—"
        mins = int(self.time_seconds // 60)
        secs = self.time_seconds % 60
        return f"{mins}:{secs:05.2f}"


class BroadcastMessage(Base):
    __tablename__ = "broadcast_messages"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    message = Column(Text, nullable=False)
    sent_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    target_role = Column(String(20), nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    event = relationship("Event")
    sender = relationship("User", foreign_keys=[sent_by])


class RaceAssignment(Base):
    """Pins a specific race_marshal to a specific race."""
    __tablename__ = "race_assignments"

    id = Column(Integer, primary_key=True, index=True)
    race_id = Column(Integer, ForeignKey("races.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    race = relationship("Race", back_populates="marshal_assignments")
    user = relationship("User")


class CrewMembership(Base):
    """A scout can belong to multiple crews, with optional skipper flag."""
    __tablename__ = "crew_memberships"

    id = Column(Integer, primary_key=True, index=True)
    crew_id = Column(Integer, ForeignKey("crews.id"), nullable=False)
    scout_id = Column(Integer, ForeignKey("scouts.id"), nullable=False)
    is_skipper = Column(Boolean, default=False)
    created_at = Column(DateTime, server_default=func.now())

    crew = relationship("Crew", back_populates="memberships")
    scout = relationship("Scout", back_populates="crew_memberships")


class Heat(Base):
    """A heat is a sub-division of a race class."""
    __tablename__ = "heats"

    id = Column(Integer, primary_key=True, index=True)
    race_id = Column(Integer, ForeignKey("races.id"), nullable=False)
    class_id = Column(Integer, ForeignKey("race_classes.id"), nullable=True)
    heat_number = Column(Integer, nullable=False, default=1)
    name = Column(String(100))
    # heat | quarter_final | semi_final | final
    round_type = Column(String(20), default="heat", nullable=False)
    status = Column(String(20), default="scheduled")
    started_at = Column(DateTime, nullable=True)
    # Scheduling — heat can override the class/race time and location
    heat_time = Column(String(10), nullable=True)   # HH:MM scheduled start
    location = Column(String(200), nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    race = relationship("Race", back_populates="heats")
    race_class = relationship("RaceClass", back_populates="heats")
    entries = relationship("Entry", back_populates="heat")
