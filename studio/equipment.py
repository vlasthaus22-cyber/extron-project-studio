"""Static lookups for wiring and module edges. Never import a project module."""
import ast
import configparser
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import PurePosixPath


def local_path(modules, owner, name):
    depth = len(name) - len(name.lstrip("."))
    base = PurePosixPath(owner).parent
    if depth > len(base.parts) + 1:
        return
    for _ in range(max(depth - 1, 0)):
        base = base.parent
    stem = name.lstrip(".").replace(".", "/")
    paths = [str(base / stem)] if depth else [stem, str(base / stem)]
    for path in paths:
        for option in (path + ".py", path + "/__init__.py"):
            if option in modules:
                return option


def imported_devices(project):
    """Resolve local module aliases and unambiguous star imports without importing Python."""
    devices = defaultdict(dict)
    for item in project.devices:
        d = item.info
        if d["moduleLevel"] and d["name"].isidentifier():
            devices[d["path"]][d["name"]] = d
    return imported_members(project.modules, devices)


def imported_members(modules, members):
    result = defaultdict(dict)
    written = {}
    for path, module in modules.items():
        counts = Counter()
        for node in ast.walk(module.tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                counts[node.id] += 1
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                counts[node.name] += 1
            elif isinstance(node, ast.alias):
                counts[node.asname or node.name.split(".")[0]] += 1
        written[path] = counts
    for path, module in modules.items():
        for node in module.tree.body:
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            prefix = ""
            if isinstance(node, ast.ImportFrom):
                prefix = "." * node.level + (node.module + "." if node.module else "")
            for item in node.names:
                star = item.name == "*"
                alias = item.asname or item.name
                root = alias.split(".")[0]
                if written[path][root] != 1:
                    continue
                if isinstance(node, ast.ImportFrom) and node.module and not star:
                    source = local_path(modules, path, prefix[:-1])
                    if item.name in members.get(source, {}) and written[source][item.name] == 1:
                        result[path][alias] = members[source][item.name]
                        continue
                origin = local_path(modules, path, prefix[:-1] if star else prefix + item.name)
                if not origin or (star and written[origin]["__all__"]):
                    continue
                for name, info in members.get(origin, {}).items():
                    if written[origin][name] != 1:
                        continue
                    if star and (name.startswith("_") or written[path][name]):
                        continue
                    result[path][name if star else alias + "." + name] = info
    return result


def module_links(modules, module):
    links = {}
    for node in module.imports:
        for item in node.names:
            prefix = "." * node.level + (node.module or "") if isinstance(node, ast.ImportFrom) else ""
            full = prefix + ("." if prefix and not prefix.endswith(".") else "") + item.name
            path = local_path(modules, module.path, full)
            if not path and prefix:
                path = local_path(modules, module.path, prefix)
            if path:
                links[path] = node.lineno
    return [{"path": path, "line": line} for path, line in links.items()]


def key(name):
    return re.sub(r"[\s_-]", "", str(name)).casefold()


def records(files, documents):
    """Match only explicitly named records, including keyed JSON and XML attributes."""
    index = defaultdict(list)

    def store(row, path, name=""):
        row = {key(k): str(v) for k, v in row.items() if isinstance(v, (str, float, int))}
        ident = next((row[x] for x in ("alias", "devicealias", "псевдоним", "name", "имя", "id")
                      if x in row), name)
        if ident:
            index[str(ident).casefold()].append((path, row))

    def visit(data, path, name="", depth=0):
        if depth > 12:
            return
        if isinstance(data, dict):
            store(data, path, name)
            for k, value in data.items():
                visit(value, path, k, depth+1)
        elif isinstance(data, list):
            for value in data:
                visit(value, path, depth=depth+1)

    for path, data in files.items():
        ext = PurePosixPath(path).suffix.lower()
        if len(data) > 2_000_000 or ext not in (".json", ".ini", ".xml", ".config", ".cfg", ".gs"):
            continue
        try:
            text = data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
            if ext == ".json":
                documents[path] = json.loads(text)
                visit(documents[path], path)
            elif text.lstrip().startswith("<"):
                if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
                    continue
                for element in ET.fromstring(text).iter():
                    row = {child.tag.split("}")[-1]: child.text for child in element if not len(child)}
                    store({**row, **element.attrib}, path)
            else:
                ini = configparser.ConfigParser(interpolation=None)
                ini.read_string(text)
                for name in ini.sections():
                    store(ini[name], path, name)
        except (ValueError, RecursionError, ET.ParseError, configparser.Error):
            continue
    return index


class StaticValues:
    def __init__(self, modules, documents):
        self.modules = modules
        self.documents = documents
        self.defs = defaultdict(dict)
        for path, module in modules.items():
            for node in module.tree.body:
                if isinstance(node, ast.ClassDef) and not node.decorator_list:
                    self.defs[path][node.name] = node
                if isinstance(node, (ast.Assign, ast.AnnAssign)):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    for t in targets:
                        if isinstance(t, ast.Name):
                            self.defs[path][t.id] = node.value
            # A reassignment, conditional write or mutation makes a global ambiguous.
            written = set()
            for node in ast.walk(module.tree):
                if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                    if node.id in written:
                        self.defs[path].pop(node.id, None)
                    written.add(node.id)
                if isinstance(node, (ast.Subscript, ast.Attribute)) and isinstance(node.ctx, ast.Store):
                    if isinstance(node.value, ast.Name):
                        self.defs[path].pop(node.value.id, None)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in (
                        "update", "pop", "clear", "append", "extend", "setdefault"):
                    if isinstance(node.func.value, ast.Name):
                        self.defs[path].pop(node.func.value.id, None)

    def resolve(self, path, expr, blocked):
        self.budget = 160
        self.blocked = blocked
        self.owner = path
        try:
            val, file, line = self.lookup(path, expr, (), 0)
            if type(val) in (str, int, float, bool) and len(str(val)) <= 1024:
                return val, ({"path": file, "line": line} if line else {"path": file, "config": True})
        except (KeyError, ValueError, IndexError, TypeError, RecursionError, OverflowError):
            pass

    def lookup(self, path, node, keys, depth):
        self.budget -= 1
        if self.budget < 0 or depth > 24 or node is None:
            raise ValueError

        def sub(expr, more=()):
            return self.lookup(path, expr, more, depth + 1)

        if isinstance(node, ast.Subscript):
            return sub(node.value, (sub(node.slice)[0], *keys))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
            if node.func.attr == "get":
                return sub(node.func.value, (sub(node.args[0])[0], *keys))
            if (isinstance(node.func.value, ast.Name) and node.func.value.id == "json"
                    and node.func.attr == "load" and isinstance(node.args[0], ast.Call)):
                opened = node.args[0]
                if isinstance(opened.func, ast.Name) and opened.func.id == "open" and opened.args:
                    # Look up uploaded bytes only. No path supplied by a project is opened.
                    file = sub(opened.args[0])[0]
                    data = self.documents[file]
                    for part in keys:
                        data = data[part]
                    return data, file, None
        if isinstance(node, ast.Attribute):
            return sub(node.value, (node.attr, *keys))
        if isinstance(node, ast.Name):
            if path == self.owner and node.id in self.blocked:
                raise ValueError
            alias = self.modules[path].aliases.get(node.id)
            if alias:
                target = local_path(self.modules, path, alias)
                if target and keys:
                    symbol, *keys = keys
                else:
                    prefix, _, symbol = alias.rpartition(".")
                    target = local_path(self.modules, path, prefix) if prefix else None
                if target:
                    return self.lookup(target, self.defs[target][symbol], tuple(keys), depth+1)
            expr = self.defs[path][node.id]
            if expr.lineno >= node.lineno:
                raise ValueError
            return sub(expr, keys)
        if keys:
            name, *tail = keys
            if isinstance(node, ast.ClassDef):
                matches = [item.value for item in node.body if isinstance(item, ast.Assign)
                           and any(isinstance(t, ast.Name) and t.id == name for t in item.targets)]
                if len(matches) == 1:
                    return sub(matches[0], tuple(tail))
            if isinstance(node, ast.Dict):
                for k, v in reversed(list(zip(node.keys, node.values))):
                    if sub(k)[0] == name:
                        return sub(v, tuple(tail))
            if isinstance(node, (ast.List, ast.Tuple)) and type(name) is int:
                return sub(node.elts[name], tuple(tail))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict":
                for item in node.keywords:
                    if item.arg == name:
                        return sub(item.value, tuple(tail))
            raise ValueError
        if isinstance(node, ast.Constant):
            val = node.value
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            a, b = sub(node.left)[0], sub(node.right)[0]
            val = a + b if isinstance(node.op, ast.Add) else a - b
        elif isinstance(node, ast.JoinedStr):
            val = "".join(str(sub(part)[0]) for part in node.values)
        elif isinstance(node, ast.FormattedValue) and node.format_spec is None and node.conversion == -1:
            return sub(node.value)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("str", "int") and len(node.args) == 1:
            val = (str if node.func.id == "str" else int)(sub(node.args[0])[0])
        else:
            raise ValueError
        if type(val) not in (str, int, float, bool) or len(str(val)) > 1024:
            raise ValueError
        return val, path, node.lineno


CONFIG_FIELDS = {
    "Модель": ("model", "modelname", "devicemodel", "модель"),
    "Адрес": ("address", "ip", "ipaddress", "host", "адрес"),
    "Порт": ("port", "порт"), "Протокол": ("protocol", "протокол"),
    "Производитель": ("manufacturer", "vendor", "brand", "производитель"),
    "Название": ("displayname", "label", "название"),
}


def enrich(project):
    modules = project.modules
    documents = {}
    config = records(project.files, documents)
    resolver = StaticValues(modules, documents)
    by_name = defaultdict(list)
    for device in project.devices:
        by_name[device.module.path, device.info["name"]].append(device.info)
    for dev in project.devices:
        info = dev.info
        path, name = info["path"], info["name"]
        origins, reasons = {}, {}
        info.update(origins=origins, reasons=reasons, conflicts=[])
        # A positional model is reliable only with an explicit signature in the local driver.
        if dev.model is None and not info["dynamic"] and info["family"].endswith("Class"):
            prefix, _, cls = dev.driver.rpartition(".")
            driver_path = local_path(modules, path, prefix) if prefix else path
            if driver_path:
                constructors = [fn for obj in modules[driver_path].tree.body
                                if isinstance(obj, ast.ClassDef) and obj.name == cls
                                for fn in obj.body if isinstance(fn, ast.FunctionDef) and fn.name == "__init__"]
                if len(constructors) == 1:
                    args = constructors[0].args
                    for param, expr in zip((args.posonlyargs + args.args)[1:], dev.call.args):
                        if param.arg.casefold() == "model":
                            dev.model = expr
                            info["positionalModel"] = True
                            dev.fields = {k: v for k, v in dev.fields.items() if v is not expr}
                            info["fields"] = [field for field in info["fields"] if field["name"] in dev.fields]
        fields = {f["name"]: f for f in info["fields"]}
        blocked = set()
        if not info["moduleLevel"]:
            for fn in ast.walk(dev.module.tree):
                if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.lineno <= info["line"] <= fn.end_lineno:
                    blocked.update(n.arg for n in ast.walk(fn) if isinstance(n, ast.arg))
                    blocked.update(n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
        for label, expr in {**dev.fields, "Модель": dev.model}.items():
            if expr is None:
                continue
            value = info["model"] if label == "Модель" else fields[label]["value"]
            if value == "Скрыто":
                continue
            origins[label] = {"path": path, "line": expr.lineno}
            if label in ("Контроллер", "Панель"):
                parent = ast.unparse(expr)
                prefix, _, tail = dev.module.aliases.get(parent, "").rpartition(".")
                ref = (local_path(modules, path, prefix), tail) if prefix else (path, parent)
                peers = by_name.get(ref, [])
                if len(peers) == 1:
                    info["parentId"] = peers[0]["id"]
                    fields[label]["value"] = peers[0]["name"]
                    origins[label] = {"path": peers[0]["path"], "line": peers[0]["line"]}
                    continue
            result = resolver.resolve(path, expr, blocked)
            if result:
                resolved, origins[label] = result
                if label == "Модель":
                    info["model"] = str(resolved)
                elif type(resolved) is not bool:
                    fields[label]["value"] = str(resolved)
            elif value.endswith(" (вычисляется)"):
                reasons[label] = ("Значение возвращает вызов при запуске" if isinstance(expr, ast.Call)
                                  else "Не удалось однозначно проследить значение") + " · " + ast.unparse(expr)[:160]
                if label == "Модель":
                    info["model"] = "Не задано"
                else:
                    fields[label]["value"] = "Не определено"
        alias = fields.get("Псевдоним", {}).get("value")
        matches = config.get((alias or name).casefold(), []) if alias != "Не определено" else []
        for label, keys in CONFIG_FIELDS.items():
            candidates = {row[k].strip(): file for file, row in matches for k in keys if row.get(k, "").strip()}
            if not candidates:
                continue
            old = info["model"] if label == "Модель" else fields.get(label, {}).get("value")
            if len(candidates) > 1 or old and old not in ("Не задано", "Не определено") and old not in candidates:
                info["conflicts"].append(f"{label} · сверьте код и конфигурацию ({', '.join(candidates.values())})")
                continue
            if old and old not in ("Не задано", "Не определено"):
                continue
            value, file = next(iter(candidates.items()))
            if label == "Модель":
                info["model"] = value
            elif label in fields:
                fields[label]["value"] = value
            else:
                info["fields"].append({"name": label, "value": value, "editable": False})
            origins[label] = {"path": file, "config": True}
            reasons.pop(label, None)
        if info["model"] == "Не задано" and info["family"] not in ("Button", "Slider", "Level", "Label", "Knob"):
            reasons.setdefault("Модель", "Порт не определяет модель оборудования" if info.get("parentId")
                               else "В коде и доступной конфигурации модель не найдена")
