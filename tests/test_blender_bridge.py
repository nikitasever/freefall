"""Unit & integration tests for Freefall's native Blender (`bpy`) bridge."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from freefall import blender_bridge, paint
from freefall.live import intent36


class _FakeProvider:
    def __init__(self, reply: str):
        self._reply = reply
        self.calls: list[str] = []

    async def stream(self, messages, **kwargs):
        self.calls.append(messages[-1].content)
        yield self._reply


@pytest.mark.parametrize(
    "prompt,expected_mode,expected_ops",
    [
        (
            "В открытом Blender закрой заставку, удали куб и добавь обезьяну (Monkey)",
            "ops",
            [("delete", "Cube"), ("add", "monkey")],
        ),
        (
            "в блендере очисти сцену, добавь тор и сгладь",
            "ops",
            [("clear", ""), ("add", "torus"), ("subsurf", "")],
        ),
        (
            "in Blender delete cube, add sphere, export glb",
            "ops",
            [("delete", "Cube"), ("add", "sphere"), ("export_glb", "")],
        ),
        (
            "в blender что в сцене",
            "ops",
            [("inspect", "")],
        ),
        (
            "в Blender нарисуй модель самолёта Су-34",
            "llm_bpy",
            [],
        ),
        (
            "создай в блендере ракету",
            "llm_bpy",
            [],
        ),
    ],
)
def test_parse_blender_command(prompt: str, expected_mode: str, expected_ops):
    cmd = blender_bridge.parse_blender_command(prompt)
    assert cmd is not None
    assert cmd.mode == expected_mode
    assert [(o.kind, o.target) for o in cmd.ops] == expected_ops


@pytest.mark.parametrize(
    "prompt",
    [
        "открой блендер",
        "открой Blender пожалуйста",
        "нарисуй домик в paint",
        "не удаляй куб в blender",
        "как использовать blender?",
    ],
)
def test_non_bridge_prompts_return_none(prompt: str):
    assert blender_bridge.parse_blender_command(prompt) is None


def test_paint_and_intent36_do_not_hijack_blender_prompts():
    assert not paint.requested("нарисуй модель Су-34 в Blender")
    assert not paint.requested("Нарисуй домик в блендере")
    assert intent36.route("нарисуй модель Су-34 в Blender") is None
    assert intent36.route("открой блендер") == ("open", "Blender")


@pytest.mark.parametrize(
    "bad_code,needle",
    [
        ("import os\nos.system('calc')", "os"),
        ("import subprocess\nsubprocess.Popen(['cmd'])", "subprocess"),
        ("from pathlib import Path\nPath('a').write_text('x')", "pathlib"),
        ("import socket", "socket"),
        ("eval('1+1')", "eval"),
        ("exec('x=1')", "exec"),
        ("open('secret.txt', 'r')", "open"),
        ("import bpy\nbpy.ops.wm.quit_blender()", "quit_blender"),
        ("import bpy\nbpy.ops.wm.save_as_mainfile(filepath='x.blend')", "save_as_mainfile"),
        ("import bpy\nbpy.ops.script.python_file_run(filepath='x.py')", "script"),
        ("import bpy\nx = ().__class__.__bases__", "__class__"),
        ("from . import foo", "relative imports"),
        ("", "empty script"),
    ],
)
def test_ast_safety_rejects_dangerous_code(bad_code: str, needle: str):
    issues = blender_bridge.validate_bpy_script(bad_code)
    assert issues, f"expected rejection for: {bad_code}"
    assert any(needle.lower() in i.lower() for i in issues), f"got {issues}"


def test_ast_safety_accepts_clean_bpy_script():
    good = """
import bpy
import math
from mathutils import Vector

bpy.ops.mesh.primitive_monkey_add(size=2.0, location=(0, 0, 1))
obj = bpy.context.active_object
obj.name = "HeroMonkey"
mod = obj.modifiers.new("Subsurf", type="SUBSURF")
mod.levels = 2
"""
    assert blender_bridge.validate_bpy_script(good) == []


def test_dry_run_ops_and_llm_retry_on_ast_error():
    res = asyncio.run(
        blender_bridge.execute_blender_request(
            "В открытом Blender удали куб и добавь обезьяну",
            dry_run=True,
            open_in_gui=False,
        )
    )
    assert res.ok and res.simulated
    assert "delete:Cube" in res.summary
    assert "add:monkey" in res.summary

    # Fake provider returns unsafe code first, safe code second: self-healing dry-run should pass!
    calls = 0

    class _RetryProvider:
        async def stream(self, messages, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                yield "```python\nimport os\nos.system('nope')\n```"
            else:
                yield "```python\nimport bpy\nbpy.ops.mesh.primitive_cylinder_add(radius=0.5, depth=2.0)\n```"

    res2 = asyncio.run(
        blender_bridge.execute_blender_request(
            "в Blender создай ракету",
            provider=_RetryProvider(),
            dry_run=True,
            open_in_gui=False,
        )
    )
    assert res2.ok and res2.simulated
    assert calls == 2


def test_verify_catches_hallucinated_monkey():
    cmd = blender_bridge.parse_blender_command("В открытом Blender удали куб и добавь обезьяну (Monkey)")
    bad = blender_bridge.BlenderResult(
        ok=True,
        summary="",
        mode="ops",
        objects=[
            {"name": "Cube", "type": "MESH", "vertices": 8, "faces": 6},
            {"name": "GPencil", "type": "GPENCIL", "vertices": 0, "faces": 0},
        ],
    )
    ok, why = blender_bridge.verify_blender_result(cmd, bad)
    assert not ok
    assert "Cube" in why


def test_live_blender_headless_delete_cube_add_monkey(tmp_path: Path):
    exe = blender_bridge.find_blender_exe()
    if not exe:
        pytest.skip("Blender not installed")
    out_dir = Path(r"F:\FreefallTestLab\blender_pytest") if Path(r"F:\FreefallTestLab").is_dir() else tmp_path
    res = asyncio.run(
        blender_bridge.execute_blender_request(
            "В открытом Blender закрой заставку, удали куб и добавь обезьяну (Monkey)",
            dry_run=False,
            open_in_gui=False,
            out_dir=out_dir,
        )
    )
    assert res.ok, f"Blender run failed: {res.error} / {res.summary}"
    names = {o["name"] for o in res.objects}
    assert "Cube" not in names
    assert any(n.startswith("Suzanne") for n in names), f"Suzanne missing in {names}"
    assert res.total_vertices > 500
    assert Path(res.blend_path).is_file()
    assert Path(res.render_path).is_file()
    assert Path(res.render_path).stat().st_size > 10_000


def test_live_blender_headless_custom_code_with_multiline_string(tmp_path: Path):
    exe = blender_bridge.find_blender_exe()
    if not exe:
        pytest.skip("Blender not installed")
    code = '''"""Rocket helper module."""
import bpy

bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete()
bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=0.4, depth=2.4, location=(0, 0, 1.2))
body = bpy.context.active_object
body.name = "RocketBody"
bpy.ops.mesh.primitive_cone_add(vertices=32, radius1=0.4, depth=0.9, location=(0, 0, 2.85))
nose = bpy.context.active_object
nose.name = "RocketNose"
'''
    out_dir = Path(r"F:\FreefallTestLab\blender_pytest") if Path(r"F:\FreefallTestLab").is_dir() else tmp_path
    res = asyncio.run(
        blender_bridge.execute_blender_request(
            "в Blender создай простую ракету",
            provider=_FakeProvider(f"```python\n{code}\n```"),
            dry_run=False,
            open_in_gui=False,
            out_dir=out_dir,
        )
    )
    assert res.ok, f"Custom bpy run failed: {res.error} / {res.summary}"
    names = {o["name"] for o in res.objects}
    assert {"RocketBody", "RocketNose"} <= names
    assert Path(res.render_path).is_file()

