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
                assert "Файл/Открыть" in ask("цель в 7zFM.exe найди Добавить затем найди Файл/Открыть затем найди Извлечь")
                focus = ui.win.gui.GetForegroundWindow()
                def task(body):
                    result = ask("цель в msinfo32.exe "+body+", подтверждаю")
                    assert ui.win.gui.GetForegroundWindow()==focus
                    return result
                result = task("открой раздел Мультимедиа затем открой раздел Сведения о системе")
                assert "Компоненты/Мультимедиа" in result
                ask("поручение в msinfo32.exe сверни Сведения о системе/Компоненты, подтверждаю")
                repeat = task("открой раздел Мультимедиа затем открой раздел Сведения о системе")
                assert "действий 3 " in repeat and "действий 5 " in result
                assert "действий 0 " in task("открой раздел Сведения о системе")
                opt = "Поиск только в именах категорий"
                reader = map58.Reader("msinfo32.exe",lambda:True)
                checkbox, = [n for n in reader.snapshot()[0] if n.role==50002 and n.name==opt]
                before = reader.satisfied(checkbox,"toggle",True)
                verbs = ["включи","выключи"]
                if before:
                    verbs.reverse()
                result = task(f"{verbs[0]} флажок {opt} затем {verbs[1]} флажок {opt}")
                assert "действий 2 " in result and reader.satisfied(checkbox,"toggle",before)
                task("выполни команду Скрыть поиск -> исчез Поиск только в именах категорий")
                assert not any(n.visible and n.role==50002 for n in map58.Reader("msinfo32.exe",lambda:True).snapshot()[0])
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=10)


if __name__=="__main__":
    check(Path(os.environ["SystemRoot"])/"System32"/"msinfo32.exe",[])
