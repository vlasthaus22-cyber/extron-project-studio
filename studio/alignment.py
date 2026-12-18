"""Сопоставление сценариев по образцу. Правки строятся только из загруженных исходников."""
import ast
from collections import Counter, defaultdict
from dataclasses import dataclass

from .analyze import Analysis, EVENTS, dotted, resolve_alias
from .changes import MODEL_CLASSES, action_catalog, hardware, make_plan, newline, span
from .equipment import local_path
from .project import ProjectError
from .transfer_logic import combine_changes, extend_plan


UI = {"ShowPage": {"UIDevice"}, "ShowPopup": {"UIDevice"}, "HidePopup": {"UIDevice"},
      "SetText": {"Label", "Button"}, "SetLevel": {"Level", "Slider"}, "SetState": {"Button"}}
LABELS = {"Power": "Питание", "Volume": "Громкость", "AudioMute": "Отключение звука",
          "Input": "Выбор входа", "VideoMute": "Отключение видео", "ShowPage": "Страница",
          "ShowPopup": "Открыть окно", "HidePopup": "Закрыть окно", "SetText": "Текст",
          "SetLevel": "Уровень", "SetState": "Состояние кнопки"}


@dataclass
class Step:
    device: tuple
    command: str
    slot: tuple
    label: str
    path: str
    statement: ast.Expr
    anchor: ast.stmt


def describe(action):
    call = ast.parse(action["command"], mode="eval").body
    method = action["method"]
    if call.keywords or not call.args:
        raise ValueError("Команда с именованными или неизвестными параметрами требует проверки.")
    if method in ("Set", "Update"):
        first = call.args[0]
        if not isinstance(first, ast.Constant) or type(first.value) is not str:
            raise ValueError("Название команды вычисляется во время работы.")
        key = first.value
        if ((method == "Set" and len(call.args) not in (2, 3)) or
                (method == "Update" and len(call.args) > 2)):
            raise ValueError("Проверьте параметры команды драйвера.")
        label = LABELS.get(key, key)
        if method == "Update":
            return (method, key), "Запрос · " + label
        value = ast.unparse(call.args[1])
    else:
        key, value = "", ast.unparse(call.args[0])
        label = LABELS[method]
    return (method, key), label + " · " + {"'On'": "вкл.", "'Off'": "выкл."}.get(value, value)


def params(fn):
    args = fn.args
    return {p.arg for p in args.posonlyargs + args.args + args.kwonlyargs +
            [a for a in (args.vararg, args.kwarg) if a]}


class Index:
    """Разрешаем только прямые команды и линейные вызовы простых локальных функций."""
    def __init__(self, project):
        self.project = project
        self.actions = {a["id"]: a for a in action_catalog(project)}
        self.devices, self.functions, self.events = {}, {}, {}
        self.writes = {}
        for path, module in project.modules.items():
            writes = Counter(n.id for n in ast.walk(module.tree)
                             if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)))
            for node in module.tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    writes[node.name] += 1
                    if isinstance(node, ast.FunctionDef):
                        self.functions[path, node.name] = node
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    writes.update(a.asname or a.name.split(".")[0] for a in node.names)
            self.writes[path] = writes
        for device in project.devices:
            d = device.info
            if d["moduleLevel"] and d["name"].isidentifier() and self.writes[d["path"]][d["name"]] == 1:
                self.devices[d["path"], d["name"]] = d
        declared = self.devices.copy()
        for path, module in project.modules.items():
            for node in module.tree.body:
                if not isinstance(node, ast.ImportFrom) or not node.module:
                    continue
                origin = local_path(project.modules, path, "." * node.level + node.module)
                for item in node.names:
                    alias = item.asname or item.name
                    if (origin, item.name) in declared and self.writes[path][alias] == 1:
                        self.devices[path, alias] = declared[origin, item.name]
        self.used = set()
        for block in project.blocks:
            if not block["triggers"]:
                continue
            path, name = block["path"], block["name"]
            fn = self.functions.get((path, name))
            trigger = block["triggers"][0]
            key = f"{path}:{name}"
            event = dict(id=key, path=path, name=name, line=block["line"], trigger=trigger,
                         label=f"{trigger['text']} · {name}", fn=fn, steps=[], reason="")
            self.events[key] = event
            if (not fn or not block["transferable"] or len(block["triggers"]) != 1
                    or len(fn.decorator_list) != 1 or trigger.get("status")
                    or trigger["key"] not in EVENTS or trigger["key"] in {"Repeated", "ReceiveData"}
                    or not trigger.get("receiver", "").isidentifier()):
                event["reason"] = "Таймеры, статусы, частые и составные события настраиваются отдельно."
                continue
            try:
                self.trace(path, fn, {}, [], event["steps"], None)
                self.used.update((self.devices[s.device]["id"], s.slot, s.command) for s in event["steps"])
            except (ValueError, SyntaxError) as error:
                event["reason"] = str(error)

    def trace(self, path, fn, bindings, stack, steps, anchor):
        if fn in stack or len(stack) >= 8 or self.writes[path][fn.name] != 1:
            raise ValueError("Обработчик неоднозначен или содержит рекурсию.")
        module = self.project.modules[path]
        body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
        if not body or body[0].lineno == fn.lineno:
            raise ValueError("Нужен многострочный обработчик.")
        for stmt in body:
            if isinstance(stmt, ast.Pass):
                continue
            if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
                raise ValueError("Есть условия, вычисления или циклы. Переносите логику с проверкой условий.")
            if len(steps) >= 300:
                raise ValueError("Слишком длинная цепочка действий.")
            call = stmt.value
            action = self.actions.get(f"{path}:{call.lineno}:{call.col_offset}")
            if action:
                for arg in call.args:
                    if isinstance(arg, ast.Name) and (arg.id in params(fn) or self.writes[path][arg.id] != 1):
                        raise ValueError("Параметр команды может меняться.")
                name = action["receiver"]
                device = bindings.get(name, (path, name))
                if (name in params(fn) and name not in bindings) or device not in self.devices:
                    raise ValueError("Не удалось однозначно определить устройство команды.")
                slot, label = describe(action)
                if self.devices[device]["family"] not in UI.get(slot[0], MODEL_CLASSES):
                    raise ValueError("Для команды нужно проверить тип оборудования.")
                steps.append(Step(device, action["command"], slot, label, path, stmt, anchor or stmt))
                continue
            name = dotted(call.func)
            target = resolve_alias(name, module.aliases)
            prefix, _, symbol = target.rpartition(".")
            dest = local_path(self.project.modules, path, prefix) if prefix else path
            child = self.functions.get((dest, symbol))
            if (not child or child.decorator_list or call.keywords or name.split(".")[0] in params(fn)
                    or self.writes[path][name.split(".")[0]] != 1
                    or not all(isinstance(a, ast.Name) for a in call.args)
                    or len(call.args) != len(params(child)) or child.args.kwonlyargs
                    or child.args.vararg or child.args.kwarg):
                raise ValueError("Есть вызов с неизвестными зависимостями или динамическими параметрами.")
            args = child.args.posonlyargs + child.args.args
            mapped = {p.arg: bindings.get(a.id, (path, a.id)) for p, a in zip(args, call.args)}
            if any(a.id in params(fn) and a.id not in bindings for a in call.args):
                raise ValueError("Неизвестно, какое устройство получит функция.")
            length = len(steps)
            self.trace(dest, child, mapped, stack + [fn], steps, anchor or stmt)
            if len(steps) == length:
                raise ValueError("Не удалось восстановить действия вспомогательной функции.")


def choose_event(source, possible):
    trigger = source["trigger"]
    same = [e for e in possible if e["name"] == source["name"]
            or e["trigger"]["receiver"] == trigger["receiver"]]
    return same[0]["id"] if len(same) == 1 else ""


def row_state(step, target, device):
    matches = [(i, s) for i, s in enumerate(target["steps"])
               if s.device == (target["path"], device) and s.slot == step.slot]
    if not matches:
        return "add", None, ""
    if len(matches) > 1:
        return "manual", None, "В обработчике несколько похожих команд."
    index, old = matches[0]
    if old.command == step.command:
        return "same", index, "Уже есть"
    if old.statement is not old.anchor:
        return "manual", None, "Старая команда находится в общей функции."
    if step.slot[0] in {"Set", "Update"}:
        a, b = [ast.parse(s.command, mode="eval").body for s in (step, old)]
        if step.slot[0] == "Update" or [ast.dump(x) for x in a.args[2:]] != [ast.dump(x) for x in b.args[2:]]:
            return "manual", None, "Разные каналы или уточнения команды."
    return "replace", index, "Заменить · " + old.command


def evidence(dest, target, step, name):
    device = dest.devices[target["path"], name]
    if (device["id"], step.slot, step.command) in dest.used:
        return "Такой вызов уже есть в другом сценарии."
    if step.slot[0] in {"ShowPage", "ShowPopup", "HidePopup"}:
        return "Проверьте наличие страницы или окна на панели."
    if step.slot[0] in UI:
        return "Проверьте допустимое значение элемента панели."
    capabilities = [c for c in device.get("capabilities", []) if (c["method"], c["command"]) == step.slot]
    if any(c["evidence"] == "Метод драйвера" for c in capabilities):
        return "Метод найден в драйвере. Проверьте значение."
    if capabilities or any(uid == device["id"] and slot == step.slot for uid, slot, _ in dest.used):
        return "Команда уже встречается в проекте. Проверьте значение."
    return "Поддержка команды драйвером не подтверждена."

def device_mapping(source, dest, event, target, request):
    options, mapped = [], {}
    for step in event["steps"]:
        if step.device in mapped:
            continue
        _, name = step.device
        family = source.devices[step.device]["family"]
        choices = [{"id": n, "label": f"{n} · {d['manualModel'] if d.get('manualModel') else d['model'] or d['kind']}"}
                   for (path, n), d in dest.devices.items() if path == target["path"] and n not in params(target["fn"])
                   and (family == d["family"] or family in MODEL_CLASSES and d["family"] in MODEL_CLASSES)]
        names = [c["id"] for c in choices]
        default = name if name in names else names[0] if len(names) == 1 else ""
        key = f"{event['id']}:{step.device[0]}:{name}"
        selected = request.get("devices", {}).get(key, default)
        if selected and selected not in names:
            raise ProjectError("Выберите устройство из доступных в обработчике.")
        mapped[step.device] = selected
        options.append(dict(key=key, label=name, choices=choices, selected=selected))
    return options, mapped


def build_plan(dest, source, request):
    groups, edits = [], {}
    for event in source.events.values():
        key = event["id"]
        group = {k: event[k] for k in ("id", "path", "line", "label", "reason")}
        group.update(rows=[], devices=[], choices=[], selected="", examples=[s.label for s in event["steps"]])
        groups.append(group)
        if event["reason"] or not event["steps"]:
            group["reason"] = event["reason"] or "Нет самостоятельных команд."
            continue
        possible = [t for t in dest.events.values() if not t["reason"]
                    and t["trigger"]["key"] == event["trigger"]["key"]]
        group["choices"] = [{k: t[k] for k in ("id", "path", "line", "label")} for t in possible]
        if not possible:
            group["reason"] = "Нет простого обработчика с тем же событием. Проверьте кнопки и условия."
            continue
        selected = request.get("events", {}).get(key, choose_event(event, possible))
        group["selected"] = selected
        if not selected:
            group["reason"] = "Выберите, какое событие должно запускать эти действия."
            continue
        target = next((t for t in possible if t["id"] == selected), None)
        if not target:
            raise ProjectError("Обработчик не подходит для этого события.")
        group["devices"], mapped = device_mapping(source, dest, event, target, request)
        counts = Counter((mapped[s.device], s.slot) for s in event["steps"])
        positions = {}
        for i, step in enumerate(event["steps"]):
            device = mapped[step.device]
            if not device:
                kind, index, reason = "manual", None, "Нужно выбрать подходящее устройство."
            elif counts[device, step.slot] > 1:
                kind, index, reason = "manual", None, "На устройстве есть несколько команд одного типа."
            else:
                kind, index, reason = row_state(step, target, device)
            if index is not None:
                positions[i] = index
            row = dict(id=f"{key}:{i}", kind=kind, device=device, label=step.label, command=step.command,
                       reason=reason, path=step.path, line=step.statement.lineno)
            if kind in {"add", "replace"}:
                row["evidence"] = evidence(dest, target, step, device)
            group["rows"].append(row)
        order = list(positions.values())
        if order != sorted(order):
            group["reason"] = "Действия уже идут в другом порядке. Проверьте последовательность вручную."
        for i, row in enumerate(group["rows"]):
            if row["kind"] not in ("add", "replace"):
                continue
            before = [v for k, v in positions.items() if k < i]
            after = [v for k, v in positions.items() if k > i]
            steps = target["steps"]
            if group["reason"] or (before and after and steps[before[-1]].anchor is steps[after[0]].anchor):
                row.update(kind="manual", reason="Нельзя изменить порядок внутри общей функции.")
                continue
            if row["kind"] == "replace":
                anchor = steps[positions[i]].statement
            else:
                anchor = steps[after[0]].anchor if after else None
            edits[row["id"]] = (target, row, anchor)
    for warning in source.project.warnings:
        groups.append(dict(id="", label="Ошибка разбора образца", path=warning["path"], line=warning["line"],
                           reason=warning["message"], devices=[], choices=[], rows=[], examples=[], selected=""))
    extend_plan(dest, source, request, groups, edits)
    return groups, edits


def proposals(project, donor, request):
    groups, _ = build_plan(Index(project), Index(donor), request)
    return {"groups": groups}


def change_span(module, target, row, anchor):
    text = module.text
    call = row["device"] + "." + row["command"]
    if row["kind"] == "replace":
        return (*span(text, anchor.value), call)
    stmt = anchor or target["fn"].body[-1]
    lines = text.splitlines(keepends=True)
    line = lines[stmt.lineno - 1]
    indent = line[:len(line) - len(line.lstrip())]
    eol = newline(text)
    if anchor:
        if len(indent.encode()) != stmt.col_offset:
            raise ProjectError("На одной строке несколько действий. Разделите команды перед переносом.")
        point = sum(map(len, lines[:stmt.lineno - 1]))
        return point, point, indent + call + eol
    point = sum(map(len, lines[:stmt.end_lineno]))
    return point, point, ("" if text[:point].endswith(("\r", "\n")) else eol) + indent + call + eol


def align(project, donor, request):
    """Build edits afresh, re-read the copy and confirm every requested match."""
    source = Index(donor)
    groups, available = build_plan(Index(project), source, request)
    selection = request.get("selected")
    if not isinstance(selection, list) or not selection or not set(selection) <= available.keys():
        raise ProjectError("Выберите доступные действия и проверьте соответствия заново.")
    selected = set(selection)
    edits, applied, owners = defaultdict(list), [], {}
    registrations = set()
    for group in groups:
        for row in group["rows"]:
            if row["id"] not in selected:
                continue
            if row["kind"] == "logic":
                block = available[row["id"]]
                if block["conflict"] in registrations:
                    raise ProjectError("Выбраны пересекающиеся события, таймеры или подписки.")
                registrations.add(block["conflict"])
                if group["block"] == "event":
                    if group["selected"] in owners:
                        raise ProjectError("Два сценария назначены одному обработчику.")
                    owners[group["selected"]] = group["id"]
                edits[block["path"]].extend(block["changes"])
                applied.append(dict(title=row["label"], action=row["reason"], path=block["path"], line=block["line"]))
                continue
            target, row, anchor = available[row["id"]]
            if owners.setdefault(target["id"], group["id"]) != group["id"]:
                raise ProjectError("Для разных сценариев образца выберите разные события проекта.")
            path = target["path"]
            start, end, code = change_span(project.modules[path], target, row, anchor)
            changes = edits[path]
            if changes and start == end and changes[-1][:2] == (start, end):
                changes[-1] = (start, end, changes[-1][2] + code)
            else:
                changes.append((start, end, code))
            verb = "Добавлено" if row["kind"] == "add" else "Заменено"
            applied.append(dict(title=row["label"], action=f"{verb} · {target['label']} → {row['device']}. " + row["evidence"],
                                path=path, line=anchor.lineno if anchor else target["fn"].body[-1].end_lineno))
    combine_changes(edits)
    files, diffs = make_plan(project, None, {}, repair_edits=edits)
    updated = Analysis(project.name.removesuffix(" · исправлено") + " · исправлено", files, archived=project.archived)
    if hardware(updated) != hardware(project):
        raise ProjectError("Изменились устройства или подключения. Перенос отменён.")

    def issues(p):
        return Counter((i["kind"], i["path"], i["title"]) for i in p.issues)

    if issues(updated) - issues(project):
        raise ProjectError("После переноса появились новые замечания. Проверьте команды и переносите их по одной.")
    for original, copy in zip(project.devices, updated.devices):
        if original.info.get("manualModel"):
            copy.info["manualModel"] = original.info["manualModel"]
    # An unselected row can point at an event that now contains a whole block.
    # Do not let that stale suggestion invalidate a different, selected transfer.
    events = dict(request.get("events", {}))
    converted = {g["selected"] for g in groups if g.get("block") == "event"
                 and owners.get(g["selected"]) == g["id"]}
    for group in groups:
        if group["selected"] in converted and owners[group["selected"]] != group["id"]:
            events[group["id"]] = ""
    checked, _ = build_plan(Index(updated), source, dict(request, events=events))
    matched = {r["id"] for g in checked for r in g["rows"] if r["kind"] == "same"}
    if not selected <= matched or any(g["reason"] and g["id"] in owners.values() for g in checked):
        raise ProjectError("Повторная проверка не подтвердила состав и порядок выбранных действий.")
    gaps = []
    for group in checked:
        if group["reason"]:
            gaps.append(f"{group['label']} — {group['reason']}")
        for row in group["rows"]:
            if row["kind"] != "same":
                reason = "обработчик не выбран" if row["kind"] == "logic" else row["reason"] or "не добавлено"
                gaps.append(f"{group['label']} · {row['label']} — {reason}")
    return updated, dict(scope="По образцу · " + donor.name, files=diffs, applied=applied, gaps=gaps,
                         before=len(project.issues), after=len(updated.issues), remaining=updated.issues,
                         matched=len(matched), skipped=[])
