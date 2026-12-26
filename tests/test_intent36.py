import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import pytest
from freefall.live import intent36 as r
from freefall.live.agent import LiveAgent
from freefall import paint,illustration36
from freefall.providers.gemini_live import LiveSessionConfig,build_setup_message


@pytest.mark.parametrize("speech,expected",[
    ("Открой Microsoft Word.",("open","Word")),
    ("Открой майкрософт ворд",("open","Word")),
    ("Открои мне YouTube.",("open","YouTube")),
    ("Откроем Microsoft Edge.",("open","Microsoft Edge")),
    ("Открой YouTube в браузере и выведи на передний план.",("open","YouTube")),
    ("Открой Ютуб",("open","YouTube")),
    ("YouTube открой.",("open","YouTube")),
    ("Открой Ютуб в новой вкладке",("open","YouTube")),
    ("Полистай ленту.",("scroll",-3)),
    ("Прокрути страницу вверх",("scroll",3)),
    ("Железного человека рисуй теперь.",("draw","Нарисуй железного человека")),
    ("Открой.",None),("Несу 104.",None),("Зачем ты открыл AnyDesk?",None),
    ("Не открывай Word",None),("Нарисуй форт.",None)])
def test_route(speech,expected):
    assert r.route(speech)==expected


@pytest.mark.parametrize("speech",["Открой Энтовис.","А теперь откупает.","Открой","Krój tu.","Зачем ты открыл мне индекс?"])
def test_no_anydesk(speech):
    assert r.blocked(speech,"act",dict(lines=['open "AnyDesk"']))
    assert r.blocked(speech,"task",dict(text="Открой AnyDesk"))


def test_wrong_draw():
    for t in ("Живи в человеке.","Открой Microsoft Word.","Несу 104."):
        assert r.blocked(t,"task",dict(text="Нарисуй человека"))
    assert not r.blocked("Открой AnyDesk","act",dict(lines=['open "AnyDesk"']))


def test_stt():
    cfg=LiveSessionConfig(input_audio_transcription=True,speech_locale="ru-RU")
    setup=build_setup_message("gemini-4-live",cfg)["setup"]
    assert setup["inputAudioTranscription"]["languageCodes"]==["ru-RU"]


def test_drawing():
    plan=paint.paths(illustration36.composition("Нарисуй футуристичную модель Су-34 в новом Paint"))
    assert 50<len(plan)<=80
    assert illustration36.composition("Нарисуй Су-34 над морем") is None


def test_dispatch_once(monkeypatch):
    async def case():
        session=NS(mode="drive",target_app=None,clock=NS(now=lambda:10))
        a=LiveAgent(session,NS(name="gemini-live:gemini-4-live"),None,None)
        a.request_text="Открой Microsoft Word."
        a.request_at=9
        a.tool_act=AsyncMock(return_value={"ok":True})
        bad=AsyncMock()
        ev=NS(name="task",args={"op":"delegate","text":"Нарисуй Word"})
        assert (await a._dispatch36(ev,bad))["ok"]
        assert not (await a._dispatch36(ev,bad))["ok"]
        a.tool_act.assert_awaited_once_with(['open "Word"'])
        bad.assert_not_called()
    monkeypatch.setattr("sys.platform","win32")
    asyncio.run(case())


def test_existing_tab(monkeypatch):
    monkeypatch.setattr(r,"activate_tab",lambda *a:False)
    monkeypatch.setattr(r,"browser_tabs",lambda value:[(11,42,45)])
    monkeypatch.setattr(r,"foreground_tab",lambda tabs,site:tabs[0][1:])
    session=NS(displays={},guard_tripped=lambda:False)
    frame=NS(meta={"region":[0,0,500,500]},width=500,height=500)
    def line(text):
        return asyncio.run(r.desktop_line(session,r.route(text),text,frame,set(),lambda:True))
    assert line("Открой YouTube")=="click 42 45"
    assert line("Открой YouTube в новой вкладке")=='open "YouTube"'
    monkeypatch.setattr(r,"scroll_point",lambda *_:(32,44))
    assert line("Полистай ленту")=="scroll 32 44 0 -3"


def test_stop_loop_until_new_speech(monkeypatch):
    async def case():
        session=NS(mode="drive",target_app=None,clock=NS(now=lambda:10),emit=AsyncMock())
        a=LiveAgent(session,NS(name="gemini-live:test",send_tool_result=AsyncMock()),None,None)
        a.tool_act=AsyncMock(return_value={"ok":True})
        a.tool_find=AsyncMock()
        async def say(t):
            await a._on_event(NS(kind="transcript_in",text=t,final=True))
        await say("Нет Google Chrome, есть Microsoft Edge.")
        for n in ("find","act","find","act"):
            await a._tool(NS(name=n,args={},call_id=n))
        a.tool_act.assert_not_called()
        a.tool_find.assert_not_called()
        assert sum(c.kwargs.get("role")=="agent" for c in session.emit.await_args_list)==1
        await say("Открой Word")
        await a._tool(NS(name="find",args={},call_id="new"))
        a.tool_act.assert_awaited_once_with(['open "Word"'])
        assert a._choice36("Открой YouTube")==a._choice36("На экран выведи мне.")
    monkeypatch.setattr("sys.platform","win32")
    asyncio.run(case())


def test_freefall_covers_first_tab(monkeypatch):
    gui=NS(IsIconic=lambda h:False,GetForegroundWindow=lambda:10,
           WindowFromPoint=lambda pt:99 if pt[0]==822 else 10,
           GetAncestor=lambda h,level:h)
    monkeypatch.setitem(__import__("sys").modules,"win32gui",gui)
    tabs=[(10,822,20),(10,1388,20)]
    monkeypatch.setattr(r,"browser_tabs",lambda site:tabs)
    assert r.foreground_tab(tabs,"YouTube")== (1388,20)


def test_queue_site_while_drawing():
    s=NS(job=NS(done=lambda:False),consent=True,target_app=None,stopping=False,guard_tripped=lambda:False)
    agent=NS(s=s,pending_jobs={},tool_task=AsyncMock(return_value={"ok":True}))
    result=asyncio.run(r.perform(agent,("open","YouTube"),"Открой мне YouTube"))
    assert result["ok"] and "В очереди" in result["note"]
    agent.tool_task.assert_awaited_once_with("delegate","Открой YouTube")


def test_selected_tab_needs_no_click(monkeypatch):
    assert r.route("Открой Google.")==r.route("Переключи меня на вкладку Гугл")==("open","google.com")
    assert r.tab_title("Google","google.com")
    assert not r.tab_title("Google Chrome","google.com")
    monkeypatch.setattr(r,"browser_tabs",lambda site:[(10,None,None)])
    monkeypatch.setattr(r,"activate_tab",lambda tabs,site,valid:valid())
    session=NS(guard_tripped=lambda:False)
    assert asyncio.run(r.desktop_line(session,("open","google.com"),"Открой Google",None,set(),lambda:True)) is None


@pytest.mark.parametrize("text",["Листай ещё страницу.","Ещё листни страницу.","Страницу листай.","Пролистай страницу."])
def test_scroll9(text):
    assert r.route(text)==("scroll",-3)


@pytest.mark.parametrize("text,op",[("Новый документ создай","new"),("Создай новый документ в Word","new"),
    ("Напиши статью про кадры.","article"),("Этого очень мало, пиши больше, ну, полноценную статью написать.","extend")])
def test_word9(text,op):
    assert r.route(text)==("word",op)
    assert r.route("Не "+text) is None


def test_word_denied_before_mutation(monkeypatch):
    from freefall.live import word36
    s=NS(validate_mode=lambda m:None,consent=True,mode="drive",target_app=None,local=False,
         stopping=False,guard_tripped=lambda:False,job=None,request=AsyncMock(return_value=False))
    a=NS(s=s,turn36=1,act_lock=asyncio.Lock(),closed=False,pending_jobs={})
    monkeypatch.setattr(word36,"word_call",lambda *a:pytest.fail("unexpected edit"))
    assert not asyncio.run(word36.perform(a,"new","Новый документ"))["ok"]
    assert s.request.await_args.kwargs["cmd_id"] is None


def test_user_reported_live_phrases():
    from freefall.act.window_grid import GridSpec

    assert r.route("ютуб открой") == ("open", "YouTube")
    assert r.route("начинай скролить ленту") == ("scroll", -3)
    assert r.route("ютуб начинай прокручивать") == ("compound", (("open", "YouTube"), ("scroll", -3)))
    assert r.route("теперь раздели экран на 4 окна") == ("tile", GridSpec(2, 2))
    assert r.route("раздели экран мне и открой ютуб. начинай скролить ленту") == (
        "compound",
        (("tile", GridSpec(2, 1)), ("open", "YouTube"), ("scroll", -3)),
    )


def test_live_send_text_handles_tile_natively(monkeypatch):
    async def case():
        from freefall.act.window_grid import GridSpec

        session = NS(mode="drive", target_app=None, clock=NS(now=lambda: 10), emit=AsyncMock())
        backend = NS(name="gemini-live:gemini-4-live", send_text=AsyncMock())
        a = LiveAgent(session, backend, None, None)
        called = []

        async def fake_perform(agent, choice, text):
            called.append((choice, text))
            return {"ok": True, "note": "Сетка 2x2: 4/4 за 120.0 мс."}

        monkeypatch.setattr("sys.platform", "win32")
        monkeypatch.setattr(r, "perform", fake_perform)
        await a.send_text("теперь раздели экран на 4 окна")
        assert called == [(("tile", GridSpec(2, 2)), "теперь раздели экран на 4 окна")]
        backend.send_text.assert_not_awaited()
        session.emit.assert_awaited()
        assert "2x2" in session.emit.await_args.kwargs["text"]

    asyncio.run(case())


def test_voice_log_system_apps_start_menu_and_spanish_stt():
    assert r.route("Abre YouTube.") == ("open", "YouTube")
    assert r.route("Открой браузер.") == ("open", "Microsoft Edge")
    assert r.route("Открой командную строку.") == ("open", "cmd")
    assert r.route("Открой проводник.") == ("open", "explorer")
    assert r.route("Открой калькулятор.") == ("open", "calc")
    assert r.route("Открой диспетчер задач.") == ("open", "taskmgr")
    assert r.route("Открой пуск.") == ("key", "win")
    assert r.route("Открой мандрагору.") is None
    clar = r.clarify_unknown_open("Открой мандрагору.")
    assert clar is not None and "мандрагору" in clar
    assert r.clarify_unknown_open("Открой AnyDesk.") is None


def test_paint_render_plan_works_without_scripts_on_sys_path():
    plan = paint.paths(["rect #ed1c24 200 200 400 400", "fill #ffc90e 300 300"])
    img = paint.render_plan(plan)
    assert img.size == (961, 721)


def test_browser_navigation_search_and_address_bar_rescue(monkeypatch):
    assert r.route("Закрой браузер.") == ("close_app", "Microsoft Edge")
    assert r.route("Закрой вкладку.") == ("key", "ctrl+w")
    assert r.route("Обнови страницу.") == ("key", "f5")
    assert r.route("Извини, обратно.") == ("key", "alt+left")
    assert r.route("Нет, вернись обратно.") == ("key", "alt+left")
    assert r.route("вперед") == ("key", "alt+right")
    assert r.route("Открой сайт Новая Жизнь.") == ("browse", "новая жизнь")
    assert r.route("Открой сайт wikipedia.org") == ("browse", "wikipedia.org")
    assert r.route("загугли Новая Ижора") == ("browse", "новая ижора")
    assert r.route("Найди в интернете погода спб") == ("browse", "погода спб")
    assert r.route("Открой сайт YouTube") == ("open", "YouTube")

    async def case():
        monkeypatch.setattr("sys.platform", "win32")
        a = LiveAgent(NS(mode="drive", target_app=None, clock=NS(now=lambda: 10)), NS(name="gemini-live:t"), None, None)
        line, err = await a._resolve_line('click @"Адресная строка"')
        assert (line, err) == ("press ctrl+l", None)
        line2, err2 = await a._resolve_line('click @"address bar"')
        assert (line2, err2) == ("press ctrl+l", None)

    asyncio.run(case())


def test_phonetic_youtube_refined_site_and_chat_ping():
    assert r.route("Открою ту.") == ("open", "YouTube")
    assert r.route("Открой Юб.") == ("open", "YouTube")
    assert r.route("Открой юту.") == ("open", "YouTube")
    assert r.route("Я тебе говорю открыть сайт Новая Ижора, который находится в Славянке.") == (
        "browse",
        "новая ижора славянке",
    )
    assert r.route("Открой сайт Новая Ижора в Славянке") == ("browse", "новая ижора в славянке")
    assert r.is_chat_ping("проверка")
    assert r.is_chat_ping("Привет!")
    assert not r.is_chat_ping("Открой YouTube")


def test_close_app_scroll_typos_and_visible_pair():
    assert r.route("Я говорю, закрой Paint.") == ("close_app", "Paint")
    assert r.route("Закрой блокнот") == ("close_app", "Notepad")
    assert r.route("Закрой командную строку") == ("close_app", "cmd")
    assert r.route("Paint открой только.") == ("open", "Paint")
    assert r.route("Пролитай ленту.") == ("scroll", -3)
    assert r.route("Летай дальше, летай, думай. Прокручивай.") == ("scroll", -3)
    assert r.route("Ну, чтобы было видно и браузер, и Paint.") == ("window_pair", ("браузер", "paint", False))
    assert r.route("Летай на самолёте") is None


def test_verbless_grid_correction_search_and_chatgpt_compound():
    from freefall.act.window_grid import GridSpec

    assert r.route("экран на две части") == ("tile", GridSpec(2, 1))
    assert r.route("на 4 части") == ("tile", GridSpec(2, 2))
    assert r.route("Говорю, открой мне YouTube.") == ("open", "YouTube")
    assert r.route("Не Новый Журнал, а Нойшванштайн.") == ("browse", "нойшванштайн")
    assert r.route("Теперь на четыре части открой ещё и ChatGPT.") == (
        "compound",
        (("open", "ChatGPT"), ("tile", GridSpec(2, 2))),
    )
    assert r.route("Используй функцию Windows Разделить экран. Paint и браузер.") == (
        "window_pair",
        ("paint", "браузер", False),
    )


def test_questions_paint_compound_and_tile_error_message(monkeypatch):
    from freefall.act.window_grid import GridSpec
    import freefall.act.window_grid as wg

    # Capability questions must never trigger execution.
    assert r.route("Ты можешь разделить на четыре части?") is None
    assert r.route("Можно ли разделить экран?") is None
    # New natural Russian grid phrasing + direct Paint compound.
    assert r.route("Раздели экран мой дисплея на две части.") == ("tile", GridSpec(2, 1))
    assert r.route("Делай на три части") == ("tile", GridSpec(3, 1))
    assert r.route("Хорошо, открой Paint и нарисуй дом.") == ("draw", "Нарисуй дом")

    async def case():
        monkeypatch.setattr(
            wg,
            "tile_windows",
            lambda spec, dry_run=False: {
                "ok": False,
                "grid": "2x2",
                "requested": 4,
                "placed": 0,
                "available": 2,
                "elapsed_ms": 0.0,
                "error": "not enough distinct windows",
            },
        )
        session = NS(
            mode="drive",
            consent=True,
            stopping=False,
            validate_mode=lambda m: None,
            guard_tripped=lambda: False,
        )
        agent = NS(s=session)
        res = await r.perform(agent, ("tile", GridSpec(2, 2)), "Раздели экран на четыре части.")
        assert res["ok"] is False
        assert "Недостаточно открытых окон для сетки 2x2" in res["error"]
        assert "найдено 2, нужно 4" in res["error"]
        assert "4 окна YouTube" in res["error"]

    asyncio.run(case())


def test_latest_log_russian_notes_search_guard_youtube_stt_and_volume():
    # Phonetic YouTube STT drift ("туп", "ютуп").
    assert r.route("Запусти туп.") == ("open", "YouTube")
    assert r.route("Открой ютуп") == ("open", "YouTube")
    # Volume step keys require explicit "звук" / "громкость" so stray STT "потише" never changes system volume.
    assert r.route("Сделай потише.") is None
    assert r.route("потише") is None
    assert r.route("Сделай громче") is None
    assert r.route("Сделай звук потише.") == ("volume", ("volumedown", 3))
    assert r.route("Сделай громкость погромче") == ("volume", ("volumeup", 3))
    assert r.route("Убавь звук") == ("volume", ("volumedown", 3))
    assert r.route("Прибавь громкость") == ("volume", ("volumeup", 3))
    # Cross-browser replay ("сделай то же самое, но в Яндексе").
    assert r.route("Сделай то же самое, но в Яндексе. Яндекс браузер открой и там то же самое открой.") == (
        "replay_in_browser",
        "Yandex",
    )
    assert r.route("Открой ту же страницу в Edge") == ("replay_in_browser", "Microsoft Edge")
    assert "browser" in r.BROWSER_EXES
    assert r._CLOSE_EXE_MAP["Yandex"] == ("browser.exe",)
    # On-page find requests must NOT open Google web searches.
    assert r.route("Найди в данном счетчике показания и страницу.") is None
    assert r.route("Найди документ отчётности.") is None
    assert r.route("Найди на странице кнопку Войти") is None
    # Explicit web searches and short queries still browse immediately.
    assert r.route("загугли Новая Ижора") == ("browse", "новая ижора")
    assert r.route("Найди в интернете погода спб") == ("browse", "погода спб")
    assert r.route("найди погода спб") == ("browse", "погода спб")

    # Scroll returns clean Russian note (never internal English instruction).
    async def check_scroll_note():
        session = NS(
            mode="drive",
            consent=True,
            target_app=None,
            stopping=False,
            displays={},
            clock=NS(now=lambda: 10),
            validate_mode=lambda m: None,
            guard_tripped=lambda: False,
            job=None,
            ring=NS(newest=lambda: NS(width=500, height=500, meta={})),
            live_act=AsyncMock(return_value=["ok"]),
        )
        agent = NS(
            s=session,
            pending_jobs={},
            act_lock=asyncio.Lock(),
            visited36=set(),
            request_text="Пролистать страницу вниз.",
            turn36=1,
            closed=False,
        )
        orig_dl = r.desktop_line
        r.desktop_line = AsyncMock(return_value="scroll 250 250 0 -3")
        try:
            res = await r.perform(agent, ("scroll", -3), "Пролистать страницу вниз.")
        finally:
            r.desktop_line = orig_dl
        assert res["ok"] is True
        assert res["note"] == "Прокручиваю страницу вниз."
        assert "Check the screen" not in res["note"]

    asyncio.run(check_scroll_note())


def test_close_prefix_alt_f4_guard_and_clamped_grid_message(monkeypatch):
    from freefall.act.window_grid import GridSpec
    import freefall.act.window_grid as wg

    assert r.route("О'кей, закрой Яндекс Браузер.") == ("close_app", "Yandex")
    assert r.route("Окей, закрой Paint") == ("close_app", "Paint")
    assert r.route("Выведи на экран и раздели на три части.") == ("tile", GridSpec(3, 1))

    async def case():
        monkeypatch.setattr("sys.platform", "win32")
        # Named-app close request with blind alt+f4 MUST redirect to safe close_app instead of killing Edge.
        session = NS(mode="drive", target_app=None, consent=True, stopping=False, clock=NS(now=lambda: 10.0), guard_tripped=lambda: False)
        a = LiveAgent(session, NS(name="gemini-live:test"), None, None)
        a.request_text = "Закрой Яндекс Браузер."
        a.request_at = 9.0
        called = []
        async def fake_perform(agent, choice, req):
            called.append(choice)
            return {"ok": True, "note": "Закрываю Yandex."}
        monkeypatch.setattr(r, "perform", fake_perform)
        res = await a.tool_act(["press alt+f4"])
        assert res["ok"] is True
        assert called == [("close_app", "Yandex")]

        # Clamped 3x1 grid gives a clear min-width explanation in Russian.
        monkeypatch.setattr(
            wg,
            "tile_windows",
            lambda spec, dry_run=False: {
                "ok": False,
                "grid": "3x1",
                "requested": 3,
                "placed": 1,
                "clamped_titles": ["Yandex", "Paint"],
                "elapsed_ms": 2.0,
            },
        )
        session.validate_mode = lambda m: None
        res_grid = await orig_perform(NS(s=session), ("tile", GridSpec(3, 1)), "раздели на три части")
        assert res_grid["ok"] is False
        assert "минимальную ширину Windows" in res_grid["error"]

    orig_perform = r.perform
    asyncio.run(case())


def test_antigravity_alias_clarify_strip_and_russian_compound_note():
    from freefall.act.window_grid import GridSpec

    assert r.route("Теперь открой Антиравити и раздели на два экрана.") == (
        "compound",
        (("open", "Antigravity"), ("tile", GridSpec(2, 1))),
    )
    clar = r.clarify_unknown_open("Открой неизвестную и раздели на два экрана")
    assert clar == "Не знаю приложение «неизвестную». Уточните название программы или сайта?"

    async def case():
        agent = NS(
            tool_act=AsyncMock(return_value={"ok": True, "done": ["ok"]}),
            s=NS(
                mode="drive",
                consent=True,
                stopping=False,
                validate_mode=lambda m: None,
                guard_tripped=lambda: False,
            ),
        )
        import freefall.act.window_grid as wg
        orig = wg.tile_windows
        wg.tile_windows = lambda spec, dry_run=False: {
            "ok": False, "grid": "3x1", "requested": 3, "placed": 1, "clamped_titles": ["a"], "elapsed_ms": 1.0,
        }
        try:
            res = await r.perform(agent, ("compound", (("open", "Paint"), ("tile", GridSpec(3, 1)))), "открой Paint и раздели на 3")
        finally:
            wg.tile_windows = orig
        assert res["ok"] is False
        assert "открыто Paint" in res["error"]
        assert "Выполнено: open" not in res["error"]

    asyncio.run(case())


def test_youtube_mne_escape_and_exit_fullscreen():
    assert r.route("Открой мне юб.") == ("open", "YouTube")
    assert r.route("Запусти мне ютуп") == ("open", "YouTube")
    assert r.route("Ну, нажимай Escape.") == ("key", "escape")
    assert r.route("Варю, нажимай Escape.") == ("key", "escape")
    assert r.route("Нажми эскейп") == ("key", "escape")
    assert r.route("Тебе нужно выйти на страницу просмотра видео не в полноэкран.") == ("key", "escape")
    assert r.route("Выйди из полноэкранного режима") == ("key", "escape")


def test_tab_switching_reopen_closed_tab_and_video_fullscreen():
    assert r.route("Прошлую вкладку открой, там где был YouTube.") == ("key", "ctrl+shift+tab")
    assert r.route("Наверни предыдущую вкладку, там, где мы смотрели видео") == ("key", "ctrl+shift+tab")
    assert r.route("Открой следующую вкладку") == ("key", "ctrl+tab")
    assert r.route("Восстанови закрытую вкладку") == ("key", "ctrl+shift+t")
    assert r.route("Восстанови вкладку") == ("key", "ctrl+shift+t")
    assert r.route("экран видео") == ("key", "f")
    assert r.route("разверни видео на весь экран") == ("key", "f")
    # Paint fullscreen must NOT be routed to video 'f' key.
    assert r.route("В полный экран Paint открой.") != ("key", "f")


def test_browse_russian_search_engine_and_natural_phrasings(monkeypatch):
    # Exact phrases from user log.
    assert r.route("Открой сайт Новые Жоры.") == ("browse", "новые жоры")
    assert r.route("Ну я тебе говорю ещё раз, открой сайт Новая Ижора.") == ("browse", "новая ижора")
    assert r.route("Это в поиске, можешь открыть просто? Новые Жоры вбить и поискать.") == ("browse", "новые жоры")
    assert r.route("Вбей Новая Ижора в поиск") == ("browse", "новая ижора")
    assert r.route("Вбей в поисковик Славянка СПБ") == ("browse", "славянка спб")
    # Cyrillic auto-search picks Yandex (avoids google.com SSL timeouts in Russia).
    monkeypatch.delenv("FREEFALL_SEARCH_ENGINE", raising=False)
    assert r.search_url("Новая Ижора").startswith("https://ya.ru/search/?text=")
    assert r.search_url("python docs", "Microsoft Edge").startswith("https://www.google.com/search?q=")
    assert r.search_url("python docs", "Yandex").startswith("https://ya.ru/search/?text=")
    monkeypatch.setenv("FREEFALL_SEARCH_ENGINE", "duckduckgo")
    assert r.search_url("Новая Ижора").startswith("https://duckduckgo.com/?q=")


def test_otkroem_otkryvay_and_address_bar_batch_bypass(monkeypatch):
    assert r.route("Откроем сайт Новые Жоры.") == ("browse", "новые жоры")
    assert r.route("Открывай сайт Новая Ижора.") == ("browse", "новая ижора")
    assert r.route("Открой мне сайт Новая Ижора.") == ("browse", "новая ижора")

    from freefall.live.agent import LiveAgent

    async def case():
        opened = []
        monkeypatch.setattr(r, "open_url_in_browser", lambda url, br=None: opened.append((url, br)) or True)
        monkeypatch.setattr(r, "_pick_browser_name", lambda br=None: "Microsoft Edge")
        s = NS(
            mode="drive",
            consent=True,
            target_app=None,
            local=False,
            stopping=False,
            isolated_background=False,
            validate_mode=lambda m: None,
            guard_tripped=lambda: False,
            clock=NS(now=lambda: 10.0),
        )
        agent = LiveAgent(s, NS(name="gemini-live:gemini-4-live", max_fps=1.0, prefers_crops=False), NS(), None)
        agent.request_text = "найди Новые Ижоры"
        res = await agent.tool_act(["press ctrl+l", 'type "Новые Ижоры"', "press enter"])
        assert res["ok"] is True
        assert opened and opened[0][0].startswith("https://ya.ru/search/?text=")
        assert "Яндексе" in res["note"]

        # Click address bar -> type -> enter also routes directly without popup.
        opened.clear()
        res2 = await agent.tool_act(['click @"адресная строка"', 'type "Новая Ижора"', "press enter"])
        assert res2["ok"] is True and opened

        # Separate 1-line ctrl+l followed by 2-line type+enter also routes directly.
        opened.clear()
        agent.request_text = "проверь"
        agent._addr_bar_focused_t = agent.s.clock.now()
        res3 = await agent.tool_act(['type "Новая Ижора"', "press enter"])
        assert res3["ok"] is True and opened

        # 1-line ctrl+l alone while user asked to open a site immediately opens that search.
        opened.clear()
        agent.request_text = "Открой сайт Новая Ижора"
        res4 = await agent.tool_act(["press ctrl+l"])
        assert res4["ok"] is True and opened

    asyncio.run(case())


def test_browse_allows_followup_click_and_blocks_duplicate_search_tab(monkeypatch):
    from freefall.live.agent import LiveAgent
    from freefall.live.base import LiveEvent

    async def case():
        opened = []
        clicked = []
        monkeypatch.setattr(r, "open_url_in_browser", lambda url, br=None: opened.append(url) or True)
        monkeypatch.setattr(r, "_pick_browser_name", lambda br=None: "Microsoft Edge")
        s = NS(
            mode="drive",
            consent=True,
            target_app=None,
            local=False,
            stopping=False,
            isolated_background=False,
            validate_mode=lambda m: None,
            guard_tripped=lambda: False,
            clock=NS(now=lambda: 20.0),
        )
        agent = LiveAgent(s, NS(name="gemini-live:gemini-4-live", max_fps=1.0, prefers_crops=False), NS(), None)
        agent.turn36 = 1
        agent.routed36 = 1
        agent.request_text = "Открой сайт Новая Ижора"
        agent.request_at = 20.0
        agent.last_url = "https://ya.ru/search/?text=%D0%9D%D0%BE%D0%B2%D0%B0%D1%8F+%D0%98%D0%B6%D0%BE%D1%80%D0%B0"

        # Duplicate browse() in the same turn is blocked cleanly.
        dup = await agent.tool_browse("официальный сайт Новая Ижора")
        assert dup.get("duplicate") is True and not opened

        # Follow-up click on a search result IS allowed through _dispatch36!
        async def fake_act(lines=()):
            clicked.append(list(lines))
            return {"ok": True, "done": ["clicked"]}

        ev = LiveEvent("tool_call", call_id="c1", name="act", args={"lines": ['click @"Информация о компании"']})
        res = await agent._dispatch36(ev, fake_act)
        assert res["ok"] is True and clicked == [['click @"Информация о компании"']]

        # Duplicate press ctrl+l in the same turn stays blocked.
        ev_dup = LiveEvent("tool_call", call_id="c2", name="act", args={"lines": ["press ctrl+l"]})
        res_dup = await agent._dispatch36(ev_dup, fake_act)
        assert res_dup.get("duplicate") is True

    monkeypatch.setattr("sys.platform", "win32")
    asyncio.run(case())







