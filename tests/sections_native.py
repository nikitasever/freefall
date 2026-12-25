"""Real Windows integration tests, isolated instances only."""
import subprocess, tempfile, time, os
from pathlib import Path
from freefall import map58
from freefall._win32 import ensure_dpi_aware
import psutil
ensure_dpi_aware()


def check(exe, args, parent=None):
    app = exe.name.lower()
    if any(p.info["name"].lower()==app for p in psutil.process_iter(["name"]) if p.info["name"]):
        raise RuntimeError("Close existing instance before testing " + app)
    info = subprocess.STARTUPINFO()
    info.dwFlags = subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 4
    with tempfile.TemporaryDirectory() as folder:
        child = subprocess.Popen([str(exe), *args], startupinfo=info)
        try:
            time.sleep(3)
            ui = map58.Reader(app,lambda:True)
            assert ui.win.proc.pid == child.pid
            def ask(command):
                result = map58.run(**map58.parse(command)["map58"],root=Path(folder),alive=lambda:True,
                                   report=lambda *args:print(*args,flush=True))
                print(result,flush=True)
                return result
            ask("структура "+app)

            if not parent:
                with tempfile.TemporaryDirectory() as d:
                    (Path(d)/"Sample"/"Nested").mkdir(parents=True)
                    check(Path(os.environ["ProgramFiles"])/"7-Zip"/"7zFM.exe",[d],child)
            else:
                import json
                data = json.loads(next(Path(folder).rglob("*.json")).read_text("utf8"))
                assert "Добавить" in data["toolbar"] and "Файл/Открыть" in data["menu"]
                assert map58.Reader("msinfo32.exe",lambda:True).win.proc.pid==parent.pid
                ask("поручение в 7zFM.exe проверь Добавить; проверь Файл/Открыть; проверь Извлечь")
                focus = ui.win.gui.GetForegroundWindow()
                root = "Сведения о системе"
                branch = root+"/Компоненты"
                sub = branch+"/Мультимедиа"
                def task(steps):
                    ask("поручение в msinfo32.exe "+steps+", подтверждаю")
                    assert ui.win.gui.GetForegroundWindow()==focus
                task(f"раскрой {branch}; исследуй {sub}; выбери {sub}; выбери {root}; сверни {branch}")
                entries = [json.loads(f.read_text("utf8")) for f in Path(folder).rglob("*.json")]
                record, = [e for e in entries if len(e["verified"])==5]
                assert any(n.startswith(sub+"/") for n in record["verified"][1]["paths"])
                assert sub not in record["tree"]
                task("меню Правка/Скрыть поиск -> исчез Поиск только в именах категорий")
                assert not any(n.visible and n.role==50002 for n in map58.Reader("msinfo32.exe",lambda:True).snapshot()[0])
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=10)


if __name__=="__main__":
    check(Path(os.environ["SystemRoot"])/"System32"/"msinfo32.exe",[])
