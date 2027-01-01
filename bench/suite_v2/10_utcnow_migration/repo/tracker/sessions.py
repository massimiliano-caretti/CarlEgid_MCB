from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from tracker import clock


@dataclass
class Session:
    project: str
    started: datetime
    stopped: datetime | None = None

    @property
    def duration(self) -> timedelta:
        return (self.stopped or clock.now()) - self.started


class Tracker:
    def __init__(self) -> None:
        self.sessions: list[Session] = []

    def start(self, project: str, at: datetime | None = None) -> Session:
        if self.running():
            raise RuntimeError("a session is already running")
        session = Session(project, at or clock.now())
        self.sessions.append(session)
        return session

    def stop(self, at: datetime | None = None) -> Session:
        session = self.running()
        if session is None:
            raise RuntimeError("no session running")
        session.stopped = at or clock.now()
        return session

    def running(self) -> Session | None:
        return next((s for s in self.sessions if s.stopped is None), None)

    def total(self, project: str) -> timedelta:
        return sum((s.duration for s in self.sessions if s.project == project), timedelta())

    def import_epoch(self, project: str, start_ts: float, stop_ts: float) -> Session:
        session = Session(project, clock.from_epoch(start_ts), clock.from_epoch(stop_ts))
        self.sessions.append(session)
        return session
