"""Детерминированный виртуальный стенд. Один запрос воспроизводит журнал действий с нуля."""
import ast
import json
from collections import Counter, deque

from .alignment import Index
from .analyze import EVENTS, dotted, target_assign, resolve_alias
from .bench_review import RunReview, verify_replay
from .equipment import imported_members
from .inspection import argument, method
from .project import ProjectError
from .repairs import repair
from .transfer_logic import startup_subscriptions
from .virtual import Limit, Ref, Rules, Unsupported, compact, scalar


PANEL = {"ShowPage": "Страница", "ShowPopup": "Окно", "HidePopup": "Окно", "SetText": "Текст",
         "SetState": "Индикация", "SetLevel": "Уровень"}
NETWORK = {"Set", "Update", "WriteStatus", "ReadStatus"}
MICRO = 1_000_000
MAX_ACTIONS = 100
LOG_SIZE = 500


def seconds(t):
    return t / MICRO


def display(value):
    if isinstance(value, Ref):
        return value.key
    return (value if type(value) is str else json.dumps(compact(value), ensure_ascii=False))[:180]


def channel(qualifier):
    if qualifier is None or qualifier == {}:
        return ""
    if not isinstance(qualifier, dict) or len(qualifier) > 16:
        raise Unsupported("Канал должен быть задан словарём.")
    return json.dumps({str(scalar(k)): scalar(v) for k, v in qualifier.items()}, sort_keys=True, ensure_ascii=False)


def literal(node):
    if node is None:
        return None
    if isinstance(node, ast.Dict) and len(node.keys) <= 16 and None not in node.keys:
        return {scalar(literal(k)): scalar(literal(v)) for k, v in zip(node.keys, node.values)}
    if isinstance(node, ast.Constant):
        return scalar(node.value)
    raise Unsupported("Не удалось определить параметр регистрации.")


class Bench(Rules):
    def __init__(self, project):
        self.project = project
        self.review = RunReview(project)
        self.index = Index(project)
        self.stack, self.site, self.budget = [], ("", 1), 100_000
        self.time = self.tick = self.action = 0
        self.echo = self.limited = False
        self.bindings, self.devices, self.buttons, self.timers = {}, {}, {}, {}
        self.subscriptions, self.signals, self.panel = [], {}, {}
        self.log, self.counts = deque(maxlen=LOG_SIZE), Counter()
        self.samples, self.deliveries = Counter(), Counter()
        self.warnings, self.traffic, self.alerts = {}, {}, {}
        self.active = set()
        for path, names in project.imported_devices.items():
            for name, d in names.items():
                if (d["path"], d["name"]) in self.index.devices:
                    self.bindings[path, name] = Ref(d["path"] + ":" + d["name"])
        for (path, name), d in self.index.devices.items():
            ref = Ref(d["path"] + ":" + d["name"])
            self.bindings[path, name] = ref
            fields = {f["name"]: f["value"] for f in d["fields"]}
            self.devices[ref.key] = dict(id=ref.key, name=d["name"], family=d["family"], path=d["path"],
                                         line=d["line"], number=fields.get("Номер"), model=d["model"])
        for warning in project.warnings:
            self.warn("Файл пропущен при анализе.", (warning["path"], warning["line"]))
        self.bind_groups()
        for path, module in project.modules.items():
            self.discover(path, module)
        known = {(path, fn.lineno) for b in self.buttons.values() for path, fn in b["handlers"]}
        registered = {(t["path"], t["fn"].lineno) for t in self.timers.values()}
        registered.update((path, fn.lineno) for _, path, _, fn in self.subscriptions)
        recognized = known | registered
        for block in project.blocks:
            if block["triggers"] and (block["path"], block["line"]) not in recognized:
                self.warn(f"Запуск {block['name']} не моделируется.", (block["path"], block["line"]))
        if not (self.buttons or self.timers or self.subscriptions):
            self.warn("Нет распознанных точек запуска. Проверьте модули и обработчики.", ("", 1))

    def record(self, kind, text, site=None):
        path, line = site or self.site
        self.counts[kind] += 1
        self.counts["total"] += 1
        if kind in {"status", "request"}:
            self.samples[self.time, kind] += 1
        self.log.append(dict(kind=kind, time=seconds(self.time), text=text[:600], path=path, line=line,
                             number=self.counts["total"]))

    def warn(self, message, site=None):
        path, line = site or self.site
        key = path, line, message
        if key not in self.warnings:
            if len(self.warnings) >= 100:
                if "overflow" not in self.warnings:
                    text = "Показаны первые 100 пропусков. Стенд продолжает проверку распознанных событий."
                    self.warnings["overflow"] = dict(text=text, path=path, line=line)
                    self.record("warning", text, (path, line))
                return
            self.warnings[key] = dict(text=message, path=path, line=line)
            self.record("warning", message, key[:2])

    def bind_groups(self):
        groups = {}
        for path, module in self.project.modules.items():
            for stmt in module.tree.body:
                name, value = target_assign(stmt)
                if (name and self.index.writes[path][name] == 1 and isinstance(value, (ast.List, ast.Tuple))
                        and 0 < len(value.elts) <= 256):
                    refs = [self.bindings.get((path, ast.unparse(x))) for x in value.elts]
                    if all(isinstance(x, Ref) for x in refs):
                        self.bindings[path, name] = refs
                        groups.setdefault(path, {})[name] = refs
        if groups:
            for path, names in imported_members(self.project.modules, groups).items():
                for name, refs in names.items():
                    self.bindings.setdefault((path, name), refs)

    def discover(self, path, module):
        for fn in module.tree.body:
            if not isinstance(fn, ast.FunctionDef):
                continue
            for dec in fn.decorator_list:
                if not isinstance(dec, ast.Call) or len(dec.args) < 2:
                    continue
                if resolve_alias(dotted(dec.func), module.aliases).split(".")[-1] != "event":
                    continue
                try:
                    if any(isinstance(n, ast.Call) for n in ast.walk(dec.args[0])) or any(
                            isinstance(n, ast.Call) for n in ast.walk(dec.args[1])):
                        raise Unsupported("Динамическое событие.")
                    keys = self.expr(path, dec.args[1], {})
                    receivers = self.expr(path, dec.args[0], {})
                    for ref in receivers if isinstance(receivers, list) else [receivers]:
                        if not isinstance(ref, Ref) or ref.key not in self.devices:
                            raise Unsupported("Не распознано устройство события.")
                        for key in keys if isinstance(keys, list) else [keys]:
                            if type(key) is not str or key not in EVENTS:
                                raise Unsupported("Неизвестный тип события.")
                            uid = ref.key + "/" + key
                            event = self.buttons.setdefault(uid, dict(id=uid, device=ref.key, event=key,
                                label=EVENTS[key], path=path, line=dec.lineno, handlers=[], count=0))
                            event["handlers"].append((path, fn))
                except (Unsupported, TypeError, IndexError, KeyError, ArithmeticError, ValueError):
                    self.warn("Не удалось распознать событие и его устройство.", (path, dec.lineno))
        startup = dict(startup_subscriptions(module))
        def parameter(node):
            if isinstance(node, ast.Name) and self.index.writes[path][node.id] == 1:
                return scalar(module.values.get(node.id, node))
            return literal(node)

        calls = {id(stmt.value) for stmt in module.tree.body if isinstance(stmt, ast.Expr)}
        calls.update(id(s.value) for s, ok in startup.items() if ok)
        for node in ast.walk(module.tree):
            if not isinstance(node, ast.Call):
                continue
            m = method(node)
            if m not in NETWORK and m != "SubscribeStatus":
                continue
            ref = self.bindings.get((path, dotted(node.func.value)))
            first = argument(node, 0, "command")
            if m == "SubscribeStatus":
                try:
                    if id(node) not in calls or not isinstance(ref, Ref):
                        raise Unsupported("Неизвестны условия регистрации подписки.")
                    callback = argument(node, 2, "callback", "handler")
                    handler = self.index.functions.get((path, dotted(callback)))
                    if not handler:
                        raise Unsupported("Не найден обработчик подписки.")
                    signal = self.signal(ref, parameter(first), parameter(argument(node, 1, "qualifier")))
                    self.subscriptions.append((signal, path, node, handler))
                except (Unsupported, Limit) as exc:
                    self.warn(str(exc), (path, node.lineno))
            elif isinstance(ref, Ref):
                try:
                    self.signal(ref, parameter(first), parameter(argument(node, 2 if m in {"Set", "WriteStatus"} else 1, "qualifier")))
                except Limit as error:
                    self.warn(str(error), (path, node.lineno))
                except Unsupported:
                    pass
        self.discover_timers(path, module)

    def discover_timers(self, path, module):
        top = {id(s.value): dotted(s.targets[0]) if isinstance(s, ast.Assign) else ""
               for s in module.tree.body if isinstance(s, (ast.Assign, ast.Expr))}
        top.update((id(d), f.name) for f in module.tree.body if isinstance(f, ast.FunctionDef)
                   for d in f.decorator_list)
        by_id = {f"{path}:{c.lineno}:{c.col_offset}": c for c in ast.walk(module.tree) if isinstance(c, ast.Call)}
        for p in self.project.periods:
            if p["path"] != path:
                continue
            name, interval = p["callback"], p["seconds"]
            fn = self.index.functions.get((path, name))
            node = by_id.get(p["id"])
            if not fn or not interval or interval <= 0 or id(node) not in top or interval < .000001:
                self.warn(f"{p['family']} · {name}. Неизвестен период, обработчик или момент запуска.", (path, p["line"]))
                continue
            uid = f"timer:{path}:{name}:{p['line']}"
            delay = round(interval * MICRO)
            self.timers[uid] = dict(id=uid, path=path, line=p["line"], name=name, family=p["family"], period=p["id"],
                                    interval=interval, delay=delay, due=delay, count=0, fn=fn, rest=None)
            alias = top[id(node)]
            if alias:
                self.bindings[path, alias] = Ref(uid)
        for stmt in module.tree.body:
            if isinstance(stmt, ast.Expr) and method(stmt.value) in {"Stop", "Pause", "Resume", "Restart"}:
                ref = self.bindings.get((path, dotted(stmt.value.func.value)))
                if isinstance(ref, Ref) and ref.key in self.timers:
                    self.site = path, stmt.lineno
                    self.timer_control(ref.key, method(stmt.value))

    def signal(self, ref, command, qualifier):
        if ref.key not in self.devices or not isinstance(command, str) or not 1 <= len(command) <= 120:
            raise Unsupported("Не определена команда статуса.")
        key = (ref.key, command, channel(qualifier))
        if key not in self.signals:
            if len(self.signals) >= 500:
                raise Limit("Более 500 разных статусов. Выберите меньший проект.")
            self.signals[key] = dict(device=ref.key, command=command, channel=key[2], known=False,
                                     value=None, requested=None, replies=0, updates=0, waiting=False)
        return key

    def track(self, ref, method_name, command, qualifier, feedback=False):
        key = ref.key, method_name, command, channel(qualifier)
        label = f"{self.devices[ref.key]['name']} · {method_name} · {command}"
        if key not in self.traffic:
            if len(self.traffic) >= 1000:
                raise Limit("Слишком много разных команд.")
            self.traffic[key] = dict(label=label, count=0, last=None, previous=None, action=None)
        stats = self.traffic[key]
        stats["count"] += 1
        reason = None
        if feedback:
            reason = "Обратная связь по тому же статусу"
        elif stats["last"] == self.time and stats["action"] == self.action:
            reason = "Повтор в один момент"
        elif (stats["previous"] is not None and 0 < self.time - stats["previous"] < 2 * MICRO
              and self.time - stats["last"] < MICRO and stats["last"] - stats["previous"] < MICRO):
            reason = "Три вызова подряд с интервалами меньше секунды"
        stats.update(previous=stats["last"], last=self.time, action=self.action)
        if reason and (key, reason) not in self.alerts:
            self.alerts[key, reason] = dict(label=label, reason=reason, time=seconds(self.time),
                                           path=self.site[0], line=self.site[1], channel=key[3])
            self.record("spam", f"{label} · {reason}")

    def handler(self, path, fn, args):
        try:
            self.invoke(path, fn, args)
        except Unsupported as error:
            self.warn(str(error))
        except (ArithmeticError, KeyError, TypeError, ValueError, IndexError, RecursionError):
            self.warn(f"Не удалось определить параметры или результат {fn.name}. Обработчик прерван.")

    def receive(self, signal, value, origin, site, repeated=True):
        device, command, ch = signal
        status = self.signals[signal]
        if not repeated and status["known"] and status["value"] == value:
            status["waiting"] = False
            return
        status.update(known=True, value=scalar(value), waiting=False, replies=status["replies"] + 1)
        self.site = site
        label = f"{origin} · {self.devices[device]['name']} · {command} → {display(value)}"
        self.record("status", label + (" · " + ch if ch else ""), site)
        if signal in self.active:
            self.warn("Остановлена повторная доставка того же статуса.", site)
            return
        self.active.add(signal)
        try:
            for (dev, name, channel_id), path, node, fn in self.subscriptions:
                if (dev, name) != (device, command) or (channel_id and ch != channel_id):
                    continue
                line = node.lineno
                self.review.hit(node, seconds(self.time))
                self.deliveries[path, line, fn.name] += 1
                self.record("subscription", f"Подписка · {command} → {fn.name}", (path, line))
                self.handler(path, fn, [command, value, json.loads(ch) if ch else None])
        finally:
            self.active.remove(signal)

    def branch(self, stmt, env):
        self.review.branch(stmt, env, seconds(self.time))

    def operation(self, ref, op, args, kwargs, node):
        if ref.key in self.timers:
            return self.timer_control(ref.key, op)
        device = self.devices[ref.key]
        label = device["name"]

        def arg(i, key):
            return args[i] if i < len(args) else kwargs.get(key, kwargs.get(key.capitalize()))

        if op in PANEL and args:
            value = scalar(args[0])
            popup = op in ("ShowPopup", "HidePopup")
            prop = PANEL[op] + (" " + display(value) if popup else "")
            screen = ("открыто" if op == "ShowPopup" else "закрыто") if popup else display(value)
            self.review.hit(node, seconds(self.time))
            self.review.write((ref.key, prop), f"{label} · {prop}", screen, self.site, seconds(self.time))
            self.panel[ref.key, prop] = dict(device=label, name=prop, value=screen, time=seconds(self.time))
            self.record("panel", f"{label} · {prop} → {screen}")
            self.track(ref, op, display(value), None)
            return
        if op in {"Send", "SendAndWait"}:
            self.review.outputs.append((ref.key, op, args, kwargs, self.time))
            self.record("request", f"{label} · {op} · данные не отправлены")
            self.track(ref, op, "пакет", None)
            if op == "SendAndWait":
                raise Unsupported("Ответ на необработанный пакет неизвестен.")
            return
        if op not in NETWORK:
            raise Unsupported(f"{label}.{op} не моделируется.")
        command = arg(0, "command")
        qualifier = arg(2 if op in {"Set", "WriteStatus"} else 1, "qualifier")
        signal = self.signal(ref, command, qualifier)
        status = self.signals[signal]
        if op == "ReadStatus":
            if not status["known"]:
                raise Unsupported(f"Задайте ответ {label} · {command}. Условие с неизвестным статусом пропущено.")
            self.record("read", f"{label} · {command} = {display(status['value'])}")
            return status["value"]
        value = scalar(arg(1, "value")) if op != "Update" else None
        self.review.hit(node, seconds(self.time), feedback=signal in self.active)
        if op == "Set":
            self.review.write(signal, f"{label} · {command} {signal[2]}".strip(), value, self.site, seconds(self.time))
        self.track(ref, op, command, qualifier, signal in self.active)
        if op == "WriteStatus":
            self.receive(signal, value, "WriteStatus", self.site, repeated=False)
            return
        if op == "Set":
            status["requested"] = value
        else:
            status["updates"] += 1
        status["waiting"] = True
        text = f"{label} · {op} · {command}"
        if op == "Set":
            text += " → " + display(value)
        self.record("request", text + (" · " + signal[2] if signal[2] else ""))
        if self.echo and (op == "Set" or status["known"]):
            self.receive(signal, value if op == "Set" else status["value"], "Автоответ", self.site)

    def timer_control(self, key, op):
        timer = self.timers[key]
        if op not in {"Stop", "Pause", "Resume", "Restart"}:
            raise Unsupported(f"Действие таймера {op} не моделируется.")
        if op in ("Stop", "Pause"):
            if timer["due"] is not None:
                timer["rest"] = max(0, timer["due"] - self.time) if op == "Pause" else None
            timer["due"] = None
        elif op == "Restart":
            timer.update(due=self.time + timer["delay"], count=0, rest=None)
        elif timer["due"] is None and timer["rest"] is not None:
            timer.update(due=self.time + timer["rest"], rest=None)
        self.record("control", f"{timer['name']} · {op}")

    def advance(self, span):
        if type(span) not in (int, float) or not .000001 <= span <= 86400:
            raise ProjectError("Укажите сдвиг времени до одних суток.")
        end = self.time + round(span * MICRO)
        while True:
            timer = min((t for t in self.timers.values() if t["due"] is not None),
                        key=lambda t: (t["due"], t["path"], t["line"]), default=None)
            if not timer or timer["due"] > end:
                self.time = end
                break
            self.tick += 1
            if self.tick > 3000:
                raise Limit("После 3000 срабатываний прогон остановлен. Уменьшите шаг времени.")
            self.time = timer["due"]
            timer["count"] += 1
            repeat = timer["family"] == "Timer"
            timer["due"] = self.time + timer["delay"] if repeat else None
            self.record("timer", f"{timer['name']} · запуск {timer['count']}", (timer["path"], timer["line"]))
            self.review.begin()
            self.review.tick(timer, seconds(self.time))
            self.handler(timer["path"], timer["fn"],
                         [Ref(timer["id"]), timer["count"]] if repeat else [])
        self.record("clock", f"Прошло {span:g} с", ("", 1))

    def press(self, uid):
        btn = self.buttons.get(uid)
        if not btn:
            raise ProjectError("Событие отсутствует в проекте.")
        btn["count"] += 1
        self.review.begin(("button", uid))
        ref = Ref(btn["device"])
        self.record("button", f"{self.devices[ref.key]['name']} · {btn['label']}", (btn["path"], btn["line"]))
        for path, fn in btn["handlers"]:
            self.handler(path, fn, [ref, btn["event"]])

    def manual_status(self, item, origin="Введено вручную"):
        device = item.get("device")
        if device not in self.devices:
            raise ProjectError("Выберите устройство из проекта.")
        d = self.devices[device]
        try:
            signal = self.signal(Ref(device), item.get("command"), item.get("qualifier"))
            value = scalar(item["value"])
        except (Unsupported, KeyError) as error:
            raise ProjectError("Проверьте название статуса, значение и канал.") from error
        self.site = d["path"], d["line"]
        self.review.begin(("status", signal, value))
        self.track(Ref(device), "Статус", signal[1], item.get("qualifier"))
        self.receive(signal, value, origin, self.site)

    def run(self, actions):
        if not isinstance(actions, list) or len(actions) > MAX_ACTIONS:
            raise ProjectError("До 100 действий за один прогон. Сбросьте стенд или отмените шаг.")
        try:
            for item in actions:
                self.action += 1
                kind = item.get("type")
                if kind == "button":
                    self.press(item["id"])
                elif kind == "advance":
                    self.advance(item.get("seconds"))
                elif kind == "status":
                    self.manual_status(item)
                elif kind == "echo":
                    self.echo = item["enabled"] is True
                    self.review.begin(("echo", self.echo))
                    self.record("control", "Автоответы " + ("включены" if self.echo else "выключены"), ("", 1))
                elif kind == "test":
                    for event in self.buttons.values():
                        if self.devices[event["device"]]["family"] == "Button":
                            self.action += 1
                            self.press(event["id"])
                    for signal in list(self.signals.values()):
                        if signal["command"] in {"Power", "AudioMute", "VideoMute"}:
                            for value in ("On", "Off"):
                                self.action += 1
                                self.manual_status(dict(device=signal["device"], command=signal["command"],
                                                        value=value, qualifier=json.loads(signal["channel"])
                                                        if signal["channel"] else None), "Пробный ответ")
                    self.advance(60)
                else:
                    raise ProjectError("Неизвестное действие стенда.")
        except Limit as error:
            self.limited = True
            self.record("warning", str(error))
            self.warnings["limit"] = dict(text=str(error), path=self.site[0], line=self.site[1])
        return self.report()

    def report(self):
        buttons = []
        for b in self.buttons.values():
            buttons.append({**b, "handlers": [f"{path}:{fn.lineno}:{fn.name}" for path, fn in b["handlers"]]})
        timers = [{k: v for k, v in t.items() if k not in {"fn", "rest", "delay", "due"}} |
                  {"next": seconds(t["due"]) if t["due"] is not None else None,
                   "handler": f"{t['path']}:{t['fn'].lineno}:{t['name']}"} for t in self.timers.values()]
        subscriptions = [dict(device=s[0], command=s[1], channel=s[2], path=path, line=node.lineno,
                              handler=f"{path}:{fn.lineno}:{fn.name}", name=fn.name, count=self.deliveries[path, node.lineno, fn.name])
                         for s, path, node, fn in self.subscriptions]
        alerts = [dict(data, count=self.traffic[key]["count"]) for (key, _), data in self.alerts.items()]
        # Equal windows over the entire run, including events that have left the visible log.
        width = max(1, (self.time + 59) // 60)
        samples = [dict(request=0, status=0) for _ in range(60)]
        for (t, kind), count in self.samples.items():
            samples[max(0, (t - 1) // width)][kind] += count
        return dict(time=seconds(self.time), samples=samples, buttons=buttons, timers=timers, subscriptions=subscriptions,
                    devices=list(self.devices.values()), signals=list(self.signals.values()),
                    panel=list(self.panel.values()), log=list(self.log), counts=dict(self.counts),
                    alerts=alerts, warnings=list(self.warnings.values()), echo=self.echo, limited=self.limited,
                    findings=self.review.findings(self.limited))


def run_model(project, actions):
    try:
        bench = Bench(project)
        return bench, bench.run(actions)
    except Limit as error:
        raise ProjectError(str(error)) from error


def simulate(project, actions):
    return run_model(project, actions)[1]


def repair_run(project, data):
    """Rebuild the evidence on the server. Never trust a client-supplied diagnosis."""
    actions = data.get("actions")
    index = data.get("issue")
    before, initial = run_model(project, actions)
    if type(index) is not int or not any(f["issue"] == index and f["fix"] for f in initial["findings"]):
        raise ProjectError("Выберите доступное исправление из завершённого прогона.")
    issue = project.issues[index]
    request = {"issue": index}
    if issue["rule"] == "period" and "seconds" in data:
        request["seconds"] = data["seconds"]
    updated, report = repair(project, request, tested=True)
    after, result = run_model(updated, actions)
    report["indicator"] = verify_replay(before, after, issue)
    report["replay"] = result
    return updated, report
