"""Статическая модель проекта и правила распознавания ControlScript."""

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .project import decode_source
from .inspection import inspect_project
from .equipment import enrich, imported_devices, module_links, local_path
from .repairs import qualify_repairs


INTERFACES = {
    "EthernetClientInterface": ("Сеть • клиент", ("Адрес", "Порт", "Протокол")),
    "EthernetClientInterfaceEx": ("Сеть • клиент", ("Адрес", "Порт", "Протокол")),
    "EthernetServerInterface": ("Сеть • сервер", ("Порт", "Протокол")),
    "EthernetServerInterfaceEx": ("Сеть • сервер", ("Порт", "Протокол")),
    "EthernetClass": ("Сеть • драйвер", ("Адрес", "Порт", "Протокол")),
    "SerialInterface": ("Последовательный порт", ("Контроллер", "Порт", "Скорость", "Биты данных", "Чётность", "Стоп-биты", "Управление потоком", "Стандарт")),
    "SerialClass": ("Последовательный порт • драйвер", ("Контроллер", "Порт", "Скорость", "Биты данных", "Чётность", "Стоп-биты", "Управление потоком", "Стандарт")),
    "SerialOverEthernetClass": ("Последовательный порт по сети", ("Адрес", "Порт", "Протокол")),
    "IRInterface": ("Инфракрасное управление", ("Контроллер", "Порт", "IR-файл")),
    "RelayInterface": ("Реле", ("Контроллер", "Порт")),
    "ContactInterface": ("Датчик контакта", ("Контроллер", "Порт")),
    "DigitalInputInterface": ("Цифровой вход", ("Контроллер", "Порт")),
    "DigitalIOInterface": ("Цифровой вход / выход", ("Контроллер", "Порт")),
    "FlexIOInterface": ("Универсальный вход / выход", ("Контроллер", "Порт")),
    "ProcessorDevice": ("Контроллер Extron", ("Псевдоним",)),
    "UIDevice": ("Панель оператора", ("Псевдоним",)),
    "Button": ("Кнопка панели", ("Панель", "Номер")),
    "Knob": ("Регулятор панели", ("Панель", "Номер")),
    "Slider": ("Ползунок панели", ("Панель", "Номер")),
    "Level": ("Индикатор уровня", ("Панель", "Номер")),
    "Label": ("Текст на панели", ("Панель", "Номер")),
}
KEYWORDS = {
    "hostname": "Адрес", "host": "Адрес", "ip": "Адрес", "ipaddress": "Адрес", "ip_address": "Адрес",
    "port": "Порт", "ipport": "Порт", "portnumber": "Порт", "comport": "Порт",
    "protocol": "Протокол", "baud": "Скорость", "baudrate": "Скорость",
    "databits": "Биты данных", "parity": "Чётность", "stopbits": "Стоп-биты",
    "flowcontrol": "Управление потоком", "char_delay": "Пауза между символами", "mode": "Стандарт",
    "hostdevice": "Контроллер", "device": "Контроллер", "filename": "IR-файл",
    "devicealias": "Псевдоним", "uihost": "Панель", "buttonid": "Номер",
    "username": "Имя пользователя", "password": "Пароль",
}
ACTIONS = {
    "Set": "Устанавливает", "Update": "Запрашивает", "SubscribeStatus": "Подписывается на состояние",
    "ReadStatus": "Читает состояние", "WriteStatus": "Записывает состояние",
    "Connect": "Открывает соединение", "Disconnect": "Закрывает соединение",
    "Send": "Отправляет команду", "SendAndWait": "Отправляет команду и ждёт ответ",
    "SetState": "Меняет состояние на панели", "SetText": "Меняет текст на панели",
    "SetLevel": "Меняет уровень на панели", "ShowPage": "Показывает страницу",
    "ShowPopup": "Открывает окно", "HidePopup": "Закрывает окно",
    "Play": "Запускает воспроизведение", "Pulse": "Подаёт импульс", "Toggle": "Переключает состояние",
    "Start": "Запускает", "Stop": "Останавливает", "Restart": "Перезапускает",
}
COMMAND_METHODS = {"Set", "Update", "SubscribeStatus", "ReadStatus", "WriteStatus"}
MOVABLE_METHODS = {"Set", "Update", "ShowPage", "ShowPopup", "HidePopup", "SetText", "SetLevel", "SetState"}
EVENTS = {"Pressed": "нажатие", "Released": "отпускание", "Held": "удержание",
          "Tapped": "касание", "Repeated": "повтор", "Connected": "подключение",
          "Disconnected": "отключение", "ReceiveData": "получение данных",
          "Online": "выход на связь", "Offline": "потеря связи",
          "Clicked": "щелчок", "Changed": "изменение значения"}
DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
MISSING = object()


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return ".".join(filter(None, (dotted(node.value), node.attr)))
    return ""


def source(node):
    return ast.unparse(node) if node is not None else ""


def scope_nodes(body):
    pending = list(reversed(body))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (*DEFINITIONS, ast.Lambda)):
            pending.extend(reversed(list(ast.iter_child_nodes(node))))


def literal(node, values):
    if isinstance(node, ast.Name):
        return values.get(node.id, MISSING)
    if isinstance(node, (ast.List, ast.Tuple)):
        items = [literal(child, values) for child in node.elts]
        return MISSING if MISSING in items else items
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = literal(node.operand, values)
        if type(value) in {int, float}:
            return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.Constant) and type(node.value) in {str, int, float, bool, type(None)}:
        return node.value
    return MISSING


def display(value, expression=None):
    if value is MISSING:
        return f"{source(expression)} (вычисляется)" if expression is not None else "Не задано"
    if isinstance(value, list):
        return ", ".join(display(item) for item in value)
    if type(value) is bool:
        return "да" if value else "нет"
    return "Пусто" if value is None else str(value)


def target_assign(node):
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        return dotted(node.targets[0]), node.value
    if isinstance(node, ast.AnnAssign):
        return dotted(node.target), node.value
    return "", None


def binding_values(body, initial=None):
    values = dict(initial or {})
    for node in body:
        name, value = target_assign(node)
        if name and value is not None:
            values[name] = literal(value, values)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.If, ast.Try, ast.For, ast.While,
                               ast.With, ast.Match, ast.Delete)):
            for child in ast.walk(node):
                if isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
                    values.pop(child.id, None)
    return values


def imports_of(tree):
    aliases = {}
    imports = []
    for node in scope_nodes(tree.body):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imports.append(node)
            for item in node.names:
                if isinstance(node, ast.ImportFrom):
                    name = "." * node.level + (node.module or "")
                    aliases[item.asname or item.name] = (name.rstrip(".") + "." + item.name if node.module else name + item.name)
                else:
                    aliases[item.asname or item.name.split(".")[0]] = item.name if item.asname else item.name.split(".")[0]
    return aliases, imports


def resolve_alias(name, aliases):
    first, dot, rest = name.partition(".")
    return aliases.get(first, first) + dot + rest


@dataclass
class Module:
    path: str
    text: str
    encoding: str
    tree: ast.Module
    aliases: dict
    imports: list
    values: dict
    blocks: list = field(default_factory=list)


@dataclass
class Device:
    info: dict
    module: Module
    call: ast.Call
    fields: dict
    model: ast.expr | None
    driver: str


def interface_fields(call, family):
    fields = dict(zip(INTERFACES[family][1], call.args))
    for keyword in call.keywords:
        if keyword.arg:
            label = KEYWORDS.get(keyword.arg.lower(), keyword.arg)
            if keyword.arg.lower() == "host" and "Контроллер" in INTERFACES[family][1]:
                label = "Контроллер"
            if keyword.arg.lower() != "model":
                fields[label] = keyword.value
    return fields


def find_devices(module):
    devices = []

    def scan(body, values):
        for node in body:
            name, call = target_assign(node)
            if name and isinstance(call, ast.Call):
                constructor = dotted(call.func)
                driver = resolve_alias(constructor, module.aliases)
                family = driver.rsplit(".", 1)[-1]
                if family in INTERFACES:
                    fields = interface_fields(call, family)
                    model = next((kw.value for kw in call.keywords if kw.arg and kw.arg.lower() == "model"), None)
                    devices.append(Device({
                        "id": f"{module.path}:{node.lineno}:{name}", "name": name, "kind": INTERFACES[family][0],
                        "family": family, "constructor": constructor, "driver": driver, "path": module.path,
                        "line": node.lineno, "model": display(literal(model, values), model),
                        "moduleLevel": node in module.tree.body,
                        "fields": [{"name": label, "value": "Скрыто" if "парол" in label.lower()
                                    or "password" in label.lower() else display(literal(expr, values), expr),
                                    "editable": label in {"Адрес", "Порт", "Протокол", "Скорость", "Биты данных",
                                                          "Чётность", "Стоп-биты", "Управление потоком", "Стандарт",
                                                          "IR-файл", "Псевдоним", "Номер"}
                                    and isinstance(expr, ast.Constant) and type(expr.value) in {str, int}}
                                   for label, expr in fields.items()],
                        "dynamic": any(isinstance(arg, ast.Starred) for arg in call.args)
                        or any(kw.arg is None for kw in call.keywords),
                    }, module, call, fields, model, driver))
            if isinstance(node, DEFINITIONS):
                scope = dict(values)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    args = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
                    scope.update((arg.arg, MISSING) for arg in args)
                scan(node.body, scope)
            for attr in ("body", "orelse", "finalbody"):
                children = getattr(node, attr, None)
                if not isinstance(node, DEFINITIONS) and isinstance(children, list):
                    scan(children, values)
            if isinstance(node, (ast.Try, ast.TryStar)):
                for handler in node.handlers:
                    scan(handler.body, values)
            if isinstance(node, ast.Match):
                for case in node.cases:
                    scan(case.body, values)
            values = binding_values([node], values)

    scan(module.tree.body, {})
    return devices


def call_details(node, values, names):
    callee = dotted(node.func)
    method = callee.rsplit(".", 1)[-1]
    if method in ACTIONS:
        first = node.args[0] if node.args else next(
            (kw.value for kw in node.keywords if kw.arg in {"command", "Command"}), None)
        value = literal(first, values)
        command = value if method in COMMAND_METHODS and isinstance(value, str) else ""
        suffix = f" «{command}»" if command else ""
        argument = ""
        if command and method in {"Set", "WriteStatus"}:
            setting = node.args[1] if len(node.args) > 1 else next(
                (kw.value for kw in node.keywords if kw.arg in {"value", "Value"}), None)
            if setting is not None:
                argument = display(literal(setting, values), setting)
                suffix += f" → {argument}"
        if not suffix and first is not None and method in {"ShowPage", "ShowPopup", "HidePopup", "SetState", "SetText", "SetLevel"}:
            suffix = f" «{display(value, first)}»"
        receiver = callee.rpartition(".")[0]
        return {"text": ACTIONS[method] + suffix + (f" · {receiver}" if receiver else ""),
                "line": node.lineno, "column": node.col_offset, "method": method, "command": command,
                "callee": callee, "argument": argument, "parameters": source(node)[len(source(node.func)):]}
    if callee in names or "." in callee and callee.split(".")[0] in names:
        return {"text": f"Вызывает {callee}", "line": node.lineno, "method": "", "command": "", "callee": callee,
                "args": [dotted(arg) for arg in node.args],
                "kwargs": {kw.arg: dotted(kw.value) for kw in node.keywords if kw.arg}}
    return None


def triggers_of(node, module):
    result = []
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        name = resolve_alias(dotted(decorator.func), module.aliases).rsplit(".", 1)[-1]
        if name == "event" and len(decorator.args) >= 2:
            device, events = decorator.args[:2]
            value = literal(events, module.values)
            options = value if isinstance(value, list) else [value]
            for option in options:
                label = EVENTS.get(option, option) if isinstance(option, str) else display(option, events)
                result.append({"text": f"{source(device)} · {label}", "key": option if isinstance(option, str) else source(events),
                               "receiver": dotted(device), "line": decorator.lineno})
        if name in {"Wait", "Timer"} and decorator.args:
            argument = decorator.args[0]
            result.append({"text": f"Таймер {name} · {display(literal(argument, module.values), argument)}",
                           "key": name, "line": decorator.lineno})
    return result


def build_blocks(module, known_names):
    subscriptions = defaultdict(list)
    for item in module.tree.body:
        if not isinstance(item, ast.Expr) or not isinstance(item.value, ast.Call):
            continue
        call = item.value
        if (isinstance(call.func, ast.Attribute) and call.func.attr == "SubscribeStatus"
                and len(call.args) == 3 and isinstance(call.args[2], ast.Name)
                and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str)):
            receiver, command = dotted(call.func.value), call.args[0].value
            subscriptions[call.args[2].id].append(dict(text=f"Статус «{command}» · {receiver}", key=command,
                                                      line=call.lineno, receiver=receiver, status=command))

    def scan(name, body, node=None):
        values = binding_values(body, module.values)
        calls = sorted((item for item in scope_nodes(body) if isinstance(item, ast.Call)),
                       key=lambda item: (item.lineno, item.col_offset))
        actions = [detail for call in calls if (detail := call_details(call, values, known_names))]
        standalone = {(stmt.value.lineno, stmt.value.col_offset) for stmt in scope_nodes(body)
                      if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)}
        for action in actions:
            if action["method"] in MOVABLE_METHODS and (action["line"], action["column"]) in standalone:
                action["statement"] = f"{action['line']}:{action['column']}"
        triggers = triggers_of(node, module) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else []
        if isinstance(node, ast.FunctionDef) and node in module.tree.body:
            triggers.extend(subscriptions.get(name, []))
        control = Counter()
        for item in scope_nodes(body):
            if isinstance(item, (ast.If, ast.Match)):
                control["ветвления"] += 1
            elif isinstance(item, (ast.For, ast.AsyncFor, ast.While)):
                control["циклы"] += 1
            elif isinstance(item, (ast.Try, ast.TryStar)):
                control["обработка ошибок"] += 1
        kind = ("инициализация" if node is None else "обработчик" if triggers
                else "класс" if isinstance(node, ast.ClassDef) else "функция")
        summary_parts = []
        if triggers:
            summary_parts.append("Запуск: " + "; ".join(t["text"] for t in triggers) + ".")
        if actions:
            summary_parts.append("Действия: " + "; ".join(dict.fromkeys(action["text"] for action in actions[:4])) + ".")
        if control:
            summary_parts.append("Управление потоком: " + ", ".join(f"{key} — {count}" for key, count in control.items()) + ".")
        if not summary_parts:
            summary_parts.append("Определяет структуру и вспомогательную логику." if kind == "класс"
                                 else "При загрузке модуля выполняет его код верхнего уровня." if node is None
                                 else "Вспомогательный блок. Откройте исходник для просмотра вычислений.")
        if node is not None or actions:
            module.blocks.append({
                "id": f"{module.path}:{node.lineno if node else 1}:{name}", "name": name,
                "kind": kind, "line": node.lineno if node else 1, "end": node.end_lineno if node else None,
                "path": module.path, "actions": actions, "triggers": triggers, "summary": " ".join(summary_parts),
                "doc": (ast.get_docstring(node) or "")[:600] if node is not None else "",
                "transferable": node in module.tree.body and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)),
                "requiredArgs": (len(node.args.posonlyargs) + len(node.args.args) - len(node.args.defaults))
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else 0,
            })
        for child in scope_nodes(body):
            if isinstance(child, DEFINITIONS):
                qualified = f"{name}.{child.name}" if node is not None else child.name
                scan(qualified, child.body, child)

    scan("Загрузка модуля", module.tree.body)


def scenarios(modules, blocks):
    """Expand unambiguous calls in source order without executing project code."""
    definitions = {}
    for module in modules.values():
        by_line = {block["line"]: block for block in module.blocks if block["transferable"]}
        for node in module.tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                key = (module.path, node.name)
                params = [arg.arg for arg in node.args.posonlyargs + node.args.args]
                definitions[key] = None if key in definitions else (by_line[node.lineno], params)

    def resolve(path, callee):
        if (path, callee) in definitions:
            return definitions[path, callee]
        name = resolve_alias(callee, modules[path].aliases)
        package, _, function = name.rpartition(".")
        if not package or name.startswith("."):
            return None
        prefix = package.replace(".", "/")
        for filename in (prefix + ".py", prefix + "/__init__.py"):
            if filename in modules:
                return definitions.get((filename, function))
        return None

    def expand(block, bindings, stack, steps):
        path = block["path"]
        for action in block["actions"]:
            if len(steps) >= 300:
                return
            receiver = action["callee"].rpartition(".")[0]
            target = bindings.get(receiver, (path, receiver))
            if not action["method"]:
                found = resolve(path, action["callee"])
                if found and found[0]["id"] not in stack and len(stack) < 10:
                    child, params = found
                    arguments = dict(zip(params, action["args"]))
                    arguments.update(action["kwargs"])
                    bound = {key: bindings.get(value, (path, value)) for key, value in arguments.items()}
                    before = len(steps)
                    expand(child, bound, stack | {child["id"]}, steps)
                    if len(steps) > before:
                        continue
            reference = resolve_alias(target[1], modules[target[0]].aliases)
            prefix, _, symbol = reference.rpartition(".")
            imported = local_path(modules, target[0], prefix) if prefix else None
            if imported:
                target = (imported, symbol)
            steps.append({**action, "path": path, "receiverPath": target[0], "receiver": target[1]})

    handlers = [block for block in blocks if block["triggers"]]
    candidates = handlers or [block for block in blocks if any(a["method"] for a in block["actions"])]
    result = []
    for block in candidates:
        steps = []
        if block["triggers"]:
            receivers = {trigger.get("receiver", "") for trigger in block["triggers"]}
            steps.append({"text": " или ".join(trigger["text"] for trigger in block["triggers"]),
                          "path": block["path"], "line": block["triggers"][0]["line"], "method": "event",
                          "receiverPath": block["path"], "receiver": receivers.pop() if len(receivers) == 1 else ""})
            if len(block["triggers"]) == 1:
                steps[0]["status"] = block["triggers"][0].get("status")
        expand(block, {}, {block["id"]}, steps)
        result.append({"id": block["id"], "name": block["name"], "path": block["path"],
                       "steps": steps, "limited": len(steps) >= 300})
    return result


class Analysis:
    def __init__(self, name, files, archived=False):
        self.name = name
        self.files = files
        self.archived = archived
        self.modules = {}
        self.warnings = []
        for path, data in sorted(files.items(), key=lambda item: item[0].casefold()):
            if not path.lower().endswith(".py"):
                continue
            try:
                code, encoding = decode_source(data)
                tree = ast.parse(code, filename=path)
                compile(tree, path, "exec")
                aliases, imports = imports_of(tree)
                self.modules[path] = Module(path, code, encoding, tree, aliases, imports, binding_values(tree.body))
            except (UnicodeError, ValueError, SyntaxError, LookupError, RecursionError) as error:
                self.warnings.append({"path": path, "line": getattr(error, "lineno", None), "message": str(error)})
        self.devices = [device for module in self.modules.values() for device in find_devices(module)]
        self.imported_devices = imported_devices(self)
        enrich(self)
        for module in self.modules.values():
            known_names = set(module.aliases) | {node.name for node in ast.walk(module.tree) if isinstance(node, DEFINITIONS)} | {"self"}
            build_blocks(module, known_names)
        self.blocks = [block for module in self.modules.values() for block in module.blocks]
        self.scenarios = scenarios(self.modules, self.blocks)
        self.issues, self.periods, self.period_nodes = inspect_project(self)
        qualify_repairs(self)
        from .assistant import analyze_commands
        self.assistant = analyze_commands(self)

    def view(self):
        modules = [{
            "links": module_links(self.modules, module),
            "path": module.path, "lines": len(module.text.splitlines()),
            "imports": [{"name": source(node), "line": node.lineno} for node in module.imports],
            "blocks": len(module.blocks), "devices": sum(device.module is module for device in self.devices),
            "doc": (ast.get_docstring(module.tree) or "")[:600],
        } for module in self.modules.values()]
        return {
            "name": self.name, "fileCount": len(self.files), "modules": modules, "blocks": self.blocks,
            "devices": [device.info for device in self.devices], "warnings": self.warnings,
            "eventCount": sum(bool(block["triggers"]) for block in self.blocks),
            "entryPoints": [path for path in self.modules if PurePosixPath(path).name == "main.py"],
            "otherFiles": [path for path in self.files if not path.lower().endswith(".py")],
            "summary": self.summary(), "scenarios": self.scenarios,
            "issues": self.issues, "periods": self.periods, "assistant": self.assistant,
        }

    def summary(self):
        actions = Counter(action["command"] for block in self.blocks for action in block["actions"] if action["command"])
        events = sum(bool(block["triggers"]) for block in self.blocks)
        parts = [f"В проекте распознано модулей Python: {len(self.modules)}. Найдено событийных блоков: {events}."]
        kinds = Counter(device.info["kind"] for device in self.devices)
        if kinds:
            parts.append("В коде объявлены: " + ", ".join(f"{kind.lower()} ({count})" for kind, count in kinds.items()) + ".")
        if actions:
            parts.append("Часто используемые команды: " + ", ".join(f"«{name}»" for name, _ in actions.most_common(6)) + ".")
        if self.warnings:
            parts.append(f"Исходников с ошибками разбора: {len(self.warnings)}.")
        return " ".join(parts)


def capabilities(analysis):
    result = {}

    def add(key, title, kind, path, line):
        group = result.setdefault(key, {"key": key, "title": title, "kind": kind, "locations": []})
        loc = {"path": path, "line": line}
        if loc not in group["locations"]:
            group["locations"].append(loc)

    for block in analysis.blocks:
        if block["kind"] != "инициализация":
            add(f"block:{block['name'].casefold()}", block["name"], "Блок", block["path"], block["line"])
        for trigger in block["triggers"]:
            key = ",".join(sorted({action["method"] + ":" + action["command"].casefold()
                                    + ":" + action.get("argument", "") for action in block["actions"] if action["method"]}))
            add(f"event:{trigger['key']}:{key}:{block['name'].casefold()}",
                f"{block['name']} · {trigger['text']}", "Событие", block["path"], block["line"])
        for action in block["actions"]:
            if action["command"]:
                add(f"command:{action['method']}:{action['command'].casefold()}",
                    f"{action['command']} · {ACTIONS[action['method']]}",
                    "Команда", block["path"], action["line"])
    for device in analysis.devices:
        info = device.info
        add(f"interface:{info['family']}:{info['model'].casefold()}",
            f"{info['kind']} · {info['model']}" if device.model else info["kind"], "Устройство", info["path"], info["line"])
    for path in analysis.modules:
        add(f"module:{path.casefold()}", path, "Модуль", path, 1)
    for timer in analysis.periods:
        interval = timer["expr"] if timer["seconds"] is None else f"{timer['seconds']:g} с"
        add(f"period:{timer['family']}:{timer['callback']}:{interval}",
            f"{timer['callback']} · {interval}", "Интервал", timer["path"], timer["line"])
    for scenario in analysis.scenarios:
        steps = scenario["steps"]
        signature = tuple((item["method"], item.get("parameters", item["text"]), item.get("argument"))
                          for item in steps)
        summary = " → ".join(item["text"] for item in steps)
        add(f"scenario:{scenario['name']}:{signature!r}", f"{scenario['name']} · {summary}",
            "Логика", scenario["path"], steps[0]["line"])
    return result


def compare(primary, secondary):
    first, second = capabilities(primary), capabilities(secondary)
    return {"first": [entry for key, entry in first.items() if key not in second],
            "second": [entry for key, entry in second.items() if key not in first],
            "common": [{"first": entry, "second": second[key]} for key, entry in first.items() if key in second]}
