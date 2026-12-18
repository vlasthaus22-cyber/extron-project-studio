"""Печатный атлас. Генерация в памяти, без запуска загруженных исходников."""

import ast
import io
import os
import threading
from collections import defaultdict
from functools import lru_cache
from math import cos, sin, tau
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .analyze import DEFINITIONS
from .project import ProjectError


W, H = A4
MARGIN = 49
WIDTH = W - MARGIN * 2
BLUE, INK, GREY, RULE, WHITE = map(HexColor, ("#203dba", "#1f2332", "#52596e", "#c9cedd", "#ffffff"))
CHAPTERS = ("Сценарии", "Устройства и подключения", "Модули и логика")
DEMO_NAMES = {"start_meeting": "Начало встречи", "power_off": "Выключение",
              "audio_off": "Отключение звука", "poll_power": "Опрос питания"}
# ReportLab may share registered font instances across HTTP threads.
PDF_LOCK = threading.Lock()


@lru_cache(maxsize=1)
def register_fonts():
    roots = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
             Path("/usr/share/fonts/truetype/dejavu"), Path("/System/Library/Fonts/Supplemental"),
             Path("/usr/share/fonts/truetype/liberation2"), Path("/usr/local/share/fonts")]
    for role, choices in {
        "Body": ("segoeui.ttf", "Arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf"),
        "Bold": ("segoeuib.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"),
        "Title": ("Georgia.ttf", "DejaVuSerif.ttf", "LiberationSerif-Regular.ttf", "Arial.ttf"),
        "Signature": ("Georgia Italic.ttf", "georgiai.ttf", "DejaVuSerif-Italic.ttf",
                      "DejaVuSerif.ttf", "LiberationSerif-Italic.ttf", "Arial Italic.ttf"),
    }.items():
        font = next((root / file for root in roots for file in choices if (root / file).is_file()), None)
        if not font:
            raise ProjectError("Для PDF нужны шрифты с кириллицей. Установите семейства DejaVu Sans и Serif.")
        pdfmetrics.registerFont(TTFont(role, str(font)))


def lines(text, font, size, width):
    """Wrap by glyph width, including long paths and unbroken identifiers."""
    def measure(s):
        return pdfmetrics.stringWidth(s, font, size)

    for paragraph in str(text).splitlines():
        line = ""
        for word in paragraph.split():
            if line and measure(line + " " + word) <= width:
                line += " " + word
                continue
            if line:
                yield line
            line = ""
            used = 0
            for char in word:
                advance = measure(char)
                if used + advance > width:
                    yield line
                    line, used = "", 0
                line += char
                used += advance
        if line:
            yield line


def draw_cover(c, name, title, subtitle):
    c.linearGradient(0, H * .56, W, H * .49, list(map(HexColor, ["#1637c3", "#243fcb", "#102998"])),
                     [0, .89, 1], extend=True)
    c.setFillColor(WHITE)
    c.setFont("Bold", 11)
    c.drawString(MARGIN, H - 65, "ПАСПОРТ ПРОЕКТА       /       EXTRON")
    for size in range(66, 15, -1):
        title_lines = list(lines(" ".join(title.split()), "Title", size, WIDTH))
        if len(title_lines) * size * 1.12 <= 180:
            break
    y = H - 97
    c.setFont("Title", size)
    for line in title_lines:
        c.drawString(MARGIN, y - size, line)
        y -= size * 1.12
    c.setFont("Body", 16)
    c.drawString(MARGIN, y - 32, subtitle)
    c.setFont("Signature", 20)
    c.drawString(MARGIN + 56, 55, "Global Scripter")
    c.setStrokeColor(WHITE)
    c.line(MARGIN, 61, MARGIN + 40, 61)

    # Same contours and name-dependent phase as drawAtlasCover in web/drawing.js.
    seed = 0
    for char in name:
        seed = (seed * 31 + ord(char)) % 997
    phase = (seed / 997 - .5) * .6
    height = y - 150
    c.saveState()
    c.translate(W * .47, 98 + height * .49)
    c.scale(W / 535, -height / 460)
    c.setLineWidth(.85)
    c.setStrokeColor(HexColor("#ecf5ff"))
    for layer in range(90):
        r = layer / 90
        angle = -.42 + .5 * r
        path = c.beginPath()
        for point in range(351):
            t = point / 350 * tau
            x = (218 - 101*r)*cos(t) + 65*cos(2*t + 3.1*r + phase) + 18*cos(3*t + r) - 5
            y = (115 - 10*r)*sin(t) + 55*sin(2*t + 4.9*r) + 15*sin(3*t + r + phase)
            draw = path.lineTo if point else path.moveTo
            draw(x*cos(angle) - y*sin(angle) - 40 + 78*r, x*sin(angle) + y*cos(angle) + 54*r)
        c.setStrokeAlpha(.78 - .28*r)
        c.drawPath(path)
    c.restoreState()
    c.showPage()


class Book:
    """A4 pages with repeated navigation and keep-with-next headings."""

    def __init__(self, canvas, title):
        self.c = canvas
        self.title = next(lines(title, "Body", 9, WIDTH - 170), "")
        if self.title != title:
            self.title += "…"
        self.section = ""
        self.context = ""

    def label(self, x, y, text, font="Body", size=10, color=INK):
        self.c.setFont(font, size)
        self.c.setFillColor(color)
        self.c.drawString(x, y, text)

    def rule(self, y):
        self.c.setStrokeColor(RULE)
        self.c.setLineWidth(.45)
        self.c.line(MARGIN, y, W - MARGIN, y)

    def page(self, chapter=None):
        if self.section:
            self.c.showPage()
        if chapter is not None:
            self.section = CHAPTERS[chapter - 1] if chapter else "О проекте"
            self.context = ""
            self.c.bookmarkPage(str(chapter))
            self.c.addOutlineEntry(self.section, str(chapter))
        self.label(MARGIN, H - 39, "АТЛАС    /    EXTRON", "Bold", 9, BLUE)
        self.label(MARGIN + 128, H - 39, self.title, size=9, color=GREY)
        self.rule(H - 51)
        self.rule(52)
        self.label(MARGIN, 33, self.section, "Bold", 9, BLUE)
        self.label(W - MARGIN - 25, 33, f"{self.c.getPageNumber():02}", "Bold", 10, BLUE)
        self.c.linkRect("", "0", (MARGIN, 22, MARGIN + 200, 49), thickness=0)
        self.y = H - 66
        if chapter is not None:
            self.text(self.section, "Title", 29, gap=15)
        elif self.context:
            short = next(lines(self.context, "Bold", 10, WIDTH - 110), "")
            self.label(MARGIN, self.y - 10, short + "   /   продолжение", "Bold", 10, BLUE)
            self.y -= 27

    def ensure(self, amount):
        if self.y - amount < 68:
            self.page()

    def text(self, value, font="Body", size=11, color=INK, gap=5, indent=0, keep=0):
        rows = list(lines(value, font, size, WIDTH - indent))
        leading = size * 1.4
        if rows:
            self.ensure(min(len(rows), 2) * leading + (keep if len(rows) <= 2 else 0))
        for row in rows:
            self.ensure(leading)
            self.label(MARGIN + indent, self.y - size, row, font, size, color)
            self.y -= leading
        if rows:
            self.y -= gap

    def heading(self, title, keep=36):
        self.context = ""
        self.ensure(40 + keep)
        self.context = title
        self.y -= 9
        self.rule(self.y)
        self.y -= 8
        self.text(title, "Bold", 14, BLUE, keep=keep)

    def note(self, text):
        self.text(text, size=9.5, color=GREY)

    def step(self, index, text, source):
        self.ensure(53)
        self.label(MARGIN, self.y - 11, f"{index:02}", "Bold", 10, BLUE)
        self.text(text, gap=1, indent=29, keep=15)
        self.text(source, size=9, color=GREY, indent=29, gap=8)

    def diagram(self, labels, keep=0, dashed=False):
        """One vector row. The full values remain in the text directly below."""
        self.ensure(48 + keep)
        gap = 25
        width = (WIDTH - gap * (len(labels) - 1)) / len(labels)
        y = self.y - 20
        for i, label in enumerate(labels):
            x = MARGIN + (width + gap) * i
            self.c.setStrokeColor(BLUE)
            self.c.setLineWidth(.9)
            if i:
                if dashed:
                    self.c.setDash(3, 2)
                self.c.line(x - gap, y, x - 3, y)
                self.c.setDash()
                for off in (-3, 3):
                    self.c.line(x - 6, y + off, x - 2, y)
            self.c.setFillColor(HexColor("#edf1fd"))
            self.c.roundRect(x, y - 16, width, 32, 3, stroke=0, fill=1)
            parts = list(lines(label, "Bold", 9, width - 18))
            if len(parts) > 2:
                parts = [parts[0], parts[1] + "…"]
            for j, part in enumerate(parts):
                self.label(x + 7, y + (2 if len(parts) > 1 else -3) - j * 11, part, "Bold", 9, BLUE)
        self.y -= 44


def overview(book, view):
    book.page(0)
    book.text(view["summary"], size=12, gap=10)
    book.note("Точки входа по имени файла · " + (", ".join(view["entryPoints"]) or "main.py не найден"))
    book.y -= 14
    for i, (chapter, key) in enumerate(zip(CHAPTERS, ("scenarios", "devices", "modules")), 1):
        book.ensure(42)
        book.rule(book.y)
        book.label(MARGIN, book.y - 25, f"{i:02}", "Bold", 11, BLUE)
        book.label(MARGIN + 40, book.y - 26, chapter, "Title", 17)
        book.label(W - MARGIN - 64, book.y - 25, f"Всего  {len(view[key])}", "Bold", 10, BLUE)
        book.c.linkRect("", str(i), (MARGIN, book.y - 42, W - MARGIN, book.y), thickness=0)
        book.y -= 42
    book.rule(book.y)
    book.y -= 10
    book.note("Выберите раздел для перехода. Название внизу страницы возвращает к содержанию.")
    book.heading("Диагностика")
    if not view["issues"]:
        book.text("По доступным проверкам замечаний нет.")
    for issue in view["issues"]:
        book.text(f"{issue['title']}  ·  {issue['path']}:{issue['line']}", "Bold", keep=22)
        book.text(issue["detail"], gap=10)
    if view["periods"]:
        book.heading("Таймеры и интервалы")
        for timer in view["periods"]:
            seconds = timer["seconds"]
            interval = f"{seconds} с" if seconds is not None else "вычисляется при запуске"
            book.text(f"{timer['family']}  ·  {timer['callback']}  ·  {interval}", keep=18)
            book.note(f"{timer['path']}:{timer['line']}  ·  Выражение в коде  {timer['expr']}")


def step_description(step):
    receiver = step["receiver"]
    method = step["method"]
    if method == "event":
        return "Запуск по событию · " + step["text"]
    if not receiver or not method:
        return step["text"]
    if method == "Set":
        value = step["argument"]
        if step["command"] == "Power" and value in ("On", "Off"):
            action = "включения" if value == "On" else "выключения"
            return f"Программа отправляет устройству «{receiver}» команду {action} питания."
        if step["command"] == "Input" and value:
            return f"Программа выбирает вход «{value}» на устройстве «{receiver}»."
    if method == "Update" and step["command"] == "Power":
        return f"Программа запрашивает состояние питания устройства «{receiver}»."
    return step["text"].rsplit(" · ", 1)[0] + " · " + receiver


def scenarios(book, view, demo):
    book.page(1)
    book.text("Шаги перечислены по исходному коду. Условия, циклы и состояние оборудования "
              "могут изменить порядок выполнения.")
    usage = defaultdict(list)
    if not view["scenarios"]:
        book.text("Сценарии не распознаны.")
    for scenario in view["scenarios"]:
        name = scenario["name"]
        title = f"{DEMO_NAMES[name]}  ·  {name}" if demo and name in DEMO_NAMES else name
        book.heading(title, 104)
        for first in range(0, len(scenario["steps"]), 3):
            steps = scenario["steps"][first:first+3]
            book.diagram([f"{first+i+1}. " + ("Событие" if step["method"] == "event" else step["text"])
                          for i, step in enumerate(steps)], keep=53)
        for i, step in enumerate(scenario["steps"], 1):
            receiver = step["receiver"]
            book.step(i, step_description(step), f"{step['path']}:{step['line']}")
            if receiver:
                usage[step["receiverPath"], receiver].append(f"{name}, шаг {i}")
        if scenario["limited"]:
            book.note("Показаны первые 300 шагов сценария.")
    return usage


def devices(book, view, usage):
    book.page(2)
    if not view["devices"]:
        book.text("Устройства и подключения не распознаны.")
    by_id = {d["id"]: d for d in view["devices"]}
    for device in view["devices"]:
        book.heading(f"{device['name']}  ·  {device['kind']}", min(270, 125 + 21 * len(device["fields"])))
        fields = {f["name"]: f["value"] for f in device["fields"]}
        parent = by_id.get(device.get("parentId"))
        network = "Адрес" in fields or "Ethernet" in device["family"]
        left = parent["name"] if parent else "Сеть" if network else fields.get("Контроллер", "Проект")
        middle = " · ".join(fields[k] for k in ("Адрес", "Протокол", "Порт", "Номер") if k in fields)
        book.diagram([left, middle or device["kind"], device["name"]], keep=44, dashed=network)
        book.note(f"{device['path']}:{device['line']}  ·  {device['driver']}")
        if device.get("manualModel"):
            book.text("Модель со слов пользователя  ·  " + device["manualModel"], "Bold")
        if device["model"] != "Не задано":
            book.text("Модель  ·  " + device["model"], "Bold")
        for field in device["fields"]:
            book.text(f"{field['name']}  ·  {field['value']}")
        sources = {}
        for key, origin in device["origins"].items():
            if origin.get("config"):
                sources.setdefault(origin["path"], []).append(key)
            elif (origin["path"], origin["line"]) != (device["path"], device["line"]):
                sources.setdefault(f"{origin['path']}:{origin['line']}", []).append(key)
        for file, labels in sources.items():
            book.note(f"Источник · {file}  ({', '.join(labels)})")
        for key, reason in device["reasons"].items():
            book.note(f"{key}  ·  {reason}")
        if device["dynamic"]:
            book.note("Часть параметров передаётся при запуске и может отсутствовать в описании.")
        mentions = usage.get((device["path"], device["name"]))
        if mentions:
            book.note("В сценариях  ·  " + " / ".join(mentions))


def modules(book, project, view):
    book.page(3)
    if not view["modules"]:
        book.text("Нет доступных модулей Python. Проверьте раздел диагностики.")
    for module in view["modules"]:
        source = project.modules[module["path"]]
        book.heading(module["path"])
        book.note(f"Строк кода  ·  {module['lines']}      Блоков  ·  {module['blocks']}")
        for link in module["links"]:
            book.diagram([module["path"], f"Импорт · строка {link['line']}", link["path"]])
        book.text(ast.get_docstring(source.tree) or "")
        for item in module["imports"]:
            book.note(f"Импорт  ·  {item['line']}    {item['name']}")
        # The interactive preview limits docstrings to 600 characters.
        docs = {node.lineno: ast.get_docstring(node) for node in ast.walk(source.tree)
                if isinstance(node, DEFINITIONS)}
        for block in source.blocks:
            book.y -= 7
            book.text(f"{block['name']}  ·  {block['kind']}  ·  строка {block['line']}", "Bold", keep=24)
            if block["doc"]:
                book.text(docs.get(block["line"]) or block["doc"])
            book.text(block["summary"])
            for action in block["actions"]:
                book.text(f"Строка {action['line']}  ·  {action['text']}", size=10, color=GREY, indent=16)


def atlas_pdf(project, *, demo=False, secondary=False):
    with PDF_LOCK:
        register_fonts()
        output = io.BytesIO()
        c = Canvas(output, pagesize=A4, pageCompression=1)
        title = project.name.removesuffix(" · демо") if demo else project.name
        subtitle = "Демонстрационный проект" if demo else "Проект для сравнения" if secondary else "Основной проект"
        c.setTitle("Атлас · " + title)
        c.setAuthor("Extron Project Studio")
        draw_cover(c, project.name, title, subtitle)
        book = Book(c, title)
        view = project.view()
        overview(book, view)
        usage = scenarios(book, view, demo)
        devices(book, view, usage)
        modules(book, project, view)
        c.save()
        return output.getvalue()
