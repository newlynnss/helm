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
    # admin | organiser | staff | volunteer | group_leader
    role = Column(String(20), default="volunteer", nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, server_default=func.now())
    # Simple access code for volunteers/group_leaders (no password needed)
    access_code = Column(String(20), unique=True, nullable=True, index=True)
    # For group_leader role: which group they represent
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=True)

    organised_events = relationship(
        "Event", back_populates="organiser", foreign_keys="Event.organiser_id"
    )
    event_assignments = relationship("EventAssignment", back_populates="user")
    recorded_results = relationship(
        "Result", back_populates="recorded_by_user", foreign_keys="Result.recorded_by"
    )
    group = relationship("Group", foreign_keys=[group_id])


class Group(Base):
    __tablename__ = "groups"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    district = Column(String(100))
    region = Column(String(100))
    contact_name = Column(String(100))
    contact_email = Column(String(100))
    created_at = Column(DateTime, server_default=func.now())

    crews = relationship("Crew", back_populates="group", cascade="all, delete-orphan")
    participants = relationship(
        "Participant", back_populates="group", cascade="all, delete-orphan"
    )
    entries = relationship("Entry", back_populates="group", foreign_keys="Entry.group_id")


class Crew(Base):
    __tablename__ = "crews"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    description = Column(Text)
    created_at = Column(DateTime, server_default=func.now())

    group = relationship("Group", back_populates="crews")
    participants = relationship("Participant", back_populates="crew")
    entries = relationship("Entry", back_populates="crew", foreign_keys="Entry.crew_id")


class Participant(Base):
    __tablename__ = "participants"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(100), nullable=False)
    email = Column(String(100))
    date_of_birth = Column(Date)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    crew_id = Column(Integer, ForeignKey("crews.id"), nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    group = relationship("Group", back_populates="participants")
    crew = relationship("Crew", back_populates="participants")
    entries = relationship(
        "Entry", back_populates="participant", foreign_keys="Entry.participant_id"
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
    registration_code = Column(String(20), unique=True, nullable=True, index=True)
    created_at = Column(DateTime, server_default=func.now())

    organiser = relationship(
        "User", back_populates="organised_events", foreign_keys=[organiser_id]
    )
    races = relationship("Race", back_populates="event", cascade="all, delete-orphan")
    assignments = relationship(
        "EventAssignment", back_populates="event", cascade="all, delete-orphan"
    )


class EventAssignment(Base):
    __tablename__ = "event_assignments"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # staff | volunteer
    assignment_role = Column(String(20), nullable=False)

    event = relationship("Event", back_populates="assignments")
    user = relationship("User", back_populates="event_assignments")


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
    created_at = Column(DateTime, server_default=func.now())

    event = relationship("Event", back_populates="races")
    classes = relationship(
        "RaceClass", back_populates="race", cascade="all, delete-orphan"
    )
    entries = relationship("Entry", back_populates="race")


class RaceClass(Base):
    __tablename__ = "race_classes"

    id = Column(Integer, primary_key=True, index=True)
    race_id = Column(Integer, ForeignKey("races.id"), nullable=False)
    name = Column(String(100), nullable=False)
    description = Column(Text)
    max_entries = Column(Integer)
    sort_order = Column(Integer, default=0)

    race = relationship("Race", back_populates="classes")
    entries = relationship("Entry", back_populates="race_class")


class Entry(Base):
    __tablename__ = "entries"

    id = Column(Integer, primary_key=True, index=True)
    race_id = Column(Integer, ForeignKey("races.id"), nullable=False)
    class_id = Column(Integer, ForeignKey("race_classes.id"), nullable=False)
    # group | crew | individual
    entry_type = Column(String(20), nullable=False)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=True)
    crew_id = Column(Integer, ForeignKey("crews.id"), nullable=True)
    participant_id = Column(Integer, ForeignKey("participants.id"), nullable=True)
    bib_number = Column(String(20))
    # registered | confirmed | scratched
    status = Column(String(20), default="registered", nullable=False)
    registered_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    race = relationship("Race", back_populates="entries")
    race_class = relationship("RaceClass", back_populates="entries")
    group = relationship("Group", back_populates="entries", foreign_keys=[group_id])
    crew = relationship("Crew", back_populates="entries", foreign_keys=[crew_id])
    participant = relationship(
        "Participant", back_populates="entries", foreign_keys=[participant_id]
    )
    result = relationship("Result", back_populates="entry", uselist=False)

    @property
    def display_name(self) -> str:
        if self.entry_type == "individual" and self.participant:
            p = self.participant
            suffix = f" ({p.crew.name if p.crew else p.group.name})" if p.group else ""
            return p.full_name + suffix
        if self.entry_type == "crew" and self.crew:
            return f"{self.crew.name} ({self.crew.group.name})"
        if self.entry_type == "group" and self.group:
            return self.group.name
        return "Unknown"

    @property
    def group_name(self) -> str:
        if self.entry_type == "individual" and self.participant and self.participant.group:
            return self.participant.group.name
        if self.entry_type == "crew" and self.crew and self.crew.group:
            return self.crew.group.name
        if self.entry_type == "group" and self.group:
            return self.group.name
        return "—"

    @property
    def resolved_group_id(self) -> int | None:
        if self.entry_type == "individual" and self.participant:
            return self.participant.group_id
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
    created_at = Column(DateTime, server_default=func.now())

    event = relationship("Event")
    sender = relationship("User", foreign_keys=[sent_by])
