"""Evidence-based suggestions. All edits are re-derived from the uploaded AST."""
import ast
from collections import defaultdict

from .analyze import dotted, local_path, resolve_alias


def call_id(path, node):
    return f"{path}:{node.lineno}:{node.col_offset}"


def driver_methods(module, cls):
    """Only direct methods and methods of unambiguous in-file bases."""
    classes = {n.name: n for n in module.tree.body if isinstance(n, ast.ClassDef)}
    queue, seen = [cls], set()
    methods = {}
    while queue:
        name = queue.pop()
        if name not in classes or name in seen:
            continue
        seen.add(name)
        for node in classes[name].body:
            if isinstance(node, ast.FunctionDef):
                methods.setdefault(node.name, node.lineno)
        queue.extend(dotted(b) for b in classes[name].bases)
    return methods


def analyze_commands(project):
    bindings, use, names = defaultdict(set), defaultdict(list), defaultdict(list)
    for dev in project.devices:
        d = dev.info
        names[d["path"], d["name"]].append(d["id"])
    by_id = {dev.info["id"]: dev.info for dev in project.devices}
    for scenario in project.scenarios:
        for step in scenario["steps"]:
            if "column" not in step:
                continue
            uid = f"{step['path']}:{step['line']}:{step['column']}"
            use[uid].append(scenario["name"])
            bindings[uid].add((step["receiverPath"], step["receiver"]))
    methods = {}
    for d in by_id.values():
        prefix, _, cls = d["driver"].rpartition(".")
        file = local_path(project.modules, d["path"], prefix) if prefix else d["path"]
        if file:
            if (file, cls) not in methods:
                methods[file, cls] = driver_methods(project.modules[file], cls)
            d["driverPath"] = file if methods[file, cls] else None
        d["capabilities"] = []
        for method, line in methods.get((file, cls), {}).items():
            for kind in ("Set", "Update"):
                if method.startswith(kind) and len(method) > len(kind):
                    d["capabilities"].append(dict(method=kind, command=method[len(kind):], path=file,
                                                  line=line, evidence="Метод драйвера"))
        d["subscription"] = "SubscribeStatus" in methods.get((file, cls), {})

    calls, samples, duplicates, guards = {}, defaultdict(dict), set(), {}
    for path, module in project.modules.items():
        handlers = {b["line"] for b in module.blocks if len(b["triggers"]) == 1 and b["triggers"][0].get("status")}
        for fn in module.tree.body:
            if (not isinstance(fn, ast.FunctionDef) or fn.lineno not in handlers or fn.decorator_list
                    or len(fn.args.args) != 3 or len(fn.body) != 1 or not isinstance(fn.body[0], ast.Expr)):
                continue
            call = fn.body[0].value
            if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute)
                    or call.func.attr not in ("SetState", "SetText", "SetLevel") or call.keywords
                    or len(call.args) != 1 or not isinstance(call.args[0], ast.Name)
                    or call.args[0].id != fn.args.args[1].arg or call.lineno == fn.lineno):
                continue
            arg = call.args[0].id
            if ("_studio_value" in module.text or fn.name in {a.arg for a in fn.args.args}
                    or not isinstance(call.func.value, ast.Name) or call.col_offset > 64):
                continue
            indent = module.text.splitlines()[call.lineno - 1][:call.col_offset]
            if not indent.isspace():
                continue
            eol = "\r\n" if "\r\n" in module.text else "\n"
            guards[call_id(path, call)] = (f"if not hasattr({fn.name}, '_studio_value') or {fn.name}._studio_value != {arg}:"
                                           f"{eol}{indent}    {ast.unparse(call)}"
                                           f"{eol}{indent}    {fn.name}._studio_value = {arg}")
        for node in ast.walk(module.tree):
            for _, group in ast.iter_fields(node):
                if not isinstance(group, list):
                    continue
                prev = None
                for stmt in group:
                    if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
                        prev = None
                        continue
                    call = stmt.value
                    if not isinstance(call.func, ast.Attribute):
                        prev = None
                        continue
                    method = call.func.attr
                    if method not in ("Update", "Set", "WriteStatus", "SetText", "SetState", "SetLevel"):
                        prev = None
                        continue
                    uid = call_id(path, call)
                    signature = ast.dump(call)
                    simple = not call.keywords and all(isinstance(a, ast.Constant) for a in call.args)
                    if simple and prev == signature and isinstance(call.func.value, ast.Name):
                        duplicates.add(uid)
                    prev = signature
                    receiver = dotted(call.func.value)
                    ref = resolve_alias(receiver, module.aliases)
                    prefix, _, symbol = ref.rpartition(".")
                    imported = local_path(project.modules, path, prefix) if prefix else None
                    default = (imported, symbol) if imported else (path, receiver)
                    refs = bindings.get(uid, {default})
                    ids = names.get(next(iter(refs)), []) if len(refs) == 1 else []
                    device = by_id.get(ids[0]) if len(ids) == 1 else None
                    command = call.args[0].value if call.args and isinstance(call.args[0], ast.Constant) else None
                    direct = bool(receiver and all(p.isidentifier() for p in receiver.split(".")))
                    valid = (direct and device and simple and isinstance(command, str) and
                             ((method == "Update" and len(call.args) == 1) or
                              (method == "Set" and len(call.args) == 2)))
                    record = dict(id=uid, path=path, line=call.lineno, before=ast.unparse(call),
                                  device=device["id"] if device else "", method=method, scenarios=sorted(set(use[uid])),
                                  options=[], notes=[])
                    calls[uid] = (record, call, valid)
                    if valid:
                        args = ", ".join(ast.unparse(a) for a in call.args)
                        origin = dict(path=path, line=call.lineno, evidence="Вызов на этом устройстве")
                        samples[device["id"], method][args] = origin
                        if not any(x["command"] == command and x["method"] == method for x in device["capabilities"]):
                            device["capabilities"].append(dict(method=method, command=command, **origin))
    for uid, (record, call, valid) in calls.items():
        def propose(label, after, impact, origin):
            record["options"].append(dict(label=label, after=after, impact=impact, **origin))

        method = record["method"]
        if uid in guards and by_id.get(record["device"], {}).get("family") in ("Button", "Level", "Label", "Slider"):
            propose("Обновлять индикацию только при изменении", guards[uid],
                    "Первое значение передаётся всегда. После переподключения потребуется сброс сохранённого значения.",
                    dict(path=record["path"], line=record["line"], evidence="Обработчик подписки с одним действием"))
        if uid in duplicates and dotted(call.func.value):
            propose("Убрать повтор", "pass", "Останется предыдущая команда. Проверьте, не нужен ли повтор.",
                    dict(path=record["path"], line=record["line"], evidence="Идентичные вызовы подряд"))
        if valid:
            device = by_id[record["device"]]
            choices = dict(samples[device["id"], method])
            if method == "Update":
                for cap in device["capabilities"]:
                    if cap["method"] == method:
                        choices.setdefault(repr(cap["command"]), cap)
            for args, origin in choices.items():
                if len(record["options"]) >= 40:
                    record["notes"].append("Показаны первые 40 вариантов для этого вызова.")
                    break
                after = f"{ast.unparse(call.func)}({args})"
                if after == record["before"]:
                    continue
                impact = ("Прежний статус больше не запрашивается здесь. Проверьте индикацию на панели."
                          if method == "Update" else "Изменятся действие или значение. Проверьте порядок команд.")
                propose("Заменить вызов", after, impact, origin)
                if method == "Update":
                    propose("Запросить оба статуса", record["before"] + "; " + after,
                            "Сохранится первый запрос. Число запросов на этом шаге удвоится.", origin)
        if method == "Update":
            device = by_id.get(record["device"], {})
            if device and call.args and isinstance(call.args[0], ast.Constant):
                record["feedback"] = [i for i, scenario in enumerate(project.scenarios)
                                      if scenario["path"] == device["path"] and
                                      scenario["steps"][0].get("status") == call.args[0].value and
                                      scenario["steps"][0]["receiver"] == device["name"]]
            if record.get("feedback"):
                record["notes"].append("На этот статус уже есть подписка. Проверьте, как поступают ответы без опроса.")
            elif device.get("subscription"):
                record["notes"].append("В драйвере есть SubscribeStatus. Сверьте обработчик, параметры и источник обновлений перед отключением опроса.")
            else:
                record["notes"].append("Поддержка подписки не подтверждена. Сначала проверьте период опроса.")
        if method in ("SetText", "SetState", "SetLevel", "WriteStatus"):
            record["notes"].append("Сравните со старым значением перед обновлением. Первый статус и синхронизацию после переподключения сохраните.")
    return {uid: record for uid, (record, _, _) in calls.items()}
