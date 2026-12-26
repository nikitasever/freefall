"""Conservative routing for a single spoken Russian Windows command."""
import re
import ctypes
import sys
from .. import instant
from ..commands import Command,parse_line

ALIASES={
    "Word": ("word","ворд","майкрософт ворд","microsoft word","винворд"),
    "Paint": ("пейнт","пэйнт","паинт","пайнт","paint","ms paint","microsoft paint"),
    "YouTube": ("youtube","ютуб","ютюб","ю туб","you tube","youtube.com","www.youtube.com"),
    "Notepad": ("блокнот","notepad"),
    "Microsoft Edge": ("edge","microsoft edge","майкрософт эдж","браузер","browser"),
    "cmd": ("cmd","cmd.exe","command prompt","командная строка","командную строку","командной строки","командную","консоль","терминал","terminal","windows terminal"),
    "powershell": ("powershell","пауэршелл","павершелл","повершелл","повершел"),
    "explorer": ("explorer","проводник","файлы","файловый менеджер","file explorer"),
    "calc": ("calc","calculator","калькулятор"),
    "taskmgr": ("task manager","диспетчер задач"),
    "google.com": ("google","гугл","гугл поиск","google.com","www.google.com","гугл точка ком"),
    "Gmail": ("gmail","джимейл","gmail.com"),
    "Google Maps": ("google maps","гугл карты"),
    "YouTube Music": ("youtube music","ютуб музыка"),
    "7-Zip": ("7-zip","7zip","7-зип","7 зип","севен зип","7z"),
    "WinRAR": ("winrar","винрар"),
    "Blender": ("blender","блендер"),
    "VLC": ("vlc","влс","виэлси","vlc media player"),
    "OBS Studio": ("obs","obs studio","обс","обс студио"),
    "VS Code": ("vs code","vscode","вс код","visual studio code"),
    "Yandex": ("yandex","яндекс","яндекс браузер","yandex browser"),
    "Wireshark": ("wireshark","вайршарк","варшарк"),
    "Discord": ("discord","дискорд"),
    "Obsidian": ("obsidian","обсидиан"),
    "ChatGPT": ("chatgpt","chat gpt","чатгпт","чат гпт","чат джпт","чатджипити"),
    "Antigravity": ("antigravity","антигравити","антиравити","анти гравити","антигравитация"),
}
_START_MENU_NAMES = {"пуск", "меню пуск", "start", "start menu", "меню старт"}
_NAV_KEYS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^(?:(?:извини|нет|подожди|стой|не туда)[, ]+)*(?:вернись|вернитесь|откати|перейди|иди|шаг)?\s*(?:назад|обратно)(?:\s+(?:на\s+)?(?:предыдущую\s+)?страницу)?$|^back$|^go back$", re.I), "alt+left"),
    (re.compile(r"^(?:перейди\s+)?впер[её]д(?:\s+на\s+следующую\s+страницу)?$|^forward$|^go forward$", re.I), "alt+right"),
    (re.compile(r"^(?:обнови(?:ть|те)?|перезагрузи(?:ть|те)?)(?:\s+(?:эту\s+)?(?:страницу|вкладку|сайт))?$|^refresh$|^reload$", re.I), "f5"),
    (re.compile(r"^(?:закрой|закройте|закрыть)\s+(?:эту\s+|текущую\s+)?вкладку$|^close\s+tab$", re.I), "ctrl+w"),
    (re.compile(r"^(?:закрой|закройте|закрыть)\s+(?:браузер|окно|microsoft edge|edge|chrome|хром)$|^close\s+(?:browser|window)$", re.I), "alt+f4"),
    (re.compile(r"^(?:(?:(?:я\s+)?(?:тебе\s+)?(?:говорю|варю|ну|эй|давай|сейчас)[, ]+)*)(?:нажми|нажима[йе]|жми|press)\s+(?:на\s+)?(?:кнопку\s+|клавишу\s+)?(?:escape|эскейп|эск|esc)(?:\s+.*)?$|^escape$|^эскейп$", re.I), "escape"),
    (re.compile(r"(?:выйд(?:и|ти)|выход|убер(?:и|ите)|закрой)\s+из\s+полноэкранн\w*(?:\s+режима)?|не\s+в\s+полноэкран\w*|exit\s+fullscreen", re.I), "escape"),
    (re.compile(r"^(?:(?:верни|наверни|открой|переключи(?:\s+меня)?(?:\s+на)?|покажи)\s+)?(?:прошл\w+|предыдущ\w+)\s+вкладк\w*(?:\s+(?:открой|покажи|верни))?(?:[, ]+там[,]?\s+где.*)?$", re.I), "ctrl+shift+tab"),
    (re.compile(r"^(?:(?:открой|переключи(?:\s+меня)?(?:\s+на)?|покажи)\s+)?следующ\w+\s+вкладк\w*(?:\s+(?:открой|покажи))?$", re.I), "ctrl+tab"),
    (re.compile(r"^(?:восстанови(?:ть|те)?|верни(?:те)?|наверни|открой(?:те)?)\s+(?:(?:эту|последн\w+)\s+)?закрыт\w+\s+вкладк\w*$|^восстанови(?:ть|те)?\s+вкладк\w*$", re.I), "ctrl+shift+t"),
    (re.compile(r"^(?:(?:разверни|переведи|включи)\s+)?(?:(?:видео|плеер|ролик)\s+на\s+(?:полный|весь)\s+экран|(?:полный\s+)?экран\s+видео)$", re.I), "f"),
)
_BROWSE_SEARCH = re.compile(
    r"^(?:открой|откройте|открои|откроем|открывай|открывайте|открыть|откроешь|запусти|запустить|найди|поищи|загугли|погугли|перейди\s+на|open|launch|search|find|google)\s+"
    r"(?:мне\s+)?"
    r"(?:(?:в\s+(?:интернете|браузере|гугле|поиске|сети)\s+)?(?:сайт|страницу|страничку)\s+|"
    r"(?:в\s+(?:интернете|браузере|гугле|поиске|сети)\s+))(.+)$",
    re.I,
)
_DIRECT_SEARCH = re.compile(r"^(?:найди|поищи|загугли|погугли|search|google)\s+(.+)$", re.I)
_EXPLICIT_WEB_SEARCH = re.compile(r"^(?:загугли|погугли|google)\b", re.I)
_ON_PAGE_FIND = re.compile(
    r"(?:на\s+(?:этой\s+)?страниц|на\s+(?:этом\s+)?сайт|в\s+меню|в\s+данн\w*|в\s+этом\b|"
    r"раздел\w*|вкладк\w*|ссылк\w*|кнопк\w*|документ\w*|отч[её]т\w*|файл\w*|папк\w*|"
    r"ошибк\w*|показани\w*|сч[её]тчик\w*|личн\w*\s+кабинет\w*|страниц\w*|таблиц\w*|"
    r"спис\w*|панел\w*)",
    re.I,
)
BROWSER_EXES = ("msedge", "chrome", "firefox", "brave", "browser")
_BROWSER_EXE_BY_APP = {
    "Microsoft Edge": ("msedge.exe",),
    "Yandex": ("browser.exe",),
}
_VOLUME_DOWN = re.compile(
    r"^(?:(?:сделай|ставь|поставь|убавь|уменьши|снизь)\s+)(?:звук|громкость)(?:\s+(?:по)?тише)?$|"
    r"^(?:сделай\s+)(?:по)?тише\s+(?:звук|громкость)$|"
    r"^volume\s+down$",
    re.I,
)
_VOLUME_UP = re.compile(
    r"^(?:(?:сделай|ставь|поставь|прибавь|увеличь|повысь)\s+)(?:звук|громкость)(?:\s+(?:по)?громче)?$|"
    r"^(?:сделай\s+)(?:по)?громче\s+(?:звук|громкость)$|"
    r"^volume\s+up$",
    re.I,
)
_REPLAY_IN_BROWSER = re.compile(
    r"(?:сделай|повтори|открой)\s+(?:то\s+же\s+самое|ту\s+же\s+страницу|этот\s+же\s+сайт|эту\s+же\s+страницу|тоже\s+самое)"
    r"(?:[, ]+но)?\s+в\s+(яндекс(?:е|\s+браузере?)?|yandex(?:\s+browser)?|edge|эдж(?:е)?|microsoft\s+edge|chrome|хром(?:е)?|firefox|фаерфокс(?:е)?)",
    re.I,
)
_ADDRESS_BAR_NAMES = (
    "адресная строка",
    "address and search",
    "address bar",
    "search or enter web address",
    "omnibox",
)
_DOMAIN_LIKE = re.compile(r"^(?:https?://)?[a-z0-9а-яё-]+(?:\.[a-z0-9а-яё-]+)+(?:/\S*)?$", re.I)
_ADDRESS_BAR_REF = re.compile(r"(?:адресн\w*\s+строк\w*|address\s+bar|search\s+or\s+enter\s+web\s+address|url\s+bar|omnibox)", re.I)
SITES={"google.com","YouTube","YouTube Music","Google Maps","Gmail"}
SITE_URLS={
    "YouTube": "https://www.youtube.com",
    "google.com": "https://www.google.com",
    "Gmail": "https://mail.google.com",
    "Google Maps": "https://maps.google.com",
    "YouTube Music": "https://music.youtube.com",
}
_MEDIA_PAUSE=re.compile(
    r"^(?:останови(?:ть)?|поставь(?: на)? паузу|пауза|на паузу|приостанови|выключи|прерви)\s+(?:видео|ролик|воспроизведение|музыку|трек|ютуб|youtube)$|"
    r"^(?:пауза|на паузу|pause(?:\s+video)?|stop\s+video)$",
    re.I,
)
_MEDIA_PLAY=re.compile(
    r"^(?:продолжи(?:ть)?|включи(?:ть)?|запусти|возобнови(?:ть)?|сними с паузы)\s+(?:видео|ролик|воспроизведение|музыку|трек)$|"
    r"^(?:play(?:\s+video)?|resume(?:\s+video)?)$",
    re.I,
)
_WORD_NUM={"два":2,"две":2,"two":2,"три":3,"three":3,"четыре":4,"four":4,"шесть":6,"six":6,"2":2,"3":3,"4":4,"6":6}
_MULTI_TILE=re.compile(
    r"(?:открой|откройте|запусти|open|launch)\s+"
    r"(2|3|4|6|два|две|три|четыре|шесть|two|three|four|six)\s+"
    r"(?:(?:вклад(?:ки|ок|ку)|окн(?:а|о)|окон|tabs?|windows?)\s+([a-zа-яё0-9.\s]+?)"
    r"|([a-zа-яё0-9.]+)\s+(?:вклад(?:ки|ок|ку)|окн(?:а|о)|окон|tabs?|windows?))"
    r"(?:\s+(?:и\s+(?:раздели|разложи|поставь|распредели|tile|split|arrange)|and\s+(?:tile|split|arrange)|рядом|сеткой|пополам|side\s+by\s+side).*)?$",
    re.I,
)
REMOTE=re.compile(r"any[ ._-]*desk|team[ ._-]*viewer|ан[иь]деск|эн[иь]деск|тимвьювер",re.I)
DRAW=re.compile(r"\b(?:нарису(?:й|йте|ешь|ем)|нарисовать|рисуй|рисуем|дорисуй|перерисуй|изобрази|draw|sketch|redraw)\b",re.I)
OPEN=r"(?:открой|откройте|открои|откроем|открывай|открывайте|открыть|откроешь|запусти|запустить|open|launch|abre|abra)"
NEW=re.compile(r"\b(?:в новой вкладке|новую вкладку|в новом окне|in a new tab|new tab)\b",re.I)


def clean(text):
    return " ".join(text.casefold().replace("ё","е").strip(" ,.?!«»").split())


def app(text):
    name=clean(text)
    return next((k for k,v in ALIASES.items() if name in v),None)


_SCROLL_VERBS = {
    "полистай", "листай", "листни", "листать",
    "пролистай", "пролистни", "пролистать", "пролитай",
    "прокрути", "прокручивай", "прокручивать", "прокрутить",
    "проскролль", "проскролить", "проскроллить",
    "скролль", "скроль", "скролить", "скроллить",
    "scroll",
}
_CLOSE_APP = re.compile(
    r"^(?:(?:я\s+(?:тебе\s+)?говорю|о'?кей|окей|ок|хорошо|ладно|ну|а|пожалуйста|плиз|плз|давай|сейчас|теперь)[, ]+)*"
    r"(?:закрой|закройте|закрыть|выключи|убери)\s+(?:приложение\s+|окно\s+|программу\s+)?(.+?)(?:\s+пожалуйста)?$",
    re.I,
)
_CLOSE_EXE_MAP = {
    "Paint": ("mspaint.exe",),
    "Notepad": ("notepad.exe",),
    "Word": ("winword.exe",),
    "Excel": ("excel.exe",),
    "PowerPoint": ("powerpnt.exe",),
    "Microsoft Edge": ("msedge.exe",),
    "Yandex": ("browser.exe",),
    "cmd": ("cmd.exe", "windowsterminal.exe"),
    "powershell": ("powershell.exe", "pwsh.exe", "windowsterminal.exe"),
    "explorer": ("explorer.exe",),
    "calc": ("calculatorapp.exe", "calc.exe"),
    "taskmgr": ("taskmgr.exe",),
    "Blender": ("blender.exe",),
    "VLC": ("vlc.exe",),
    "OBS Studio": ("obs64.exe",),
    "VS Code": ("code.exe",),
    "Discord": ("discord.exe",),
    "Obsidian": ("obsidian.exe",),
    "Antigravity": ("antigravity.exe",),
}
_SCROLL_FILLERS = {
    "ленту", "страницу", "вверх", "вниз", "еще", "дальше", "немного", "ниже", "выше",
    "начинай", "начни", "продолжай", "давай", "мне", "тут", "здесь", "её", "ее",
    "думай", "все", "шортс", "shorts", "up", "down",
}


def _match_scroll(t):
    # Handle STT "летай дальше / летай ленту" as "листай" strictly when scroll context is present.
    t_norm = re.sub(r"[,.!?;:]+", " ", t)
    t_norm = " ".join(t_norm.split())
    t_norm = re.sub(r"\bлетай\b", "листай", t_norm) if re.search(r"\b(?:дальше|ленту|страницу|еще|вниз|вверх|прокручивай|прокрути)\b", t_norm) else t_norm
    words = t_norm.split()
    if not (1 <= len(words) <= 8):
        return None
    verb_count = sum(w in _SCROLL_VERBS for w in words)
    if verb_count < 1:
        return None
    if set(words) & {"вверх", "выше", "up"} and set(words) & {"вниз", "ниже", "down"}:
        return None
    extras = [w for w in words if w not in _SCROLL_VERBS and w not in _SCROLL_FILLERS]
    count = 1 if "немного" in words else 3
    dy = count if re.search(r"вверх|выше|\bup\b", t_norm) else -count
    if not extras:
        return ("scroll", dy)
    site = app(" ".join(extras))
    if site in SITES:
        return ("compound", (("open", site), ("scroll", dy)))
    return None


_CORRECTION_SEARCH = re.compile(r"^не\s+[^,]{2,48},\s*а\s+(.+)$", re.I)
_REFINE_SITE = re.compile(
    r"^(?:я\s+(?:тебе\s+)?говорю\s+(?:ещ[её]\s+раз[, ]+)?|нет[, ]+|я\s+имею\s+в\s+виду\s+)(?:открой|открыть|найди|найти)\s+(?:мне\s+)?(?:сайт\s+)?(.+)$",
    re.I,
)
_TYPE_AND_SEARCH = re.compile(
    r"^(?:(?:вбей|введи|забей)\s+(?:в\s+(?:поиск|поисковик|браузер|адресную\s+строку)\s+)?(.+?)(?:\s+в\s+(?:поиск|поисковик|браузер|адресную\s+строку))?(?:\s+и\s+(?:поищи|найди|поискать))?|"
    r"(.+?)\s+(?:вбить|ввести|забить)\s+(?:в\s+поиск\s+)?и\s+(?:поищи|поискать|найди|найти))$",
    re.I,
)
_STT_YOUTUBE_OPEN = re.compile(
    r"^(?:открой|открою|открои|запусти|open|abre)(?:\s+мне)?\s+(?:ютуп|юту|ютю|ют|юб|туб|туп|ту|ю\s*ту)$",
    re.I,
)
_CHAT_PING = re.compile(
    r"^(?:проверка(?:\s+связи)?|ты\s+(?:тут|здесь)|слышишь(?:\s+меня)?|привет|здравствуй(?:те)?|"
    r"спасибо|благодарю|ок|окей|хорошо|ладно|понял|ясно|test|testing|ping|hello|hi)$",
    re.I,
)


def is_chat_ping(text):
    """True when the user only greeted, checked connection, or acknowledged."""
    return bool(_CHAT_PING.fullmatch(clean(text or "")))


def _clean_site_query(raw):
    q = clean(raw).replace(",", " ").strip(" .!?«»\"")
    q = re.sub(r"\b(?:который|которая|которое|что)\s+(?:находится|расположен\w*|стоит|есть)\s+(?:в|на)\s+", " ", q, flags=re.I)
    return " ".join(q.split())


def _route_single(text):
    raw_trimmed = (text or "").strip()
    # Questions about capabilities ("Ты можешь разделить на четыре части?") must never execute commands.
    if raw_trimmed.endswith("?") or re.match(
        r"^(?:(?:а|но|ну|слушай|скажи)[, ]+)*(?:ты\s+)?(?:можешь(?:\s+ли)?|умеешь(?:\s+ли)?|сможешь(?:\s+ли)?|можно\s+ли|can\s+you|could\s+you|do\s+you)\b",
        raw_trimmed,
        re.I,
    ):
        return None
    t = re.sub(r"^(?:(?:я\s+говорю|говорю|о'?кей|окей|ок|хорошо|ладно|пожалуйста|плиз|плз|давай|сейчас|теперь|а теперь|ну|только|а|please|pls)[, ]+)+", "", clean(text))
    t = re.sub(r"[, ]+(?:пожалуйста|плиз|плз|please|pls)$", "", t)
    if not t:
        return None
    # Direct Paint compound: "открой Paint и нарисуй дом" -> delegate directly so Paint opens/reuses ONE canvas.
    mpaint = re.fullmatch(
        r"(?:открой|откройте|запусти|open)\s+(?:paint|пейнт|пэйнт|паинт|пайнт|ms\s+paint|microsoft\s+paint)\s+"
        r"(?:и|and)\s+(?:нарису(?:й|йте|ем)|рисуй|рисуем|изобрази|draw|sketch)\s+(.+)",
        t,
        re.I,
    )
    if mpaint:
        subj = _clean_site_query(mpaint.group(1))
        if subj and not REMOTE.search(subj) and not re.search(r"\b(?:blender|блендер\w*)\b", subj, re.I):
            return ("draw", "Нарисуй " + subj)
    # Handle Russian spoken correction: "Не Новый Журнал, а Нойшванштайн." -> search "нойшванштайн".
    mcorr = _CORRECTION_SEARCH.fullmatch(t)
    if mcorr:
        q = _clean_site_query(mcorr.group(1))
        if q and not REMOTE.search(q):
            known = app(q)
            if known in SITES:
                return ("open", known)
            return ("browse", q)
    # Handle "на четыре части открой ещё и ChatGPT" -> open("ChatGPT") + tile(2x2).
    mmix = re.fullmatch(
        r"(?:(?:экран\s+)?на\s+)?(2|3|4|6|два|две|три|четыре|шесть)\s+(?:части|частей|окна|окон)\s+"
        r"(?:открой|запусти|добавь)\s+(?:ещ[её]\s+)?(?:и\s+)?(.+)",
        t,
    )
    if mmix:
        from ..act.window_grid import GridSpec
        cnt_map = {"2": 2, "два": 2, "две": 2, "3": 3, "три": 3, "4": 4, "четыре": 4, "6": 6, "шесть": 6}
        presets = {2: (2, 1), 3: (3, 1), 4: (2, 2), 6: (3, 2)}
        target = app(mmix.group(2))
        if target:
            return ("compound", (("open", target), ("tile", GridSpec(*presets[cnt_map[mmix.group(1).lower()]]))))
    # Cross-browser replay: "Сделай то же самое, но в Яндексе" -> copy exact live URL into target browser.
    mrep = _REPLAY_IN_BROWSER.search(t)
    if mrep:
        raw_br = mrep.group(1).casefold()
        target_br = (
            "Yandex" if "яндекс" in raw_br or "yandex" in raw_br else
            "Microsoft Edge" if "edge" in raw_br or "эдж" in raw_br else
            app(raw_br) or raw_br
        )
        return ("replay_in_browser", target_br)
    if _STT_YOUTUBE_OPEN.fullmatch(t):
        return ("open", "YouTube")
    if _VOLUME_DOWN.fullmatch(t):
        return ("volume", ("volumedown", 3))
    if _VOLUME_UP.fullmatch(t):
        return ("volume", ("volumeup", 3))
    mclose = _CLOSE_APP.fullmatch(t)
    if mclose:
        cname = app(mclose.group(1))
        if cname in _CLOSE_EXE_MAP:
            return ("close_app", cname)
    mref = _REFINE_SITE.fullmatch(t)
    if mref:
        q = _clean_site_query(mref.group(1))
        if q and not REMOTE.search(q):
            known = app(q)
            if known in SITES:
                return ("open", known)
            return ("browse", q)
    # Allow browser navigation even after natural corrections like "нет, вернись обратно" or "извини, обратно".
    for pat, combo in _NAV_KEYS:
        if pat.search(t) if combo == "escape" else pat.fullmatch(t):
            return ("key", combo)
    if re.search(r"\b(?:не|нет|отмена|хватит|стоп|зачем|почему|если|dont|stop|never)\b", t):
        return None
    t = re.sub(r"^переключи(?: меня)? на (?:вкладку )?", "открой ", t)
    t = re.sub(r"^ну(?:-ка| ка)?[, ]+", "", t)
    from . import word36
    word = word36.route(t)
    if word:
        return word
    if re.fullmatch(r"(?:открой )?новую вкладку(?: открой)?", t):
        return "tab", "new"
    if _MEDIA_PAUSE.fullmatch(t) or _MEDIA_PLAY.fullmatch(t):
        return "media", "space"
    mt = _MULTI_TILE.fullmatch(t)
    if mt:
        cnt = _WORD_NUM.get(mt.group(1).lower(), 4)
        site_raw = re.sub(
            r"\b(?:ютуба|ютюба|гугла)\b",
            lambda m: {"ютуба": "ютуб", "ютюба": "ютюб", "гугла": "гугл"}[m.group(0)],
            (mt.group(2) or mt.group(3) or "").strip(),
        )
        site = app(site_raw)
        if site in SITE_URLS:
            return ("multi_tile", (site, cnt))
    t_open = re.sub(r"^((?:ютуб|ютюб|youtube)) (?:открой|открои) мне$", r"открой \1", t)
    t_open = re.sub(r"\s+только$", "", t_open)
    t_open = re.sub(r"^(?:выведи на экран|покажи на экране|разверни) ", "открой ", t_open)
    m = re.fullmatch(OPEN + r" +(?:мне +)?(?:приложение |сайт |меню )?(.+?)|(.+?) +" + OPEN, t_open)
    if m:
        target = re.sub(r"(?: в браузере)?(?: и выведи (?:его )?на передний план)?$", "", m[1] or m[2])
        cleaned_target = clean(NEW.sub("", target))
        if cleaned_target in _START_MENU_NAMES:
            return ("key", "win")
        name = app(cleaned_target)
        if name:
            return ("open", name)
    mb = _BROWSE_SEARCH.fullmatch(t)
    if mb:
        q = _clean_site_query(mb.group(1))
        if q and not REMOTE.search(q):
            known = app(q)
            if known in SITES:
                return ("open", known)
            return ("browse", q)
    md = _DIRECT_SEARCH.fullmatch(t)
    if md:
        q = md.group(1).strip(" .!?«»\"")
        explicit_web = bool(_EXPLICIT_WEB_SEARCH.match(t))
        if q and not REMOTE.search(q) and (
            explicit_web or (len(q.split()) <= 4 and not _ON_PAGE_FIND.search(q))
        ):
            return ("browse", q)
    mts = _TYPE_AND_SEARCH.fullmatch(t)
    if mts:
        q = _clean_site_query(mts.group(1) or mts.group(2))
        if q and not REMOTE.search(q) and len(q.split()) <= 6:
            return ("browse", q)
    from ..act.window_grid import parse_grid
    # Strip polite trailing pronoun "мне" so "раздели экран мне" matches clean GridSpec(2,1)
    t_grid = re.sub(r"\s+мне$", "", t)
    g = parse_grid(t_grid)
    if g is not None:
        return ("tile", g)
    scr = _match_scroll(t)
    if scr is not None:
        return scr
    if (re.match(r"^(?:как|можно ли|ты можешь|что|покажи как)\b", t) or
            re.fullmatch(r"(?:нарисуй|рисуй) (?:форт|форд|ворд|word)", t)):
        return None
    if DRAW.search(t) and not re.search(r"\b(?:потом|затем|параллельно|после|открой|запусти|open|blender|блендер\w*)\b", t):
        subject = clean(DRAW.sub("", t, 1)).removesuffix(" теперь")
        if subject and subject not in {"это", "его", "ее", "так", "ещё", "еще", "снова", "в paint"}:
            return ("draw", "Нарисуй " + subject)
    return None


def _route_compound(text):
    raw = re.sub(r"[,;]+", ".", text or "")
    parts = [p.strip() for p in re.split(r"(?:\.+|\s+(?:и|а затем|затем|потом|and|then)\s+)", raw, flags=re.I) if p.strip()]
    if len(parts) < 2:
        return None
    steps = []
    for part in parts:
        c = _route_single(part)
        if c is None:
            continue
        if c[0] == "compound":
            steps.extend(c[1])
        elif c[0] in ("tile", "multi_tile", "open", "scroll", "media", "tab"):
            steps.append(c)
    # Require >=2 distinct actions so single-clause phrases never become fake compounds.
    if len(steps) >= 2 and len({(s[0], str(s[1])) for s in steps}) >= 2:
        return ("compound", tuple(steps))
    return None


def route(text):
    from ..act.window_group import group_request
    group = group_request(text)
    if group:
        return group
    from ..file36 import classify
    if classify(text):
        return "file", text.strip()
    t_clean = clean(text)
    if not _CORRECTION_SEARCH.fullmatch(t_clean) and not any(
        (pat.search(t_clean) if combo == "escape" else pat.fullmatch(t_clean)) for pat, combo in _NAV_KEYS
    ):
        if re.search(r"\b(?:не|нет|отмена|хватит|стоп|зачем|почему|если|dont|stop|never)\b", t_clean):
            return None
    # Check compound BEFORE parse_grid swallows multi-step sentences like
    # "раздели экран мне и открой ютуб. начинай скролить ленту".
    has_sep = bool(re.search(r"(?:[.;]|\s+(?:и|затем|потом|and|then)\s+)", text or "", flags=re.I))
    single = _route_single(text)
    if single is None and "?" in (text or ""):
        tail = (text or "").rsplit("?", 1)[-1].strip()
        if tail:
            tail_route = _route_single(tail)
            if tail_route and tail_route[0] in ("browse", "open", "replay_in_browser"):
                return tail_route
    if has_sep and (single is None or single[0] == "tile"):
        comp = _route_compound(text)
        if comp is not None:
            return comp
    return single


def clarify_unknown_open(request):
    """Return a friendly Russian clarification when the user asked to open an unrecognized target."""
    t = re.sub(r"^(?:(?:пожалуйста|плиз|плз|давай|сейчас|теперь|а теперь|ну|хорошо|о'?кей|окей|please|pls)[, ]+)+", "", clean(request))
    m = re.fullmatch(OPEN + r" +(?:мне +)?(?:приложение |сайт )?(.+)", t)
    if not m:
        return None
    target = re.split(r"[,.;]|\s+(?:и|а\s+затем|затем|потом|and|then)\s+", m.group(1), maxsplit=1)[0].strip(" .!?«»")
    if not target or REMOTE.search(target) or len(target) > 48 or len(target.split()) > 4:
        return None
    return f"Не знаю приложение «{target}». Уточните название программы или сайта?"


def blocked(request,name,args):
    t=clean(request)
    goal=str(args.get("text",""))
    lines=args.get("lines",[])
    if isinstance(lines,str):
        lines=lines.splitlines()
    payload=" ".join([goal,*map(str,lines)])
    if t in {"еще раз","еще раз, пожалуйста","не понял","00:00"} or not t or re.fullmatch(OPEN,t) or re.search(r"^(?:зачем|почему|не |нет[, ]|отмена|что ты|зачем ты)",t):
        return True
    if re.fullmatch(r"(?:нарисуй|рисуй) (?:форт|форд|ворд|word)",t):
        return True
    if REMOTE.search(payload) and not re.fullmatch(OPEN+r" (?:any ?desk|team ?viewer)",t):
        return True
    if name=="task" and re.match(OPEN+r"\b",clean(goal)) and not re.search(r"\b"+OPEN+r"\b",t):
        return True
    if name=="task" and (args.get("shapes") or DRAW.search(goal)) and not DRAW.search(t):
        return True
    for line in lines:
        cmd=parse_line(line)
        if isinstance(cmd,Command) and cmd.verb=="open":
            target=clean(cmd.args["text"])
            known=app(target)
            if not re.search(r"\b"+OPEN+r"\b",t) and (not known or app(t)!=known):
                return True
            if known and not any(re.search(r"(?<!\w)"+re.escape(alias)+r"(?!\w)",t) for alias in ALIASES[known]):
                return True
            if not known and target not in t:
                return True
    return False


def tab_title(title,site):
    t=clean(title)
    if site=="YouTube":
        return bool(re.search(r"(?:^| - |^\(\d+\) )youtube$",t))
    if site=="google.com":
        return t in ("google","google.com","гугл") or t.endswith((" - поиск в google"," - google search"))
    if site=="Gmail":
        return t=="gmail" or t.endswith(" - gmail")
    return t==site.casefold() or t.endswith(" - "+site.casefold())


def browser_tabs(site):
    from ..capture.windows import list_windows,_exe_matches
    from ..act.uia import window_nodes
    user=ctypes.windll.user32
    front=user.GetForegroundWindow()
    found=[]
    for w in sorted(list_windows(),key=lambda w:w.hwnd!=front):
        if not w.hwnd or w.cloaked or not any(_exe_matches(w.pid,x) for x in BROWSER_EXES):
            continue
        if w.minimized and tab_title(w.title.split(" и еще ")[0].split(" — ")[0].split(" - Microsoft Edge")[0],site):
            found.append((w.hwnd,None,None))
            continue
        nodes=window_nodes(w,limit=180,tabs_only=True)
        for n in nodes:
            if (n.role.casefold() in ("элемент вкладки","tab item","tabitem","вкладка")
                    and n.enabled and n.rect and tab_title(n.name,site)):
                x,y,width,height=n.rect
                if w.minimized:
                    found.append((w.hwnd,None,None))
                    break
                if width<28 or height<10 or y>w.top+110 or y<w.top-10:
                    found.append((w.hwnd,None,None))
                    continue
                found.append((w.hwnd,x+width//2,y+height//2))
                # Keep the entire match set for diagnostics and duplicate checks.
    return sorted(found,key=lambda row:(row[0]!=front,row[1] is None))


def scroll_point(frame,displays):
    from ..capture.windows import list_windows
    user=ctypes.windll.user32
    hwnd=user.GetAncestor(user.GetForegroundWindow(),2) or user.GetForegroundWindow()
    w=next((x for x in list_windows() if x.hwnd==hwnd and not x.minimized and not x.cloaked),None)
    if w is None:
        return None
    return instant.pointer_in_frame((w.left+w.right)//2,w.top+int(w.height*.58),frame,displays)


def hidden_tabs(site,valid):
    import time
    import win32gui as gui
    from ..capture.windows import list_windows,_exe_matches
    for w in list_windows():
        if not valid():
            break
        if not w.minimized or w.cloaked or not gui.IsIconic(w.hwnd):
            continue
        if not any(_exe_matches(w.pid,n) for n in BROWSER_EXES):
            continue
        gui.ShowWindow(w.hwnd,4)
        matches=[]
        try:
            time.sleep(.2)
            matches=browser_tabs(site)
            if matches and valid():
                return matches
        finally:
            if not any(t[0]==w.hwnd for t in matches) and gui.GetForegroundWindow()!=w.hwnd:
                gui.ShowWindow(w.hwnd,7)
    return []


def activate_tab(tabs,site,valid):
    """Select the native tab even if its coordinates are covered or offscreen."""
    import time
    import win32gui as gui
    from ..act import uia
    from ..capture.windows import list_windows,_exe_matches
    from .side36 import foreground,refocus
    for h in dict.fromkeys(row[0] for row in tabs):
        if not valid():
            break
        w=next((x for x in list_windows() if x.hwnd==h and not x.cloaked),None)
        if not w or not any(_exe_matches(w.pid,n) for n in BROWSER_EXES):
            continue
        if gui.IsIconic(h):
            gui.ShowWindow(h,9)
            time.sleep(.18)
        if not valid():
            break
        if foreground()!=h:
            try:
                fg=foreground()
                ctypes.windll.user32.SetForegroundWindow(h)
                if foreground()!=h and fg:
                    refocus(h,fg)
                if foreground()!=h:
                    gui.ShowWindow(h,5)
                    gui.BringWindowToTop(h)
            except Exception:
                pass
        if foreground()!=h or gui.IsIconic(h):
            continue
        nodes=uia.window_nodes(w,keep=True,tabs_only=True)
        try:
            for n in nodes:
                if not n.ptr or not n.enabled or not tab_title(n.name,site):
                    continue
                pat=uia._pattern(n.ptr,10010,uia._guid("a8efa66a-0fda-421a-9194-38021f3578ea"))
                if not pat:
                    continue
                try:
                    if not valid() or foreground()!=h:
                        return False
                    if not uia._get_bool(pat,6) and uia._call(pat,3,uia._HRESULT,[],[])<0:
                        continue
                    for _ in range(10):
                        if not valid() or foreground()!=h:
                            return False
                        if uia._get_bool(pat,6):
                            return True
                        time.sleep(.04)
                finally:
                    uia._release(pat)
        finally:
            for n in nodes:
                if n.ptr:
                    uia._release(n.ptr)
    return False


def foreground_tab(tabs,site=None):
    import win32gui as gui
    if not tabs:
        return None
    import time
    h,x,y=tabs[0]
    if gui.IsIconic(h):
        if not site:
            return None
        gui.ShowWindow(h,9)
        for _ in range(12):
            if not gui.IsIconic(h):
                break
            time.sleep(.04)
        if gui.IsIconic(h):
            return None
    if gui.GetForegroundWindow()!=h:
        try:
            gui.SetForegroundWindow(h)
        except Exception:
            pass
    if site:
        # Never use the screen coordinates of a minimized or repositioned window.
        fresh=[row for row in browser_tabs(site) if row[0]==h and row[1] is not None]
        if not fresh:
            return None
    else:
        fresh=tabs
    for _ in range(15):
        for hwnd,x,y in fresh:
            if hwnd!=h or x is None or y is None:
                continue
            if gui.GetForegroundWindow()==h and gui.GetAncestor(gui.WindowFromPoint((x,y)),2)==h:
                return (x,y)
        time.sleep(.025)
    return None


def find_browser_exe(browser_name: str) -> str | None:
    """Resolve an installed browser executable (including Yandex Browser on non-standard drives)."""
    import os
    import shutil
    import psutil

    wanted = tuple(x.casefold() for x in _BROWSER_EXE_BY_APP.get(browser_name, ()))
    if not wanted:
        if browser_name.casefold().startswith("yandex"):
            wanted = ("browser.exe",)
        elif "edge" in browser_name.casefold():
            wanted = ("msedge.exe",)
        elif "chrome" in browser_name.casefold():
            wanted = ("chrome.exe",)
    if wanted:
        for proc in psutil.process_iter(["name", "exe"]):
            try:
                name = (proc.info.get("name") or "").casefold()
                exe = proc.info.get("exe") or ""
                if name in wanted and exe and os.path.exists(exe):
                    return exe
            except (psutil.Error, OSError):
                continue
        for exe_name in wanted:
            found = shutil.which(exe_name)
            if found:
                return found
    local_app = os.environ.get("LOCALAPPDATA", "")
    for cand in (
        os.path.join(local_app, r"Yandex\YandexBrowser\Application\browser.exe") if "yandex" in browser_name.casefold() else "",
        r"C:\Program Files (x86)\Yandex\YandexBrowser\Application\browser.exe" if "yandex" in browser_name.casefold() else "",
        r"D:\AppDataLocal\Yandex\YandexBrowser\Application\browser.exe" if "yandex" in browser_name.casefold() else "",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" if "edge" in browser_name.casefold() else "",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe" if "edge" in browser_name.casefold() else "",
    ):
        if cand and os.path.exists(cand):
            return cand
    return None


def read_browser_url(exclude_browser: str | None = None) -> str | None:
    """Read the exact active URL from an open browser's UIA address bar."""
    from ..capture.windows import list_windows, _exe_matches
    from ..act.uia import window_nodes

    exclude = tuple(x.casefold().removesuffix(".exe") for x in _BROWSER_EXE_BY_APP.get(exclude_browser or "", ()))
    user = ctypes.windll.user32
    front = user.GetForegroundWindow()
    for w in sorted(list_windows(), key=lambda win: win.hwnd != front):
        if not w.hwnd or w.cloaked or w.minimized:
            continue
        if not any(_exe_matches(w.pid, x) for x in BROWSER_EXES):
            continue
        if exclude and any(_exe_matches(w.pid, x) for x in exclude):
            continue
        for n in window_nodes(w, limit=120):
            label = (n.name or "").replace("\xa0", " ").casefold()
            if not any(k in label for k in _ADDRESS_BAR_NAMES):
                continue
            val = (n.value or "").strip()
            if not val:
                continue
            if val.startswith(("http://", "https://")):
                return val
            if _DOMAIN_LIKE.fullmatch(val) and " " not in val:
                return f"https://{val}"
    return None


def search_url(query: str, browser_name: str | None = None) -> str:
    """Build a fast, reliable search URL (Yandex for Russian/Yandex Browser, Google otherwise)."""
    import os
    from urllib.parse import quote_plus

    q = quote_plus(str(query).strip())
    pref = os.getenv("FREEFALL_SEARCH_ENGINE", "auto").strip().lower()
    if pref == "yandex":
        return f"https://ya.ru/search/?text={q}"
    if pref == "bing":
        return f"https://www.bing.com/search?q={q}"
    if pref == "duckduckgo":
        return f"https://duckduckgo.com/?q={q}"
    if pref == "google":
        return f"https://www.google.com/search?q={q}"
    if browser_name == "Yandex" or re.search(r"[а-яА-ЯёЁ]", str(query)):
        return f"https://ya.ru/search/?text={q}"
    return f"https://www.google.com/search?q={q}"


def _default_browser_name() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
        ) as reg:
            prog = str(winreg.QueryValueEx(reg, "ProgId")[0]).casefold()
        if "yandex" in prog:
            return "Yandex"
        if "msedge" in prog:
            return "Microsoft Edge"
    except Exception:
        pass
    return None


def _focus_browser_window(browser_name: str | None, timeout_s: float = 0.6) -> bool:
    """Unminimize and bring the target browser window visibly to the foreground."""
    if sys.platform != "win32":
        return False
    import time
    import win32gui as gui
    from ..capture.windows import list_windows, _exe_matches

    exes = _BROWSER_EXE_BY_APP.get(browser_name or "", ()) or BROWSER_EXES
    deadline = time.monotonic() + timeout_s
    while time.monotonic() <= deadline:
        for w in list_windows():
            if not w.hwnd or w.cloaked:
                continue
            if any(_exe_matches(w.pid, e.removesuffix(".exe")) for e in exes):
                try:
                    if gui.IsIconic(w.hwnd):
                        gui.ShowWindow(w.hwnd, 9)  # SW_RESTORE
                    ctypes.windll.user32.SetForegroundWindow(w.hwnd)
                    gui.BringWindowToTop(w.hwnd)
                    if ctypes.windll.user32.GetAncestor(ctypes.windll.user32.GetForegroundWindow(), 2) == w.hwnd:
                        return True
                except Exception:
                    pass
                return True
        time.sleep(0.08)
    return False


def _pick_browser_name(browser_name: str | None = None) -> str | None:
    if browser_name:
        return browser_name
    if sys.platform != "win32":
        return None
    try:
        from ..capture.windows import list_windows, _exe_matches
        fg = ctypes.windll.user32.GetAncestor(ctypes.windll.user32.GetForegroundWindow(), 2)
        for w in list_windows():
            if w.hwnd == fg:
                if _exe_matches(w.pid, "browser"):
                    return "Yandex"
                if _exe_matches(w.pid, "msedge"):
                    return "Microsoft Edge"
                break
        default = _default_browser_name()
        if default and find_browser_exe(default):
            return default
        for w in list_windows():
            if not w.cloaked and _exe_matches(w.pid, "browser"):
                return "Yandex"
            if not w.cloaked and _exe_matches(w.pid, "msedge"):
                return "Microsoft Edge"
    except Exception:
        pass
    return _default_browser_name()


def open_url_in_browser(url: str, browser_name: str | None = None) -> bool:
    """Open an http(s) URL in the requested/active/default browser and bring it to front."""
    import subprocess
    import webbrowser

    if not url.startswith(("http://", "https://")):
        return False
    chosen = _pick_browser_name(browser_name)
    if chosen:
        exe = find_browser_exe(chosen)
        if exe:
            subprocess.Popen([exe, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _focus_browser_window(chosen)
            return True
    ok = bool(webbrowser.open(url, 2))
    if ok:
        _focus_browser_window(chosen)
    return ok


async def perform(agent,choice,request):
    import asyncio
    session=agent.s
    kind,value=choice
    if kind == "compound":
        notes = []
        for idx, step in enumerate(value):
            res = await perform(agent, step, request)
            if not res.get("ok"):
                err = res.get("error") or "шаг не выполнен"
                prefix = ("Выполнено: " + "; ".join(notes) + ". ") if notes else ""
                return {"ok": False, "error": f"{prefix}Ошибка: {err}"}
            fallback_labels = {
                "open": f"открыто {step[1]}",
                "tile": "разложено",
                "multi_tile": "окна открыты и разложены",
                "scroll": "прокручено",
                "media": "переключено",
                "tab": "открыта вкладка",
            }
            note = res.get("note") or fallback_labels.get(step[0], step[0])
            notes.append(str(note))
            if idx + 1 < len(value):
                await asyncio.sleep(0.75 if step[0] == "open" else 0.15)
        return {"ok": True, "note": " · ".join(notes)}
    if kind in ("window_scroll", "window_stop", "window_pair", "motion54"):
        ok, message = await session.window_group.handle(choice)
        return {"ok": ok, "note" if ok else "error": message}
    if kind in ("tile", "multi_tile") and getattr(getattr(session, "window_group", None), "jobs", None):
        return {"ok": False, "error": "Сначала остановите прокрутку окон."}
    if kind=="tab":
        from .side36 import foreground
        from ..capture.windows import list_windows,_exe_matches
        h=foreground()
        if (not session.consent or session.guard_tripped() or session.stopping or agent.pending_jobs
                or not any(w.hwnd==h and any(_exe_matches(w.pid,x) for x in BROWSER_EXES)
                           for w in list_windows())):
            return {"ok":False,"error":"Для новой вкладки нужен активный браузер."}
        return await agent.tool_act(["press ctrl+t"])
    if kind=="media":
        session.validate_mode(session.mode)
        if not session.consent or session.guard_tripped() or session.stopping:
            return {"ok":False,"error":"Нет разрешения на управление видео."}
        return await agent.tool_act([f"press {value}"])
    if kind=="key":
        session.validate_mode(session.mode)
        if not session.consent or session.guard_tripped() or session.stopping:
            return {"ok":False,"error":"Нет разрешения на нажатие клавиши."}
        if value == "alt+f4":
            agent.close_used = True
        return await agent.tool_act([f"press {value}"])
    if kind=="volume":
        key_name, steps = value
        session.validate_mode(session.mode)
        if not session.consent or session.guard_tripped() or session.stopping:
            return {"ok":False,"error":"Нет разрешения на изменение громкости."}
        res = await agent.tool_act([f"press {key_name}"] * max(1, min(10, int(steps))))
        if res.get("ok"):
            return {"ok": True, "note": "Сделал тише." if key_name == "volumedown" else "Сделал громче."}
        return res
    if kind=="close_app":
        session.validate_mode(session.mode)
        if not session.consent or session.guard_tripped() or session.stopping:
            return {"ok":False,"error":"Нет разрешения на закрытие приложения."}
        if session.mode != "drive":
            return {"ok": True, "dry_run": True, "note": f"Проба: закрыл бы {value}."}
        import psutil
        import win32con
        import win32gui as gui
        import win32process
        from ..capture.windows import list_windows
        exes = _CLOSE_EXE_MAP.get(value, ())
        closed = 0
        for w in list_windows():
            if not w.hwnd or w.cloaked:
                continue
            try:
                pname = psutil.Process(win32process.GetWindowThreadProcessId(w.hwnd)[1]).name().casefold()
            except (psutil.Error, OSError):
                continue
            if pname in exes:
                gui.PostMessage(w.hwnd, win32con.WM_CLOSE, 0, 0)
                closed += 1
        agent.close_used = True
        if not closed:
            return {"ok": False, "error": f"Окно {value} не найдено."}
        return {"ok": True, "note": f"Закрываю {value}."}
    if kind=="browse":
        session.validate_mode(session.mode)
        if not session.consent or session.guard_tripped() or session.stopping:
            return {"ok":False,"error":"Нет разрешения на открытие сайта."}
        q = str(value).strip()
        target_browser = _pick_browser_name(None)
        if _DOMAIN_LIKE.fullmatch(q) and not re.search(r"\s", q):
            url = q if q.startswith(("http://", "https://")) else f"https://{q}"
            note = f"Открываю сайт {url}"
        else:
            url = search_url(q, target_browser)
            engine_label = "Яндексе" if "ya.ru" in url else ("Bing" if "bing.com" in url else ("DuckDuckGo" if "duckduckgo.com" in url else "Google"))
            note = f"Ищу «{q}» в {engine_label}"
        if session.mode != "drive":
            return {"ok": True, "dry_run": True, "note": f"Проба: {note}."}
        ok = await asyncio.to_thread(open_url_in_browser, url, target_browser)
        if ok:
            agent.last_url = url
        return {"ok": bool(ok), "note": note if ok else "Не удалось открыть браузер."}
    if kind=="replay_in_browser":
        session.validate_mode(session.mode)
        if not session.consent or session.guard_tripped() or session.stopping:
            return {"ok":False,"error":"Нет разрешения на открытие сайта."}
        target_browser = str(value)
        url = await asyncio.to_thread(read_browser_url, target_browser) if sys.platform == "win32" else None
        if not url:
            url = getattr(agent, "last_url", None)
        if not url:
            return {
                "ok": False,
                "error": f"Не удалось прочитать текущий адрес страницы. Назовите сайт или адрес для {target_browser}.",
            }
        if session.mode != "drive":
            return {"ok": True, "dry_run": True, "note": f"Проба: открыл бы {url} в {target_browser}."}
        ok = await asyncio.to_thread(open_url_in_browser, url, target_browser)
        if ok:
            agent.last_url = url
            return {"ok": True, "note": f"Открываю ту же страницу в {target_browser}: {url}"}
        return {"ok": False, "error": f"Не удалось запустить {target_browser}."}
    if kind=="tile":
        session.validate_mode(session.mode)
        if not session.consent or session.guard_tripped() or session.stopping:
            return {"ok":False,"error":"Нет разрешения на раскладку окон."}
        from ..act.window_grid import tile_windows
        res=await asyncio.to_thread(tile_windows,value,dry_run=session.mode!="drive")
        if hasattr(session, "window_group"):
            session.window_group.bind(res)
        if not res.get("ok"):
            avail = res.get("available")
            req = int(res.get("requested", value.count))
            if res.get("error") == "not enough distinct windows" and avail is not None:
                need = max(1, req - int(avail))
                word = "окно" if need == 1 else ("окна" if 2 <= need <= 4 else "окон")
                req_word = "окна" if 2 <= req <= 4 else "окон"
                return {
                    "ok": False,
                    "error": f"Недостаточно открытых окон для сетки {res['grid']}: найдено {avail}, нужно {req}. Откройте ещё {need} {word} или скажите «открой {req} {req_word} YouTube».",
                }
            clamped = res.get("clamped_titles") or []
            if clamped:
                return {
                    "ok": False,
                    "error": (
                        f"Сетка {res['grid']}: точно размещено {res.get('placed', 0)}/{req} — "
                        f"окна упёрлись в минимальную ширину Windows ({len(clamped)} шт.). Попробуйте 2x1 или 2x2."
                    ),
                }
            err = res.get("error") or f"размещено {res.get('placed', 0)}/{req}"
            return {"ok": False, "error": f"Не удалось разложить сетку {res['grid']}: {err}."}
        return {"ok":True,"note":f"Сетка {res['grid']}: {res['placed']}/{res['requested']} за {res['elapsed_ms']} мс."}
    if kind=="multi_tile":
        site,cnt=value
        session.validate_mode(session.mode)
        if not session.consent or session.guard_tripped() or session.stopping:
            return {"ok":False,"error":"Нет разрешения на запуск окон."}
        from ..act.window_grid import GridSpec,launch_and_tile
        presets={2:(2,1),3:(3,1),4:(2,2),6:(3,2)}
        spec=GridSpec(*presets.get(cnt,(2,2)))
        url=SITE_URLS[site]
        import threading
        cancelled = threading.Event()
        if hasattr(session, "window_group"):
            session.window_group.windows = ()
        try:
            res = await asyncio.to_thread(launch_and_tile, url, spec, cancelled=cancelled)
        finally:
            cancelled.set()
        if hasattr(session, "window_group"):
            session.window_group.bind(res)
        if not res["ok"]:
            return {"ok": False, "error": f"Раскладка не подтверждена: {res['placed']}/{spec.count}."}
        return {"ok": True, "note": f"Открыто и разложено {site} ({spec.label}): {res['placed']}/{spec.count}."}
    if kind=="word":
        from . import word36
        return await word36.perform(agent,value,request)
    if kind in ("file","draw"):
        return await agent.tool_task("delegate",value)
    if kind=="open" and value=="Microsoft Edge" and not agent.pending_jobs and not session.job:
        session.validate_mode(session.mode)
        if session.consent and not session.guard_tripped() and not session.stopping:
            import win32gui as gui
            from ..capture.windows import list_windows,_exe_matches
            for w in list_windows():
                if w.hwnd and not w.cloaked and _exe_matches(w.pid,"msedge"):
                    if gui.IsIconic(w.hwnd):
                        gui.ShowWindow(w.hwnd,9)
                    try:
                        gui.SetForegroundWindow(w.hwnd)
                    except Exception:
                        pass
                    await asyncio.sleep(.2)
                    ok=gui.GetForegroundWindow()==w.hwnd
                    return {"ok":ok,"note":"Microsoft Edge на переднем плане." if ok else "Не удалось вывести Edge. Не повторяйте."}
    if kind=="open" and value not in SITES:
        return await agent.tool_act([f'open "{value}"'])
    if session.job and not session.job.done() or agent.pending_jobs:
        if (kind=="open" and value in SITES and session.consent and not session.target_app
                and not session.stopping and not session.guard_tripped()):
            title="Открой "+value+(" в новой вкладке" if NEW.search(request) else "")
            result=await agent.tool_task("delegate",title)
            if result.get("ok"):
                result["note"]="В очереди. Пока Paint рисует, открою вкладку рядом между штрихами."
            return result
        return {"ok":False,"error":"Рабочий стол занят. Повторите после окончания действия."}
    session.validate_mode(session.mode)
    if not session.consent or session.target_app or session.stopping or session.guard_tripped():
        return {"ok":False,"error":"Нет разрешения на управление рабочим столом."}
    async with agent.act_lock:
        frame=session.ring.newest()
        if not frame:
            return {"ok":False,"error":"Нет кадра экрана."}
        start_turn = agent.turn36
        line=await desktop_line(session,choice,request,frame,agent.visited36,
                                lambda: agent.turn36==start_turn and not agent.closed)
        if line is None:
            agent.visited36.add(value)
            return {"ok":True,"note":"Вкладка уже открыта и выбрана."}
        out=await session.live_act([line])
        ok=bool(out) and not re.search("error|denied|blocked|skipped|busy|failed",out[-1],re.I)
        if ok and kind=="open":
            agent.visited36.add(value)
        if not ok:
            return {"ok":False,"error":"Windows не подтвердила действие. "+(str(out[-1])[:110] if out else "Нет ответа клиента.")}
        if kind=="scroll":
            msg="Прокручиваю страницу вверх." if value > 0 else "Прокручиваю страницу вниз."
        else:
            msg=f"Открываю {value}." if kind=="open" else "Готово."
        return {"ok":ok,"done":out,"note":msg}


async def desktop_line(session,choice,request,frame,visited,valid):
    import asyncio
    kind,value=choice
    if kind=="scroll":
        point=await asyncio.to_thread(scroll_point,frame,session.displays)
        if not point:
            raise instant.InstantError("Активное окно вне выбранного экрана.")
        line=f"scroll {point[0]} {point[1]} 0 {value}"
    else:
        duplicate=NEW.search(request)
        tabs=[] if duplicate else await asyncio.wait_for(asyncio.to_thread(browser_tabs,value),3)
        if not valid() or session.guard_tripped():
            raise instant.InstantError("Команда изменилась.")
        if not tabs and not duplicate and sys.platform=="win32":
            tabs=await asyncio.to_thread(hidden_tabs,value,lambda:valid() and not session.guard_tripped())
        if tabs:
            if await asyncio.to_thread(activate_tab,tabs,value,lambda:valid() and not session.guard_tripped()):
                return None
            if not valid() or session.guard_tripped():
                raise instant.InstantError("Команда изменилась.")
            loc=await asyncio.to_thread(foreground_tab,tabs,value)
            if not loc:
                # Fall back to launching the site/app directly so the user isn't stuck
                # in a retry loop when Windows foreground lock blocks UIA tab switching.
                line=f'open "{value}"'
            else:
                point=instant.pointer_in_frame(*loc,frame,session.displays)
                if not point:
                    raise instant.InstantError("Вкладка на другом экране. Не создавайте копию.")
                line=f"click {point[0]} {point[1]}"
        else:
            if not duplicate and value in visited:
                raise instant.InstantError("Сайт уже запускался, открытая вкладка не найдена. Уточните, нужна ли новая вкладка.")
            line=f'open "{value}"'
    if not valid() or session.guard_tripped():
        raise instant.InstantError("Команда устарела.")
    return line
