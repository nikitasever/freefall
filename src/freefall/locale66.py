"""Translate fixed application messages only. Never rewrite dictated content."""
from pathlib import Path
import os,re
EN={
"Нет сохранённого шага.":"No saved checkpoint.",
"Для восстановления укажите Word или Excel.":"Choose Word or Excel to resume.",
"Срок восстановления истёк.":"The recovery window has expired.",
"Недопустимый шаг.":"Invalid recovery step.",
"Содержимое изменилось. Продолжение отменено.":"Content changed. Resume cancelled.",
"Другое окно. Восстановление отменено.":"Different window. Resume cancelled.",
"Проверяю сохранённый шаг.":"Checking saved checkpoint.",
"Оставьте один видимый пустой документ.":"Keep one blank document visible.",
"Для Студии нужен новый несохранённый документ.":"Studio requires a new unsaved document.",
"Word не пуст или включены исправления.":"Word is not blank or Track Changes is enabled.",
"Word изменён или текст не подтверждён.":"Word changed or the text could not be verified.",
"Первый лист не пуст или защищён.":"The first sheet is not empty or is protected.",
"Данные Excel не совпали с образцом.":"Excel data does not match the requested rows.",
"Строка занята.":"Row is not empty.",
"Изменился документ.":"Document changed.",
"Защита листа изменилась.":"Sheet or protection changed.",
"Фокус или окно изменены.":"Focus or window changed.",
"Цель занята или изменилась.":"Target busy or changed.",
"Пауза":"Paused","Продолжаю":"Resuming","Проверка задания":"Checking task",
"Нужен чистый холст.":"A blank canvas is required.",
"Задач нет":"No tasks","Проверено":"Verified","Отменено":"Cancelled","Не подтверждено":"Not verified",
"Слушаю продолжение.":"Waiting for the rest of the sentence.",
"Незаконченное поручение снято.":"Incomplete request cleared.",
"Контекст сброшен. Задачи продолжаются.":"Context cleared. Tasks continue.",
"Разговорная реплика. Команд нет.":"Conversation only. No command.",
"Приложение уже занято.":"Application already busy.",
"Нет такой активной задачи.":"No matching active task.",
"Остановлено":"Stopped","Запуск":"Starting",
"Нет доступных путей.":"No supported installation found.",
"Для свободного диалога подключите провайдера.":"Connect a provider to use open-ended chat.",
"Для создания нового содержания подключите провайдера. Диктовка текста и строк доступна локально.":"Connect a provider for original content. Dictation is available offline.",
"Для свободного содержания нужен подключённый провайдер. Локально продиктуйте текст или строки.":"Connect a provider or dictate text and rows locally.",
"Приложение уже занято или превышен лимит восьми задач.":"Application busy or eight-task limit reached.",
"Неизвестное или неоднозначное приложение. Скажите «Поток приложения».":"Unknown or ambiguous application. Say «Поток приложения».",
"Команда передана. Применяется на следующем шаге, пока исполнитель активен.":"Command sent. Takes effect at the next active step.",
"Нужно одно окно приложения.":"One application window required.",
"Фокус изменился до старта.":"Focus changed before start.",
"Активное окно изменилось. Дальнейшие действия остановлены.":"Foreground window changed. Further actions stopped.",
"Проверьте ширину строк Excel.":"Check the width of Excel rows.",
"В Excel разрешены только данные без формул.":"Only literal data is allowed in Excel.",
"Нужно от 1 до 500 абзацев или строк.":"Use 1 to 500 paragraphs or rows.",
"Нужен непустой текст без управляющих символов.":"Provide non-empty text without control characters.",
"Назовите приложение.":"Name an application.",
"Нужно одно активное задание этого типа.":"One active task of this type is required.",
"Оставьте одно окно приложения.":"Keep only one application window open.",
"Окно занято. Группа не запущена.":"Window busy. Group not started.",
}
def english():
    try:return (Path(os.environ["LOCALAPPDATA"])/"Freefall/language.txt").read_text("utf-8-sig").strip()=="en"
    except (OSError,KeyError):return False

def translate(line):
    if not isinstance(line,str) or not english():return line
    if line in EN:return EN[line]
    if line.startswith("Последнее поручение · "):return "Last request · "+line.partition(" · ")[2]
    if re.fullmatch(r"Проверено записей · \d+\. Документ оставлен открытым без сохранения\.",line):
        return "Verified entries · "+line.split()[3].rstrip(".")+". Document left open and unsaved."
    if re.match(r"^(Студия \d+ · |Подготовка · |Передано · |[a-z]+ · |Проверено · )",line):
        for src,dst in (("Студия ","Studio "),("Подготовка · ","Preparing · "),("Передано · ","Sent · "),(" · Браузер"," · Browser"),("передано исполнителю","sent to worker"),("окно доступно","window available"),("Проверено","Verified"),("Не подтверждено","Not verified"),("Отменено","Cancelled"),("Пауза","Paused")):
            line=line.replace(src,dst)
    return line
