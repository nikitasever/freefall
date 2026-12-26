"""One app, one task store and at most one acting turn at a time."""

import asyncio
import json
import math
import re
import struct
import sys
import time
import uuid
from contextlib import AsyncExitStack
from dataclasses import asdict
from io import BytesIO
from typing import Callable

from PIL import Image

from .. import instant, paint
from ..redact import redact
from ..audio.stt import make_stt
from ..brain import BrainConfig
from ..commands import PIXELS
from ..capture.ring import FrameRing
from ..clock import SessionClock
from ..decide import Question, get_decider
from ..providers import get_provider
from ..tasks import TaskStore
from ..elements import ElementStore
from ..types import Frame
from .dispatch import DryRunOnly, SessionBrain, WireGate, WireSink, scripted

HEADER = struct.Struct(">BdI")
MODES = {"dry-run", "background", "drive", "guide"}
GUIDE_HISTORY = 6  # earlier question/answer pairs a Guide follow-up sees


class NoModel:
    """The planner stand-in for instant commands: they never call a model."""

    name = "instant"
    coordinate_space = PIXELS
    timing = None

    def stream(self, *args, **kwargs):
        raise RuntimeError("instant commands never call a model")


def _point(value):
    """A client-sent {x, y} in global points, or None."""
    if not isinstance(value, dict):
        return None
    x, y = value.get("x"), value.get("y")
    if type(x) not in (int, float) or type(y) not in (int, float) or not (math.isfinite(x) and math.isfinite(y)):
        return None
    return {"x": float(x), "y": float(y)}


def summarize_timings(timings) -> dict[str, int | float | None]:
    """Compute privacy-safe latency metrics from ActionTiming records (no prompts or titles)."""
    first_action_ms = None
    verify_total = 0.0
    has_verify = False
    errors_count = 0
    for item in timings or ():
        start = item.frame_t if getattr(item, "frame_t", None) is not None else getattr(item, "request_t", None)
        dispatched = getattr(item, "dispatched_t", None)
        if first_action_ms is None and start is not None and dispatched is not None:
            first_action_ms = round(max(0.0, (dispatched - start) * 1000.0), 1)
        feedback = getattr(item, "feedback_t", None)
        if dispatched is not None and feedback is not None:
            verify_total += max(0.0, (feedback - dispatched) * 1000.0)
            has_verify = True
        if getattr(item, "extra", None) and item.extra.get("error"):
            errors_count += 1
    return {
        "first_action_ms": first_action_ms,
        "verify_ms": round(verify_total, 1) if has_verify else None,
        "errors_count": errors_count,
    }


class Session:
    def __init__(self, cfg, ws=None, target_app: str | None = None, capture_mode: str | None = None):
        self.ws = ws
        self.local = ws is None
        self.cfg = cfg
        self.id = "s_" + uuid.uuid4().hex
        self.clock = SessionClock()
        self.ring = FrameRing(cfg.ring_size)
        self.tasks = TaskStore()
        self.mode = "dry-run"
        self.modes = {"dry-run"}
        self.consent = False
        self.serial = 0
        self.pending = {}
        self.audio = bytearray()
        self.job = None
        self.active_brain = None
        self.pending_paint={}
        self.file_jobs={}
        self.last_deck=None
        self.tokens41={}
        self.journals41={}
        self.disconnect41=False
        self.file_slots=asyncio.Semaphore(4)
        self.file_running=set()
        from ..act.window_group import Group
        self.window_group = Group(self)
        self.tts_job = None
        self.current = None
        self.stopping = False
        self.stopped = set()
        self._published_terminal = set()
        self.state = {}
        self.held = set()
        self.status = "Listening"
        self.fresh_after = None
        self.capture = None
        self.transcription = None
        self.display = 0
        self.live = None
        # Set from session.create (or the server's --target-app): the app the
        # session aims capture and input at, if any.
        self.target_app = target_app if isinstance(target_app, str) and target_app.strip() else None
        # What the client's frames show: "screen" (the whole display, the
        # default) or "app" (Private mode: only target_app's window). macOS
        # masks everything outside it; Windows crops to its rectangle, so an
        # overlapping window is still inside the frame. The pointer lane needs
        # "app": it never sees the whole display.
        self.capture_mode = capture_mode or ("app" if self.target_app else "screen")
        self.confirmations = getattr(cfg, "confirmations", True)
        self.last_error = None
        self.capabilities = set()
        self.acted = []  # (t, verb, line) for every acknowledged mutating command
        self.media_seq = 0
        self.frame_guard = None  # optional per-frame privacy check (privacy.FrameGuard)
        self.ax_windows = []  # target window rects from the last ax.result, frame px
        self.ax_frame = None  # [w, h] of the frame those rects belong to
        self.elements = ElementStore()  # accessibility element tables (ax.elements)
        self.guide_history = []  # Guide mode: (question, what was said and shown), oldest first
        self.guard_refresh = None
        self.guard_stopped = False
        self.displays = {}  # display id -> session.create display info (origin, size in points)
        self.last_scroll = None  # (brain clock, dx, dy) of the last scroll that ran: "again"
        self.request_pointer = None  # {x, y} global points sent with the current request
        self.telemetry = None  # also set by the bench for planner runs
        from ..live.fence import FrameFence, SteeringState
        self.steering = SteeringState()
        self.fence = FrameFence()
        self.store = None
        if getattr(cfg, "log_sessions", False):
            from ..telemetry import Telemetry
            from ..session_store import SessionStore

            self.telemetry = Telemetry(cfg.runs_dir, self.clock, session_id=self.id)
            try:
                self.store = SessionStore(cfg.runs_dir / "freefall_state.sqlite3")
                self.store.start_session(self.id, mode=self.mode, provider=getattr(cfg, "provider", ""))
            except Exception:
                self.store = None

    async def emit(self, kind, **data):
        if kind == "live.transcript" and data.get("final") and self.store is not None:
            try:
                self.store.append_history(self.id, str(data.get("role") or ""), str(data.get("text") or ""))
            except Exception:
                pass
        if self.ws is not None:
            await self.ws.send(
                json.dumps(
                    dict(
                        type=kind,
                        id="evt_" + uuid.uuid4().hex,
                        session=self.id,
                        ts=self.clock.now(),
                        data=data,
                    ),
                    allow_nan=False,
                )
            )

    async def emit_media(self, kind, payload):
        """Binary frame to the client (kind 3 = agent voice, PCM16 24 kHz)."""
        if self.ws is not None and payload:
            self.media_seq += 1
            await self.ws.send(HEADER.pack(kind, self.clock.now(), self.media_seq) + payload)

    def start_tts(self, text: str) -> None:
        """Synthesize and stream neural TTS (`VoiceOut` 24 kHz PCM) for `say`."""
        if self.isolated_background or self.ws is None or "voice.out" not in self.capabilities or not (text or "").strip():
            return
        if self.tts_job is not None and not self.tts_job.done():
            self.tts_job.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.tts_job = loop.create_task(self._speak_tts(text))

    async def _speak_tts(self, text: str) -> None:
        from ..audio.tts import get_tts

        try:
            tts = get_tts(getattr(self.cfg, "tts", "auto"), self.cfg)
            if tts is None:
                return
            pcm = await tts.synthesize(text)
            if not pcm or self.stopping:
                return
            chunk_bytes = 9600  # 200 ms of 24 kHz mono PCM16LE
            for offset in range(0, len(pcm), chunk_bytes):
                if self.stopping:
                    return
                await self.emit_media(3, pcm[offset : offset + chunk_bytes])
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.last_error = f"tts: {type(exc).__name__}: {exc}"[:300]

    async def label(self, value):
        if value in ("Paused", "Listening"):
            self.held.clear()
        if value != self.status:
            self.status = value
            await self.emit("computer.label.updated", label=value)

    async def request(self, key, kind, timeout, **data):
        future = self.pending[key] = asyncio.get_running_loop().create_future()
        try:
            await self.emit(kind, **data)
            return await asyncio.wait_for(future, timeout)
        except TimeoutError:
            return None
        finally:
            self.pending.pop(key, None)

    def resolve(self, key, value):
        future = self.pending.get(key)
        if future and not future.done():
            future.set_result(value)

    def validate_mode(self, mode):
        if mode not in MODES or mode not in self.modes:
            raise ValueError("mode unavailable on this client")
        if mode == "drive" and not self.consent:
            raise ValueError("drive requires explicit app consent")

    def scripted_ok(self, mode):
        """May a scripted model (fake:) send input in `mode`? Dry-run and
        Guide always (Guide never sends input). Otherwise only background
        mode for a client that limits capture and input to one declared app
        (`target_app`, e.g. FixtureApp in tests and benches): events then go
        to that app's pid and nowhere else."""
        return mode in ("dry-run", "guide") or (mode == "background" and bool(self.target_app) and not self.local)

    async def create(self, data):
        modes = data.get("modes", [])
        displays = data.get("displays", [])
        if not isinstance(modes, list) or not isinstance(displays, list):
            raise ValueError("invalid session capabilities")
        if displays and (type(displays[0]["id"]) is not int or not 0 <= displays[0]["id"] <= 0xFFFFFFFF):
            raise ValueError("invalid display")
        self.modes = MODES.intersection(modes) | {"dry-run"}
        self.consent = data.get("drive_consent") is True
        self.mode = data.get("mode", "dry-run")
        self.validate_mode(self.mode)
        if data.get("displays"):
            self.display = data["displays"][0]["id"]
        self.displays = {
            d["id"]: d for d in displays if isinstance(d, dict) and type(d.get("id")) is int
        }
        self.capabilities = {c for c in data.get("capabilities", []) if isinstance(c, str)}
        target = data.get("target_app")
        if target is not None and not (isinstance(target, str) and len(target) <= 256 and target.isprintable()):
            raise ValueError("invalid target_app")
        self.target_app = target if isinstance(target, str) and target.strip() else None
        capture = data.get("capture")
        if capture is not None and capture not in ("screen", "app"):
            raise ValueError("invalid capture")
        # Clients from before capture modes limited capture to the target app.
        # ("app" without a target app: the client captures nothing.)
        self.capture_mode = capture or ("app" if self.target_app else "screen")
        if data.get("confirmations") is False:
            self.confirmations = False
        await self.emit(
            "session.created",
            session=self.id,
            brain="freefall/0.2",
            provider=self.cfg.provider,
            decider=self.cfg.decider,
        )
        await self.emit("computer.label.updated", label=self.status)

    def media(self, msg):
        kind, ts, seq = HEADER.unpack_from(msg)
        if not math.isfinite(ts) or ts < 0:
            raise ValueError('invalid timestamp')
        payload = msg[HEADER.size :]
        if kind == 2 and self.live is not None:
            if len(payload) % 2:
                raise ValueError("invalid PCM16")
            self.live.feed_audio(payload)
            return
        if kind == 2:
            if len(payload) % 2 or len(self.audio) + len(payload) > 24000 * 2 * 120:
                self.audio.clear()
                raise ValueError("invalid or oversized PCM16")
            self.audio.extend(payload)
            return
        if kind != 1 or (self.ring.newest() and seq <= self.ring.seq):
            raise ValueError("invalid frame kind or sequence")
        try:
            image = Image.open(BytesIO(payload), formats=["JPEG"])
        except Image.DecompressionBombError as exc:
            raise ValueError("frame too large") from exc
        with image as im:
            if im.width * im.height > 16000000:
                raise ValueError("frame too large")
            im.load()
            w, h = im.size
        if self.frame_guard is not None and not self.frame_guard(payload):
            # Dropped before the ring, so no model ever sees it. A tripped
            # guard ends Live and any task at once; a frame of a new size
            # (the capture region changed) needs fresh window rects.
            g = self.frame_guard
            work = None
            if g.tripped and not self.guard_stopped:
                self.guard_stopped = True
                work = self.stop_for_guard()
            elif not g.tripped and g.unknown and (self.guard_refresh is None or self.guard_refresh.done()):
                work = self.refresh_guard()
            if work is not None:
                try:
                    self.guard_refresh = asyncio.get_running_loop().create_task(work)
                except RuntimeError:
                    work.close()  # no event loop (unit tests)
            return
        prev = self.ring.newest()
        self.ring.push(
            Frame(
                payload,
                w,
                h,
                self.clock.now(),
                changed=not prev or prev.jpeg != payload,
                meta={"client_ts": ts, "display": self.display},
            ),
            seq=seq,
        )

    def guard_tripped(self):
        return self.frame_guard is not None and bool(self.frame_guard.tripped)

    async def listen(self, pcm):
        try:
            text = await make_stt(self.cfg.stt, self.cfg).transcribe(pcm, 24000)
            heard = text.strip()
            if not heard or self.guard_tripped():
                # Nothing can run: report it and close the request. Without
                # this the client waits for a task that never starts and only
                # gives up when its own time limit expires.
                await self.reject_request(
                    "audio" if not heard else "safety",
                    (
                        "I could not hear anything. Say the task again and speak closer to the microphone."
                        if not heard
                        else "The safety checker stopped this request; nothing was run."
                    ),
                    title=heard or "(nothing was heard)",
                )
                return
            await self.start(heard)
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"[:300]  # local only, for logs and benches
            await self.emit(
                "error", code="audio", message="Cannot transcribe or start task"
            )

    async def reject_request(self, code, message, title):
        """End a request that cannot become a task.

        A client ends its run when the task it started reaches `done` or
        `stopped`, so a refused request has to close one: it is recorded as a
        stopped task with the reason in the notes, exactly like a task that the
        safety gate refused mid-run.
        """
        await self.emit("error", code=code, message=message)
        t = self.tasks.add(title, activate=True)
        self.tasks.note(message, t.id)
        self.stopped.add(t.id)
        self.tasks.done(t.id)
        self.active_brain = None
        self.current = None
        await self.publish_tasks()
        await self.label("Listening")

    async def receive(self, msg):
        if isinstance(msg, bytes):
            self.media(msg)
            return
        event = json.loads(msg)
        d = event["data"]
        if not isinstance(d, dict):
            raise ValueError("invalid event data")
        match event["type"]:
            case "media.frame.meta":
                if type(d["seq"]) is not int or ("display" in d and (
                    type(d["display"]) is not int or not 0 <= d["display"] <= 0xFFFFFFFF
                )):
                    raise ValueError("invalid frame metadata")
                for f in self.ring.latest(self.cfg.ring_size):
                    if f.seq == d["seq"]:
                        f.meta.update(
                            {
                                k: d[k]
                                for k in ("display", "scale", "changed_rect", "region", "windows")
                                if k in d
                            }
                        )
            case "input.audio.end":
                if (
                    not self.audio
                    or self.transcription
                    and not self.transcription.done()
                ):
                    raise ValueError("missing audio or busy")
                # Where a spoken "click" lands: the pointer when the talk keys
                # were released (instant commands).
                pointer = _point(d.get("pointer"))
                if not self.job or self.job.done():
                    self.request_pointer=pointer
                self.transcription = asyncio.create_task(self.listen(bytes(self.audio)))
                self.audio.clear()
            case "input.text.append":
                pointer = _point(d.get("pointer"))
                if not self.job or self.job.done():
                    self.request_pointer=pointer
                if self.live is not None:
                    text = d["text"]
                    if not isinstance(text, str) or not text.strip() or self.guard_tripped():
                        raise ValueError("invalid Live input")
                    await self.live.send_text(text)
                else:
                    from ..reliable41 import control
                    if not await control(self,d["text"]):
                        await self.start(d["text"])
            case "client.state":
                held = d.get("held", [])
                if not isinstance(held, list) or not all(isinstance(k, str) for k in held):
                    raise ValueError("invalid held keys")
                self.state.update(d)
                if "drive_consent" in d:
                    self.consent = d["drive_consent"] is True
                    if not self.consent and self.mode == "drive":
                        await self.stop()
                        self.mode = "dry-run"
            case "computer.command.results":
                for r in d["results"]:
                    if r["cmd_id"] == getattr(self, "cmd_id", None):
                        self.resolve(r["cmd_id"], r)
            case "confirm.reply":
                if d["confirm_id"] != getattr(self, "cmd_id", None):
                    self.resolve(d["confirm_id"], d["approved"] is True)
            case "computer.input.nack":
                scope = d.get("scope")
                reason = str(d.get("reason") or "")[:64]
                if scope not in ("escape", "permission", "user-input", "quiet-period"):
                    scope = "unknown"
                print(f"[nack] session={self.id} scope={scope}" + (f" reason={reason}" if reason else ""),
                      file=sys.stderr, flush=True)
                if scope == "quiet-period":
                    # Soft conflict: user briefly moved mouse / typed / clicked inside the quiet window.
                    # Reject only the conflicting command and advance steering revision without tearing down Live.
                    self.steering.soft_nacks += 1
                    self.steering.bump(reason or "quiet_period")
                    await self.emit("live.activity", who="user", active=True, reason=reason or "quiet-period")
                else:
                    await self.stop()
                    if scope == "escape":
                        await self.live_stop()  # Esc twice ends the live session too
            case "live.start":
                try:
                    await self.live_start(d.get("provider"))
                except ValueError:
                    # live.state already emitted with the redacted root cause; do not
                    # emit a second misleading "Invalid event or busy session" error.
                    pass
            case "live.stop":
                await self.live_stop()
            case "ax.result":
                self.resolve(d["query_id"], d)
            case "ax.elements":
                # Only from a client bound to one target app: its tables hold
                # that app's elements and nothing else (PROTOCOL.md).
                if not self.target_app or self.local:
                    raise ValueError("element tables need a client with a target app")
                self.elements.receive(d)
            case "task.activate" | "task.dismiss" | "task.finish":
                key = int(d["task_id"])
                if not self.tasks.get(key):
                    raise ValueError("unknown task")
                if key in self.window_group.jobs:
                    if event["type"] != "task.activate":
                        await self.window_group.cancel(key)
                    return
                if key in self.pending_paint:
                    if event["type"]!="task.activate":
                        self.pending_paint.pop(key)
                        self.stopped.add(key)
                        self.tasks.done(key)
                        await self.publish_tasks()
                    return
                if key in self.file_jobs:
                    if event["type"]=="task.activate":
                        return
                    await self.cancel_file(key)
                    await self.publish_tasks()
                    return
                if self.current == key or (
                    event["type"] == "task.activate"
                    and self.job
                    and not self.job.done()
                ):
                    # Explicit finish publishes one final result, not stopped followed by done.
                    await self.stop(notify=event["type"] != "task.finish")
                if event["type"] == "task.activate":
                    await self.start(self.tasks.get(key).title, key=key)
                else:
                    self.tasks.done(key)
                    if event["type"] == "task.dismiss":
                        self.stopped.add(key)
                    else:
                        self.stopped.discard(key)
                    await self.publish_tasks()
            case _:
                raise ValueError("unknown event")

    def describe(self, t):
        if t is None:
            raise ValueError("unknown task")
        return dict(
            task_id=t.id,
            title=t.title,
            state="stopped" if t.id in self.stopped else "active" if t.id in self.file_running or t.id in self.window_group.jobs else "queued" if t.id in self.file_jobs else t.status,
            notes=self.tasks.notes(t.id),
        )

    async def publish_tasks(self):
        for t in self.tasks.list():
            data = self.describe(t)
            # Old terminal events must not finish a later command in the Windows panel.
            # Live queue clients require a complete snapshot, including cancelled entries.
            if self.live is None and data["state"] in ("done", "stopped"):
                if t.id in self._published_terminal:
                    continue
                self._published_terminal.add(t.id)
            else:
                self._published_terminal.discard(t.id)
            pending = getattr(self.live, "pending_jobs", {})
            if t.id in pending:
                data.update(queue_position=list(pending).index(t.id) + 1, queue_paused=self.live.queue_paused)
            await self.emit("task.updated", **data)

    @property
    def private_capture(self):
        """Frames show only the target app's windows (Private mode)."""
        return bool(self.target_app) and self.capture_mode == "app" and not self.local

    def pointer(self):
        """The pointer lane, only for a remote client capturing one target app
        (Private mode). Screen capture and local sessions never get one.
        """
        if not self.cfg.pointer or not self.private_capture:
            return None
        from ..point import get_pointer

        return get_pointer(self.cfg.pointer, self.cfg)

    @property
    def isolated_background(self):
        return bool(self.mode == "background" and self.private_capture and not self.local
                    and re.fullmatch(r"[0-9]+@[0-9]+", self.target_app or ""))

    def _elements_available(self) -> bool:
        """Tables need a target app; a local session also needs app capture."""
        return bool(self.target_app) and (self.capture_mode == "app" or not self.local)

    def _refresh_uia_table(self, frame):
        """Read the target app's UIA tree into the element table (Windows).

        A table sent by the client always wins; this one fills the gap when the
        client captures an app but sends no elements (the native Windows client
        does not implement UIA yet). Returns the table now in effect."""
        if not self.target_app or self.capture_mode != "app":
            return None
        latest = self.elements.latest
        if self.isolated_background:
            # Only the bound native client may enumerate this process.
            return latest if latest and latest.source == "client" and latest.fits(frame.width, frame.height) else None
        if latest is not None and latest.source == "client" and latest.fits(frame.width, frame.height):
            return latest
        try:
            from ..act import uia
            from ..elements import parse_table

            payload = uia.table_payload(self.target_app, frame)
            if payload is None:
                return None
            table = parse_table(payload, source="uia")
        except Exception:
            return None
        self.elements.put(table)
        return table

    def brain(self, provider=None, decider=None, planning=False, model=None):
        """planning=True: the provider writes the lines (a task), not the owner (`act`).
        model: a provider object to use instead of building one (instant commands)."""
        cfg = self.cfg
        if model is None:
            decision = get_decider(decider or cfg.decider, cfg)
        else:
            try:
                decision = get_decider(decider or cfg.decider, cfg)
            except Exception:
                decision = None  # no key yet: the gate's offline checker answers
        sink = WireSink(self, scripted=planning and scripted(provider or cfg.provider))
        sink.planner_pixels = planning
        sink.held.keys = list(self.state.get("held", []))
        guide = self.mode == "guide"
        frame = self.ring.newest()
        refresh = self._refresh_uia_table if frame is not None else None
        b = SessionBrain(
            provider=model or get_provider(provider or cfg.provider, cfg),
            decider=decision,
            ring=self.ring,
            executor=sink,
            clock=self.clock,
            tasks=self.tasks,
            gate=WireGate(self, decision),
            printer=lambda _: None,
            pointer=None if guide or self.isolated_background else self.pointer(),  # the pointer lane clicks: never in Guide
            elements=self.elements if self._elements_available() else None,
            elements_refresh=refresh,
            telemetry=self.telemetry,
            config=BrainConfig(
                dry_run=self.mode == "dry-run",
                max_turns=cfg.max_turns,
                max_seconds=cfg.max_seconds,
                max_tokens=cfg.max_tokens,
                frames_per_turn=cfg.frames_per_turn,
                app_response_timeout_s=cfg.app_response_timeout_s,
                coordinate_space=cfg.coordinate_space,
                guide=guide,
                background=self.mode == "background",
                isolated=self.isolated_background,
            ),
        )
        state_hint = {k: v for k, v in self.state.items() if k != "drive_consent"}
        if state_hint:
            b.hints.append("Client state (untrusted): " + json.dumps(state_hint)[:1024])
        if guide and self.guide_history:
            b.hints.append("Earlier in this conversation (oldest first):\n" + "\n".join(
                f"- User asked: {q!r}; you answered: {a}" for q, a in self.guide_history[-GUIDE_HISTORY:]
            ))
        return b

    def idle(self):
        if self.stopping or self.job and not self.job.done():
            raise ValueError("busy, stop the active task first")

    async def start(self, text, mode=None, provider=None, decider=None, key=None, *, prepared=None, queued=False):
        if self.stopping or not isinstance(text,str) or not text.strip():
            raise ValueError("empty task")
        self.validate_mode(mode or self.mode)
        if sys.platform == "win32" and (mode or self.mode) == "drive" and not self.target_app and not self.local:
            from ..act.window_group import group_request
            choice = group_request(text)
            if choice:
                try:
                    ok, note = await self.window_group.handle(choice)
                except (OSError, ValueError) as exc:
                    ok, note = False, f"Не удалось проверить окна ({type(exc).__name__})"
                if ok:
                    await self.emit("say", text=note)
                else:
                    await self.emit("error", code="windows", message=note)
                if not self.window_group.jobs:
                    await self.label("Listening")
                return {"ok": ok, "message": note}
        from .. import file36
        if (sys.platform=="win32" and (mode or self.mode)=="drive" and not self.target_app
                and not self.local and not self.isolated_background and file36.classify(text)
                and not scripted(provider or self.cfg.provider)):
            if len(self.file_jobs)>=32 or key in self.file_jobs:
                raise ValueError("File queue full or duplicate")
            from ..reliable41 import enqueue
            t=enqueue(self,text,provider or self.cfg.provider,key)
            await self.publish_tasks()
            return self.describe(t)
        if (key is None and self.job and not self.job.done() and sys.platform=="win32"
                and self.mode=="drive" and not self.local and not self.target_app
                and not provider and paint.requested(text)
                and re.search(r"\b(?:новом|новый|new) (?:paint|пейнт)\b",text,re.I)):
            if len(self.pending_paint)>=12:
                raise ValueError("Drawing queue full")
            t=self.tasks.add(text)
            self.pending_paint[t.id]=text
            self.job.add_done_callback(self.next_paint)
            await self.publish_tasks()
            return self.describe(t)
        self.idle()
        # Instant commands ("scroll down", "next tab", ...) run without a model.
        # A task re-activated from the list or sent to a named provider is
        # always planned by the model.
        if (key is None or queued) and provider is None and not self.isolated_background:
            if (sys.platform == "win32" and (mode or self.mode) in ("drive", "dry-run")
                    and not self.target_app and not self.local and not scripted(self.cfg.provider)):
                from .. import blender_bridge
                if blender_bridge.parse_blender_command(text) is not None:
                    t = self.tasks.activate(key) if key else self.tasks.add(text, activate=True)
                    self.stopped.discard(t.id)
                    self.current = t.id
                    self.job = asyncio.create_task(self.run_blender(t, mode or self.mode))
                    return self.describe(t)
            if (sys.platform == "win32" and (mode or self.mode) in ("drive", "dry-run")
                    and not self.target_app and (prepared is not None or paint.requested(text))):
                return self.start_instant(text, instant.Intent("drawing"), mode, decider, key, prepared)
            if sys.platform == "win32" and not self.target_app and (mode or self.mode) in ("drive", "dry-run"):
                from ..act.window_grid import clarify_if_vague, parse_grid_command, tile_windows
                clarify_q = clarify_if_vague(text)
                if clarify_q is not None:
                    t = self.tasks.activate(key) if key else self.tasks.add(text, activate=True)
                    self.tasks.note(clarify_q, t.id)
                    finished = self.tasks.done(t.id)
                    self.current = None
                    await self.emit("say", text=clarify_q)
                    await self.publish_tasks()
                    await self.label("Listening")
                    return self.describe(finished)
                grid_cmd = parse_grid_command(text)
                if grid_cmd is not None and not self.local and (mode or self.mode) == "drive":
                    from ..live import intent36
                    comp = intent36.route(text)
                    if comp and comp[0] == "compound":
                        t = self.tasks.activate(key) if key else self.tasks.add(text, activate=True)
                        self.stopped.discard(t.id)
                        self.current = t.id
                        self.job = asyncio.create_task(self.run_compound(t, comp[1]))
                        return self.describe(t)
                if grid_cmd is not None:
                    if self.window_group.jobs:
                        raise ValueError("Сначала остановите прокрутку окон.")
                    t = self.tasks.activate(key) if key else self.tasks.add(text, activate=True)
                    self.window_group.windows = ()
                    res = tile_windows(
                        grid_cmd.spec,
                        dry_run=(mode or self.mode) != "drive",
                        exclude=grid_cmd.exclude_apps,
                        minimize_excluded=grid_cmd.minimize_excluded,
                    )
                    self.window_group.bind(res)
                    complete = res["ok"] and res["placed"] == res["requested"]
                    verb = "Предпросмотр сетки" if res["dry_run"] else "Разложил окна"
                    if not complete:
                        self.stopped.add(t.id)
                        verb = "Недостаточно окон" if res["dry_run"] else "Раскладка не подтверждена"
                    ex_note = ""
                    if grid_cmd.exclude_label and complete and not res["dry_run"]:
                        ex_note = f"Убрал {grid_cmd.exclude_label} · " if grid_cmd.minimize_excluded else f"Без {grid_cmd.exclude_label} · "
                    msg = f"{ex_note}{verb} {res['grid']}: {res['placed']}/{res['requested']} за {res['elapsed_ms']} мс."
                    prefix = "[simulation] " if complete and res["dry_run"] else ""
                    self.tasks.note(prefix + msg, t.id)
                    finished = self.tasks.done(t.id)
                    self.current = None
                    await self.emit("say", text=msg)
                    await self.publish_tasks()
                    await self.label("Listening")
                    return self.describe(finished)
            intent = instant.match(text, last_scroll=self.last_scroll, now=self.clock.now())
            if sys.platform=="win32" and (mode or self.mode)=="drive" and not self.local and not self.target_app:
                from ..live import intent36
                route=intent36.route(text)
                if route and route[0]=="compound":
                    t = self.tasks.activate(key) if key else self.tasks.add(text, activate=True)
                    self.stopped.discard(t.id)
                    self.current = t.id
                    self.job = asyncio.create_task(self.run_compound(t, route[1]))
                    return self.describe(t)
                if route and route[0]=="scroll":
                    intent=instant.Intent("scroll",dy=-route[1]*instant.NOTCH_PX)
                elif route and route[0]=="open":
                    intent=instant.Intent("open",text=route[1])
            if intent is not None:
                return self.start_instant(text, intent, mode, decider, key)
        # A scripted planner (fake:demo and friends) replays fixed clicks and
        # keys without looking at the screen: never let them reach a real app.
        if scripted(provider or self.cfg.provider) and not self.scripted_ok(mode or self.mode):
            raise DryRunOnly()
        previous = self.mode
        self.mode = mode or self.mode
        try:
            b = self.brain(provider, decider, planning=True)
        except Exception:
            self.mode = previous
            raise
        t = self.tasks.activate(key) if key else self.tasks.add(text, activate=True)
        if self.telemetry:
            self.telemetry.event("task_start", task_id=t.id, mode=self.mode)
        self.stopped.discard(t.id)
        self.current = t.id
        self.active_brain = b
        self.job = asyncio.create_task(self.plan(b, t))
        return self.describe(t)

    async def fresh(self):
        if self.fresh_after is not None:
            if not await self.ring.wait_for(lambda f: f.t > self.fresh_after, 5):
                raise ValueError("waiting for a fresh frame")
            self.fresh_after = None

    async def plan(self, b, t):
        t0 = time.monotonic()
        watchdog = None
        async def _stall_watch():
            stall_s = 25.0
            try:
                await asyncio.sleep(stall_s)
                if self.current == t.id:
                    print(f"task {t.id} still running after {stall_s:.0f}s", file=sys.stderr, flush=True)
                    await self.label("Продолжаю задачу…" if sys.platform == "win32" else "Still working…")
            except asyncio.CancelledError:
                pass
        try:
            await self.publish_tasks()
            await self.label("Thinking")
            watchdog = asyncio.create_task(_stall_watch())
            async with asyncio.timeout(self.cfg.max_seconds):
                await self.fresh()
                result = await b.run(t.title)
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            stats = summarize_timings(getattr(b, "timings", ()))
            ttfa_txt = f"{stats['first_action_ms']:.0f}" if stats["first_action_ms"] is not None else "-"
            print(
                f"task {t.id} status={result.status} elapsed_ms={elapsed_ms:.0f} "
                f"ttfa_ms={ttfa_txt} cmds={result.commands}",
                file=sys.stderr,
                flush=True,
            )
            if self.telemetry:
                self.telemetry.event(
                    "task_end",
                    task_id=t.id,
                    mode=self.mode,
                    status=result.status,
                    elapsed_ms=round(elapsed_ms, 1),
                    cmds=result.commands,
                    **stats,
                )
            if b.cfg.guide:
                shown = "; ".join(b.confirmed)
                self.guide_history.append((t.title[:300], shown[:600] or "(nothing)"))
                del self.guide_history[:-GUIDE_HISTORY]
            note = result.summary or result.status
            if result.status == "answered":
                note = "[answer] " + note
            elif getattr(result, "simulated", False):
                note = "[simulation] " + note
            self.tasks.note(note, t.id)
            # "asked": the model put a question to the user (spoken as a say
            # line); the user answers with a new request. Not a failure.
            if result.status not in ("done", "asked", "answered"):
                self.stopped.add(t.id)
                cause=next((str(m.extra.get("error")) for m in reversed(getattr(b,"timings",[])) if m.extra.get("error")),"")
                detail = redact(str(getattr(result, "error", "") or cause or getattr(result, "summary", "") or "").strip())
                print(f"[brain] task {t.id} ended ({result.status}): {detail or 'no detail'}", file=sys.stderr, flush=True)
                if b.cfg.background and cause:
                    detail = redact(cause.strip())
                reason="Task ended without verification"
                if sys.platform=="win32" and self.mode=="drive":
                    reason="Результат не подтверждён."
                    if cause.startswith("open_not_found"):
                        reason="Не удалось однозначно определить приложение. Уточните программу или формат результата."
                    elif cause == "no_frame_mapping" or detail == "no_frame_mapping":
                        reason="Кадр устарел — повторите команду."
                    elif "step_done returned no verdict" in detail:
                        reason="Действие завершилось, но проверка не смогла подтвердить результат на экране."
                    elif detail:
                        reason+=" "+detail[:180]
                elif b.cfg.guide and cause.startswith("guide_overlay_unavailable"):
                    reason = "Слой подсказок недоступен. Перезапустите клиент Freefall."
                elif b.cfg.guide and result.status == "unverified" and detail:
                    reason = detail[:180]
                elif b.cfg.background and result.status == "refused":
                    reason = "Отказ: " + detail[:180]
                elif detail:
                    reason+=" ("+detail[:180]+")"
                await self.emit(
                    "error",
                    code=result.status,
                    message=reason,
                )
        except TimeoutError:
            message = "Task exceeded its time limit"
            self.stopped.add(t.id)
            self.tasks.note(message, t.id)
            print(f"[brain] task {t.id} timed out after {self.cfg.max_seconds}s", file=sys.stderr, flush=True)
            await self.emit("error", code="timeout", message=message)
        except Exception as exc:
            detail = redact(f"{type(exc).__name__}: {exc}")[:200]
            self.stopped.add(t.id)
            print(f"[brain] task {t.id} failed: {detail}", file=sys.stderr, flush=True)
            await self.emit("error", code="task", message=f"Task failed ({detail})")
        finally:
            if watchdog is not None:
                watchdog.cancel()
        self.tasks.done(t.id)
        self.active_brain = None
        self.current = None
        await self.publish_tasks()
        await self.label("Listening")

    async def run_blender(self, t, run_mode: str):
        """Execute a verified headless Blender `bpy` task without blind OpenGL clicks."""
        from .. import blender_bridge

        try:
            await self.publish_tasks()
            await self.label("Thinking")
            provider = None
            if run_mode == "drive" or blender_bridge.parse_blender_command(t.title).mode == "llm_bpy":
                try:
                    provider = get_provider(self.cfg.provider, self.cfg)
                except Exception:
                    provider = None
            res = await blender_bridge.execute_blender_request(
                t.title,
                provider=provider,
                dry_run=(run_mode != "drive"),
                open_in_gui=(run_mode == "drive"),
            )
            prefix = "[simulation] " if res.simulated else ""
            self.tasks.note(prefix + res.summary, t.id)
            if res.ok:
                await self.emit("say", text=res.summary)
            else:
                self.stopped.add(t.id)
                await self.emit("error", code="blender", message=res.summary or res.error or "Blender failed")
        except Exception as exc:
            detail = redact(f"{type(exc).__name__}: {exc}")[:200]
            self.stopped.add(t.id)
            self.tasks.note(detail, t.id)
            await self.emit("error", code="blender", message=f"Ошибка Blender ({detail})")
        self.tasks.done(t.id)
        self.active_brain = None
        self.current = None
        await self.publish_tasks()
        await self.label("Listening")

    async def run_compound(self, t, steps):
        """Execute a sequential compound desktop command (tile -> open -> scroll) in Drive mode."""
        from ..act.window_grid import tile_windows
        from ..live import intent36

        notes = []
        ok = True
        try:
            await self.publish_tasks()
            await self.label("Thinking")
            for idx, step in enumerate(steps):
                kind, value = step
                if self.stopping or self.guard_tripped():
                    ok = False
                    notes.append("Остановлено")
                    break
                if kind == "tile":
                    res = await asyncio.to_thread(tile_windows, value, dry_run=self.mode != "drive")
                    self.window_group.bind(res)
                    if not (res["ok"] and res["placed"] == res["requested"]):
                        ok = False
                        notes.append(f"Раскладка не подтверждена {res['placed']}/{res['requested']}")
                        break
                    notes.append(f"Сетка {res['grid']}: {res['placed']}/{res['requested']} за {res['elapsed_ms']} мс")
                elif kind in ("open", "scroll"):
                    frame = self.ring.newest() or await self.ring.wait_first()
                    if frame is None:
                        ok = False
                        notes.append("Нет кадра экрана")
                        break
                    line = await intent36.desktop_line(self, step, t.title, frame, set(), lambda: not self.stopping)
                    if line is None:
                        notes.append(f"{value}: вкладка уже активна")
                    else:
                        b = self.brain(model=NoModel())
                        await b.raw([line])
                        failed = [m for m in b.timings if m.extra.get("error") or m.extra.get("verdict") == "deny"]
                        if failed:
                            ok = False
                            notes.append(f"Ошибка ({kind}): {failed[0].extra.get('error') or 'blocked'}")
                            break
                        notes.append(f"Открыто: {value}" if kind == "open" else "Прокрутка выполнена")
                if idx + 1 < len(steps):
                    await asyncio.sleep(0.75 if kind == "open" else 0.15)
            msg = " · ".join(notes) or "Готово"
            self.tasks.note(msg, t.id)
            if ok:
                await self.emit("say", text=msg)
            else:
                self.stopped.add(t.id)
                await self.emit("error", code="compound", message=msg)
        except Exception as exc:
            detail = redact(f"{type(exc).__name__}: {exc}")[:180]
            self.stopped.add(t.id)
            self.tasks.note(detail, t.id)
            await self.emit("error", code="compound", message=f"Ошибка выполнения ({detail})")
        self.tasks.done(t.id)
        self.active_brain = None
        self.current = None
        await self.publish_tasks()
        await self.label("Listening")

    def steer(self, text: str) -> bool:
        """Inject a mid-task course correction into the currently running BrainLoop without resetting."""
        b = getattr(self, "active_brain", None)
        if b is None or self.job is None or self.job.done() or not hasattr(b, "steer"):
            return False
        return bool(b.steer(text))

    # ------------------------------------------------------- instant commands
    INSTANT_ERRORS = {
        "open_not_found": "no app or folder by that name",
        "off_target_app": "this session only acts in its target app",
        "stale_target": "the screen changed; try again",
        "stale_steering": "command superseded by your new instruction",
        "no_frame_mapping": "кадр устарел — повторите команду",
        "display_changed": "the display or resolution changed; try again",
        "quiet_period": "paused briefly because you moved the mouse or typed",
        "mode_unavailable": "that mode is not available",
        "guide_mode": "Guide mode never acts; switch to Background or Drive to run it",
    }

    def start_instant(self, text, intent, mode=None, decider=None, key=None, prepared=None):
        """Run an instant command as a task of its own (src/freefall/instant.py)."""
        self.mode = mode or self.mode
        t = self.tasks.activate(key) if key else self.tasks.add(text, activate=True)
        if self.telemetry:
            self.telemetry.event("task_start", task_id=t.id, mode=self.mode, instant=intent.kind)
        self.stopped.discard(t.id)
        self.current = t.id
        self.job = asyncio.create_task(self.run_instant(t, intent, decider, prepared))
        return self.describe(t)

    def pointer_px(self, frame):
        """The pointer sent with this request (push to talk), in `frame`
        pixels, or None: typed text carries none, so its scrolls land at the
        frame centre and a typed "click" asks the user to point and say it."""
        p = self.request_pointer
        return instant.pointer_in_frame(p["x"], p["y"], frame, self.displays) if p else None

    async def run_instant(self, t, intent, decider=None, prepared=None):
        """The matched lines go through the same safety gate, mode checks and
        client acknowledgements as a model's lines; no model is called."""
        try:
            async with asyncio.timeout(self.cfg.max_seconds):
                await self.fresh()
                frame = self.ring.newest() or await self.ring.wait_first()
                if frame is None:
                    raise instant.InstantError("No screen frame yet: Freefall needs Screen Recording to act.")
                b = self.brain(decider=decider, model=NoModel())
                await self.publish_tasks()
                if intent.kind == "drawing":
                    if prepared is None:
                        prepared = await paint.illustrate(get_provider(self.cfg.provider, self.cfg), t.title)
                    outcome = await paint.draw(self, b, prepared, t.title)
                    prefix = "[simulation] " if self.mode == "dry-run" else ""
                    self.tasks.note(prefix + outcome, t.id)
                    self.tasks.done(t.id)
                    self.current = None
                    await self.publish_tasks()
                    await self.label("Listening")
                    return
                lines = instant.plan(intent, frame.width, frame.height, self.pointer_px(frame))
                choice=None
                if sys.platform=="win32" and not self.local and self.mode=="drive" and not self.target_app:
                    from ..live import intent36
                    choice=intent36.route(t.title)
                    if choice and (choice[0]=="scroll" or choice[0]=="open" and choice[1] in intent36.SITES):
                        line=await intent36.desktop_line(self,choice,t.title,frame,set(),lambda: not self.stopping)
                        if line is None:
                            self.tasks.note("Вкладка выбрана, браузер на переднем плане",t.id)
                        lines=[] if line is None else [line]
                if sys.platform=="win32" and not self.local and intent.kind in ("scroll","repeat") and not (choice and choice[0]=="scroll"):
                    # Wire client uses wheel notches, with positive vertical deltas up.
                    prefix,dx,dy=lines[0].rsplit(" ",2)
                    lines = [f"{prefix} {instant.windows_notches(int(dx))} {instant.windows_notches(int(dy))}"]
                if lines:
                    await b.raw(lines)
            failed = [m for m in b.timings if m.extra.get("error") or m.extra.get("verdict") == "deny"]
            prefix = "[simulation] " if self.mode == "dry-run" else ""
            self.tasks.note(prefix + "instant: " + "; ".join(b.confirmed), t.id)
            if failed or len(b.timings) < len(lines):
                self.stopped.add(t.id)
                why = failed[0].extra.get("error") if failed and failed[0].extra.get("error") else (
                    "guide_mode" if failed and b.cfg.guide else "blocked by the safety gate" if failed else "stopped")
                why = self.INSTANT_ERRORS.get(why.split(":")[0], why)
                if why.startswith("scroll_unverified"):
                    message = "Прокрутка не подтверждена. Не удалось увидеть движение страницы в нужную сторону."
                else:
                    message = f"“{t.title[:80]}” did not run: {why}"[:300]
                await self.emit("error", code="instant", message=message)
            elif intent.kind == "open" and intent.text:
                if self.mode == "dry-run":
                    msg = f"Проба: открыл бы «{intent.text}»." if sys.platform == "win32" else f"Dry run: would open {intent.text}."
                else:
                    msg = f"Открыто: {intent.text}." if sys.platform == "win32" else f"Opened {intent.text}."
                await self.emit("say", text=msg)
        except instant.InstantError as exc:
            self.stopped.add(t.id)
            self.tasks.note(str(exc), t.id)
            await self.emit("error", code="instant", message=str(exc))
        except TimeoutError:
            message = "Task exceeded its time limit"
            self.stopped.add(t.id)
            self.tasks.note(message, t.id)
            await self.emit("error", code="timeout", message=message)
        except Exception:
            self.stopped.add(t.id)
            await self.emit("error", code="task", message="Task failed")
        self.tasks.done(t.id)
        self.active_brain = None
        self.current = None
        await self.publish_tasks()
        await self.label("Listening")

    # ------------------------------------------------------------- live mode
    async def live_start(self, provider=None):
        from ..live import LiveAgent, ProviderGrounder, Resolver, make_backend

        if self.live is not None:
            return
        if self.guard_tripped():
            await self.emit("live.state", on=False, provider="unknown", error="frame guard tripped")
            return
        cfg = self.cfg
        backend = None
        if not self.local and not scripted(provider or cfg.live_provider):
            from ..session_store import prewarm_tls
            asyncio.create_task(prewarm_tls())
        try:
            backend = make_backend(provider or cfg.live_provider, cfg, silence_ms=cfg.live_silence_ms)
            grounder = None
            if cfg.grounder:
                try:
                    grounder = ProviderGrounder(cfg.grounder, cfg)
                except Exception:
                    grounder = None
            ax = self.ax_query if "ax.query" in self.capabilities else None
            decider = get_decider(cfg.decider, cfg)
            elements = self.elements if self._elements_available() else None
            resolver = Resolver(ax, grounder, self.ring.newest, chooser=decider, elements=elements)
            agent = LiveAgent(self, backend, resolver, decider)
            await agent.start()
        except Exception as exc:
            detail = redact(f"{type(exc).__name__}: {exc}")[:160]
            self.last_error = f"live_start: {detail}"
            print(f"[brain] live_start failed: {detail}", file=sys.stderr, flush=True)
            # Even setup errors must tell clients to release the microphone.
            try:
                if backend is not None:
                    await backend.close()
            finally:
                await self.emit("live.state", on=False, provider=backend.name if backend else "unknown",
                                error=f"cannot start the live session ({detail})")
            raise ValueError("live session failed to start") from exc
        self.live = agent
        self.audio.clear()
        await self.emit("live.state", on=True, provider=backend.name, fps=backend.max_fps, audio_rate=24000)
        await self.label("Listening")

    async def live_stop(self, notify=True, *, disconnected=False, reason: str = ""):
        agent, self.live = self.live, None
        if agent is None:
            return
        try:
            await agent.close()
        finally:
            # A replacement may have started while the old backend was closing.
            if notify and self.live is None:
                msg = f"live session closed ({reason})" if reason else "live session closed"
                detail = {"error": msg} if disconnected else {}
                await self.emit("live.state", on=False, provider=agent.backend.name, **detail)

    async def ax_query(self):
        """Actionable elements of the session's target app (only that app when
        one is set; the frontmost app only without a target), in frame px."""
        key = "ax_" + uuid.uuid4().hex
        reply = await self.request(key, "ax.query", 2.0, query_id=key)
        if not reply:
            return None
        wins = reply.get("windows")
        self.ax_windows = [r for r in wins if isinstance(r, list)] if isinstance(wins, list) else []
        self.ax_frame = reply.get("frame")
        if self.frame_guard is not None:
            self.frame_guard.learn(self.ax_frame, self.ax_windows)
        return [e for e in reply.get("elements", []) if isinstance(e, dict)]

    async def refresh_guard(self):
        """Fetch window rects for the client's newest frame size; the guard
        keeps dropping frames until they arrive."""
        try:
            await self.ax_query()
        except Exception as exc:
            self.last_error = f"guard refresh: {type(exc).__name__}: {exc}"[:300]

    async def stop_for_guard(self):
        """The frame guard tripped: end Live and any running task now, so no
        further model call happens in this session."""
        self.last_error = f"frame guard tripped: {self.frame_guard.tripped}"
        await self.live_stop()
        await self.stop(False)

    async def live_act(self, lines):
        """Live tool `act`: the same path as MCP act (safety gate, modes)."""
        if self.job and not self.job.done():
            return ["busy: a delegated task is running (task stop to cancel it)"]
        self.validate_mode(self.mode)
        if self.live is not None and scripted(self.live.backend.name) and not self.scripted_ok(self.mode):
            return ["denied: " + DryRunOnly.MESSAGE]
        await self.fresh()
        try:
            return await self.brain().raw(lines)
        finally:
            await self.label("Listening")

    def next_paint(self,previous):
        if not self.pending_paint or self.stopping:
            return
        if self.job and not self.job.done():
            self.job.add_done_callback(self.next_paint)
            return
        if self.mode!="drive" or not self.consent or self.guard_tripped():
            self.clear_paint()
            return
        key=next(iter(self.pending_paint))
        text=self.pending_paint.pop(key)
        self.start_instant(text,instant.Intent("drawing"),key=key)
        if self.pending_paint:
            self.job.add_done_callback(self.next_paint)

    def clear_paint(self):
        for key in self.pending_paint:
            self.stopped.add(key)
            self.tasks.done(key)
        self.pending_paint.clear()

    async def cancel_file(self,key):
        job=self.file_jobs.get(key)
        if job and job!=asyncio.current_task():
            job.cancel()
            await asyncio.gather(job,return_exceptions=True)
            from ..reliable41 import release
            release(self,key)
            self.file_jobs.pop(key,None)
            self.file_running.discard(key)
            self.stopped.add(key)
            self.tasks.done(key)

    async def stop(self, notify=True):
        self.stopping = True
        await self.window_group.cancel()
        self.clear_paint()
        await asyncio.gather(*(self.cancel_file(k) for k in list(self.file_jobs)))
        self.audio.clear()
        if self.live is not None:
            self.live.cancel_tools()
        self.fresh_after = self.clock.now()
        for job in (self.transcription, self.tts_job, self.job):
            if job and not job.done() and job != asyncio.current_task():
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)
        if self.current:
            self.stopped.add(self.current)
            self.tasks.done(self.current)
            self.current = None
        self.stopping = False
        if notify:
            await self.label("Paused")
            await self.publish_tasks()

    async def close(self):
        self.disconnect41=True
        async with AsyncExitStack() as cleanup:
            if self.store is not None:
                def _close_store():
                    try:
                        newest = self.ring.newest()
                        self.store.save_checkpoint(
                            self.id,
                            seq=int(getattr(newest, "seq", 0) or 0),
                            steering_rev=self.steering.revision,
                            last_app=str(self.state.get("frontmost_app") or ""),
                            note="session_close",
                        )
                        self.store.end_session(self.id, summary={"steering": self.steering.snapshot(), "fence_rejected": self.fence.rejected})
                    finally:
                        self.store.close()
                cleanup.callback(_close_store)
            if self.telemetry:
                cleanup.callback(self.telemetry.close)
            cleanup.callback(self.tasks.close)
            if self.capture:
                cleanup.callback(self.capture.stop)
            cleanup.push_async_callback(self.live_stop, notify=False)
            await self.stop(False)

    def _capture_window_region(self) -> Callable[[], dict] | None:
        """Per-grab crop for app capture: follows the window as it moves."""
        if sys.platform != "win32" or self.capture_mode != "app" or not self.target_app:
            return None
        return self._capture_region

    def _capture_window_occluders(self) -> Callable[[], list] | None:
        """Per-grab mask for app capture: windows layered over the target.

        Cropping to the target's rectangle is not occlusion-aware, so anything
        on top of it is still inside the frame. These rectangles are blacked
        out after the grab; see `capture.windows.occluders_for`."""
        if sys.platform != "win32" or self.capture_mode != "app" or not self.target_app:
            return None

        def occluders():
            from ..capture.windows import occluders_for, window_for_app

            window = window_for_app(self.target_app)
            return occluders_for(window) if window is not None else []

        return occluders

    def _capture_region(self) -> dict | None:
        """Crop rectangle for app capture on Windows, or None for the full display.

        Fails closed: an app-capture session whose window cannot be found
        refuses to fall back to the whole screen."""
        if sys.platform != "win32" or self.capture_mode != "app" or not self.target_app:
            return None
        from ..capture.backends import CaptureError
        from ..capture.windows import region_for_app

        region = region_for_app(self.target_app)
        if region is None:
            raise CaptureError("could not find the target window; refusing full-screen capture")
        return region

    async def call(self, op, **args):
        if self.local and op == "run_task":
            self.validate_mode(args.get("mode") or self.mode)
        if (
            self.local
            and op in ("observe", "run_task", "act", "decide")
            and not self.capture
        ):
            from ..capture.backends import make_backend
            from ..capture.capturer import Capturer
            from ..capture.displays import pick_display
            from ..capture.gate import ChangeGate

            # Validate the crop before starting: an app-capture session whose
            # window vanished must not silently fall back to the whole screen.
            self._capture_region()
            self.capture = Capturer(
                make_backend("auto", self.cfg.exclude_bundle_ids,
                             region=self._capture_window_region(),
                             mask=self._capture_window_occluders()),
                pick_display(self.cfg.display),
                self.clock,
                self.ring,
                fps=self.cfg.fps,
                max_edge=self.cfg.max_edge,
                jpeg_quality=self.cfg.jpeg_quality,
                gate=ChangeGate(self.cfg.change_threshold, self.cfg.heartbeat_s),
            ).start()
        if self.local and op in ("act", "decide") and not await self.ring.wait_first():
            raise ValueError("no screen frame")
        match op:
            case "observe":
                if not await self.ring.wait_first():
                    raise ValueError("no screen frame")
                f = self.ring.newest()
                return dict(
                    jpeg=f.b64(),
                    seq=f.seq,
                    label=self.status,
                    mode=self.mode,
                    tasks=await self.call("tasks"),
                )
            case "tasks":
                return [self.describe(t) for t in self.tasks.list()]
            case "task_status":
                return self.describe(self.tasks.get(args["id"]))
            case "set_mode":
                self.idle()
                self.validate_mode(args["mode"])
                self.mode = args["mode"]
                return dict(mode=self.mode)
            case "stop":
                await self.stop()
                return dict(stopped=True)
            case "run_task":
                return await self.start(**args)
            case "act":
                self.idle()
                self.validate_mode(self.mode)

                async def act():
                    await self.fresh()
                    return await self.brain().raw(args["lines"])

                self.job = asyncio.create_task(act())
                try:
                    return await self.job
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        raise
                    raise ValueError("interrupted")
                finally:
                    await self.label("Listening")
            case "decide":
                answers = await get_decider(self.cfg.decider, self.cfg).decide(
                    [Question(**q) for q in args["questions"]],
                    images=self.ring.latest(),
                )
                return [asdict(a) for a in answers]
            case _:
                raise ValueError("unknown operation")
