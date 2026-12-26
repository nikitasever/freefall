"""Per-run bridge from the streaming planner to an acknowledging client."""

import re
import sys
import uuid
from io import BytesIO

from PIL import Image
from ..act.quartz import DryRunBackend
from ..act.executor import Executor, ExecResult
from ..brain.loop import Brain
from ..clock import ActionTiming
from ..commands import COORD_VERBS, ELEMENT_REF_VERBS, GUIDE_VERBS, MUTATING, Command, describe_command, parse_line
from ..safety.gate import SafetyGate


def target(cmd, frame):
    if cmd.verb in ELEMENT_REF_VERBS:
        el = cmd.args["element"]
        return dict(x=el["x"] + el["w"] // 2, y=el["y"] + el["h"] // 2, display=frame.meta.get("display", 0))
    if cmd.verb not in COORD_VERBS:
        return None
    a = cmd.args
    return dict(
        x=a.get("x", a.get("x1")),
        y=a.get("y", a.get("y1")),
        display=frame.meta.get("display", 0),
    )


def stale(cmd, frame, latest, now):
    if cmd.verb in ELEMENT_REF_VERBS:
        return False  # the client re-reads the element itself before acting
    point = target(cmd, frame)
    if not point or latest is frame or now - frame.t <= 1.5:
        return False
    if (frame.width, frame.height, frame.meta.get("display")) != (
        latest.width,
        latest.height,
        latest.meta.get("display"),
    ):
        return True
    if frame.jpeg == latest.jpeg:
        return False
    x, y = point["x"], point["y"]
    u, v = cmd.args.get("x2", x), cmd.args.get("y2", y)
    box = (min(x, u) - 8, min(y, v) - 8, max(x, u) + 9, max(y, v) + 9)

    def pixels(f):
        with Image.open(BytesIO(f.jpeg)) as im:
            return im.crop(box).tobytes()

    return pixels(frame) != pixels(latest)


class WireGate(SafetyGate):
    def __init__(self, session, decider):
        self.s = session
        cfg = session.cfg
        live = session.mode != "dry-run"
        super().__init__(
            decider,
            live=live,
            confirm=self.ask,
            threshold=cfg.risk_threshold,
            timeout_s=cfg.risk_timeout_s,
            # risk_check = "off" only applies to dry runs. In background and
            # drive mode, sends, deletes, purchases, payments and credentials
            # are always risk-checked, whatever the config file says; they ask
            # first in Drive even if a client disables optional confirmations.
            mode=cfg.risk_check if not live else "mutating",
            confirmations=session.mode == "drive" or getattr(session, "confirmations", True),
        )

        self.held = session.held

    async def ask(self, cmd, verdict):
        s = self.s
        key = uuid.uuid4().hex
        mode, command_id = s.mode, s.cmd_id
        app = s.state.get("frontmost_app")
        await s.label("Waiting for you")
        approved = await s.request(
            key,
            "confirm.request",
            60,
            confirm_id=key,
            cmd_id=s.cmd_id,
            summary=describe_command(cmd) + (" (held: " + ", ".join(sorted(self.held)) + ")" if self.held else ""),
            countdown_s=60,
        )
        await s.label("Working")
        if mode == "drive" and (
            not s.consent or s.mode != mode or s.cmd_id != command_id
            or s.state.get("frontmost_app") != app
        ):
            return False
        return approved is True

    async def finalize(self, cmd, v):
        v = self.ordered_verdict(cmd, v)
        s = self.s
        await s.emit(
            "computer.safety.finished",
            cmd_id=s.cmd_id,
            outcome="block" if v.action == "deny" else v.action,
            risk=v.risk,
            reason=v.reason,
        )
        requested = v.action
        result = await super().finalize(cmd, v)
        target = s.target_app or ""
        if not re.fullmatch(r"[0-9]+@[0-9]+", target):
            target = "bound" if target else "screen"
        print(f"[safety] session={s.id} cmd={s.cmd_id} mode={s.mode} target={target} "
              f"verb={cmd.verb} policy={requested} decision={result.action}", file=sys.stderr, flush=True)
        return result


class DryRunOnly(ValueError):
    """A scripted (fake:) planner asked to act outside dry-run."""

    MESSAGE = ("The Demo model is scripted and runs in dry-run only. "
               "Switch to Dry-run, or pick a real model for Background or Drive.")

    def __init__(self, message: str = MESSAGE):
        super().__init__(message)


SCRIPTED_VENDORS = {"fake"}


def scripted(spec: str | None) -> bool:
    """True for providers that replay a fixed script instead of looking at the screen."""
    return (spec or "").partition(":")[0].strip().lower() in SCRIPTED_VENDORS


class WireSink(Executor):
    def __init__(self, session, scripted=False):
        super().__init__(DryRunBackend(), session.clock)
        self.s = session
        # Set when a scripted planner drives this sink: its lines never leave dry-run.
        self.scripted = scripted
        self.planner_pixels = False
        self.before_input = None
        self.steering_rev = None

    async def execute(self, cmd, frame):
        s = self.s
        steering = getattr(s, "steering", None)
        stamped_rev = self.steering_rev if self.steering_rev is not None else (steering.stamp() if steering else None)
        if steering is not None and stamped_rev is not None and cmd.verb in MUTATING and steering.is_stale(stamped_rev):
            return ExecResult(cmd, error="stale_steering")
        if cmd.verb in ("type", "el_type"):
            held_now = {str(k).casefold() for k in getattr(self.held, "keys", ())}
            held_mods = sorted(held_now & {
                "shift", "control", "ctrl", "alt", "option", "win", "cmd", "meta",
                "rightshift", "rightcontrol", "rightalt",
            })
            if held_mods:
                return ExecResult(cmd, error=f"release_required: release held modifiers ({'+'.join(held_mods)}) before typing")
        if self.scripted and not s.scripted_ok(s.mode):
            return ExecResult(cmd, error="dry_run_only")
        if getattr(s, "isolated_background", False) and cmd.verb not in {
            "el_press", "el_type", "wait", "say", "done", "note", "task"
        }:
            return ExecResult(cmd, error="background: system input and focus changes are unavailable")
        if s.mode == "guide" and cmd.verb not in GUIDE_VERBS:
            # The brain refuses these first; this holds even if a caller skips it.
            return ExecResult(cmd, error="guide_mode: Guide never acts")
        if cmd.verb == "say":
            await s.emit("say", text=cmd.args["text"])
            if hasattr(s, "start_tts"):
                s.start_tts(cmd.args["text"])
        if cmd.verb in ("task", "note"):
            await s.publish_tasks()
        if s.local:
            res = await super().execute(cmd, frame)
            if cmd.verb == "scroll" and res.error is None:
                s.last_scroll = (s.clock.now(), cmd.args["dx"], cmd.args["dy"])
            return res
        s.validate_mode(s.mode)
        fence = getattr(s, "fence", None)
        if fence is not None:
            fv = fence.check(cmd, frame, s.ring.newest(), s.clock.now())
            if not fv.ok:
                return ExecResult(cmd, error=fv.reason or "stale_target")
        elif stale(cmd, frame, s.ring.newest(), s.clock.now()):
            return ExecResult(cmd, error="stale_target")
        if cmd.verb == "inspect":
            await s.emit(
                "ink.draw", shape="rect", params=cmd.args, color="#4285ff", ttl_ms=1200
            )
        item = dict(
            cmd_id=s.cmd_id,
            line=cmd.raw,
            seq=frame.seq,
            frame_seq=frame.seq,
            mode=s.mode,
        )
        if stamped_rev is not None:
            item["steering_revision"] = int(stamped_rev)
        if fence is not None:
            fence.record(s.cmd_id, frame)
        if cmd.verb == "scroll":
            from ..instant import MAX_NOTCHES, windows_notches

            dx, dy = cmd.args["dx"], cmd.args["dy"]
            if sys.platform == "win32" and getattr(self, "planner_pixels", False):
                dx, dy = windows_notches(dx), windows_notches(dy)
                item["line"] = f"scroll {cmd.args['x']} {cmd.args['y']} {dx} {dy}"
            if sys.platform == "win32" and max(abs(dx), abs(dy)) > MAX_NOTCHES:
                return ExecResult(cmd, error="scroll: expected at most 30 wheel steps")
            if not (dx or dy):
                return ExecResult(cmd, error="scroll: zero distance")
        if cmd.verb == "open" and getattr(self, "inactive", False):
            item["inactive"] = True
        if getattr(self, "paint", None) and cmd.verb in {"click", "drag"}:
            item["paint"] = self.paint
        if point := target(cmd, frame):
            item["target"] = point
        if cmd.verb in ELEMENT_REF_VERBS:
            if cmd.args.get("table") is None:
                return ExecResult(cmd, error="no element table")
            # The client resolves #N in this table and re-reads the element.
            item["element"] = dict(table=cmd.args["table"], n=cmd.args["el"])
        await s.label("Working")
        verify_scroll = cmd.verb == "scroll" and s.mode == "drive" and sys.platform == "win32"
        if s.mode == "drive" and cmd.verb in {"click", "double", "drag", "type", "press", "scroll"}:
            self.before_input = s.ring.newest() or frame
        if verify_scroll:
            before = self.before_input
            app = s.state.get("frontmost_app")
        reply = await s.request(s.cmd_id, "computer.commands", 30, cmds=[item])
        if not reply or reply.get("ok") is not True:
            return ExecResult(
                cmd, error=(reply or {}).get("error") or "no acknowledgement"
            )
        if cmd.verb in MUTATING:
            s.acted.append((s.clock.now(), cmd.verb, cmd.raw))
        if cmd.verb == "scroll":  # "again" / "a little more" repeat it (instant.py)
            from ..instant import NOTCH_PX
            if sys.platform=="win32":
                dx,dy=-dx*NOTCH_PX,-dy*NOTCH_PX
            s.last_scroll=(s.clock.now(),dx,dy)
            if verify_scroll:
                from .scroll_check import verify

                if not await verify(s, before, app, cmd.args["x"], cmd.args["y"], dx, dy):
                    return ExecResult(cmd, error="scroll_unverified: движение страницы не подтверждено")
        return ExecResult(cmd, posted_t=s.clock.now())


class SessionBrain(Brain):
    def _completion_frame(self):
        frame = super()._completion_frame()
        before = self.executor.before_input
        if before is not None and frame is not None and (
            frame.seq <= before.seq or frame.jpeg == before.jpeg
            or frame.meta.get("display") != before.meta.get("display")
        ):
            # Never let a positive model verdict on the pre-input image finish Drive.
            return None
        return frame

    def _task_cmd(self, cmd):
        if cmd.args["op"] == "done" and cmd.args["id"] == self.executor.s.current:
            self.feedback.append("The server finalizes the active task after verification.")
            return
        super()._task_cmd(cmd)

    def frontmost_app(self):
        """The client's last report (client.state); None in Private mode when
        another app is in front, or before the first report."""
        name = self.executor.s.state.get("frontmost_app")
        return name if isinstance(name, str) else None

    async def _dispatch(self, cmd, timing, frame, assessment=None):
        if cmd.verb == "point" or self.refuses(cmd):
            # Not sent to the client: the pointer lane returns lines, and each
            # one comes back through this method (cmd id, gate, client ack).
            # Guide mode refuses acting lines before they get a command id.
            return await Brain._dispatch(self, cmd, timing, frame, assessment)
        s = self.executor.s
        if self.interrupted.is_set() or self.killswitch.stopped:
            if assessment:
                assessment.cancel()
            return
        if not s.local:
            self.executor.held.keys = list(s.state.get("held", []))
        s.serial += 1
        s.cmd_id = f"c_{s.serial:012d}"
        await s.emit("computer.safety.started", cmd_id=s.cmd_id)
        await super()._dispatch(cmd, timing, frame, assessment)
        timing.extra["cmd_id"] = s.cmd_id
        await self.report(timing)
        error = timing.extra.get("error")
        outcome = "error" if error else timing.extra.get("verdict", "unknown")
        if cmd.verb == "scroll" and s.mode == "drive" and sys.platform == "win32":
            if error and error.startswith("scroll_unverified"):
                outcome = "scroll_unverified"
            elif not error and outcome == "allow":
                outcome = "scroll_verified"
        print(f"[dispatch] session={s.id} cmd={s.cmd_id} mode={s.mode} result={outcome}",
              file=sys.stderr, flush=True)
        if error or timing.extra.get("verdict") == "deny":
            self._done_summary = None
            self.interrupt("command rejected")
            if error in ("stale_target", "display_changed", "frame_decode_error"):
                if not await s.ring.wait_for(lambda f: f.seq > frame.seq, 5):
                    self.killswitch.trigger("no fresh frame")
            elif error == "stale_steering":
                # Skydive steering invariant: earlier commands may already have taken effect.
                self.feedback.append(
                    "Предыдущие команды могли уже сработать. Ориентируйся на свежий кадр и не повторяй действия вслепую."
                )
            elif isinstance(error, str) and (error.startswith("quiet_period:") or error.startswith("release_required:")):
                pass
            else:
                self.killswitch.trigger("command failed or denied")

    async def report(self, timing):
        c = timing.clocks()
        await self.executor.s.emit(
            "clock.report",
            cmd_id=timing.extra["cmd_id"],
            obs=c["observation"],
            net=c["transport"],
            inf=c["inference"],
            line=c["line"],
            disp=c["dispatch"],
            app=c["app_response"],
            fb=c["feedback"],
        )

    async def report_updates(self):
        """Re-send clocks that gained app response or feedback since."""
        for t in self.timings:
            if t.app_response_t is not None and t.extra.get("reported") != (
                t.app_response_t,
                t.feedback_t,
            ):
                await self.report(t)
                t.extra["reported"] = (t.app_response_t, t.feedback_t)

    async def _turn(self, turn):
        result = await super()._turn(turn)
        await self.report_updates()
        return result

    async def run(self, task):
        result = await super().run(task)
        await self.report_updates()
        return result

    async def raw(self, lines):
        frame = self.ring.newest()
        if not frame or not lines:
            raise ValueError("need a frame and at least one command")
        table = self.elements.for_frame(frame.width, frame.height) if self.elements else None
        commands = [
            parse_line(line, width=frame.width, height=frame.height, elements=table)
            for line in lines
        ]
        if any(
            not isinstance(c, Command) or "\n" in line or "\r" in line
            for c, line in zip(commands, lines)
        ):
            raise ValueError("invalid command batch")
        self.task = "Direct commands"
        for i, cmd in enumerate(commands, 1):
            t = self.clock.now()
            await self._dispatch(
                cmd, ActionTiming(1, i, cmd.raw, frame.t, t, t, t, t), frame
            )
            if self.interrupted.is_set() or self.timings[-1].extra["verdict"] == "deny":
                break
        return self.confirmed
