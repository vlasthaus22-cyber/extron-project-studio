import io
import unittest
from importlib.util import find_spec
from pathlib import Path

from studio.analyze import Analysis


@unittest.skipUnless(find_spec("reportlab") and find_spec("pypdf"), "PDF tests require reportlab and pypdf")
class AtlasTests(unittest.TestCase):
    def export(self, project, **options):
        from pypdf import PdfReader
        from studio.atlas_pdf import atlas_pdf

        return PdfReader(io.BytesIO(atlas_pdf(project, **options)))

    def test_book_links_and_project_contents(self):
        folder = Path(__file__).resolve().parents[1] / "examples" / "primary"
        files = {path.name: path.read_bytes() for path in folder.glob("*.py")}
        reader = self.export(Analysis("Переговорная · демо", files), demo=True)
        pages = [page.extract_text() for page in reader.pages]
        self.assertIn("Переговорная\nДемонстрационный проект", pages[0])
        self.assertNotIn(" · демо", pages[0])
        self.assertIn("Возможный спам", pages[1])
        self.assertIn("poll_power", pages[1])
        self.assertEqual(len(reader.outline), 4)
        destinations = [reader.get_destination_page_number(item) for item in reader.outline]
        self.assertEqual(destinations[0], 1)
        links = [ref.get_object()["/Dest"][0].idnum for ref in reader.pages[1]["/Annots"]]
        self.assertEqual(links, [reader.pages[n].indirect_reference.idnum for n in destinations])
        scenarios = "\n".join(pages[destinations[1]:destinations[2]])
        self.assertIn("room_modes.py:5", scenarios)
        self.assertIn("устройству «screen»", scenarios)
        self.assertIn("HDMI 1", scenarios)
        devices = "\n".join(pages[destinations[2]:destinations[3]])
        for item in ("192.0.2.10", "Порт · 23", "TCP", "Demo Display 100", "start_meeting, шаг 2"):
            self.assertIn(item, devices)
        modules = "\n".join(pages[destinations[3]:])
        for path in files:
            self.assertIn(path, modules)
        self.assertIn("EthernetClass.Update", modules)
        self.assertIn("from room_modes import meeting", modules)

    def test_long_descriptions_serial_fields_and_hidden_password(self):
        source = ('"""' + 'Описание модуля. ' * 100 + 'Конец модуля."""\n'
                  'screen = EthernetClass("10.0.0.8", 23, Password="DO_NOT_EXPORT")\n'
                  'device = SerialInterface(controller, "COM2", 9600, 8, "None", 1)\n'
                  'def start():\n    """' + 'Логика работы. ' * 600 + 'Конец функции."""\n'
                  '    screen.Set("Power", "Off")\n')
        pdf = self.export(Analysis("Я" * 120, {"x" * 145 + ".py": source.encode()}), secondary=True)
        pages = [page.extract_text() for page in pdf.pages]
        self.assertIn("Проект для сравнения", pages[0])
        self.assertIn("Я" * 120, pages[0].replace("\n", ""))
        text = " ".join("\n".join(pages).split())
        for phrase in ("Скорость · 9600", "COM2", "Пароль · Скрыто", "Конец модуля.", "Конец функции.",
                       "продолжение", "выключения питания"):
            self.assertIn(phrase, text)
        self.assertNotIn("DO_NOT_EXPORT", text)

    def test_parse_error_keeps_diagnostics_and_empty_chapters(self):
        reader = self.export(Analysis("Проект", {"main.py": b"def broken("}))
        text = "\n".join(p.extract_text() for p in reader.pages)
        for phrase in ("Ошибка разбора", "Сценарии не распознаны", "подключения не распознаны",
                       "Нет доступных модулей"):
            self.assertIn(phrase, text)
