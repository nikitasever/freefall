"""JSON-line bridge for Background Auto. No desktop control or audio files created."""
import asyncio
import json
import time
import re
import sys
from contextlib import aclosing
from pathlib import Path

from freefall.audio.sources import mic_chunks, read_wav
from freefall.audio.stt import make_stt
from freefall.config import load_config
from freefall.providers import get_provider
from freefall.voice_auto import Clarify, worker_error, Segmenter, plan


def emit(kind, **kwargs):
    print(json.dumps(dict(type=kind, **kwargs)), flush=True)


STOP = re.compile(r"(?:(?:фрифолл?|фри фолл?|freefall)[, :—]+)?(стоп|останови всё|останови все|stop|stop all)[.!?]*", re.I)
CANCEL = re.compile(r"(?:отмени|останови|стоп|cancel|stop)\s+(?:(?:задачу|задание|номер|task)\s+)*#?(\d+|один|два|три|четыре|пять|шесть)[.!?]*", re.I)
CONTROL = re.compile(
    r"(измени|замени|повтори|replace|retry)\s+(?:задачу|задание|task)\s+"
    r"(?:номер\s+)?#?(\d{1,5}|один|два|три|четыре|пять|шесть)\b[.,:!? —]*(.*)", re.I | re.S)


async def route(req, provider, stt, clip=None):
    try:
        text = req["text"] if clip is None else await asyncio.wait_for(stt.transcribe(*clip), 45)
        text = text.strip()
        if STOP.fullmatch(text):
            emit("stop")
            return True
        if text:
            emit("heard", text=text[:4000])
            if req.get("unified"):
                if clip is not None and text.startswith("/"):
                    raise Clarify("Служебные команды вводите текстом.")
                emit("unified", text=text)
                return False
            if req.get("privatePool"):
                if req.get("direct") and not CANCEL.fullmatch(text):
                    from freefall.direct import parse
                    parse(text)
                    emit("direct", text=text)
                    return False
                from freefall.isolated import plan as make_plan
                if re.fullmatch(r"восстанови очередь виртуальных машин[.!?]*", text, re.I):
                    if not req.get("vmOnly"):
                        raise Clarify("Выберите Auto - VM only.")
                    emit("restore")
                    return False
                control = CONTROL.fullmatch(text)
                if re.match(r"^(измени|замени|повтори|replace|retry)\s+(задачу|задание|task)\b", text, re.I):
                    if req.get("vmOnly") or not control:
                        raise Clarify("Укажите номер задачи в Auto - isolated.")
                    verb, value, new_text = control.groups()
                    number = int(value) if value.isdigit() else "ноль один два три четыре пять шесть".split().index(value.lower())
                    if verb.lower() in ("повтори", "retry"):
                        if new_text:
                            raise Clarify("Для повтора назовите только номер задачи.")
                        emit("retry", number=number)
                    else:
                        jobs = await asyncio.wait_for(make_plan(provider, new_text), 45)
                        emit("revise", number=number, jobs=jobs)
                    return False
                cancel = CANCEL.fullmatch(text)
                if cancel:
                    value = cancel[1].lower()
                    number = int(value) if value.isdigit() else "ноль один два три четыре пять шесть".split().index(value)
                    emit("cancel", number=number)
                    return False
                jobs = await asyncio.wait_for(make_plan(provider, text, vm_only=req.get("vmOnly") is True), 45)
                emit("batch", jobs=jobs)
                return False
            jobs = await asyncio.wait_for(plan(provider, text, req["targets"]), 45)
            emit("plan", jobs=jobs)
        else:
            emit("error", message="Речь не распознана.")
    except Clarify as exc:
        emit("error", message=str(exc))
    except Exception as exc:
        emit("error", message="Проверьте STT и Provider. Повторите команду. " + worker_error(exc))
    return False


def input65():
    import os
    if os.name!="nt":return mic_chunks()
    from freefall.audio.duplex65 import live
    return live(emit)

async def capture(queue):
    segmenter = Segmenter(getattr(queue, "end_frames", 38))
    from freefall.meter52 import Meter
    meter=Meter()
    notified=False
    async with aclosing(input65()) as stream:
        async for pcm, rate in stream:
            clip=segmenter.feed(pcm)
            if getattr(queue,"notify_speech",False):
                # Stop playback immediately on first active 30 ms frame. The
                # normal three-frame threshold still applies to transcription.
                if not notified and segmenter.speech:
                    notified=True
                    emit("speech_start")
                if notified and not segmenter.frames and not segmenter.speech:
                    notified=False
                    emit("speech_end")
            if getattr(queue,"meter52",False):
                level=meter.feed(pcm)
                if level is not None:emit("meter52",level=level)
            if clip is not None:
                if not clip or queue.full():
                    emit("error", message="Фраза слишком длинная или очередь заполнена. Повторите.")
                else:
                    queue.put_nowait((clip, rate))


async def run(req):
    if req.get("type") == "text" and req.get("privatePool") and not req.get("direct") and not req.get("unified"):
        command = req["text"].strip().lower()
        if command in ("/restore", "/discard"):
            emit(command[1:])
            return
    cfg = load_config()
    provider = None if req.get("direct") or req.get("unified") else get_provider(req["provider"], cfg)
    mode = req["type"]
    if mode == "text":
        return await route(req, provider, None)
    streaming=req["stt"]=="vosk:local"
    if streaming and (not req.get("unified") or not req.get("privatePool") or mode!="live"):
        emit("error",message="Vosk доступен в режиме Unified с живым микрофоном.")
        return
    stt = None if streaming else make_stt(req["stt"], cfg)
    if mode == "voice_file":
        if Path(req["path"]).stat().st_size > 32_000_000:
            raise ValueError("WAV too large")
        return await route(req, provider, stt, read_wav(req["path"]))
    if mode == "voice_record":
        chunks = []
        count = max(1, min(120, int(req["seconds"]))) * 1000 // 30
        async with aclosing(mic_chunks()) as stream:
            async for pcm, rate in stream:
                if not chunks:
                    emit("listening")
                chunks.append(pcm)
                if len(chunks) >= count:
                    break
        emit("processing")
        return await route(req, provider, stt, (b"".join(chunks), rate))
    if mode != "live":
        raise ValueError("Unknown input")
    queue = asyncio.Queue(3)
    if req.get("unified"):
        import os
        from freefall.memory9 import Preferences
        folder = Path(os.environ.get("LOCALAPPDATA") or Path.home()/".local/state") / "Freefall"
        from freefall.speed355 import profile,LEGACY
        queue.end_frames=profile().silence
        if profile() is LEGACY and Preferences(folder).values.get("режим")=="быстрый":
            queue.end_frames=23
    queue.notify_speech = bool(req.get("privatePool") and not req.get("vmOnly"))

    queue.meter52=queue.notify_speech and bool(req.get("unified"))
    async def consume():
        while True:
            if await route(req, provider, stt, await queue.get()):
                return

    # In the private pool, keep recognizing speech while a slow plan is pending.
    # Only explicit stop/cancel may overtake the ordered requests.
    pending = asyncio.Queue(3)

    async def recognize():
        from freefall.talk21 import Fragments
        fragments=Fragments()
        while True:
            try:
                clip = await queue.get()
                started = time.monotonic()
                if streaming:
                    task,started=clip
                    text=(await asyncio.wait_for(task,8)).strip()
                else:
                    text = (await asyncio.wait_for(stt.transcribe(*clip), 45)).strip()
                if req.get("unified"):
                    emit("timing", ms=round((time.monotonic()-started)*1000))
            except Exception:
                fragments.clear()
                emit("error", message="Проверьте Vosk на 127.0.0.1:2700. Повторите команду." if streaming else "Ошибка распознавания. Повторите команду.")
                continue
            if STOP.fullmatch(text):
                emit("stop")
                return
            if req.get("unified"):
                try:
                    text=fragments.add(text)
                except Clarify as exc:
                    emit("error",message=str(exc))
                    continue
                if text is None:
                    emit("fragment",message="Жду продолжения фразы до 12 секунд.")
                    continue
                if not text:
                    continue
            if req.get("unified") and text.startswith("/") :
                emit("error", message="Служебные команды вводите текстом.")
            elif CANCEL.fullmatch(text):
                await route(dict(req, text=text), provider, None)
            elif pending.full():
                emit("error", message="Очередь команд заполнена. Повторите.")
            else:
                pending.put_nowait(text)

    async def plan_in_order():
        while True:
            await route(dict(req, text=await pending.get()), provider, None)

    workers = [recognize(), plan_in_order()] if req.get("privatePool") else [consume()]
    if streaming:
        from freefall.audio import vosk355
        source=vosk355.capture(queue,input65(),emit)
    else:
        source=capture(queue)
    tasks = [asyncio.create_task(source), *(asyncio.create_task(w) for w in workers)]
    emit("listening")
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if streaming:
            while not queue.empty():
                task,_=queue.get_nowait()
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)


if __name__ == "__main__":
    try:
        asyncio.run(run(json.loads(sys.stdin.buffer.readline(262145).decode("utf-8-sig"))))
    except Exception as exc:
        emit("error", message="Проверьте микрофон, настройки и установку .[voice]. " + worker_error(exc))
        sys.exit(1)
