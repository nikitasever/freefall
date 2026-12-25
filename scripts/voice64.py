"""One persistent Russian SAPI stream. Partial hypotheses never dispatch work."""
import asyncio,threading,sys
from offline54 import Local
from freefall import flow64
from freefall._win32 import ensure_dpi_aware

def listen(loop,queue,stop):
    import pythoncom
    pythoncom.CoInitialize()
    try:
        from win32com.client import Dispatch,WithEvents
        def post(partial,result):
            phrase=Dispatch(result).PhraseInfo
            if partial or phrase.Rule.Confidence>=0:
                loop.call_soon_threadsafe(queue.put_nowait,(partial,phrase.GetText()))
        class Events:
            def OnHypothesis(self,StreamNumber,StreamPosition,Result):
                post(True,Result)
            def OnRecognition(self,StreamNumber,StreamPosition,RecognitionType,Result):
                post(False,Result)
        engine=Dispatch("SAPI.SpInprocRecognizer")
        tokens=engine.GetRecognizers("Language=419")
        if not tokens.Count:raise RuntimeError("Нужен русский SAPI с диктовкой. Доступен текстовый offline64.cmd.")
        engine.Recognizer=tokens.Item(0)
        engine.AudioInput=engine.GetAudioInputs().Item(0)
        context=engine.CreateRecoContext()
        sink=WithEvents(context,Events)
        grammar=context.CreateGrammar(64)
        grammar.DictationLoad()
        grammar.DictationSetState(1)
        print("Микрофон включён. Скажите «Поток» и поручение. Для выхода — «Поток выход».",flush=True)
        while not stop.wait(.012):pythoncom.PumpWaitingMessages()
        grammar.DictationSetState(0)
    except Exception as exc:loop.call_soon_threadsafe(queue.put_nowait,exc)
    finally:pythoncom.CoUninitialize()

async def main():
    ensure_dpi_aware()
    session=Local()
    if "--provider" in sys.argv:
        from freefall.config import load_config
        from freefall.providers import get_provider
        config=load_config()
        session.provider=get_provider(config.provider,config)
        print("Генерация содержания через",config.provider)
    flow=flow64.get(session)
    queue=asyncio.Queue()
    stop=threading.Event()
    thread=threading.Thread(target=listen,args=(asyncio.get_running_loop(),queue,stop),daemon=True)
    thread.start()
    try:
        while True:
            event=await queue.get()
            if isinstance(event,Exception):
                print("SAPI недоступен.",event)
                break
            partial,text=event
            if not partial and flow64.words(text)=="поток выход":break
            try:flow.hear(text,partial)
            except Exception as exc:print("Проверьте поручение.",exc)
    finally:
        stop.set()
        await session.close()
        thread.join(timeout=2)

if __name__=="__main__":asyncio.run(main())
