"""Перенос целых обработчиков в привязке к оборудованию принимающего проекта."""

import ast
import copy
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass

from .analyze import EVENTS, MOVABLE_METHODS, dotted, resolve_alias
from .changes import MODEL_CLASSES, newline
from .equipment import local_path
from .inspection import method
from .project import ProjectError


BUILTINS = {"range", "len", "int", "str", "float", "bool", "round", "abs", "min", "max", "sum",
            "enumerate", "zip", "all", "any", "sorted", "reversed", "list", "tuple", "dict"}
METHODS = MOVABLE_METHODS | {"ReadStatus", "get", "lower", "upper", "strip", "format", "startswith",
                             "endswith", "items", "values", "keys", "Stop"}
LABELS = {"event": "Сценарий", "timer": "Таймер", "status": "Подписка"}
LOOP_LIMIT = 256


class Manual(ValueError):
    """Правило не удалось доказать по исходному тексту."""


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def args_of(fn):
    a = fn.args
    if a.vararg or a.kwarg or a.kwonlyargs or a.defaults or any(p.annotation for p in a.posonlyargs + a.args):
        raise Manual("Нужны обычные позиционные параметры без вычисляемых значений.")
    return [p.arg for p in a.posonlyargs + a.args]


def literal(node):
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError):
        raise Manual("Параметр зависит от вычислений во время работы.") from None


def loop_size(node):
    """Статическая верхняя граница. Не вставляем паузы и не меняем условие выхода."""
    if isinstance(node, ast.For):
        seq = node.iter
        if isinstance(seq, (ast.List, ast.Tuple, ast.Set)):
            return len(seq.elts)
        if isinstance(seq, ast.Call) and dotted(seq.func) == "range" and not seq.keywords:
            values = [literal(a) for a in seq.args]
            if 1 <= len(values) <= 3 and all(type(v) is int for v in values):
                try:
                    return len(range(*values))
                except (ValueError, OverflowError):
                    pass
        raise Manual("Не удалось определить длину цикла for. Проверьте диапазон или список.")
    raise Manual("Нужна проверка границы цикла.")


def while_size(node, prev):
    test = node.test
    if (isinstance(prev, ast.Assign) and len(prev.targets) == 1 and isinstance(prev.targets[0], ast.Name)
            and isinstance(test, ast.Compare) and isinstance(test.left, ast.Name)
            and len(test.ops) == 1 and test.left.id == prev.targets[0].id):
        name = test.left.id
        step = node.body[-1]
        writes = [n for s in node.body for n in ast.walk(s) if isinstance(n, ast.Name)
                  and n.id == name and isinstance(n.ctx, ast.Store)]
        if (len(writes) == 1 and isinstance(step, ast.AugAssign) and step.target is writes[0]
                and isinstance(step.op, (ast.Add, ast.Sub))
                and not any(isinstance(n, ast.Continue) for n in ast.walk(node))):
            start, end, delta = map(literal, (prev.value, test.comparators[0], step.value))
            if all(type(v) is int for v in (start, end, delta)):
                delta *= 1 if isinstance(step.op, ast.Add) else -1
                op = test.ops[0]
                if (delta > 0 and isinstance(op, (ast.Lt, ast.LtE))) or (
                        delta < 0 and isinstance(op, (ast.Gt, ast.GtE))):
                    return abs(end - start) // abs(delta) + 1
    raise Manual("Для while не доказано завершение. Нужен счётчик с постоянной границей и шагом.")


def check_loops(fn):
    limit = 1
    for parent in ast.walk(fn):
        for _, statements in ast.iter_fields(parent):
            if not isinstance(statements, list):
                continue
            for i, stmt in enumerate(statements):
                if isinstance(stmt, (ast.For, ast.While)):
                    count = (loop_size(stmt) if isinstance(stmt, ast.For)
                             else while_size(stmt, statements[i - 1] if i else None))
                    limit *= max(count, 1)
                    if limit > LOOP_LIMIT:
                        raise Manual(f"Оценка числа повторов превышает {LOOP_LIMIT}. Проверьте частоту обмена.")


def normalize(fn):
    result = copy.deepcopy(fn)
    result.decorator_list = []
    result.returns = None
    return result


class Rename(ast.NodeTransformer):
    def __init__(self, names):
        self.names = names

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load) and node.id in self.names:
            value = self.names[node.id]
            return ast.copy_location(copy.deepcopy(value), node)
        return node


@dataclass
class Root:
    kind: str
    path: str
    fn: ast.FunctionDef
    key: str
    label: str
    line: int
    receiver: str = ""
    event: str = ""
    period: float = 0
    status: str = ""
    qualifier: str = ""
    problem: str = ""


def event_keys(dec):
    if not isinstance(dec, ast.Call) or len(dec.args) != 2 or dec.keywords:
        raise Manual("Уточните способ регистрации события.")
    value = literal(dec.args[1])
    keys = value if isinstance(value, (list, tuple)) else [value]
    if not keys or not all(isinstance(k, str) and k in EVENTS and k not in {"ReceiveData", "Repeated"}
                           for k in keys):
        raise Manual("Неизвестное или слишком частое событие требует ручной проверки.")
    return tuple(keys)


def startup_subscriptions(module):
    """Только прямой вызов функции инициализации один раз при загрузке модуля."""
    starts = Counter(n.value.func.id for n in module.tree.body
                     if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
                     and isinstance(n.value.func, ast.Name) and not n.value.args and not n.value.keywords)
    for fn in module.tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.decorator_list:
            continue
        direct = starts[fn.name] == 1 and not (fn.args.args or fn.args.posonlyargs or fn.args.kwonlyargs)
        local = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        for stmt in ast.walk(fn):
            if isinstance(stmt, ast.Expr) and method(stmt.value) == "SubscribeStatus":
                names = {n.id for n in ast.walk(stmt) if isinstance(n, ast.Name)}
                yield stmt, direct and stmt in fn.body and not names.intersection(local) and not any(
                    isinstance(n, (ast.Return, ast.Raise, ast.If, ast.Try, ast.While, ast.For))
                    for n in fn.body if n.lineno < stmt.lineno)


def registrations(index):
    """Выделяем именно регистрации, включая несколько подписок на одну функцию."""
    for path, module in index.project.modules.items():
        startup = dict(startup_subscriptions(module))
        for node in [*module.tree.body, *startup]:
            if isinstance(node, ast.FunctionDef):
                event = index.events.get(f"{path}:{node.name}")
                if not event:
                    continue
                t = event["trigger"]
                if t["key"] in EVENTS and event["reason"] and not t.get("status"):
                    yield Root("event", path, node, event["id"], event["label"], node.lineno,
                               t.get("receiver", ""), t["key"])
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and is_timer(module, dec):
                        yield timer(index, path, node, dec, True)
                continue
            if not isinstance(node, (ast.Assign, ast.Expr)) or not isinstance(node.value, ast.Call):
                continue
            call = node.value
            if is_timer(module, call) and len(call.args) == 2 and isinstance(call.args[1], ast.Name):
                fn = index.functions.get((path, call.args[1].id))
                if fn:
                    root = timer(index, path, fn, call, False)
                    if isinstance(node, ast.Assign):
                        name = dotted(node.targets[0])
                        if not name or len(node.targets) != 1 or any(isinstance(x, ast.Name) and x.id == name
                                and isinstance(x.ctx, ast.Load) for x in ast.walk(module.tree)):
                            root.problem = "Таймером управляет другой код. Проверьте запуск и остановку."
                    yield root
            if (isinstance(node, ast.Expr) and method(call) == "SubscribeStatus" and len(call.args) == 3
                    and isinstance(call.args[2], ast.Name)):
                fn = index.functions.get((path, call.args[2].id))
                if not fn:
                    continue
                receiver = dotted(call.func.value)
                command, qualifier = call.args[:2]
                key = f"{path}:{fn.name}:sub:{digest(ast.dump(call))}"
                root = Root("status", path, fn, key, f"{receiver} · {ast.unparse(command)} · {fn.name}",
                            node.lineno, receiver, status=getattr(command, "value", ""), qualifier=ast.unparse(qualifier))
                if not startup.get(node, True):
                    root.problem = "Подписка зависит от условий запуска. Проверьте инициализацию."
                elif (not isinstance(command, ast.Constant) or type(command.value) is not str or call.keywords
                        or not receiver.isidentifier() or fn.decorator_list):
                    root.problem = "Сложная подписка. Проверьте источник, команду и обработчик."
                else:
                    try:
                        literal(qualifier)
                    except Manual as problem:
                        root.problem = str(problem)
                yield root


def is_timer(module, call):
    return resolve_alias(dotted(call.func), module.aliases) in ("Timer", "extronlib.system.Timer")


def timer(index, path, fn, call, decorator):
    key = f"{path}:{fn.name}"
    period = next((p for p in index.project.periods
                   if p["id"] == f"{path}:{call.lineno}:{call.col_offset}"), None)
    seconds = period and period["seconds"]
    root = Root("timer", path, fn, key, f"{fn.name} · {seconds if seconds is not None else '?'} с",
                call.lineno, period=seconds)
    if decorator and any(isinstance(n, ast.Name) and n.id == fn.name and isinstance(n.ctx, ast.Load)
                         for n in ast.walk(index.project.modules[path].tree)):
        root.problem = "Таймер запускается или останавливается другим кодом. Сверьте его зависимости."
    elif seconds is None or seconds <= 0 or seconds > 86400:
        root.problem = "Проверьте период таймера. Нужен известный положительный интервал до суток."
    elif (len(fn.decorator_list) != int(decorator) or call.keywords or len(call.args) != (1 if decorator else 2)
          or index.writes[path][dotted(call.func).split(".")[0]] > 1):
        root.problem = "Проверьте параметры таймера и его зависимости."
    return root


class Bundle:
    """Замыкание зависимостей без переноса конструкторов, модулей или произвольного кода запуска."""

    def __init__(self, source, root):
        if root.problem:
            raise Manual(root.problem)
        self.root, self.source = root, source
        self.devices, self.locals, self.builtins = set(), set(), set()
        self.parts, self.active, self.commands = {}, set(), []
        self.prefix = "_studio_" + digest(root.key) + "_"
        self.features = Counter()
        if root.kind == "status":
            device = source.devices.get((root.path, root.receiver))
            if not device or device["family"] not in MODEL_CLASSES:
                raise Manual("Неизвестен драйвер подписки.")
            self.devices.add((root.path, root.receiver))
        if root.kind == "event":
            if (not root.receiver.isidentifier() or len(root.fn.decorator_list) != 1
                    or root.event in {"ReceiveData", "Repeated"}
                    or len(root.fn.decorator_list[0].args) != 2):
                raise Manual("Для составного или частого события нужна ручная проверка.")
            self.keys = event_keys(root.fn.decorator_list[0])
        else:
            if len(args_of(root.fn)) != (3 if root.kind == "status" else 2):
                raise Manual("Проверьте число параметров обработчика.")
        self.collect(root.path, root.fn)
        if not self.commands:
            raise Manual("Нет поддерживаемых команд оборудования.")
        if root.kind == "event" and not self.features:
            raise Manual("Нет самостоятельного условия или цикла для переноса.")
        if root.kind == "status":
            for call in self.commands:
                if method(call) in {"Set", "Update"} and (not call.args or not isinstance(call.args[0], ast.Constant)
                                                        or call.args[0].value == root.status):
                    raise Manual("Возможна обратная связь по тому же статусу. Проверьте обработчик вручную.")

    def collect(self, path, original):
        key = path, original.name
        if key in self.active or len(self.active) >= 8 or len(self.parts) > 30:
            raise Manual("Рекурсия или слишком длинная цепочка зависимостей.")
        if key in self.parts:
            return
        if self.source.writes[path][original.name] != 1:
            raise Manual("Имя обработчика используется неоднозначно.")
        self.active.add(key)
        module = self.source.project.modules[path]
        fn = normalize(original)
        local = set(args_of(fn))
        references = {}
        for node in ast.walk(fn):
            if isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.With, ast.Try,
                                 ast.TryStar, ast.ClassDef, ast.AsyncFunctionDef, ast.Lambda, ast.Match,
                                 ast.Delete, ast.Yield, ast.YieldFrom, ast.NamedExpr, ast.comprehension,
                                 ast.AnnAssign, ast.Raise, ast.Assert)) or (
                                 isinstance(node, ast.FunctionDef) and node is not fn):
                raise Manual("Обработчик зависит от вложенных определений, внешнего состояния или импорта.")
            if isinstance(node, (ast.If, ast.IfExp)):
                self.features["условий"] += 1
            if isinstance(node, (ast.For, ast.While)):
                self.features["циклов"] += 1
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                local.add(node.id)
            if isinstance(node, ast.Attribute) and (node.attr.startswith("_") or not isinstance(node.ctx, ast.Load)):
                raise Manual("Обработчик меняет свойства объекта или использует скрытую зависимость.")
            if isinstance(node, ast.Subscript) and not isinstance(node.ctx, ast.Load):
                raise Manual("Изменение общей структуры данных нужно проверить вручную.")
        self.locals.update(local)
        for node in ast.walk(fn):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute):
                    m = method(node)
                    if m not in METHODS:
                        raise Manual(f"Метод {m} требует ручной проверки. Подключения не переносятся.")
                    if m in MOVABLE_METHODS:
                        self.commands.append(node)
                    if m == "Stop" and (self.root.kind != "timer" or original is not self.root.fn or
                                        dotted(node.func.value) != args_of(fn)[0]):
                        raise Manual("Остановка чужого таймера не переносится.")
                elif not isinstance(node.func, ast.Name) or node.func.id in local:
                    raise Manual("Динамический вызов нужно проверить вручную.")
            if not isinstance(node, ast.Name) or not isinstance(node.ctx, ast.Load) or node.id in local:
                continue
            name = node.id
            if name in references:
                continue
            if (path, name) in self.source.devices:
                self.devices.add((path, name))
                references[name] = ("device", (path, name))
                continue
            if name in BUILTINS and not self.source.writes[path][name]:
                self.builtins.add(name)
                continue
            origin = resolve_alias(name, module.aliases)
            prefix, _, symbol = origin.rpartition(".")
            dest = local_path(self.source.project.modules, path, prefix) if prefix else path
            child = self.source.functions.get((dest, symbol))
            if child and not child.decorator_list and self.source.writes[path][name] == 1:
                self.collect(dest, child)
                references[name] = ("helper", (dest, symbol))
                continue
            if name.isupper() and self.source.writes[path][name] == 1:
                expr = next((stmt.value for stmt in module.tree.body if isinstance(stmt, ast.Assign)
                             and len(stmt.targets) == 1 and dotted(stmt.targets[0]) == name), None)
                if isinstance(expr, (ast.List, ast.Tuple)) and expr.elts and all(
                        isinstance(n, ast.Name) and (path, n.id) in self.source.devices for n in expr.elts):
                    devices = [(path, n.id) for n in expr.elts]
                    self.devices.update(devices)
                    references[name] = ("devices", devices)
                    continue
                if expr is not None:
                    literal(expr)
                    references[name] = ("constant", expr)
                    continue
            raise Manual(f"Не удалось перенести зависимость «{name}». Проверьте импорты и состояние.")
        for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)):
            if call.func.id in self.builtins and call.func.id not in references:
                continue
            kind, ref = references[call.func.id]
            if kind != "helper":
                raise Manual("Допустим вызов только известной вспомогательной функции.")
            helper = self.parts[ref][0]
            formal = args_of(helper)
            actual = formal[:len(call.args)] + [kw.arg for kw in call.keywords]
            if (len(call.args) > len(formal) or len(actual) != len(formal) or set(actual) != set(formal)
                    or len(call.args) < len(helper.args.posonlyargs)
                    or any(isinstance(a, ast.Starred) for a in call.args)):
                raise Manual(f"Проверьте параметры функции {call.func.id}.")
        self.parts[key] = (fn, references)
        self.active.remove(key)

    def functions(self, mapping):
        names = {key: self.prefix + key[1] + "_" + digest(key[0])[:5] for key in self.parts}
        result = []
        for key, (fn, refs) in self.parts.items():
            replacements = {}
            for name, (kind, ref) in refs.items():
                if kind == "devices":
                    replacements[name] = ast.List(elts=[ast.Name(id=mapping[d], ctx=ast.Load()) for d in ref],
                                                  ctx=ast.Load())
                elif kind == "constant":
                    replacements[name] = ref
                else:
                    new = mapping[ref] if kind == "device" else names[ref]
                    replacements[name] = ast.Name(id=new, ctx=ast.Load())
            updated = Rename(replacements).visit(copy.deepcopy(fn))
            updated.name = names[key]
            check_loops(updated)
            result.append(updated)
        return result


def event_options(bundle, dest):
    root = bundle.root
    choices, matches, occupied = [], [], set()
    event_label = ", ".join(EVENTS[k] for k in bundle.keys)
    for block in dest.project.blocks:
        for trigger in block["triggers"]:
            if trigger["key"] in bundle.keys:
                device = dest.devices.get((block["path"], trigger.get("receiver")))
                if device and not block["name"].startswith(bundle.prefix):
                    occupied.add(device["id"])
    for t in dest.events.values():
        fn, trigger = t["fn"], t["trigger"]
        if (not fn or fn.name.startswith(bundle.prefix) or len(fn.decorator_list) != 1 or trigger.get("status")
                or not trigger.get("receiver", "").isidentifier()
                or dest.writes[t["path"]][fn.name] != 1 or fn.body[0].lineno == fn.lineno):
            continue
        dec = fn.decorator_list[0]
        try:
            if set(event_keys(dec)) != set(bundle.keys) or len(args_of(fn)) != len(args_of(root.fn)):
                continue
        except Manual:
            continue
        choices.append(dict(id=t["id"], path=t["path"], line=t["line"],
                            label=f"{trigger['receiver']} · {event_label} · {fn.name}"))
        if t["name"] == root.fn.name or trigger["receiver"] == root.receiver:
            matches.append(t["id"])
    source_button = bundle.source.devices.get((root.path, root.receiver))
    if source_button and source_button["family"] == "Button" and len(args_of(root.fn)) == 2:
        for (path, name), d in dest.devices.items():
            if d["family"] != "Button" or d["id"] in occupied:
                continue
            key = f"button:{path}:{name}"
            choices.append(dict(id=key, path=path, line=d["line"] if path == d["path"] else 1,
                                button=name, label=f"Новое событие · {name} · {event_label}"))
            if name == root.receiver:
                matches.append(key)
    return choices, matches[0] if len(matches) == 1 else ""


def compatible(device, source):
    family = source["family"]
    return family == device["family"] or (family in MODEL_CLASSES and device["family"] in MODEL_CLASSES)


def locations(bundle, dest):
    if bundle.root.kind == "event":
        return event_options(bundle, dest)
    paths = []
    for path in dest.project.modules:
        if all(any(p == path and name not in bundle.locals and compatible(d, bundle.source.devices[key])
                   for (p, name), d in dest.devices.items()) for key in bundle.devices):
            if bundle.devices or path == bundle.root.path or path == "main.py":
                paths.append(path)
    default = (bundle.root.path if bundle.root.path in paths else
               "main.py" if "main.py" in paths else paths[0] if len(paths) == 1 else "")
    return [dict(id=p, path=p, line=1, label="Модуль") for p in paths], default


def choose_devices(bundle, dest, path, group, request):
    mapping = {}
    for key in sorted(bundle.devices):
        name = key[1]
        source = bundle.source.devices[key]
        options = [dict(id=n, label=f"{n} · {d.get('manualModel') or d['model'] or d['kind']}")
                   for (p, n), d in dest.devices.items() if p == path and n not in bundle.locals and compatible(d, source)]
        names = [o["id"] for o in options]
        uid = f"{bundle.root.key}:{key[0]}:{name}"
        default = name if name in names else names[0] if len(names) == 1 else ""
        selected = request.get("devices", {}).get(uid, default)
        if selected and selected not in names:
            raise ProjectError("Выберите устройство из списка совместимых подключений.")
        group["devices"].append(dict(key=uid, label=name, selected=selected, choices=options))
        mapping[key] = selected
    if not all(mapping.values()):
        raise Manual("Укажите соответствия устройств. Имена локальных переменных использовать нельзя.")
    if len({dest.devices[path, n]["id"] for n in mapping.values()}) < len(mapping):
        raise Manual("Разным устройствам образца назначено одно устройство. Проверьте соответствия.")
    return mapping


def registration_conflict(bundle, dest, path, mapping, generated, period):
    root = bundle.root
    if root.kind == "status":
        receiver = mapping[root.path, root.receiver]
        device = dest.devices[path, receiver]["id"]
        for p, mod in dest.project.modules.items():
            for call in ast.walk(mod.tree):
                if method(call) != "SubscribeStatus":
                    continue
                target = dest.devices.get((p, dotted(call.func.value)), {})
                if target.get("id") != device:
                    continue
                if not call.args or not isinstance(call.args[0], ast.Constant) or call.args[0].value == root.status:
                    raise Manual("На этом устройстве уже есть подписка с тем же или неизвестным статусом.")
        return "status", device, root.status
    if root.kind == "timer":
        expected = ast.dump(normalize(generated))
        for t in registrations(dest):
            if t.kind != "timer":
                continue
            existing = normalize(t.fn)
            existing.name = generated.name
            if t.fn.name == root.fn.name or ast.dump(existing) == expected:
                raise Manual("Похожий таймер уже есть. Сверьте периоды и обработчики.")
        return "timer", path, tuple(ast.dump(stmt) for stmt in generated.body), period
    return "event", path, root.key


def make_block(bundle, dest, group, request):
    root = bundle.root
    if root.kind == "event":
        group["label"] = f"{root.receiver} · {', '.join(EVENTS[k] for k in bundle.keys)} · {root.fn.name}"
    choices, default = locations(bundle, dest)
    group["choices"] = choices
    if not choices:
        raise Manual("Нет подходящего события или модуля с нужными устройствами.")
    chosen = request.get("events", {}).get(root.key, default)
    if not chosen:
        raise Manual("Укажите событие или модуль, в котором будет запускаться логика.")
    option = next((o for o in choices if o["id"] == chosen), None)
    if not option:
        raise ProjectError("Выбранное место не подходит для переноса логики.")
    group["selected"] = chosen
    path = option["path"]
    module = dest.project.modules[path]
    mapping = choose_devices(bundle, dest, path, group, request)
    if any(dest.writes[path][n] for n in bundle.builtins):
        raise Manual("Имена встроенных функций Python заняты в целевом модуле.")
    functions = bundle.functions(mapping)
    callback = functions[-1]
    chunks = [ast.unparse(f) for f in functions]
    lines = module.text.splitlines(keepends=True)
    eol = newline(module.text)
    point = len(module.text)
    calls = []
    period = root.period
    new_button = option.get("button")
    if new_button:
        alias = bundle.prefix + "event"
        chunks.insert(0, f"from extronlib import event as {alias}")
        keys = ast.unparse(root.fn.decorator_list[0].args[1])
        chunks[-1] = f"@{alias}({new_button}, {keys})\n" + chunks[-1]
        summary = option["label"]
    elif root.kind == "event":
        handler = dest.events[chosen]["fn"]
        point = sum(map(len, lines[:handler.decorator_list[0].lineno - 1]))
        body = handler.body[1:] if ast.get_docstring(handler) is not None else handler.body
        if not body:
            raise Manual("Добавьте тело целевого обработчика.")
        first = body[0]
        if getattr(first, "decorator_list", []):
            raise Manual("Вложенный декоратор в начале обработчика требует ручной проверки.")
        line = lines[first.lineno - 1]
        indent = line[:len(line) - len(line.lstrip())]
        if not indent or len(indent.encode()) != first.col_offset:
            raise Manual("Команды в одной строке нужно разделить перед переносом.")
        invoke = f"{callback.name}({', '.join(args_of(handler))})"
        start = sum(map(len, lines[:first.lineno - 1]))
        calls.append((start, start, indent + invoke + eol))
        summary = "Выполнить перед исходными действиями · " + option["label"]
    elif root.kind == "timer":
        saved = next((t["seconds"] for t in dest.project.periods if t["path"] == path
                      and t["callback"] == callback.name and t["seconds"] is not None), None)
        period = request.get("intervals", {}).get(root.key, saved or (period if period >= 1 else 10))
        if type(period) not in (int, float) or not 1 <= period <= 86400:
            raise ProjectError("Интервал переносимого таймера должен быть от 1 секунды до суток.")
        group.update(period=period, originalPeriod=root.period)
        alias = bundle.prefix + "Timer"
        chunks.insert(0, f"from extronlib.system import Timer as {alias}")
        chunks[-1] = f"@{alias}({period!r})\n" + chunks[-1]
        summary = f"Запуск каждые {period:g} с · {path}"
    else:
        device = mapping[root.path, root.receiver]
        chunks.append(f"{device}.SubscribeStatus({root.status!r}, {root.qualifier}, {callback.name})")
        channel = "без уточнения канала" if root.qualifier == "None" else f"канал {root.qualifier}"
        summary = f"{device} · {root.status} · {channel}"
    code = "\n\n".join(chunks)
    expected = ast.parse(code).body
    existing = module.tree.body
    same = any(len(existing) >= i + len(expected) and all(ast.dump(a) == ast.dump(b)
               for a, b in zip(expected, existing[i:i + len(expected)])) for i in range(len(existing)))
    if root.kind == "event" and not new_button:
        same = same and ast.dump(first) == ast.dump(ast.parse(invoke).body[0])
        if len(functions) == 1 and args_of(handler) == args_of(callback):
            same |= [ast.dump(n) for n in body] == [ast.dump(n) for n in callback.body]
    if not same:
        if any(isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef, ast.Name, ast.arg, ast.alias))
               and (getattr(n, "asname", None) or getattr(n, "name", None) or getattr(n, "id", None)
                    or getattr(n, "arg", "")).startswith(bundle.prefix) for n in ast.walk(module.tree)):
            raise Manual("Этот сценарий уже перенесён с другими параметрами или имя занято. Сверьте исходник.")
        conflict = registration_conflict(bundle, dest, path, mapping, callback, period)
        if root.kind == "event":
            conflict = ("button", dest.devices[path, new_button]["id"], root.event) if new_button else ("event", chosen)
        insert = eol * 2 + eol.join(code.splitlines()) + eol * 2
        calls.insert(0, (point, point, insert))
    else:
        conflict = None
    description = ", ".join(f"{key} — {n}" for key, n in bundle.features.items())
    methods = list(dict.fromkeys(ast.unparse(c.func) for c in bundle.commands))
    row = dict(id="logic:" + root.key, path=root.path, line=root.line, label=LABELS[root.kind] + " · " + root.fn.name,
               device="", kind="same" if same else "logic", reason="Уже перенесено" if same else summary,
               command=description or "Целый обработчик", evidence="В образце · " + ", ".join(methods),
               source=code, dependencies=len(functions) - 1)
    group["rows"].append(row)
    return row, dict(path=path, line=option["line"] if root.kind == "event" else max(1, len(lines)),
                     changes=calls, conflict=conflict)


def extend_plan(dest, source, request, groups, available):
    roots = list(registrations(source))
    counts = Counter(r.key for r in roots)
    replaced = {f"{r.path}:{r.fn.name}" for r in roots}
    groups[:] = [g for g in groups if g["id"] not in replaced]
    seen = set()
    for root in roots:
        if root.key in seen:
            continue
        seen.add(root.key)
        group = dict(id=root.key, path=root.path, line=root.line, label=LABELS[root.kind] + " · " + root.label,
                     reason="", selected="", rows=[], devices=[], choices=[], examples=[], block=root.kind)
        groups.append(group)
        try:
            if counts[root.key] > 1:
                raise Manual("Одинаковые регистрации повторяются. Проверьте источник перед переносом.")
            row, change = make_block(Bundle(source, root), dest, group, request)
            if row["kind"] == "logic":
                available[row["id"]] = change
        except (Manual, SyntaxError) as error:
            group["reason"] = str(error)


def combine_changes(edits):
    """Several registrations may be appended at the same end-of-file position."""
    for path, changes in edits.items():
        inserts = defaultdict(list)
        other = []
        for start, end, text in changes:
            if start == end:
                inserts[start].append(text)
            else:
                other.append((start, end, text))
        edits[path] = other + [(point, point, "".join(parts)) for point, parts in inserts.items()]
