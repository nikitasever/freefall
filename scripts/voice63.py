"""Explicit opt-in local Windows SAPI dictation. No recording or network provider."""
import asyncio,threading
from offline54 import Local
from freefall import route60
from freefall._win32 import ensure_dpi_aware

def listen(loop,queue,stop):
    import pythoncom
    pythoncom.CoInitialize()
    try:
        from win32com.client import Dispatch,WithEvents
        class Events:
            def OnRecognition(self,StreamNumber,StreamPosition,RecognitionType,Result):
                phrase=Result.PhraseInfo
                if phrase.Rule.Confidence>=0:
                    loop.call_soon_threadsafe(queue.put_nowait,phrase.GetText())
        engine=Dispatch("SAPI.SpInprocRecognizer")
        tokens=engine.GetRecognizers("Language=419")
        if not tokens.Count:raise RuntimeError("Не найден русский распознаватель Windows SAPI. Используйте offline63.cmd.")
        engine.Recognizer=tokens.Item(0)
        engine.AudioInput=engine.GetAudioInputs().Item(0)
        context=engine.CreateRecoContext()
        sink=WithEvents(context,Events)
        grammar=context.CreateGrammar(63)
        grammar.DictationLoad()
        grammar.DictationSetState(1)
        print("Микрофон включён. Начните со слова «Студия». Выход — «Студия выход».",flush=True)
        while not stop.wait(.03):pythoncom.PumpWaitingMessages()
        grammar.DictationSetState(0)
    except Exception as exc:loop.call_soon_threadsafe(queue.put_nowait,exc)
    finally:pythoncom.CoUninitialize()

async def main():
    ensure_dpi_aware()
    session=Local()
    queue=asyncio.Queue()
    stop=threading.Event()
    thread=threading.Thread(target=listen,args=(asyncio.get_running_loop(),queue,stop),daemon=True)
    thread.start()
    try:
        while True:
            text=await queue.get()
            if isinstance(text,Exception):
                print("SAPI недоступен.",text)
                break
            if not text.lower().startswith("студия"):continue
            if text.lower().replace(",","").rstrip(".!?")=="студия выход":break
            try:
                from freefall.conductor63 import handle
                if not handle(session,text):print("Команда не распознана.")
            except Exception as exc:print("Проверьте поручение.",exc)
    finally:
        stop.set()
        await session.close()
        thread.join(timeout=2)

if __name__=="__main__":asyncio.run(main())
