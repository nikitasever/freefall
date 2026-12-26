import array
import asyncio
import json
import math
import os
from pathlib import Path
import subprocess
import sys

import pytest

from freefall.audio.cleanup import MicFilter
from freefall.audio.vad import rms_dbfs
from freefall.isolated import Pool
from freefall.recovery import Journal
from freefall.voice_auto import Clarify


def job(text, after=None):
    return dict(app="notes", text=text, after=after or [], query="")


def test_quiet_noise_and_voice(monkeypatch):
    monkeypatch.delenv("FREEFALL_DENOISE", raising=False)
    for rate in (16000, 24000):
        filt = MicFilter(rate)
        def tone(freq, amp):
            return array.array("h", (round(amp*math.sin(2*math.pi*i*freq/rate))
                                     for i in range(rate*30//1000))).tobytes()
        noise = tone(1000, 330)
        for _ in range(70):
            filtered = filt.process(noise)
        assert rms_dbfs(filtered) < rms_dbfs(noise)-15
        voice = tone(300, 6000)
        assert rms_dbfs(filt.process(voice)) > rms_dbfs(voice)-2
        assert len(filt.process(voice)) == len(voice)
    monkeypatch.setenv("FREEFALL_DENOISE", "0")
    assert MicFilter(rate).process(noise) == noise


def test_restore_chain_and_clear(tmp_path):
    async def case():
        seen = []
        async def run(j, context):
            seen.append((j["text"], context))
            return j["text"], "ok"
        notify = lambda *a, **k: None
        first = Journal(tmp_path, "same", tmp_path)
        with pytest.raises(Clarify):
            Journal(tmp_path, "same", tmp_path)
        pool = Pool(run, notify, limit=0)
        pool.checkpoint = first.save
        pool.submit([job("one"), job("two", [1]), job("three", [1, 2])])
        pool.entries[1].state = "done"
        pool.entries[1].result = "saved"
        pool.pump()
        pool.revise(2, [job("revised")])
        token = pool.entries[2].output_id
        first.close()
        wrong = Journal(tmp_path, "wrong", tmp_path)
        other = Pool(run, notify)
        with pytest.raises(Clarify):
            wrong.restore(other)
        assert not other.entries and wrong.path.exists()
        wrong.close()
        second = Journal(tmp_path, "same", tmp_path)
        other.checkpoint = second.save
        second.restore(other)
        assert other.entries[2].output_id == token
        while other.entries:
            await asyncio.sleep(0)
        assert seen == [("revised", ["saved"]), ("three", ["saved", "revised"])]
        assert not second.path.exists()
        second.close()
    asyncio.run(asyncio.wait_for(case(), 5))


def test_cancel_not_recovered(tmp_path):
    log = Journal(tmp_path, "same", tmp_path)
    pool = Pool(None, lambda *a, **k: None, limit=0)
    pool.checkpoint = log.save
    pool.submit([job("first"), job("dependent", [1])])
    pool.cancel(1)
    assert not log.path.exists()
    log.path.write_bytes(b"bad")
    empty = Pool(None, lambda *a, **k: None)
    with pytest.raises(Clarify):
        log.restore(empty)
    assert not empty.entries
    log.close()


def test_interrupt_before_stt(monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import voice_auto
    async def stream():
        for pcm in [b"\x00\x20"*480]*12 + [bytes(960)]*40:
            yield pcm, 16000
    monkeypatch.setattr(voice_auto, "input65", stream)
    monkeypatch.setattr(voice_auto, "mic_chunks", stream)
    queue = asyncio.Queue()
    queue.notify_speech = True
    asyncio.run(voice_auto.capture(queue))
    assert [json.loads(x)["type"] for x in capsys.readouterr().out.splitlines()] == ["speech_start", "speech_end"]
    assert queue.qsize() == 1


def test_worker_restart(tmp_path):
    import shutil
    root = Path(__file__).resolve().parents[1]
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("isolated_worker.py", "draw_background.py", "preview_paint.py", "voice_auto.py"):
        shutil.copy(root / "scripts" / name, scripts)
    env = dict(os.environ, LOCALAPPDATA=str(tmp_path), PYTHONPATH=str(root / "src"))
    # Hold the first step until the parent closes stdin, independent of CPU speed.
    runner = scripts / "slow_worker.py"
    runner.write_text("import asyncio, isolated_worker as w\n"
                      "async def hold(*a, **k): await asyncio.Event().wait()\n"
                      "w.execute = hold\nasyncio.run(w.main())\n")
    def call(req, stop=False):
        result = subprocess.run([sys.executable, "-X", "utf8", str(runner)],
                                input=(json.dumps(req)+"\n"+('{"type":"stop"}\n' if stop else "")).encode(), env=env, capture_output=True,
                                check=True, timeout=15)
        return [json.loads(x) for x in result.stdout.splitlines()]
    batch = dict(type="batch", provider="fake:demo", jobs=[job("first")])
    assert call(batch)[0]["state"] == "queued"
    assert call(batch)[0]["type"] == "error"
    assert call(dict(type="restore", provider="fake:demo"))[0]["state"] == "queued"
    assert call(dict(type="discard", provider="fake:demo"))[0]["type"] == "notice"
    assert call(dict(type="restore", provider="fake:demo"))[0]["type"] == "error"
    assert call(batch, stop=True)[0]["state"] == "queued"
    assert call(dict(type="restore", provider="fake:demo"))[0]["type"] == "error"


def test_recovery_never_overwrites_published_file(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import isolated_worker
    token = "e"*32
    path = tmp_path / ("notes-" + token + ".txt")
    path.write_text("saved")
    with pytest.raises(Clarify):
        asyncio.run(isolated_worker.execute(None, job("again"), [], root=tmp_path, output_id=token))
    assert path.read_text() == "saved"
