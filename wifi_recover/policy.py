"""Pure recovery decisions. No network, process or filesystem access here."""

from dataclasses import dataclass
from typing import Tuple

TICK = 15
GRACE = 45
RETRY = 45
BACKOFF = 120
RELOAD_AFTER = 120
COOLDOWN = 600
SCAN_AGE = 90
WINDOW = 300


@dataclass(frozen=True)
class Profile:
    uuid: str
    name: str
    priority: int
    last_used: int
    automatic: bool
    visible: bool


@dataclass(frozen=True)
class View:
    interface: str
    phase: str
    current: str = ""
    profiles: Tuple[Profile, ...] = ()
    scan_age: float = 0
    path: str = ""

    def best(self, automatic=True):
        candidates = [
            p
            for p in self.profiles
            if p.visible and (not automatic or (p.automatic and p.last_used > 0))
        ]
        if not candidates:
            return ""
        if automatic:
            return max(candidates, key=lambda p: (p.priority, p.last_used, p.uuid)).uuid
        return max(candidates, key=lambda p: (p.last_used, p.priority, p.uuid)).uuid

    def accepts(self, uuid, failures):
        if not uuid or self.best() != uuid:
            return False
        if self.phase == "auth":
            return failures > 0 and self.current == uuid
        return self.phase == "down" and self.current in ("", uuid)


@dataclass(frozen=True)
class Action:
    kind: str = "wait"
    uuid: str = ""


class Recovery:
    """One engine per station. Times are monotonic seconds within this boot."""

    def __init__(self):
        self.last_up = None
        self.last_scan = self.last_try = self.last_reset_check = -float("inf")
        self.online_since = None
        self.todesk_due = False
        self.clear_outage()

    def clear_outage(self):
        self.since = None
        self.target = ""
        self.tries = 0

    def evidence_since(self, now):
        start = self.since if self.since is not None else now
        return max(0, now - WINDOW, start - TICK, self.last_up or 0)

    def reloaded(self, now):
        self.todesk_due = True
        self.since = self.last_up = now
        self.tries = 0
        self.last_scan = self.last_try = -float("inf")

    def decide(self, view, now, failures=0, allow_reload=False, last_reload=-COOLDOWN):
        if view.phase == "online":
            if self.since is not None and now - self.since >= GRACE:
                self.todesk_due = True
            self.last_up = now
            self.clear_outage()
            if self.online_since is None:
                self.online_since = now
            if self.todesk_due and now - self.online_since >= TICK:
                self.todesk_due = False
                return Action("restored")
            return Action()

        self.online_since = None
        if view.phase not in ("busy", "auth", "down"):
            self.clear_outage()
            self.todesk_due = False
            self.last_up = now
            return Action()

        if self.since is None:
            self.since = now
        elapsed = now - self.since
        if view.phase == "busy" or elapsed < GRACE:
            return Action()

        target = view.best()
        if not target:
            if view.phase == "down" and view.scan_age >= 30 and now - self.last_scan >= RETRY:
                self.last_scan = now
                return Action("scan")
            return Action()

        if self.target != target:
            # A different AP may appear in range while we are waiting.
            if self.target:
                self.since = now
                self.last_up = now
                self.target, self.tries = target, 0
                return Action()
            self.target, self.tries = target, 0
        if not view.accepts(target, failures) or now - self.last_try < RETRY:
            return Action()
        if (
            allow_reload
            and elapsed >= RELOAD_AFTER
            and self.tries
            and failures >= 2
            and now - last_reload >= COOLDOWN
            and now - self.last_reset_check >= 60
        ):
            self.last_reset_check = now
            return Action("reload", target)
        if self.tries >= 2 and now - self.last_try < BACKOFF:
            return Action()
        return Action("connect", target)

    def attempted(self, now):
        self.last_try = now
        self.tries += 1
