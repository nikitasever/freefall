"""Executor: runs validated commands as OS input (live) or prints them (dry-run)."""
from __future__ import annotations

import asyncio
import sys
from copy import deepcopy
from dataclasses import dataclass, field

from ..clock import SessionClock
from ..commands import ELEMENT_VERBS, Command
from ..safety.killswitch import KillSwitch
from ..types import Frame
from .events import HeldState, OSEvent, plan_events, release_all
from .mapping import Mapping

INPUT_VERBS = {"move", "click", "double", "drag", "scroll", "type", "press", "hold", "release", "wait"}


@dataclass
class ExecResult:
    command: Command
    events: list[OSEvent] = field(default_factory=list)
    posted_t: float | None = None  # session time the last OS event was posted
    injected: bool = False
    error: str | None = None
    observed: dict | None = None  # e.g. {"open": "app"} for a successful open


class Executor:
    def __init__(self, backend, clock: SessionClock, killswitch: KillSwitch | None = None, live: bool = False):
        self.backend = backend
        self.clock = clock
        self.killswitch = killswitch or KillSwitch()
        self.live = live
        self.held = HeldState()

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult:
        res = ExecResult(cmd)
        if cmd.verb in ELEMENT_VERBS:
            return await self._element(cmd, frame)
        if cmd.verb == "open":
            return self._open(cmd)
        if cmd.verb not in INPUT_VERBS:
            res.posted_t = self.clock.now()
            return res
        try:
            mapping = Mapping.for_frame(frame) if frame is not None else None
            res.events = plan_events(cmd, mapping, deepcopy(self.held))
        except Exception as exc:
            res.error = str(exc)
            return res
        try:
            await self._post_events(res)
        except BaseException:
            self.release_all()
            raise
        if res.error:
            self.release_all()
        res.posted_t = self.clock.now()
        res.injected = self.live and res.error is None
        return res

    async def _element(self, cmd: Command, frame: Frame | None) -> ExecResult:
        """`press #N` / `focus #N` / `type #N "text"` on Windows.

        The macOS client re-reads the AX node and presses it through AX; here
        the brain has no UIA handle, so it takes the fallback the macOS client
        also uses when an element has no AX action: click the element's centre
        (`type #N` clicks, then types). `el_point` is not routed here: it is a
        show command and stays a no-op, as before.
        """
        res = ExecResult(cmd)
        element = cmd.args.get("element") or {}
        if sys.platform != "win32":
            res.error = "element commands need a client with an element table"
            return res
        if frame is None:
            res.error = "no frame to locate the element"
            return res
        try:
            x = float(element.get("x", 0))
            y = float(element.get("y", 0))
            w = float(element.get("w", 0))
            h = float(element.get("h", 0))
            inside = 0 <= x <= frame.width and 0 <= y <= frame.height and x + w <= frame.width and y + h <= frame.height
            if not inside:
                res.error = "element is outside the frame"
                return res
            mapping = Mapping.for_frame(frame)
            click = Command("click", {"x": round(x + w / 2), "y": round(y + h / 2)}, "click", 0)
            res.events = plan_events(click, mapping, deepcopy(self.held))
            if cmd.verb == "el_type":
                text = cmd.args.get("text", "")
                res.events += plan_events(Command("type", {"text": text}, "type", 0), None, deepcopy(self.held))
        except Exception as exc:
            res.error = str(exc)
            return res
        try:
            await self._post_events(res)
        except BaseException:
            self.release_all()
            raise
        if res.error:
            self.release_all()
        res.posted_t = self.clock.now()
        res.injected = self.live and res.error is None
        return res

    def _open(self, cmd: Command) -> ExecResult:
        """Open an app or folder. macOS leaves this to the app client; on
        Windows the brain resolves the name and launches it itself."""
        res = ExecResult(cmd)
        name = cmd.args["text"]
        if sys.platform != "win32":
            if self.live:
                res.error = "open needs the Freefall app client"
            return res
        from .open_win import ERROR_TEXT, OPEN_NOT_FOUND, execute_open, resolve_open

        if self.live:
            kind, code = execute_open(name, activate=True)
            if code:
                res.error = ERROR_TEXT.get(code, code)
            else:
                res.posted_t = self.clock.now()
                res.injected = True
                res.observed = {"open": kind}
        elif resolve_open(name) is None:
            res.error = ERROR_TEXT[OPEN_NOT_FOUND]
        return res

    async def _post_events(self, res: ExecResult) -> None:
        prev: OSEvent | None = None
        for ev in res.events:
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            if ev.kind == "sleep":
                await asyncio.sleep(ev.ms / 1000.0)
                continue
            if self.live and prev is not None and prev.kind == "mouse_move" and ev.kind == "mouse_down":
                await asyncio.sleep(0.015)  # let the target see hover before the press
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            self.backend.post(ev)
            if ev.kind == "key_down" and ev.key not in self.held.keys:
                self.held.keys.append(ev.key)
            elif ev.kind == "key_up" and ev.key in self.held.keys:
                self.held.keys.remove(ev.key)
            elif ev.kind == "mouse_down":
                self.held.button = ev.button
            elif ev.kind == "mouse_up":
                self.held.button = None
            prev = ev

    def release_all(self) -> list[OSEvent]:
        evs = release_all(self.held)
        for ev in evs:
            try:
                self.backend.post(ev)
            except Exception:
                pass
        return evs
