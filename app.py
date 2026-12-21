"""Локальный HTTP-интерфейс Extron Project Studio."""

import argparse
import json
import logging
import re
import sys
import threading
import uuid
import webbrowser
from collections import OrderedDict
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from studio.analyze import Analysis, compare
from studio.changes import action_catalog, command_options, make_plan, pack, parse_request, suggestions
from studio.project import MAX_UPLOAD, ProjectError, collect_files, decode_source, read_archive
from studio.repairs import repair
from studio.alignment import align, proposals
from studio.bench import repair_run, simulate
from studio import ai_models, engineer


ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/drawing.js": ("drawing.js", "text/javascript; charset=utf-8"),
    "/views.js": ("views.js", "text/javascript; charset=utf-8"),
    "/views.css": ("views.css", "text/css; charset=utf-8"),
    "/review.js": ("review.js", "text/javascript; charset=utf-8"),
    "/bench.js": ("bench.js", "text/javascript; charset=utf-8"),
    "/bench.css": ("bench.css", "text/css; charset=utf-8"),
    "/engineer.js": ("engineer.js", "text/javascript; charset=utf-8"),
    "/engineer.css": ("engineer.css", "text/css; charset=utf-8"),
    "/alignment.js": ("alignment.js", "text/javascript; charset=utf-8"),
    "/repair.js": ("repair.js", "text/javascript; charset=utf-8"),
    "/review.css": ("review.css", "text/css; charset=utf-8"),
    "/map.js": ("map.js", "text/javascript; charset=utf-8"),
    "/map.css": ("map.css", "text/css; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
PROJECTS = OrderedDict()
LOCK = threading.Lock()


def register(project):
    with LOCK:
        key = uuid.uuid4().hex
        PROJECTS[key] = project
        # Two projects, their originals, repair and engineer previews, plus a new demo pair.
        while len(PROJECTS) > 10:
            PROJECTS.popitem(last=False)
        return key


def load_project(key):
    with LOCK:
        if not isinstance(key, str) or key not in PROJECTS:
            raise ProjectError("Проект отсутствует в текущем сеансе. Загрузите его заново.")
        PROJECTS.move_to_end(key)
        return PROJECTS[key]


def upload_folder(data, content_type):
    header = f"MIME-Version: 1.0\r\nContent-Type: {content_type}\r\n\r\n".encode("ascii")
    form = BytesParser(policy=policy.default).parsebytes(header + data)
    if not form.is_multipart():
        raise ProjectError("Не удалось прочитать папку. Выберите папку повторно.")
    parts = {}
    for part in form.iter_parts():
        field = part.get_param("name", header="content-disposition")
        if field in parts or field is None or part.is_multipart():
            raise ProjectError("Список файлов папки повреждён.")
        parts[field] = part.get_payload(decode=True)
    paths = json.loads(parts.pop("paths", b"[]"))
    if not isinstance(paths, list) or set(parts) != {f"file{i}" for i in range(len(paths))}:
        raise ProjectError("Набор загруженных файлов не совпадает с содержимым папки.")
    return collect_files((path, parts[f"file{i}"]) for i, path in enumerate(paths))


def report(project):
    view = project.view()
    lines = [f"# {project.name}", "", view["summary"], "",
             f"Точки входа (по имени файла): {', '.join(view['entryPoints']) or 'не найдены'}.",
             "", "## Устройства и подключения", ""]
    for device in view["devices"]:
        details = "; ".join(f"{field['name']}: {field['value']}" for field in device["fields"])
        model = device["model"] + (f" (уточнение пользователя: {device['manualModel']})" if device.get("manualModel") else "")
        lines.append(f"- **{device['name']}** — {device['kind']}, модель: {model}. "
                     f"{details}. `{device['path']}:{device['line']}`.")
    if project.scenarios:
        lines.extend(["", "## Сценарии", "", "Действия перечислены по коду. Условия и циклы влияют на выполнение.", ""])
        for scenario in project.scenarios:
            lines.extend([f"### {scenario['name']}", ""])
            for index, step in enumerate(scenario["steps"], 1):
                lines.append(f"{index}. {step['text']} (`{step['path']}:{step['line']}`)")
            if scenario["limited"]:
                lines.append("Показаны первые 300 шагов.")
            lines.append("")
    lines.extend(["", "## Модули и логика", ""])
    for module in project.modules.values():
        lines.extend([f"### {module.path}", ""])
        if module.imports:
            lines.extend(["Зависимости: " + ", ".join(ast_import(module, node) for node in module.imports) + ".", ""])
        for block in module.blocks:
            lines.append(f"- **{block['name']}** · {block['kind']}, строка {block['line']}. {block['summary']}")
            lines.extend(f"  - Строка {action['line']}. {action['text']}." for action in block["actions"])
        lines.append("")
    lines.extend(["## Диагностика", ""])
    for issue in project.issues:
        lines.append(f"- {issue['title']} · {issue['path']}:{issue['line']}. {issue['detail']}")
    if not project.issues:
        lines.append("По доступным проверкам замечаний нет.")
    for timer in project.periods:
        lines.append(f"- {timer['family']} · {timer['callback']} · {timer['expr']} с · {timer['path']}:{timer['line']}")
    return "\n".join(lines)


def ast_import(module, node):
    return "`" + module.text.splitlines()[node.lineno - 1].strip() + "`"


class Handler(BaseHTTPRequestHandler):
    server_version = "ExtronStudio/1.0.1"

    def log_message(self, fmt, *args):
        if len(args) > 1 and str(args[1]).startswith("5"):
            logging.error("HTTP %s", args[1])

    def respond(self, data, mime, status=200, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        if filename:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(filename, safe='')}")
        self.end_headers()
        self.wfile.write(data)

    def json(self, value, status=200):
        self.respond(json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def valid_origin(self):
        port = self.server.server_port
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"} and origin in {None, f"http://{host}"}

    def body(self, maximum):
        length = int(self.headers.get("Content-Length", 0))
        if not 0 <= length <= maximum:
            raise ProjectError("Слишком большой запрос. Для загрузки доступно до 48 МБ.")
        return self.rfile.read(length)

    def do_GET(self):
        if not self.valid_origin():
            self.json({"error": "Доступен только локальный адрес приложения."}, HTTPStatus.FORBIDDEN)
            return
        url = urlsplit(self.path)
        try:
            if url.path in ASSETS:
                filename, mime = ASSETS[url.path]
                content = (ROOT / "web" / filename).read_bytes()
                if url.path == "/" and self.server.offline:
                    content = content.replace(b'<html lang="ru">', b'<html lang="ru" data-offline>', 1)
                self.respond(content, mime)
                return
            query = parse_qs(url.query)
            if url.path == "/api/source":
                project = load_project(query.get("id", [""])[0])
                path = query.get("path", [""])[0]
                module = project.modules.get(path)
                if path not in project.files or not path.lower().endswith(".py"):
                    raise ProjectError("Исходник не найден.")
                try:
                    code = module.text if module else decode_source(project.files[path])[0]
                except (ValueError, SyntaxError, LookupError) as error:
                    raise ProjectError("Проверьте размер и кодировку исходника.") from error
                self.json({"code": code})
                return
            if url.path == "/api/report":
                project = load_project(query.get("id", [""])[0])
                self.respond(report(project).encode(), "text/markdown; charset=utf-8", filename="Описание проекта.md")
                return
            self.json({"error": "Страница не найдена."}, HTTPStatus.NOT_FOUND)
        except ProjectError as error:
            self.json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def do_POST(self):
        if not self.valid_origin() or self.headers.get("X-Studio-Request") != "1":
            self.json({"error": "Запрос должен исходить из окна приложения."}, HTTPStatus.FORBIDDEN)
            return
        try:
            self.action(urlsplit(self.path).path)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except ProjectError as error:
            self.json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
        except (ValueError, KeyError, TypeError, RecursionError, AttributeError):
            self.json({"error": "Не удалось обработать запрос. Проверьте проект или параметры."}, HTTPStatus.BAD_REQUEST)
        except Exception:
            logging.exception("Ошибка приложения")
            self.json({"error": "Неожиданная ошибка приложения. Подробности доступны в окне запуска."},
                      HTTPStatus.INTERNAL_SERVER_ERROR)

    def action(self, action):
        if self.server.offline and action in {"/api/engineer-models", "/api/engineer-ask"}:
            raise ProjectError("Закрытый режим. Обращения к сервисам моделей отключены. Используйте автономный разбор.")
        if action == "/api/upload":
            raw = self.body(MAX_UPLOAD)
            name = unquote(self.headers.get("X-Project-Name", "Проект"))[:120]
            content_type = self.headers.get("Content-Type", "")
            folder = content_type.startswith("multipart/form-data;")
            files = upload_folder(raw, content_type) if folder else read_archive(raw, name)
            project = Analysis(name, files, archived=not folder)
            self.json({"id": register(project), "project": project.view()})
            return
        data = json.loads(self.body(256 * 1024) or b"{}")
        if action == "/api/engineer-models":
            self.json(dict(models=ai_models.models(data.get("provider"))))
            return
        if action in ("/api/engineer", "/api/engineer-ask"):
            project = load_project(data.get("id"))
            review = engineer.analyze(project, data)
            if action == "/api/engineer-ask":
                self.json(ai_models.consult(project, data, review))
            else:
                del review["catalog"]
                self.json(review)
            return
        if action == "/api/engineer-fix":
            project = load_project(data.get("id"))
            updated, report = engineer.improve(project, data)
            updated.is_repaired = True
            report["copy"] = dict(id=register(updated), project=updated.view())
            self.json(report)
            return
        if action == "/api/bench":
            project = load_project(data.get("id"))
            self.json(simulate(project, data.get("actions", [])))
            return
        if action in {"/api/repair", "/api/bench-repair", "/api/alignment", "/api/align"}:
            project = load_project(data.get("id"))
            if action == "/api/bench-repair":
                updated, report = repair_run(project, data)
            elif action == "/api/repair":
                updated, report = repair(project, data)
            else:
                donor = load_project(data.get("reference"))
                if donor is project:
                    raise ProjectError("Выберите два разных проекта.")
                if action == "/api/alignment":
                    self.json(proposals(project, donor, data))
                    return
                updated, report = align(project, donor, data)
            if updated:
                updated.is_repaired = True
                report["copy"] = {"id": register(updated), "project": updated.view()}
            self.json(report)
            return
        if action == "/api/repair-export":
            project = load_project(data.get("id"))
            if not getattr(project, "is_repaired", False):
                raise ProjectError("Сначала подготовьте исправленную копию.")
            self.respond(pack(project.files), "application/zip", filename="Исправленный проект.zip")
            return
        if action == "/api/annotate":
            project = load_project(data.get("id"))
            device = next((d.info for d in project.devices if d.info["id"] == data.get("device")), None)
            model = data.get("model")
            if device is None or not isinstance(model, str) or len(model) > 160 or not all(c.isprintable() for c in model):
                raise ProjectError("Проверьте устройство и название модели.")
            device["manualModel"] = model.strip()
            self.json({"model": device["manualModel"]})
            return
        if action == "/api/atlas":
            project = load_project(data.get("id"))
            try:
                from studio.atlas_pdf import atlas_pdf
            except ModuleNotFoundError as error:
                raise ProjectError("Для выгрузки PDF установите ReportLab командой python -m pip install "
                                   "-r requirements-pdf.txt и перезапустите студию.") from error
            document = atlas_pdf(project, demo=data.get("demo") is True, secondary=data.get("side") == "secondary")
            self.respond(document, "application/pdf", filename="Атлас.pdf")
            return
        if action == "/api/demo":
            response = {}
            for side, name in (("primary", "Переговорная · демо"), ("secondary", "Учебный зал · демо")):
                directory = ROOT / "examples" / side
                files = collect_files((path.relative_to(directory).as_posix(), path.read_bytes())
                                      for path in directory.rglob("*") if path.is_file() and "__pycache__" not in path.parts)
                project = Analysis(name, files)
                response[side] = {"id": register(project), "project": project.view()}
            self.json(response)
            return
        if action == "/api/release":
            with LOCK:
                for key in data.get("ids", []):
                    PROJECTS.pop(key, None)
            self.json({})
            return
        if action == "/api/parse":
            self.json(parse_request(data.get("text", "")[:4000]))
            return
        primary = load_project(data.get("primary"))
        donor = load_project(data["secondary"]) if data.get("secondary") else None
        if action == "/api/compare" and donor:
            self.json(compare(primary, donor))
        elif action == "/api/options":
            targets, names = command_options(primary, donor)
            for target in targets:
                del target["node"]
            self.json({"drivers": suggestions(primary, donor, data.get("device")),
                       "actions": action_catalog(donor) if donor else [],
                       "commandTargets": targets, "commandNames": names})
        elif action in {"/api/preview", "/api/export"}:
            files, diffs = make_plan(primary, donor, data.get("plan", {}))
            if action == "/api/preview":
                changed = Analysis(primary.name, files)
                self.json({"files": diffs, "issues": changed.issues, "before": len(primary.issues),
                           "target": primary.name, "preserved": bool(data["plan"].get("preserve") or data["plan"].get("actions"))})
            else:
                safe_name = re.sub(r"[^\w.-]+", "-", primary.name).strip(".-") or "project"
                self.respond(pack(files), "application/zip", filename=f"{safe_name}-edited.zip")
        else:
            self.json({"error": "Команда недоступна для выбранных проектов."}, HTTPStatus.NOT_FOUND)


def main():
    parser = argparse.ArgumentParser(description="Локальная студия проектов Extron Global Scripter")
    parser.add_argument("--port", type=int, default=0, help="Порт сервера. По умолчанию выбирается свободный.")
    parser.add_argument("--no-browser", action="store_true", help="Не открывать браузер автоматически.")
    parser.add_argument("--offline", action="store_true", help="Запретить обращения к моделям. В переносной сборке включено всегда.")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.offline = args.offline or bool(getattr(sys, "frozen", False))
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Extron Project Studio 1.0.1 · {url}", flush=True)
        if server.offline:
            print("Закрытый режим. Сервисы моделей отключены.", flush=True)
        print("Оставьте это окно открытым. Если браузер не открылся, скопируйте адрес выше.\n"
              "Для завершения нажмите Ctrl+C.", flush=True)
        if not args.no_browser:
            threading.Timer(0.25, webbrowser.open, args=(url,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nСтудия закрыта.")


if __name__ == "__main__":
    main()
