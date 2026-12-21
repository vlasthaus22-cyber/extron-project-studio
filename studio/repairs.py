"""Restricted, reproducible repairs for diagnostics. Uploaded code is never executed."""

import ast
import re
from collections import Counter, defaultdict

from .inspection import argument, method
from .project import ProjectError


DEFAULT_PERIOD = 10
UI_METHODS = {"SetText", "SetState", "SetLevel"}


def fixed_call(call, imported=()):
    """No getters, dynamic receivers, evaluated arguments or embedded expressions."""
    if not method(call) or call.keywords or not call.args:
        return False
    if not isinstance(call.func.value, ast.Name) and ast.unparse(call.func.value) not in imported:
        return False
    if method(call) == "Update":
        if not isinstance(call.args[0], ast.Constant) or type(call.args[0].value) is not str:
            return False
        if len(call.args) == 2 and isinstance(call.args[1], ast.Dict):
            qualifier = call.args[1]
            return all(isinstance(x, ast.Constant) for x in qualifier.keys + qualifier.values)
        if len(call.args) > 2:
            return False
    return all(isinstance(a, ast.Constant) for a in call.args)


def just_polling(fn, imported):
    if not isinstance(fn, ast.FunctionDef):
        return False
    parts = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
    parts = [s for s in parts if not isinstance(s, ast.Pass)]
    return bool(parts) and all(isinstance(stmt, ast.Expr) and method(stmt.value) == "Update"
                               and fixed_call(stmt.value, imported) for stmt in parts)


def plain_statement(stmt):
    return stmt.lineno == stmt.end_lineno


def repeated_subscription(stmt, tree, controls):
    """Only collapse adjacent module registrations of a plain indicator callback."""
    call = stmt.value
    if not (stmt in tree.body and plain_statement(stmt) and method(call) == "SubscribeStatus"
            and isinstance(call.func.value, ast.Name) and len(call.args) == 3 and not call.keywords
            and isinstance(call.args[0], ast.Constant) and type(call.args[0].value) is str
            and isinstance(call.args[1], ast.Constant) and call.args[1].value is None
            and isinstance(call.args[2], ast.Name)):
        return False
    name = call.args[2].id
    handlers = [fn for fn in tree.body if isinstance(fn, ast.FunctionDef) and fn.name == name]
    if len(handlers) != 1:
        return False
    fn = handlers[0]
    if fn.lineno >= stmt.lineno or fn.decorator_list or len(fn.args.args) != 3 or len(fn.body) != 1:
        return False
    body = fn.body[0]
    op = body.value if isinstance(body, ast.Expr) else None
    return (method(op) in UI_METHODS and isinstance(op.func.value, ast.Name)
            and op.func.value.id in controls and op.func.value.id not in {a.arg for a in fn.args.args}
            and len(op.args) == 1 and not op.keywords and isinstance(op.args[0], ast.Name)
            and op.args[0].id == fn.args.args[1].arg)


def indicator_branches(stmt, controls):
    """Only allow opposite branches writing a literal to the very same widget."""
    if len(stmt.body) != 1 or len(stmt.orelse) != 1:
        return False
    calls = []
    for branch in [stmt.body[0], stmt.orelse[0]]:
        call = branch.value if isinstance(branch, ast.Expr) else None
        if not (method(call) in UI_METHODS and isinstance(call.func.value, ast.Name)
                and call.func.value.id in controls and not call.keywords and len(call.args) == 1
                and isinstance(call.args[0], ast.Constant) and type(call.args[0].value) in (str, int)):
            return False
        calls.append(call)
    return (ast.dump(calls[0].func) == ast.dump(calls[1].func)
            and calls[0].args[0].value != calls[1].args[0].value)


def simple_timer(timer, fn, tree, rebound, imported):
    if not just_polling(fn, imported) or fn not in tree.body or len(timer.args) > 2:
        return False
    if ast.unparse(timer.func).split(".")[0] in rebound:
        return False
    if any(not k.arg or k.arg.lower() not in ("interval", "callback", "function", "handler")
           for k in timer.keywords):
        return False
    callback = argument(timer, 1, "callback", "function", "handler")
    if timer in fn.decorator_list:
        return len(fn.decorator_list) == 1 and callback is None
    return (not fn.decorator_list and isinstance(callback, ast.Name) and callback.id == fn.name
            and fn.name not in rebound and fn.lineno < timer.lineno)


def qualify_repairs(project):
    """Attach human-readable decisions to issues. AST nodes stay on the server."""
    controls = {(d.info["path"], d.info["name"]) for d in project.devices
                if d.info["family"] in {"Button", "Label", "Level", "Slider"} and d.info["moduleLevel"]}
    references, rebindings, imported = {}, {}, {}
    external = set()
    for path, module in project.modules.items():
        references[path] = Counter()
        rebindings[path] = set()
        for node in ast.walk(module.tree):
            if isinstance(node, ast.Name):
                references[path][node.id] += 1
                if isinstance(node.ctx, (ast.Store, ast.Del)):
                    rebindings[path].add(node.id)
            elif isinstance(node, ast.arg):
                rebindings[path].add(node.arg)
            elif isinstance(node, ast.Attribute):
                external.add(node.attr)
            elif isinstance(node, ast.alias):
                external.add(node.name.split(".")[-1])
        imported[path] = {name for name in project.imported_devices.get(path, {})
                          if name.split(".")[0] not in rebindings[path]}
        controls.update((path, name) for name in imported[path]
                        if project.imported_devices[path][name]["family"] in {"Button", "Label", "Level", "Slider"})
    for item in project.issues:
        rule = item["rule"]
        if not rule:
            continue
        path = item["path"]
        candidate = project.repair_nodes.get(item["id"])
        tree = project.modules[path].tree
        if rule == "condition":
            first, other = candidate.test.values
            item["manual"] = "Проверьте оба сравнения и назначение ветвей на стенде."
            if indicator_branches(candidate, {name for p, name in controls if p == path}):
                item["benchFix"] = f"Проверять оба значения для индикации · {ast.unparse(first)} or {first.left.id} == {other.value!r}"
            else:
                item["manual"] = f"Сверьте действия в ветвях. Возможная замена · {ast.unparse(first)} or {first.left.id} == {other.value!r}"
        elif rule == "period":
            if candidate:
                timer, fn = candidate
                if simple_timer(timer, fn, tree, rebindings[path], imported[path]):
                    item["fix"] = "Изменить только период опроса"
                    item["targets"] = sorted({ast.unparse(s.value.func.value) for s in fn.body
                                              if isinstance(s, ast.Expr) and method(s.value) == "Update"})
                    continue
            item["manual"] = "Проверьте обработчик вручную. Интервал может влиять на действия помимо простого опроса."
        elif rule == "duplicate":
            call = candidate.value
            if (method(call) == "SubscribeStatus" and call.args and isinstance(call.args[-1], ast.Name)
                    and call.args[-1].id not in rebindings[path]
                    and repeated_subscription(candidate, tree, {name for p, name in controls if p == path})):
                item["benchFix"] = "Оставить одну подписку для обновления индикации"
                item["manual"] = "Подайте статус на стенде, чтобы подтвердить повторный вызов обработчика."
                item["targets"] = [call.func.value.id]
            elif (plain_statement(candidate) and fixed_call(call, imported[path])
                    and (method(call) == "Update" or (method(call) in UI_METHODS
                         and (path, ast.unparse(call.func.value)) in controls))):
                item["fix"] = "Убрать повтор, сохранив первый вызов"
                item["targets"] = [ast.unparse(call.func.value)]
            else:
                item["manual"] = "Повтор может быть нужен устройству или аргументы могут вычисляться заново."
        elif rule == "feedback":
            sub, fn, call = candidate
            stmt = next((s for s in fn.body if isinstance(s, ast.Expr) and s.value is call), None)
            if (isinstance(fn, ast.FunctionDef) and fn in tree.body and not fn.decorator_list
                    and fn.name not in external and fn.name not in rebindings[path]
                    and references[path][fn.name] == 1 and len(sub.args) == 3 and not sub.keywords
                    and isinstance(sub.args[1], ast.Constant) and sub.args[1].value is None
                    and isinstance(sub.args[2], ast.Name) and sub.args[2].id == fn.name
                    and fixed_call(call, imported[path]) and stmt and plain_statement(stmt)
                    and (len(call.args) == 1 or (isinstance(call.args[1], ast.Constant)
                                                 and call.args[1].value is None))):
                project.repair_nodes[item["id"]] = stmt
                item["fix"] = "Убрать повторный запрос из обработчика ответа, сохранив подписку"
                item["targets"] = [ast.unparse(call.func.value)]
            else:
                item["manual"] = "Сверьте каналы, условие запроса и другие места вызова обработчика."
        elif rule == "loop":
            item["manual"] = "Для цикла нужно выбрать условие выхода. Автоматическая пауза может остановить обработку событий."


def interpret(text):
    """Select explicit diagnostic families. Unknown or negated tasks never trigger broad edits."""
    if not isinstance(text, str) or len(text) > 1000:
        raise ProjectError("Опишите проблему в пределах 1000 символов.")
    query = text.casefold().strip().replace("ё", "е")
    if re.search(r"\b(?:не|кроме|исключая|только показать)\b", query):
        raise ProjectError("Уточните действие без исключений или выберите «Исправить» у конкретной строки.")
    if not query or re.fullmatch(r"(?:исправ\w* )?все(?: доступные)?(?: исправления)?[.!]?", query):
        return "all", "Все доступные исправления"
    if re.search(r"петл|обратн\w* связ|зацикл\w* ответ", query):
        return "feedback", "Петли обратной связи"
    if re.search(r"постоянн\w* цикл|бесконечн\w* цикл|while true", query):
        return "loop", "Обмен в постоянном цикле"
    if re.search(r"дубл|одинаков|повтор\w* подряд|дважды|двоит|повторяющ", query):
        return "duplicate", "Одинаковые вызовы подряд"
    if re.search(r"таймер|период|интервал|част\w* опрос|раз в \d|кажды", query):
        return "period", "Частый или некорректный опрос"
    if re.search(r"спам|spam|флуд|слишком част|сыпл\w*|засыпа|повтор|опрос|статус|зацикл|запрос", query):
        return "spam", "Спам запросами и статусами"
    if re.search(r"ошиб|неисправ|проблем|исправ\w* все", query):
        return "errors", "Ошибки проекта"
    raise ProjectError("Не удалось определить задачу. Напишите «спам», «дубли», «таймеры» или «петля обратной связи».")


def period_seconds(text, default):
    text = re.sub(r"\bраз в (минуту|секунду|час)\b", r"раз в 1 \1", text.casefold())
    matches = re.findall(r"(?<![\w.,])([+-]?\d+(?:[.,]\d+)?)\s*(мс|сек\w*|с|мин\w*|м|час\w*|ч)\b",
                         text)
    if not matches and re.search(r"\b(?:раз в|кажды\w*|интервал|период)\s*[-+]?\d", text):
        raise ProjectError("Укажите единицу времени, например «раз в 3 минуты».")
    if len(matches) > 1:
        raise ProjectError("Укажите один новый интервал, например «опрос раз в 2 минуты».")
    if matches:
        raw, unit = matches[0]
        factor = .001 if unit == "мс" else 60 if unit.startswith("м") else 3600 if unit.startswith("ч") else 1
        default = float(raw.replace(",", ".")) * factor
    if type(default) not in (int, float) or not 1 <= default <= 86400:
        raise ProjectError("Для автоматического исправления укажите интервал от 1 секунды до 24 часов.")
    return int(default) if int(default) == default else default


def choose(project, request):
    index = request.get("issue")
    if index is not None:
        if type(index) is not int or not 0 <= index < len(project.issues):
            raise ProjectError("Выберите замечание текущего проекта.")
        issue = project.issues[index]
        return [issue], issue["title"], ""
    text = request.get("text", "")
    scope, label = interpret(text)
    selected = [i for i in project.issues if scope == "all" or scope == i["rule"]
                or (scope == "spam" and i["kind"] == "spam") or (scope == "errors" and i["kind"] == "error")]
    names = {d.info["name"] for d in project.devices}
    names.update(t for item in project.issues for t in item.get("targets", []))
    mentioned = {name for name in names if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.I)}
    if not mentioned and re.search(r"\bтолько (?:на|для|у|в)\b", text, re.I):
        raise ProjectError("Для точечной правки укажите имя устройства из кода или выберите замечание в списке.")
    if mentioned:
        scoped = []
        for item in selected:
            targets = set(item.get("targets", []))
            if not targets & mentioned:
                continue
            if targets - mentioned:
                item = dict(item, fix=None, manual="Общий таймер затрагивает и другие устройства.")
            scoped.append(item)
        selected = scoped
        label += " · " + ", ".join(sorted(mentioned))
    return selected, label, text


def repair(project, request, *, tested=False):
    """Create and re-analyze an isolated copy using only server-derived edit spans."""
    from .analyze import Analysis
    from .changes import hardware, make_plan, span

    selected, label, text = choose(project, request)
    seconds = period_seconds(text, request.get("seconds", DEFAULT_PERIOD))
    edits, periods, done, skipped = defaultdict(list), {}, [], []
    intended = set()
    for issue in selected:
        path, rule = issue["path"], issue["rule"]
        info = dict(path=path, line=issue["line"], title=issue["title"])
        action = issue.get("fix") or (tested and issue.get("benchFix"))
        if not action:
            skipped.append(dict(info, reason=issue.get("manual", "Нет однозначной автоматической правки. " + issue["detail"])))
            continue
        if rule == "condition":
            first, other = project.repair_nodes[issue["id"]].test.values
            start, _ = span(project.modules[path].text, other)
            edits[path].append((start, start, first.left.id + " == "))
        elif rule == "period":
            timer = issue["timer"]
            old = project.period_nodes[timer][2]
            periods[timer] = seconds
            action += f" · {old:g} → {seconds:g} с"
        else:
            node = project.repair_nodes[issue["id"]]
            key = path, node.lineno, node.col_offset
            if key in intended:
                continue
            intended.add(key)
            code = project.modules[path].text
            start, end = span(code, node)
            # Preserve line numbers, comments, one-line suites and semicolon-delimited statements.
            edits[path].append((start, end, "pass"))
        done.append(dict(info, action=action))
    report = dict(scope=label, matched=len(selected), applied=done, skipped=skipped, files=[],
                  before=len(project.issues), after=len(project.issues), remaining=project.issues)
    if not done:
        return None, report
    files, diffs = make_plan(project, None, {"periods": periods}, repair_edits=edits)
    name = project.name.removesuffix(" · исправлено") + " · исправлено"
    updated = Analysis(name, files, archived=project.archived)
    if hardware(project) != hardware(updated):
        raise ProjectError("Исправление затрагивает оборудование или подключения. Проверьте проект вручную.")
    old = Counter((i["path"], i["line"], i["title"]) for i in project.issues)
    new = Counter((i["path"], i["line"], i["title"]) for i in updated.issues)
    if new - old or not old - new:
        raise ProjectError("Повторная проверка не подтвердила улучшение. Попробуйте исправить замечания по одному.")
    for original, copy in zip(project.devices, updated.devices):
        if original.info.get("manualModel"):
            copy.info["manualModel"] = original.info["manualModel"]
    report.update(files=diffs, after=len(updated.issues), remaining=updated.issues)
    return updated, report
