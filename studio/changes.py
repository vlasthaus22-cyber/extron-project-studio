"""Подготовка, проверка и упаковка изменений исходных файлов."""

import ast
import builtins
import difflib
import io
import math
import re
import symtable
from pathlib import PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

from .analyze import Analysis, COMMAND_METHODS, DEFINITIONS, MOVABLE_METHODS, dotted, scope_nodes, target_assign
from .project import ProjectError, collect_files


MODEL_CLASSES = {"EthernetClass", "SerialClass", "SerialOverEthernetClass"}


def newline(text):
    match = re.search(r"\r\n|\n|\r", text)
    return match.group() if match else "\n"


def insertable(code):
    return code.rstrip("\r\n")


def position(text, line, byte_col):
    lines = text.splitlines(keepends=True)
    col = len(lines[line - 1].encode("utf-8")[:byte_col].decode("utf-8"))
    return sum(map(len, lines[:line - 1])) + col


def span(text, node):
    return (position(text, node.lineno, node.col_offset),
            position(text, node.end_lineno, node.end_col_offset))


def module_dependencies(analysis, path, node):
    parent = list(PurePosixPath(path).parent.parts)
    if isinstance(node, ast.Import):
        names = [item.name.split(".") for item in node.names]
    else:
        module = (node.module or "").split(".") if node.module else []
        if node.level > len(parent) + 1:
            raise ProjectError(f"Относительный импорт выходит за пределы пакета: {path}:{node.lineno}.")
        base = (parent[:len(parent) - node.level + 1] if node.level else []) + module
        names = [base] + [base + [alias.name] for alias in node.names if alias.name != "*"]
    result = set()
    for parts in names:
        for index in range(1, len(parts) + 1):
            root = "/".join(parts[:index])
            if index == len(parts) and root + ".py" in analysis.files:
                result.add(root + ".py")
            if root + "/__init__.py" in analysis.files:
                result.add(root + "/__init__.py")
    return result - {path}


def add_module(donor, files, path, visited):
    if path in visited:
        return
    visited.add(path)
    if path not in donor.modules:
        raise ProjectError(f"Зависимость {path} нельзя разобрать как Python.")
    if path in files and files[path] != donor.files[path]:
        raise ProjectError(f"Файл {path} уже есть в основном проекте с другим содержимым. Выберите отдельную функцию или устраните конфликт.")
    files[path] = donor.files[path]
    module = donor.modules[path]
    package_files = {"/".join(PurePosixPath(path).parts[:index]) + "/__init__.py"
                     for index in range(1, len(PurePosixPath(path).parts))}
    for dependency in sorted(package_files.intersection(donor.files)):
        add_module(donor, files, dependency, visited)
    for node in ast.walk(module.tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for dependency in sorted(module_dependencies(donor, path, node)):
                add_module(donor, files, dependency, visited)


def bound_symbols(node):
    if isinstance(node, DEFINITIONS):
        return [node.name]
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return [alias.asname or alias.name.split(".")[0] for alias in node.names]
    name, _ = target_assign(node)
    return [name] if name.isidentifier() else []


def global_uses(code):
    table = symtable.symtable(code, "<перенос>", "exec")
    uses = {symbol.get_name() for symbol in table.get_symbols() if symbol.is_referenced()}

    def scan(scope):
        uses.update(symbol.get_name() for symbol in scope.get_symbols()
                    if symbol.is_referenced() and symbol.is_global())
        for child in scope.get_children():
            scan(child)

    for child in table.get_children():
        scan(child)
    return uses


def definition_source(module, node):
    lines = module.text.splitlines(keepends=True)
    start = min([node.lineno] + [decorator.lineno for decorator in getattr(node, "decorator_list", [])])
    return insertable("".join(lines[start - 1:node.end_lineno]))


def copy_function(primary, donor, files, selection):
    block = next((block for block in donor.blocks
                  if block["id"] == selection.get("id") and block["transferable"]), None)
    destination = selection.get("target")
    if not block or destination not in primary.modules:
        raise ProjectError("Выберите функцию источника и модуль назначения.")
    original = donor.modules[block["path"]]
    target = primary.modules[destination]
    bindings = {}
    for statement in original.tree.body:
        for name in bound_symbols(statement):
            bindings.setdefault(name, []).append(statement)
    selected = next(node for node in original.tree.body if isinstance(node, DEFINITIONS) and node.lineno == block["line"])
    target_symbols = {sym.get_name() for sym in symtable.symtable(target.text, destination, "exec").get_symbols() if sym.is_assigned() or sym.is_imported()}
    if selected.name in target_symbols:
        raise ProjectError(f"Имя {selected.name} уже используется в {destination}.")
    target_nodes = {name: ast.dump(node) for node in target.tree.body for name in bound_symbols(node)}
    for node in original.tree.body:
        if isinstance(node, ast.ImportFrom) and (node.module == "__future__" or "*" in bound_symbols(node)):
            if ast.dump(node) not in {ast.dump(item) for item in target.tree.body}:
                raise ProjectError("Функция зависит от специального импорта модуля. Перенесите модуль целиком.")
    donor_symbols = {sym.get_name() for sym in symtable.symtable(original.text, original.path, "exec").get_symbols() if sym.is_assigned() or sym.is_imported()}
    pending = [selected]
    needed = set()
    visited = set()
    while pending:
        node = pending.pop()
        if node in needed:
            continue
        needed.add(node)
        if isinstance(node, ast.ImportFrom) and node.level:
            raise ProjectError("Функция использует относительный импорт. Перенесите модуль целиком.")
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            raise ProjectError("Специальные импорты нельзя переносить вместе с функцией.")
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for dependency in sorted(module_dependencies(donor, original.path, node)):
                add_module(donor, files, dependency, visited)
        for name in global_uses(definition_source(original, node)) - {selected.name}:
            options = bindings.get(name, [])
            if len(options) > 1:
                raise ProjectError(f"У {name} несколько определений в источнике. Перенесите модуль целиком.")
            if options:
                dependency = options[0]
                if all(target_nodes.get(bound) == ast.dump(dependency) for bound in bound_symbols(dependency)):
                    if isinstance(dependency, (ast.Import, ast.ImportFrom)):
                        for path in sorted(module_dependencies(donor, original.path, dependency)):
                            add_module(donor, files, path, visited)
                    continue
                if any(bound in target_symbols for bound in bound_symbols(dependency)):
                    raise ProjectError(f"Зависимость {name} конфликтует с именем в {destination}.")
                if isinstance(dependency, (ast.Assign, ast.AnnAssign)):
                    _, value = target_assign(dependency)
                    try:
                        ast.literal_eval(value)
                    except (ValueError, TypeError):
                        raise ProjectError(f"Зависимость {name} вычисляется при загрузке. Перенесите модуль целиком.") from None
                pending.append(dependency)
            elif name in donor_symbols or not hasattr(builtins, name):
                raise ProjectError(f"В источнике не найдено однозначное определение {name}. Перенесите модуль целиком.")
    if files[destination] != primary.files[destination]:
        raise ProjectError(f"Другой модуль уже изменил {destination}.")
    pieces = [definition_source(original, node) for node in original.tree.body if node in needed]
    return destination, pieces, selected


def activate_function(primary, selection, destination, selected, edits):
    target = primary.modules[destination]
    block = next((block for block in target.blocks if block["id"] == selection["activate"]
                  and block["kind"] == "обработчик" and block["transferable"]), None)
    if not block:
        raise ProjectError("Выберите обработчик в модуле, куда переносится функция.")
    if isinstance(selected, ast.AsyncFunctionDef) or selected.decorator_list:
        raise ProjectError("Для асинхронной функции или функции с декораторами вызов требует ручной настройки.")
    if any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in ast.walk(selected)):
        raise ProjectError("Функцию-генератор нужно подключать вручную.")
    handler = next(node for node in target.tree.body if isinstance(node, DEFINITIONS) and node.lineno == block["line"])
    args = selected.args
    required = len(args.posonlyargs) + len(args.args) - len(args.defaults)
    if required > 1 or any(default is None for default in args.kw_defaults):
        raise ProjectError("У функции несколько обязательных параметров. Задайте их в исходнике.")
    argument = selection.get("argument", "")
    if argument:
        device = available_arguments(primary, destination).get(argument)
        if not device or not (args.args or args.posonlyargs or args.vararg):
            raise ProjectError("Выберите доступное устройство для аргумента функции.")
        scope = symtable.symtable(target.text, destination, "exec")
        symbol_scope = next(child for child in scope.get_children() if child.get_lineno() == handler.lineno)
        if argument in symbol_scope.get_identifiers() and not symbol_scope.lookup(argument).is_global():
            raise ProjectError(f"Имя {argument} используется внутри обработчика. Выберите другое устройство.")
    elif required:
        raise ProjectError("У функции есть обязательный параметр. Выберите устройство для передачи.")
    body = handler.body
    doc = ast.get_docstring(handler, clean=False)
    index = 1 if doc is not None and len(body) > 1 else 0
    next_statement = body[index]
    if next_statement.lineno <= handler.lineno:
        raise ProjectError("Однострочный обработчик нужно изменить вручную.")
    lines = target.text.splitlines(keepends=True)
    if doc is not None and len(body) == 1:
        offset = sum(map(len, lines[:next_statement.end_lineno]))
        prefix = "" if not offset or target.text[:offset].endswith(("\r", "\n")) else newline(target.text)
    else:
        offset = sum(map(len, lines[:next_statement.lineno - 1]))
        prefix = ""
    line = lines[next_statement.lineno - 1]
    indent = line[:len(line) - len(line.lstrip())]
    content = f"{prefix}{indent}{selected.name}({argument}){newline(target.text)}"
    edits.setdefault(destination, []).append((offset, offset, content))


def available_arguments(primary, path):
    module = primary.modules[path]
    assignments = {node.lineno for node in module.tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))}
    return {item.info["name"]: item for item in primary.devices if item.module is module
            and item.info["line"] in assignments and item.info["name"].isidentifier()}


def suggestions(primary, donor, device_id):
    device = next((item for item in primary.devices if item.info["id"] == device_id), None)
    if not device:
        return []
    choices = []
    seen = set()
    for side, project in (("primary", primary), ("secondary", donor)):
        if not project:
            continue
        for other in project.devices:
            if other.info["family"] != device.info["family"] or other.model is None or other.info["dynamic"]:
                continue
            if not isinstance(other.model, ast.Constant) or not isinstance(other.model.value, str):
                continue
            name, _, cls = other.driver.rpartition(".")
            if not name or not all(part.isidentifier() for part in name.split(".")):
                continue
            path = name.replace(".", "/") + ".py"
            if path not in project.modules and name.replace(".", "/") + "/__init__.py" in project.modules:
                path = name.replace(".", "/") + "/__init__.py"
            exists = path in project.modules or side == "primary" and device.driver == other.driver
            if not exists or cls not in MODEL_CLASSES:
                continue
            key = (side, other.driver, other.model.value)
            if key not in seen:
                seen.add(key)
                choices.append({"id": f"{side}:{other.info['id']}", "side": side,
                                "model": other.model.value, "driver": other.driver, "path": path})
    return choices


def edit_device(primary, donor, files, plan, edits, imports):
    device = next((item for item in primary.devices if item.info["id"] == plan.get("id")), None)
    if not device:
        raise ProjectError("Выберите устройство основного проекта.")
    if device.info["dynamic"]:
        raise ProjectError("Интерфейс использует распаковываемые параметры. Для него требуется ручная правка.")
    method = plan.get("method", "").strip()
    compact_method = re.sub(r"[\s-]", "", method.upper())
    family = device.info["family"]
    fields = plan.get("fields", {})
    if compact_method in {"RS232", "RS422", "RS485"} and not family.startswith("Serial"):
        raise ProjectError("В задании указано последовательное управление, а в коде выбран другой тип интерфейса.")
    if compact_method in {"ETHERNET", "TCP", "TCP/IP", "UDP", "SSH"} and "Ethernet" not in family:
        raise ProjectError("В задании указано сетевое управление, а в коде выбран другой тип интерфейса.")
    if compact_method in {"IR", "ИК"} and family != "IRInterface":
        raise ProjectError("В задании указано ИК-управление, а в коде выбран другой тип интерфейса.")
    if compact_method == "HDMI":
        raise ProjectError("HDMI указывает на сигнальное подключение. Уточните в мастере протокол управления устройством.")
    protocol = fields.get("Протокол") or next((field["value"] for field in device.info["fields"]
                                             if field["name"] == "Протокол"), "")
    if compact_method in {"TCP", "UDP", "SSH"} and protocol.upper() in {"TCP", "UDP", "SSH"} and protocol.upper() != compact_method:
        raise ProjectError("Протокол из задания отличается от текущего. Укажите изменение протокола явно или поправьте задание.")
    path, code = device.module.path, device.module.text
    proposed = plan.get("model", "").strip()
    driver_id = plan.get("driver")
    if driver_id and device.info.get("positionalModel"):
        raise ProjectError("Модель передана по позиции. Перед сменой драйвера вручную сверьте сигнатуры конструкторов.")
    if driver_id:
        choice = next((choice for choice in suggestions(primary, donor, device.info["id"])
                       if driver_id == choice["id"]), None)
        if choice is None:
            raise ProjectError("Выбранный драйвер для этого подключения недоступен.")
        if proposed and proposed != choice["model"]:
            raise ProjectError("Указанная модель отличается от модели выбранного драйвера.")
        proposed = choice["model"]
        if choice["side"] == "secondary":
            add_module(donor, files, choice["path"], set())
        if choice["driver"] != device.driver or choice["side"] == "secondary":
            module, _, cls = choice["driver"].rpartition(".")
            alias = f"_studio_{module.replace('.', '_')}_{cls}"
            if alias in device.module.aliases or any(isinstance(node, ast.Name) and node.id == alias
                                                      for node in ast.walk(device.module.tree)):
                raise ProjectError("Имя нового импорта уже занято в модуле.")
            imports.setdefault(path, set()).add(f"from {module} import {cls} as {alias}")
            edits.setdefault(path, []).append((*span(code, device.call.func), alias))
    if proposed and (not isinstance(device.model, ast.Constant) or proposed != device.model.value):
        if device.info["family"] not in MODEL_CLASSES:
            raise ProjectError("Для этого типа интерфейса автоматическая смена модели недоступна.")
        if not driver_id and not plan.get("compatible"):
            raise ProjectError("Выберите использованный драйвер нужной модели или подтвердите совместимость текущего.")
        if device.model is None:
            if not driver_id:
                raise ProjectError("В текущем конструкторе нет параметра Model. Выберите драйвер с известной моделью.")
            last = device.call.keywords[-1] if device.call.keywords else (device.call.args[-1] if device.call.args else None)
            point = span(code, last)[1] if last else span(code, device.call.func)[1]
            if last is None:
                point = code.index("(", point) + 1
            edits.setdefault(path, []).append((point, point, (", " if last else "") + f"Model={proposed!r}"))
        else:
            edits.setdefault(path, []).append((*span(code, device.model), repr(proposed)))
    editable = {field["name"] for field in device.info["fields"] if field["editable"]}
    for label, raw in fields.items():
        if label not in editable:
            raise ProjectError(f"Подключение «{label}» вычисляется или требует ручной правки.")
        node = device.fields[label]
        value = raw.strip()
        if not value:
            raise ProjectError(f"Поле «{label}» должно быть заполнено.")
        if type(node.value) is int:
            try:
                value = int(value)
            except ValueError:
                raise ProjectError(f"Поле «{label}» должно быть целым числом.") from None
            if value < 0 or label == "Порт" and not 1 <= value <= 65535:
                raise ProjectError(f"Поле «{label}» вне допустимого диапазона.")
        if value != node.value:
            edits.setdefault(path, []).append((*span(code, node), repr(value)))


def command_options(primary, donor):
    targets, names = [], set()
    for project in (primary, donor):
        if project is None:
            continue
        for module in project.modules.values():
            for node in ast.walk(module.tree):
                if not isinstance(node, ast.Call) or dotted(node.func).rsplit(".", 1)[-1] not in COMMAND_METHODS:
                    continue
                arg = node.args[0] if node.args else next(
                    (kw.value for kw in node.keywords if kw.arg in {"command", "Command"}), None)
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    names.add(arg.value)
                    if project is primary:
                        targets.append({"id": f"{module.path}:{node.lineno}:{node.col_offset}",
                                        "command": arg.value, "call": dotted(node.func),
                                        "path": module.path, "line": node.lineno, "node": arg})
    return targets, sorted(names, key=str.casefold)


def find_insert_after_imports(module):
    prefix = 0
    if ast.get_docstring(module.tree, clean=False) is not None:
        prefix = module.tree.body[0].end_lineno
    for node in module.tree.body[bool(prefix):]:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            prefix = node.end_lineno
        else:
            break
    if prefix:
        return sum(map(len, module.text.splitlines(keepends=True)[:prefix]))
    if module.tree.body:
        first = module.tree.body[0]
        line = min([first.lineno] + [decorator.lineno for decorator in getattr(first, "decorator_list", [])])
        return sum(map(len, module.text.splitlines(keepends=True)[:line - 1]))
    return len(module.text)


def add_comments(primary, edits):
    for module in primary.modules.values():
        lines = module.text.splitlines(keepends=True)
        eol = newline(module.text)
        existing = {line.strip() for line in lines if line.lstrip().startswith("# Студия Extron • ")}
        for block in module.blocks:
            if block["kind"] not in {"функция", "обработчик", "класс"}:
                continue
            idx = block["line"] - 1
            line = lines[idx]
            indent = line[:len(line) - len(line.lstrip())]
            label = f"# Студия Extron • {block['name']}"
            if label in existing:
                continue
            description = re.sub(r"\s+", " ", block["summary"]).strip()
            comment = f"{indent}{label}{eol}{indent}# {description}{eol}"
            point = sum(map(len, lines[:idx]))
            edits.setdefault(module.path, []).append((point, point, comment))


def adjust_periods(primary, changes, edits):
    for timer, seconds in changes.items():
        if timer not in primary.period_nodes:
            raise ProjectError("Интервал не найден или вычисляется при запуске.")
        if type(seconds) not in (int, float) or not 0 < seconds < 1e15 or not math.isfinite(seconds):
            raise ProjectError("Укажите положительный конечный интервал в секундах.")
        path, node, existing = primary.period_nodes[timer]
        if seconds != existing:
            code = primary.modules[path].text
            edits.setdefault(path, []).append((*span(code, node), repr(seconds)))


def action_catalog(project):
    """Only independent command statements with literal parameters can be rebound."""
    catalog = []
    for path, module in project.modules.items():
        for node in ast.walk(module.tree):
            if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
                continue
            call = node.value
            if not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name):
                continue
            method = call.func.attr
            if method not in MOVABLE_METHODS:
                continue
            if any(not kw.arg for kw in call.keywords):
                continue
            args = []
            for value in call.args + [kw.value for kw in call.keywords]:
                if isinstance(value, ast.Name) and value.id.isupper():
                    constant = module.values.get(value.id)
                    if value.id not in module.values or type(constant) not in (str, int, float, bool):
                        break
                    value = ast.Constant(constant)
                try:
                    ast.literal_eval(value)
                except (TypeError, ValueError):
                    break
                args.append(ast.unparse(value))
            else:
                for index, keyword in enumerate(call.keywords, len(call.args)):
                    args[index] = f"{keyword.arg}={args[index]}"
                catalog.append({"id": f"{path}:{call.lineno}:{call.col_offset}",
                                "path": path, "line": call.lineno, "receiver": call.func.value.id,
                                "method": method, "command": f"{method}({', '.join(args)})"})
    return catalog


def add_actions(primary, donor, plan, edits):
    if not donor:
        raise ProjectError("Для переноса команд нужен проект-образец.")
    handler = next((block for block in primary.blocks if block["id"] == plan.get("handler")
                    and block["transferable"] and block["triggers"]), None)
    if not handler:
        raise ProjectError("Выберите обработчик в изменяемом проекте.")
    path = handler["path"]
    module = primary.modules[path]
    function = next(node for node in module.tree.body if isinstance(node, DEFINITIONS) and node.lineno == handler["line"])
    devices = available_arguments(primary, path)
    options = {item["id"]: item for item in action_catalog(donor)}
    scope = symtable.symtable(module.text, path, "exec")
    local = next(child for child in scope.get_children() if child.get_lineno() == function.lineno)
    calls = []
    for item in plan["selected"]:
        action = options.get(item["id"])
        target = item["device"]
        if not action or target not in devices or not target.isidentifier():
            raise ProjectError("Выберите команду образца и существующее устройство в модуле обработчика.")
        if target in local.get_identifiers() and not local.lookup(target).is_global():
            raise ProjectError(f"Внутри обработчика имя {target} занято локальной переменной.")
        family = devices[target].info["family"]
        method = action["method"]
        if method in {"ShowPage", "ShowPopup", "HidePopup"} and family != "UIDevice":
            raise ProjectError("Для страниц и окон выберите панель оператора.")
        if method in {"Set", "Update"} and family not in MODEL_CLASSES:
            raise ProjectError(f"Для {method} выберите устройство с драйвером.")
        if method in {"SetLevel", "SetText", "SetState"} and family not in {
                "Button", "Label", "Level", "Slider", "RelayInterface", "DigitalIOInterface", "FlexIOInterface"}:
            raise ProjectError(f"Для {method} выберите подходящий элемент интерфейса или выход.")
        calls.append(f"{target}.{action['command']}")
    if not calls:
        raise ProjectError("Отметьте хотя бы одно действие образца.")
    lines = module.text.splitlines(keepends=True)
    eol = newline(module.text)
    if plan.get("statement"):
        statement = next((stmt for stmt in scope_nodes(function.body)
                          if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
                          and method_of_action(stmt.value)
                          and f"{stmt.value.lineno}:{stmt.value.col_offset}" == plan["statement"]), None)
        if not statement or len(calls) != 1:
            raise ProjectError("Для точечной замены выберите одну исходную команду и одну команду образца.")
        edits.setdefault(path, []).append((*span(module.text, statement.value), calls[0]))
        return
    body = function.body[1:] if ast.get_docstring(function, clean=False) is not None else function.body
    if not body or body[0].lineno <= function.lineno or getattr(body[0], "decorator_list", []):
        raise ProjectError("Для переноса выберите многострочный обработчик с телом.")
    first = body[0]
    start = sum(map(len, lines[:first.lineno - 1]))
    line = lines[first.lineno - 1]
    indent = line[:len(line) - len(line.lstrip())]
    if plan.get("replace"):
        if not all(isinstance(node, ast.Pass) or isinstance(node, ast.Expr) and
                   isinstance(node.value, ast.Call) and method_of_action(node.value) for node in body):
            raise ProjectError("В теле есть условия, вычисления или вызовы функций. Добавьте действия в начало либо выберите другой обработчик.")
        end = span(module.text, body[-1])[1]
        replacement = eol.join(indent + call for call in calls)
    else:
        end = start
        replacement = "".join(indent + call + eol for call in calls)
    edits.setdefault(path, []).append((start, end, replacement))


def method_of_action(call):
    return isinstance(call.func, ast.Attribute) and call.func.attr in MOVABLE_METHODS


def hardware(project):
    return [(device.module.path, device.info["name"], device.driver, ast.dump(device.call),
             device.info["fields"], device.info["model"]) for device in project.devices]


def make_plan(primary, donor, plan, *, repair_edits=None):
    files = primary.files.copy()
    edits, imports, append = repair_edits if repair_edits is not None else {}, {}, {}
    if plan.get("suggestion"):
        choice = plan["suggestion"]
        record = primary.assistant.get(choice["id"])
        index = choice["index"]
        if not record or type(index) is not int or not 0 <= index < len(record["options"]):
            raise ProjectError("Выбранная рекомендация недоступна.")
        path = record["path"]
        module = primary.modules[path]
        call = next(n for n in ast.walk(module.tree) if isinstance(n, ast.Call)
                    and f"{path}:{n.lineno}:{n.col_offset}" == record["id"])
        edits[path] = [(*span(module.text, call), record["options"][index]["after"])]
    if plan.get("periods"):
        adjust_periods(primary, plan["periods"], edits)
    if plan.get("actions"):
        add_actions(primary, donor, plan["actions"], edits)
    if plan.get("device"):
        edit_device(primary, donor, files, plan["device"], edits, imports)
    if plan.get("comments"):
        add_comments(primary, edits)
    transfer = plan.get("transfer", [])
    if transfer and donor is None:
        raise ProjectError("Для переноса сначала добавьте второй проект.")
    for path in dict.fromkeys(item["id"] for item in transfer if item["type"] == "module"):
        if PurePosixPath(path).name == "main.py":
            raise ProjectError("Запуск второго проекта нужно подключать вручную. Выберите функцию или вспомогательный модуль.")
        add_module(donor, files, path, set())
    function_targets = set()
    for item in transfer:
        if item["type"] == "function":
            destination, pieces, function = copy_function(primary, donor, files, item)
            if destination in function_targets:
                raise ProjectError("За одну правку выберите одну переносимую функцию на модуль назначения.")
            function_targets.add(destination)
            append[destination] = pieces
            if item.get("activate"):
                activate_function(primary, item, destination, function, edits)
    if plan.get("commands"):
        targets, names = command_options(primary, donor)
        lookup = {item["id"]: item for item in targets}
        for change in plan["commands"]:
            target = lookup.get(change["id"])
            command = change["value"]
            if not target or command not in names:
                raise ProjectError("Выберите существующий вызов и команду из проектов.")
            if command != target["command"]:
                code = primary.modules[target["path"]].text
                edits.setdefault(target["path"], []).append((*span(code, target["node"]), repr(command)))

    diffs = []
    for path in sorted(set(edits) | set(imports) | set(append)):
        module = primary.modules[path]
        if files[path] != primary.files[path]:
            raise ProjectError(f"Несколько правок меняют версию {path}.")
        code = module.text
        eol = newline(code)
        if path in imports:
            point = find_insert_after_imports(module)
            prefix = eol if point and not code[:point].endswith(("\n", "\r")) else ""
            block = prefix + eol.join(sorted(imports[path])) + eol
            edits.setdefault(path, []).append((point, point, block))
        boundary = len(code)
        for start, end, replacement in sorted(edits.get(path, []), key=lambda edit: (edit[0], edit[1]), reverse=True):
            if end > boundary:
                raise ProjectError(f"В {path} две операции меняют одну строку.")
            code = code[:start] + replacement + code[end:]
            boundary = start
        if path in append:
            pieces = [eol.join(piece.splitlines()) for piece in append[path]]
            code = insertable(code) + eol * 3 + (eol * 2).join(pieces) + eol
        try:
            compile(code, path, "exec")
            files[path] = code.encode(module.encoding)
        except (SyntaxError, UnicodeError) as error:
            raise ProjectError(f"Правку {path} нельзя сохранить в исходной кодировке или синтаксисе: {error}") from error
    if not any(primary.files.get(path) != data for path, data in files.items()):
        raise ProjectError("Выберите хотя бы одно изменение.")
    collect_files(files.items())
    if plan.get("preserve") or plan.get("actions") or plan.get("suggestion"):
        updated = Analysis(primary.name, files)
        if hardware(primary) != hardware(updated):
            raise ProjectError("Правка меняет объявления оборудования или подключения. Выберите перенос отдельных команд на существующие устройства.")
    for path, data in sorted(files.items(), key=lambda item: (PurePosixPath(item[0]).name != "main.py", item[0])):
        if primary.files.get(path) == data:
            continue
        before = primary.modules[path].text if path in primary.modules else ""
        if path in primary.modules:
            after = data.decode(primary.modules[path].encoding)
        elif donor and path in donor.modules:
            after = donor.modules[path].text
            try:
                compile(after, path, "exec")
            except SyntaxError as error:
                raise ProjectError(f"Скопированный модуль {path} содержит ошибку: {error}") from error
        else:
            after = ""
        patch = list(difflib.unified_diff(before.splitlines(), after.splitlines(),
                                        fromfile=path if before else "/dev/null", tofile=path, lineterm=""))
        limit = len(patch) if repair_edits is not None else 450
        diffs.append({"path": path, "mode": "Изменён" if path in primary.files else "Добавлен",
                      "diff": "\n".join(patch[:limit]), "truncated": len(patch) > limit})
    return files, diffs


def pack(files):
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for path, data in sorted(files.items()):
            archive.writestr(path, data)
    return output.getvalue()


def parse_request(text):
    result = {"fields": {}}
    for line in text.splitlines():
        key, separator, value = line.partition(":")
        if not separator:
            continue
        key = key.strip().lower()
        value = value.strip().strip("«»\"")
        if key in {"модель", "новая модель"}:
            result["model"] = value
        elif key in {"способ управления", "управление", "интерфейс", "подключение"}:
            result["method"] = value
        else:
            fields = {"ip": "Адрес", "ip-адрес": "Адрес", "адрес": "Адрес", "порт": "Порт",
                      "протокол": "Протокол", "скорость": "Скорость"}
            if key in fields:
                result["fields"][fields[key]] = value
    if "model" not in result:
        model = re.search(r"(?:на\s+модель\s+|новая\s+модель\s+|замен\w*[^.!?\n]{0,80}?\s+на\s+(?:модель\s+)?)[«\"]?([^»\";,\n.!?]+)", text, re.I)
        if model:
            result["model"] = re.split(r"\s+(?:с\s+управлением|через|подключени\w*|управлени\w*|и\s+сохрани\w*)\b",
                                       model[1], maxsplit=1, flags=re.I)[0].strip()
    if "method" not in result:
        method = re.search(r"\b(RS[\s-]?(?:232|422|485)|TCP/IP|TCP|UDP|SSH|Ethernet|HDMI|ИК|IR)\b", text, re.I)
        if method:
            result["method"] = method[1]
    return result
