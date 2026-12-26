"""Unit & security tests for the sandboxed Office/Python real-time executor."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from freefall import office_exec as oe
from freefall.providers.fake import FakeProvider


@pytest.mark.parametrize("bad_code", [
    "import subprocess\nsubprocess.run(['whoami'])",
    "import os\nos.system('dir')",
    "import socket\ns = socket.socket()",
    "import urllib.request\nurllib.request.urlopen('https://example.com')",
    "import ctypes\nctypes.windll.user32.MessageBoxW(0, 'x', 'y', 0)",
    "import winreg",
    "import sys\nprint(sys.executable)",
    "eval('1+1')",
    "exec('x=1')",
    "__import__('os')",
    "from win32com.client import Dispatch\nDispatch('WScript.Shell')",
    "from win32com.client import Dispatch\nDispatch('Scripting.FileSystemObject')",
    "from win32com.client import Dispatch\nprog = 'PowerPoint.Application'\nDispatch(prog)",
    "from pathlib import Path\nPath('.env').read_text()",
    "from pathlib import Path\nPath('publisher53.key').read_bytes()",
])
def test_sandbox_blocks_dangerous_code(bad_code):
    reason = oe.validate_code(bad_code)
    assert reason is not None, f"expected rejection for: {bad_code}"


@pytest.mark.parametrize("good_code", [
    "from pptx import Presentation\nfrom pathlib import Path\np = Presentation()\np.save('ok.pptx')",
    "import openpyxl\nwb = openpyxl.Workbook()\nwb.save('ok.xlsx')",
    "from PIL import Image\nim = Image.new('RGB', (100, 100), 'navy')\nim.save('cover.png')",
    "import pythoncom\nfrom win32com.client import Dispatch, GetActiveObject\napp = Dispatch('PowerPoint.Application')",
    "from win32com.client import GetActiveObject\nxl = GetActiveObject('Excel.Application')",
    "from win32com.client import Dispatch\nwd = Dispatch('Word.Application')",
])
def test_sandbox_allows_office_code(good_code):
    assert oe.validate_code(good_code) is None


def test_clean_env_strips_secrets(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-123")
    monkeypatch.setenv("OPENROUTER_API_KEY", "secret-456")
    monkeypatch.setenv("FREEFALL_DEXTER_KEY", "secret-789")
    env = oe._clean_env()
    assert "GEMINI_API_KEY" not in env
    assert "OPENROUTER_API_KEY" not in env
    assert "FREEFALL_DEXTER_KEY" not in env


def test_exec_creates_real_pptx(tmp_path):
    script = """```python
from pptx import Presentation
from pptx.util import Inches
p = Presentation()
p.slide_width = Inches(13.333)
p.slide_height = Inches(7.5)
s = p.slides.add_slide(p.slide_layouts[6])
s.shapes.add_textbox(Inches(1), Inches(1), Inches(8), Inches(2)).text_frame.text = "Привет, мир!"
p.save("demo.pptx")
print("OUTPUT_FILE=demo.pptx")
print("SUMMARY=Создана презентация demo.pptx")
```"""
    res = asyncio.run(oe.run_office_task(FakeProvider(script=script), "Создай demo.pptx", results_dir=tmp_path))
    assert res.ok is True
    assert res.attempts == 1
    assert res.output_file == (tmp_path / "demo.pptx").resolve()
    assert res.output_file.stat().st_size > 0
    assert "demo.pptx" in res.summary


def test_exec_self_heals_after_error(tmp_path):
    bad = "print(1 / 0)"
    good = "from pathlib import Path\nPath('healed.txt').write_text('ok', encoding='utf-8')\nprint('OUTPUT_FILE=healed.txt')\nprint('SUMMARY=Исправлено')"

    class SeqProvider:
        def __init__(self):
            self.i = 0

        async def stream(self, messages, max_tokens=4096):
            out = bad if self.i == 0 else good
            self.i += 1
            yield out

    res = asyncio.run(oe.run_office_task(SeqProvider(), "Сделай файл", results_dir=tmp_path))
    assert res.ok is True
    assert res.attempts == 2
    assert (tmp_path / "healed.txt").read_text(encoding="utf-8") == "ok"
