import hashlib
import json
from pathlib import Path
import zipfile
import pytest


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import setup22
    def stub(folder, report):
        py = folder / setup22.PY
        py.parent.mkdir(parents=True)
        py.touch()
    monkeypatch.setattr(setup22, "prepare", stub)
    return setup22


def package(home, version, bad=None):
    updates = home / "Updates"
    updates.mkdir(exist_ok=True)
    file = updates / f"Freefall-{version}.zip"
    with zipfile.ZipFile(file, "w") as z:
        z.writestr("Freefall-v22/BUILD.txt", str(version))
        for name in ("scripts/start-local.ps1", "scripts/setup22.py",
                     "clients/target/release/freefall-windows.exe", "pyproject.toml"):
            z.writestr("Freefall-v22/" + name, "")
        if bad:
            z.writestr("Freefall-v22/" + bad, "")
    (updates / "latest.json").write_text(json.dumps(dict(
        build=version, sha256=hashlib.sha256(file.read_bytes()).hexdigest())))
    return file


def test_update_and_rollback(tmp_path, setup):
    setup.install(tmp_path, package(tmp_path, 1), True, print)
    before = setup.read_state(tmp_path)
    assert not setup.update(tmp_path, print)
    package(tmp_path, 2)
    assert setup.update(tmp_path, print)
    assert setup.read_state(tmp_path)["version"] == 2
    setup.rollback(tmp_path)
    assert not setup.update(tmp_path, print)
    assert setup.read_state(tmp_path)["current"] == before["current"]


@pytest.mark.parametrize("bad", ["../outside", "Results/private", "C:/file", "a\\..\\f", "a./data"])
def test_bad_path(tmp_path, setup, bad):
    with pytest.raises(ValueError):
        setup.install(tmp_path, package(tmp_path, 1, bad), False, print)
    assert not setup.read_state(tmp_path)


def test_corrupt_and_failed_update(tmp_path, setup, monkeypatch):
    setup.install(tmp_path, package(tmp_path, 1), True, print)
    before = setup.read_state(tmp_path)
    package(tmp_path, 2).write_bytes(b"tampered")
    with pytest.raises(ValueError):
        setup.update(tmp_path, print)
    package(tmp_path, 2)
    def fail(*args):
        raise RuntimeError()
    monkeypatch.setattr(setup, "prepare", fail)
    with pytest.raises(RuntimeError):
        setup.update(tmp_path, print)
    assert setup.read_state(tmp_path) == before
