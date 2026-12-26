import asyncio
import math
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from freefall import paint
from freefall.types import Frame
from freefall.config import Config
from freefall.server.session import Session


def test_arbitrary_paths_have_bounded_movements():
    canvas = paint.Canvas(44, (110, 211, 986, 567), (44, 80), {"000000": (120, 80)})
    plan = paint.paths(["oval #113355 20 30 400 500", "curve #FF0000 0 0 10 698 777 650 960 720",
                        "polygon #AABBCC 0 0 70 200 960 720", "rect #998877 10 10 20 20"])
    moves = list(paint.moves(plan, canvas))
    assert moves[:2] == [[(44, 80)], [(120, 80)]]
    for stroke in moves[2:]:
        assert 2 <= len(stroke) <= 25
        assert all(110 <= x <= 986 and 211 <= y <= 567 for x, y in stroke)
        assert all(math.dist(a, b) <= 11 for a, b in zip(stroke, stroke[1:]))


@pytest.mark.parametrize("spec", [[], ["oval red 1 1 2 2"], ["rect #ffffff 0 0 961 720"],
                                 ["line #ffffff -1 4 20 20"], ["open #aaaaaa 2 2 3 3"]])
def test_invalid_shapes(spec):
    with pytest.raises(ValueError):
        paint.paths(spec)


def test_perspective_revision_preserves_the_original():
    assert paint.requested("Теперь рисуем железную дорогу.")
    assert not paint.edits_current("Нет, железную дорогу нужно нарисовать как бы в 3D.")
    assert not paint.edits_current("Не дорисовывай, открой новый холст")
    assert paint.edits_current("Дорисуй рельсы на этом холсте")


def test_perspective_crossbars_touch_both_edges_and_recede():
    edges, *bars = paint.paths(["perspective #333333 480 210 120 840 690 12"])
    assert len(bars) == 12
    assert edges[1] == [(120, 690), (480, 210), (840, 690)]
    last = 691
    for _, ((left, y), (right, y2)) in bars:
        assert y == y2 and 210 < y < last
        assert left == pytest.approx(480 - .75 * (y - 210))
        assert right == pytest.approx(480 + .75 * (y - 210))
        last = y
    with pytest.raises(ValueError):
        paint.paths(["perspective #123456 480 210 120 840 721 12"])


@pytest.mark.parametrize("scenario", ["blank", "occupied", "already-used", "edit"])
def test_drawing_through_wire_gate(monkeypatch, scenario):
    async def run():
        s = Session(Config(decider="local", provider="fake:fixture"))
        s.mode, s.modes, s.consent, s.local = "drive", {"drive"}, True, False
        s.capabilities.add("paint.mouse")
        s.displays = {1: dict(origin=[0, 0], width_pt=1000, height_pt=800)}
        canvas = paint.Canvas(123, (100, 200, 900, 600), (50, 90), {})
        monkeypatch.setattr(paint, "_windows", lambda: {})
        monkeypatch.setattr(paint, "_reveal", lambda c: False)
        monkeypatch.setattr(paint, "foreground", lambda: canvas)
        monkeypatch.setattr(paint, "save_prompt", lambda: False)
        monkeypatch.setattr(paint, "locate", lambda: canvas)
        data = BytesIO()
        Image.new("RGB", (500, 400), "white" if scenario == "blank" else "blue").save(data, "JPEG")
        s.ring.push(Frame(data.getvalue(), 500, 400, s.clock.now(), meta={"display": 1}))
        after = BytesIO()
        from PIL import ImageDraw
        result=Image.new("RGB",(500,400),"blue" if scenario=="edit" else "white")
        ImageDraw.Draw(result).line([(144,156),(200,211),(256,156)],fill="black" if scenario!="edit" else "white",width=2)
        result.save(after,"JPEG")
        frames = [s.ring.newest()]
        if scenario in ("occupied", "already-used"):
            new = BytesIO()
            Image.new("RGB", (500, 400), "white" if scenario == "occupied" else "blue").save(new, "JPEG")
            frames.append(Frame(new.getvalue(), 500, 400, 1, meta={"display": 1}))
        s.ring.wait_for = AsyncMock(side_effect=frames + [Frame(after.getvalue(), 500, 400, 2)])
        posted = []
        async def receive(key, kind, timeout, **kw):
            nonlocal canvas
            assert kind == "computer.commands"
            posted.extend(kw["cmds"])
            if posted[-1]["line"] == 'open "mspaint"':
                canvas = paint.Canvas(456, canvas.rect, canvas.pencil, {})
            return {"ok": True}
        s.request = receive
        from freefall.instant import Intent
        title = "Дорисуй дерево на этом холсте" if scenario == "edit" else "Draw a kite"
        t = s.start_instant(title, Intent("drawing"),
                            prepared=paint.paths(["line #112233 100 200 300 400 500 200"]))
        await s.job
        if scenario in ("occupied", "already-used"):
            assert posted.pop(0)["line"] == 'open "mspaint"'
        if scenario == "already-used":
            assert not posted and t["task_id"] in s.stopped
        else:
            assert not s.stopped, s.tasks.notes(t["task_id"])
            assert posted[0]["line"] == "click 25 45"
            assert posted[1]["paint"]["hwnd"] == canvas.hwnd and posted[1]["paint"]["points"]
            assert all(c["line"].startswith("drag ") for c in posted[1:])
        await s.close()
    asyncio.run(run())


def test_smooth_symmetric_shapes_and_arcs():
    side, other, outline, arc = paint.paths([
        "smooth #112233 480 210 340 30 180 360 480 600", "mirror 480",
        "loop #000000 0 360 480 0 960 360 480 720", "arc #000000 20 30 120 90 0 180"])
    assert side[0] == other[0]
    assert all(x + u == pytest.approx(960) and y == v for (x,y),(u,v) in zip(side[1],other[1]))
    assert (340,30) in side[1] and (180,360) in side[1]
    assert outline[1][0] == outline[1][-1]
    assert all(0 <= x <= 960 and 0 <= y <= 720 for x,y in outline[1])
    assert arc[1][0] == pytest.approx((120,60))
    assert arc[1][-1] == pytest.approx((20,60))
    assert min(y for x,y in arc[1]) >= 60


@pytest.mark.parametrize("spec", [
    ["mirror 480"], ["line #333333 120 80 350 700","mirror 100"],
    ["smooth #111111 1 1 2 2"], ["loop #111111 1 1 1 1 1 1"],
    ["arc #ffffff 0 0 100 100 90 400"], ["arc #ffffff 0 0 100 100 90 30"]
])
def test_bad_smooth_plans_rejected(spec):
    with pytest.raises(paint.InstantError):
        paint.paths(spec)

def test_anchored_face_and_repair():
    head, left, right, smile = paint.paths(["face #333333 400 180 560 340"])
    assert left[1][0][0] < 480 < right[1][0][0]
    assert all(400 < x < 560 and 180 < y < 340 for _,pts in (left,right,smile) for x,y in pts)
    plan = paint.paths(["oval #000000 400 180 560 340", "oval #000000 360 330 600 570"])
    fixed = paint.finish_plan(plan, "Снеговик")
    assert len(fixed) == 5
    assert paint.finish_plan(fixed, "Снеговик") == fixed
    assert paint.finish_plan(plan, "Снеговик без лица") == plan
    assert paint.finish_plan(plan, "Гитара") == plan
    with pytest.raises(paint.InstantError):
        paint.paths(["face #000000 0 0 20 30"])


@pytest.mark.parametrize("wait", [False, True])
def test_open_between_strokes(monkeypatch, wait):
    from freefall.act import open_win
    from freefall.live.agent import LiveAgent
    from types import SimpleNamespace
    async def run():
        s = Session(Config(decider="local", provider="fake:fixture"))
        s.mode, s.modes, s.consent, s.local = "drive", {"drive"}, True, False
        s.capabilities.update({"paint.mouse", "open.inactive"})
        s.ring.push(Frame(b"x", 500, 400, s.clock.now()))
        first = s.tasks.add("Draw a kite")
        s.current = first.id
        a = LiveAgent(s, SimpleNamespace(name="gemini-live:test", send_text=AsyncMock()), None, None)
        a.worker = asyncio.current_task()
        a.request_text = "После рисунка открой Блокнот" if wait else "Открой Блокнот"
        posted = []
        async def receive(key, kind, timeout, **kw):
            posted.extend(kw["cmds"])
            return {"ok": True}
        s.request = receive
        monkeypatch.setattr(open_win, "resolve_open", lambda name: open_win.OpenTarget("app", "notepad.exe"))
        second = await a.tool_task("delegate", 'open "Notepad"')
        assert wait or a.parallel_opens, (second,a.pending_jobs)
        await a.between_strokes()
        assert s.current == first.id and s.tasks.active().id == first.id
        if wait:
            assert not posted and second["task_id"] in a.pending_jobs
        else:
            assert len(posted) == 1 and posted[0]["inactive"] is True
            assert not a.pending_jobs and not s.stopped
            assert s.tasks.get(second["task_id"]).status == "done"
        await s.close()
    asyncio.run(run())

def test_winui_child_maps_to_canvas_not_dialog_owner(monkeypatch):
    from types import SimpleNamespace
    from freefall.capture import windows
    user = SimpleNamespace(GetForegroundWindow=lambda: 19, GetAncestor=lambda h,kind: 18 if kind == 2 else 17)
    monkeypatch.setattr(paint.ctypes, "windll", SimpleNamespace(user32=user), raising=False)
    monkeypatch.setattr(windows, "list_windows", lambda: [SimpleNamespace(hwnd=h, pid=1) for h in (17,18)])
    monkeypatch.setattr(windows, "_exe_matches", lambda pid, name: True)
    assert paint.foreground().hwnd == 18


def test_stack_joins_and_preserves_eyes():
    plan = paint.paths(["oval #000000 400 460 560 620", "oval #000000 430 330 530 430",
                        "face #000000 450 230 510 290"])
    result = paint.finish_plan(plan, "Снеговик")
    assert len(result) == len(plan)
    for lower, upper in zip(result[:2],result[1:3]):
        assert min(y for x,y in lower[1]) == pytest.approx(max(y for x,y in upper[1]))
    assert result[3:] == plan[3:]

def test_live_face_with_explicit_details_and_missing_scarf():
    plan = paint.paths(["face #000000 430 310 530 410", "oval #000000 390 410 550 550",
                        "oval #000000 360 550 580 700", "circle #000000 455 350 463 358",
                        "circle #000000 495 350 503 358", "curve #000000 460 380 470 395 485 395 495 380",
                        "polygon #000000 470 360 480 365 470 370"])
    assert len(plan) == 7
    fixed = paint.finish_plan(plan, "Снеговик с шарфом")
    assert len(fixed) == 9
    assert [color for color,_ in fixed[-2:]] == ["ed1c24"] * 2
    assert paint.finish_plan(fixed, "Снеговик с шарфом") == fixed

def test_reveal_only_covered_focused_canvas(monkeypatch):
    from types import SimpleNamespace
    calls = []
    user = SimpleNamespace(GetForegroundWindow=lambda: 12, GetAncestor=lambda hwnd, kind: hwnd,
                           WindowFromPoint=lambda pt: 20, SetWindowPos=lambda *args: calls.append(args) or 1)
    monkeypatch.setattr(paint.ctypes, "windll", SimpleNamespace(user32=user), raising=False)
    monkeypatch.setattr(paint.sys, "platform", "win32")
    canvas = paint.Canvas(12, (10,20,900,600), (0,0), {})
    assert paint._reveal(canvas)
    assert calls == [(12,0,0,0,0,0,0x13)]
    user.GetForegroundWindow = lambda: 21
    assert not paint._reveal(canvas)
    user.GetForegroundWindow = user.WindowFromPoint = lambda *a: 12
    assert not paint._reveal(canvas)
    assert len(calls) == 1


def test_missing_strokes():
    before=Image.new("L",(300,200),255)
    after=before.copy()
    after.paste(0,(40,40,50,48))
    with pytest.raises(paint.InstantError):
        paint.verify_strokes(before,after,(0,0,300,200),[[(40,40),(250,40)]])
    after.paste(0,(40,40,250,42))
    assert paint.verify_strokes(before,after,(0,0,300,200),[[(40,40),(250,40)]])>.99


def test_compositions():
    from freefall.illustration36 import composition
    for goal in ("Нарисуй железную дорогу красивую.", "Нарисуй Железного человека в Paint"):
        plan=asyncio.run(paint.illustrate(None,goal))
        assert 45<len(plan)<=80
        assert list(paint.moves(plan,paint.Canvas(1,(20,20,1800,920),(20,10),{})))
    assert composition("Нарисуй железную дорогу на Луне") is None
    with pytest.raises(paint.InstantError):
        paint.check_illustration(paint.paths(["oval #000000 300 200 400 300"]), "Нарисуй робота")


@pytest.mark.parametrize("existing",[True,False])
def test_parallel_site(monkeypatch,existing):
    from freefall.live import intent36,side36
    from freefall.live.agent import LiveAgent
    from types import SimpleNamespace as NS
    async def case():
        s=Session(Config(decider="local",provider="fake:fixture"))
        s.mode,s.modes,s.consent,s.local="drive",{"drive"},True,False
        s.capabilities.update({"paint.mouse","open.inactive"})
        first=s.tasks.add("Draw a kite")
        s.current=first.id
        a=LiveAgent(s,NS(name="gemini-live:test"),None,None)
        a.worker=asyncio.current_task()
        a.request_text="Открой YouTube"
        s.job=asyncio.current_task()
        launch=AsyncMock()
        monkeypatch.setattr(s,"brain",lambda **kw:NS(raw=launch,interrupted=asyncio.Event(),timings=[NS(extra={})]))
        monkeypatch.setattr(intent36,"browser_tabs",lambda site:[(10,20,30)] if existing or launch.await_count else [])
        monkeypatch.setattr(side36,"layout",lambda h:True)
        monkeypatch.setattr(side36,"foreground",lambda:5)
        monkeypatch.setattr(side36,"show",lambda h,site,valid:h==5 and site=="YouTube" and valid())
        await intent36.perform(a,("open","YouTube"),a.request_text)
        await a.between_strokes(5)
        assert launch.await_count==int(not existing)
        assert not a.pending_jobs and a.visited36=={"YouTube"}
        assert s.current==first.id and s.tasks.active().id==first.id
    asyncio.run(case())


def test_paint_fill_and_brush_tool_switching():
    plan = paint.paths([
        "rect #880015 200 200 500 400",
        "fill #ed1c24 350 300",
        "line #000000 200 400 500 400",
    ])
    assert len(plan) == 3
    assert plan[1] == ("ed1c24", [(350, 300)])
    with pytest.raises(paint.InstantError):
        paint.paths(["fill #ed1c24 999 100"])
    canvas = paint.Canvas(
        hwnd=1,
        rect=(100, 100, 1060, 820),
        pencil=(10, 10),
        colors={"880015": (20, 20), "ed1c24": (30, 20), "000000": (40, 20)},
        fill=(50, 10),
        brush=(60, 10),
    )
    seq = list(paint.moves(plan, canvas))
    assert seq[0] == [(60, 10)]  # selects Brush first
    assert [(50, 10)] in seq     # switches to Fill tool for fill primitive
    assert [(30, 20)] in seq     # selects fill color
    assert [(450, 400)] in seq   # clicks mapped interior point (100+350, 100+300)
    # Without a located Fill tool, fill commands are skipped safely.
    no_fill = paint.Canvas(1, (100, 100, 1060, 820), (10, 10), canvas.colors, fill=None, brush=None)
    seq_nf = list(paint.moves(plan, no_fill))
    assert seq_nf[0] == [(10, 10)]
    assert [(450, 400)] not in seq_nf


def test_locate_collapsed_win11_paint_and_russian_untitled(monkeypatch):
    import sys
    from types import SimpleNamespace as NS
    from freefall.act import uia

    nodes = [
        NS(automation_id="scrollViewer", name="", rect=(1, 181, 958, 812), enabled=True),
        NS(automation_id="image", name="Использование инструмента Кисть на холсте", rect=(1, 263, 958, 648), enabled=True),
        NS(automation_id="BrushesSplitButton", name="Кисти", rect=(302, 89, 40, 54), enabled=True),
        NS(automation_id="", name="Черный", rect=(474, 80, 24, 24), enabled=True),
        NS(automation_id="", name="Сизый", rect=(666, 104, 24, 24), enabled=True),
        NS(automation_id="", name="Бледный розовато-лиловый", rect=(690, 104, 24, 24), enabled=True),
    ]
    win = NS(hwnd=42, title="Без имени - Paint", left=0, top=0, width=960, height=1032, minimized=False, cloaked=False)
    monkeypatch.setattr(uia, "window_nodes", lambda w, limit=320: nodes)
    canvas = paint.locate(win)
    assert canvas is not None
    assert canvas.hwnd == 42
    # Excludes the ~58 px floating brush-size/opacity bar along the left edge of scrollViewer.
    assert canvas.rect[0] == 69
    assert canvas.brush == (322, 107)
    assert canvas.pencil == canvas.brush
    assert canvas.fill is None
    assert {"000000", "7092be", "c8bfe7"} <= set(canvas.colors)

    # Verify existing_blank() recognizes "Без имени - Paint" and never calls PyCDC.Detach().
    class FakeDC:
        def CreateCompatibleDC(self):
            return self
        def SelectObject(self, bmp):
            pass
        def GetSafeHdc(self):
            return 1
        def DeleteDC(self):
            pass

    class FakeBitmap:
        def CreateCompatibleBitmap(self, dc, w, h):
            pass
        def GetHandle(self):
            return 2
        def GetBitmapBits(self, raw):
            return b"\xff\xff\xff\xff" * (960 * 1032)

    win32gui = NS(
        IsWindowEnabled=lambda h: True,
        GetWindowDC=lambda h: 1,
        DeleteObject=lambda h: None,
        ReleaseDC=lambda h, dc: None,
    )
    win32ui = NS(CreateDCFromHandle=lambda dc: FakeDC(), CreateBitmap=lambda: FakeBitmap())
    monkeypatch.setitem(sys.modules, "win32gui", win32gui)
    monkeypatch.setitem(sys.modules, "win32ui", win32ui)
    monkeypatch.setattr(paint, "_windows", lambda: {42: win})
    monkeypatch.setattr(paint.ctypes, "windll", NS(user32=NS(PrintWindow=lambda h, dc, f: 1)), raising=False)
    assert paint.existing_blank() == 42
