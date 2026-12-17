"""Проверки исходников и каталог интервалов. Загруженный код не исполняется."""

import ast
from collections import Counter, defaultdict


TRAFFIC = {"Update", "WriteStatus", "Send", "SendAndWait", "Set", "SubscribeStatus", "SetState", "SetText", "SetLevel"}
FAST_SECONDS = 1


def number(node, constants):
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    if isinstance(node, ast.Constant) and type(node.value) in (float, int):
        return node.value if abs(node.value) < 1e15 else None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = number(node.operand, constants)
        if value is not None:
            return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        a, b = number(node.left, constants), number(node.right, constants)
        if a is None or b is None:
            return None
        if isinstance(node.op, ast.Mult):
            value = a * b
        elif isinstance(node.op, ast.Div) and b:
            value = a / b
        elif isinstance(node.op, ast.Add):
            value = a + b
        elif isinstance(node.op, ast.Sub):
            value = a - b
        else:
            return None
        if abs(value) < 1e15:
            return value


def method(call):
    if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute):
        return call.func.attr
    return ""


def events_in(function):
    pending = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(node, ast.Call):
            yield node
        pending.extend(ast.iter_child_nodes(node))


def argument(call, index, *names):
    if len(call.args) > index:
        return call.args[index]
    return next((k.value for k in call.keywords if k.arg and k.arg.lower() in names), None)


def inspect_project(project):
    issues, periods, nodes = [], [], {}

    def add(kind, path, line, title, detail, timer=None):
        issues.append(dict(kind=kind, path=path, line=line or 1, title=title, detail=detail, timer=timer))

    for warning in project.warnings:
        add("error", warning["path"], warning["line"], "Ошибка разбора", warning["message"])

    seen = {}
    for item in project.devices:
        info = item.info
        path, line = info["path"], info["line"]
        fields = {field["name"]: field["value"] for field in info["fields"]}
        port = fields.get("Порт", "")
        numeric = port.removeprefix("-").isdecimal() and len(port) < 20
        if "Ethernet" in info["family"] and numeric and not 1 <= int(port) <= 65535:
            add("error", path, line, "Недопустимый сетевой порт", f"У {info['name']} указан порт {port}. Проверьте диапазон 1–65535.")
        if not info["moduleLevel"]:
            continue
        if info["family"] == "Button":
            key = (path, fields.get("Панель"), fields.get("Номер"))
            if key[1] and key[2] and key[2].isdigit():
                if key in seen:
                    add("check", path, line, "Повтор номера кнопки", f"Кнопка № {key[2]} этой панели уже создана в строке {seen[key]}. Сверьте привязки.")
                seen[key] = line

    for path, module in project.modules.items():
        functions = defaultdict(list)
        decorators = {}
        constants = {}
        names = {}
        writes = Counter(item.id for item in ast.walk(module.tree)
                         if isinstance(item, ast.Name) and isinstance(item.ctx, (ast.Store, ast.Del)))
        writes.update(item.arg for item in ast.walk(module.tree) if isinstance(item, ast.arg))
        for node in module.tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                if writes[name] == 1:
                    constants[name] = number(node.value, constants)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.name in names:
                    add("check", path, node.lineno, "Имя определено повторно",
                        f"{node.name} уже объявлено в строке {names[node.name]}. Проверьте, какое определение будет вызвано.")
                names[node.name] = node.lineno
        for node in ast.walk(module.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions[node.name].append(node)
                decorators.update((dec, node) for dec in node.decorator_list)

        for node in ast.walk(module.tree):
            for _, statements in ast.iter_fields(node):
                if not isinstance(statements, list):
                    continue
                previous = None
                for stmt in statements:
                    call = stmt.value if isinstance(stmt, ast.Expr) else None
                    if method(call) not in TRAFFIC:
                        previous = None
                        continue
                    signature = ast.dump(call)
                    if signature == previous:
                        add("spam", path, stmt.lineno, "Одинаковые вызовы подряд",
                            f"{ast.unparse(call.func)} повторяется с теми же аргументами. Проверьте, нужен ли повтор.")
                    previous = signature
            if isinstance(node, ast.While) and isinstance(node.test, ast.Constant) and node.test.value:
                calls = list(events_in(node))
                if any(method(call) in TRAFFIC for call in calls) and not any(
                        ast.unparse(call.func).split(".")[-1] in {"sleep", "Wait", "wait"} for call in calls):
                    add("spam", path, node.lineno, "Обмен в постоянном цикле",
                        "Внутри цикла не видно паузы. Проверьте условие выхода и ограничьте частоту команд.")
            if not isinstance(node, ast.Call):
                continue
            if method(node) == "SubscribeStatus":
                callback = argument(node, 2, "callback", "handler")
                command = argument(node, 0, "command")
                if isinstance(callback, ast.Name) and len(functions[callback.id]) == 1 and isinstance(command, ast.Constant):
                    for call in events_in(functions[callback.id][0]):
                        requested = argument(call, 0, "command")
                        if (method(call) == "Update" and isinstance(requested, ast.Constant)
                                and requested.value == command.value
                                and ast.dump(call.func.value) == ast.dump(node.func.value)):
                            add("spam", path, call.lineno, "Возможная петля обратной связи",
                                f"{callback.id} запрашивает тот же статус {command.value}, на который подписан в строке {node.lineno}. Проверьте повторное срабатывание.")
                continue
            name = ast.unparse(node.func)
            root, _, suffix = name.partition(".")
            resolved = module.aliases.get(root, root) + (f".{suffix}" if suffix else "")
            if resolved not in {"Timer", "Wait", "extronlib.system.Timer", "extronlib.system.Wait"}:
                continue
            family = resolved.split(".")[-1]
            if resolved in names:
                continue
            expr = argument(node, 0, "interval", "time", "delay")
            if expr is None:
                continue
            seconds = number(expr, constants)
            callback = argument(node, 1, "callback", "function", "handler")
            function = decorators.get(node)
            if function is None and callback is not None:
                key = ast.unparse(callback).split(".")[-1]
                if len(functions[key]) == 1:
                    function = functions[key][0]
            callback_name = function.name if function else ast.unparse(callback) if callback else "Не определён"
            commands = []
            if function:
                pending = [function]
                visited = set()
                while pending:
                    current = pending.pop()
                    if current in visited:
                        continue
                    visited.add(current)
                    for call in events_in(current):
                        if method(call) in TRAFFIC:
                            commands.append(ast.unparse(call.func))
                        elif isinstance(call.func, ast.Name) and len(functions[call.func.id]) == 1:
                            pending.append(functions[call.func.id][0])
            timer = f"{path}:{node.lineno}:{node.col_offset}"
            periods.append(dict(id=timer, path=path, line=node.lineno, family=family,
                                callback=callback_name, seconds=seconds, expr=ast.unparse(expr),
                                commands=commands, editable=seconds is not None))
            if seconds is None:
                add("check", path, node.lineno, "Интервал вычисляется при запуске",
                    f"Проверьте выражение {ast.unparse(expr)} у {callback_name}.")
                continue
            nodes[timer] = (path, expr, seconds)
            if seconds <= 0:
                add("error", path, node.lineno, "Неположительный интервал",
                    f"Проверьте период {callback_name} и задайте положительное значение.", timer)
            elif family == "Timer" and seconds < FAST_SECONDS and commands:
                add("spam", path, node.lineno, "Возможный спам по таймеру",
                    f"{callback_name} запускается каждые {seconds:g} с. Проверьте частоту вызовов {', '.join(sorted(set(commands)))}.", timer)
    return issues, periods, nodes
