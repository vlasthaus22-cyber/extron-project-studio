"""Local engineering workbench. A model can propose stimuli, never Python edits."""
import difflib
import json
import re
from collections import Counter

from .bench import repair_run, simulate
from .changes import hardware
from .equipment import module_links
from .project import ProjectError


MAX_ROUNDS = 8


def connections(project):
    return [dict(path=module.path, line=link["line"], target=link["path"])
            for module in project.modules.values() for link in module_links(project.modules, module)]


def local_script(question, catalog):
    """Use physical button numbers, preserve qualifiers and allow focused timer runs."""
    text = question.casefold().replace("ё", "е")
    number = re.search(r"(?:кнопк[а-я]*|button)\s*№?\s*(\d+)", text)
    duration = re.search(r"(\d{1,5})\s*(мин\w*|сек\w*|с)\b", text)
    seconds = min(3600, max(1, int(duration[1]) * (60 if duration[2].startswith("мин") else 1))) if duration else 60
    actions = []
    if number:
        devices = {d["id"] for d in catalog["devices"] if str(d["number"]) == number[1] and d["family"] == "Button"}
        if len(devices) != 1:
            raise ProjectError("Номер кнопки не найден или неоднозначен. Выберите событие на стенде и повторите его историю.")
        actions = [dict(type="button", id=b["id"]) for b in catalog["buttons"]
                   if b["device"] in devices and b["event"] in ("Pressed", "Released")]
        if not actions:
            raise ProjectError("Для этой кнопки не распознано нажатие или отпускание.")
    if any(w in text for w in ("питани", "power", "статус", "индикац", "подписк", "звука")):
        for s in catalog["signals"][:30]:
            if s["command"] not in ("Power", "AudioMute", "VideoMute"):
                continue
            if ("питани" in text or "power" in text) and s["command"] != "Power":
                continue
            for value in ("On", "Off"):
                actions.append(status(s, value))
    if actions or duration or ("таймер" in text and "кноп" not in text):
        return actions + [dict(type="advance", seconds=seconds)]
    return [dict(type="test")]


def status(signal, value):
    return dict(type="status", device=signal["device"], command=signal["command"], value=value,
                qualifier=json.loads(signal["channel"]) if signal["channel"] else None)


def model_script(steps, catalog):
    """Accept an entire plan or reject it. No arbitrary devices, names, code or URLs."""
    if type(steps) is not list or not 1 <= len(steps) <= 24:
        raise ProjectError("В сценарии модели должно быть от 1 до 24 шагов.")
    result = []
    for step in steps:
        if type(step) is not dict:
            raise ProjectError("Неизвестный шаг модели.")
        index = step.get("index")
        value = step.get("value")
        kind = step.get("type")
        if (kind == "button" and set(step) == {"type", "index"} and type(index) is int
                and 0 <= index < min(40, len(catalog["buttons"]))):
            result.append(dict(type=kind, id=catalog["buttons"][index]["id"]))
        elif (kind == "status" and set(step) == {"type", "index", "value"} and type(index) is int
              and 0 <= index < min(40, len(catalog["signals"]))
              and (type(value) is bool or type(value) is str and len(value) <= 120
                   or type(value) in (float, int) and abs(value) <= 10**9)):
            result.append(status(catalog["signals"][index], value))
        elif kind == "advance" and set(step) == {"type", "seconds"} and type(step["seconds"]) in (int, float) and 0.001 <= step["seconds"] <= 3600:
            result.append(dict(type=kind, seconds=step["seconds"]))
        elif kind == "echo" and set(step) == {"type", "enabled"} and type(step["enabled"]) is bool:
            result.append(dict(type=kind, enabled=step["enabled"]))
        else:
            raise ProjectError("Шаг модели не соответствует событиям проекта или вышел за пределы стенда.")
    return result


def describe(actions, catalog):
    buttons = {b["id"]: b for b in catalog["buttons"]}
    names = {d["id"]: d["name"] for d in catalog["devices"]}
    result = []
    for step in actions:
        kind = step["type"]
        if kind == "test":
            result.append("Минутный тест кнопок, статусов и таймеров")
        elif kind == "button":
            b = buttons[step["id"]]
            result.append(f"{names[b['device']]} · {b['label']}")
        elif kind == "status":
            qualifier = json.dumps(step.get("qualifier"), ensure_ascii=False) if step.get("qualifier") else ""
            result.append(f"{names[step['device']]} · {step['command']} {qualifier} → {step['value']}")
        elif kind == "advance":
            result.append(f"Продвинуть время на {step['seconds']:g} с")
        elif kind == "echo":
            result.append("Автоответы включены" if step["enabled"] else "Автоответы выключены")
    return result


def metrics(run):
    return dict(time=run["time"], findings=len(run["findings"]), alerts=len(run["alerts"]),
                warnings=len(run["warnings"]), **{k: run["counts"].get(k, 0)
                for k in ("request", "timer", "subscription", "panel", "status", "button")})


def explain(project, result):
    """Relate exercised controls to paths, including helper functions in other files."""
    lines = []
    active = {fn for button in result["buttons"] if button["count"] for fn in button["handlers"]}
    for scenario in project.scenarios:
        if scenario["id"] not in active:
            continue
        route = [f"{step['text'][:110]} ({step['path']}:{step['line']})"
                 for step in scenario["steps"][:5] if step.get("text")]
        if route:
            lines.append("Путь по коду · " + " → ".join(route))
        if len(lines) == 3:
            break
    for signal in result["signals"]:
        if signal["requested"] is None and not signal["updates"]:
            continue
        label = f"{signal['device'].split(':')[-1]} · {signal['command']} {signal['channel']}".strip()
        if signal["waiting"]:
            lines.append(f"{label} · последний запрос без ответа. Подайте статус на стенде. "
                         "Это само по себе не доказывает неисправность.")
        elif signal["known"]:
            lines.append(f"{label} · последний ответ в модели «{signal['value']}».")
        if len(lines) >= 6:
            break
    return lines


def analyze(project, data):
    question = data.get("question")
    if type(question) is not str or not 1 <= len(question.strip()) <= 2000:
        raise ProjectError("Введите вопрос до 2000 символов.")
    catalog = simulate(project, [])
    actions = data.get("actions") or local_script(question, catalog)
    result = simulate(project, actions)
    links = connections(project)
    focus = [link for link in links if any(p.casefold() in question.casefold() for p in (link["path"], link["target"]))]
    lines = [project.summary(), f"Внутренних связей модулей · {len(links)}."]
    for item in (focus or links)[:5]:
        lines.append(f"{item['path']}:{item['line']} → {item['target']}")
    lines.extend(explain(project, result))
    if result["limited"]:
        lines.append("Стенд достиг предела. Сократите сценарий.")
    elif result["findings"]:
        lines.append(f"В прогоне замечаний · {len(result['findings'])}. Сначала проверьте «{result['findings'][0]['title']}».")
    else:
        lines.append("В этом сценарии нет совпадений с правилами исправления. Другие ветви могут вести себя иначе.")
    if result["warnings"]:
        lines.append("Часть событий не смоделирована. " + result["warnings"][0]["text"])
    if result["alerts"]:
        lines.append("Возможный спам. " + result["alerts"][0]["label"] + " · " + result["alerts"][0]["reason"] + ".")
    return dict(answer="\n".join(lines), actions=actions, steps=describe(actions, catalog), run=result,
                metrics=metrics(result), catalog=catalog, links=links)


def signature(finding):
    return finding["path"], finding["line"], finding["rule"], finding["fix"]


def changes(original, copy):
    files = []
    for path, module in copy.modules.items():
        before = original.modules[path].text
        if before != module.text:
            patch = difflib.unified_diff(before.splitlines(), module.text.splitlines(), path, path, lineterm="")
            files.append(dict(path=path, mode="Изменён", diff="\n".join(patch), truncated=False))
    return files


def improve(project, data):
    """Revalidate selected evidence on each copy. Never extend consent to new findings."""
    actions = data.get("actions")
    initial = run = simulate(project, actions)
    offered = {f["issue"]: f for f in run["findings"] if f["fix"]}
    ids = data.get("selected")
    if (type(ids) is not list or not ids or any(type(i) is not int or i not in offered for i in ids)
            or len(set(ids)) != len(ids)):
        raise ProjectError("Выберите подтверждённые стендом исправления.")
    all_keys = Counter(signature(f) for f in offered.values())
    selected = [signature(offered[i]) for i in ids]
    if any(all_keys[key] > 1 for key in selected):
        raise ProjectError("На одной строке несколько одинаковых замечаний. Исправляйте их по одному на стенде.")
    current = project
    rounds = []
    stop = ""
    for key in selected[:MAX_ROUNDS]:
        matches = [f for f in run["findings"] if signature(f) == key]
        if not matches:
            continue
        if len(matches) != 1 or run["limited"]:
            stop = "Изменились условия проверки. Запустите разбор заново."
            break
        try:
            candidate, report = repair_run(current, dict(actions=actions, issue=matches[0]["issue"],
                                                         seconds=data.get("seconds", 10)))
        except ProjectError as error:
            stop = str(error)
            break
        next_run = report["replay"]
        if hardware(candidate) != hardware(project) or len(candidate.issues) >= len(current.issues):
            stop = "Следующий шаг не прошёл проверку подключений или не уменьшил число замечаний."
            break
        rounds.append(dict(**report["applied"][0], before=metrics(run), after=metrics(next_run),
                           indicator=report.get("indicator")))
        current, run = candidate, next_run
    if not rounds:
        raise ProjectError(stop or "Нет подтверждённых правок.")
    if not stop:
        if len(ids) > MAX_ROUNDS:
            stop = "Достигнут предел в восемь проверок. Продолжите разбор на проверенной копии."
        elif run["findings"] or run["warnings"] or run["alerts"]:
            stop = "Выбранные шаги завершены. Остались замечания или ограничения модели."
        else:
            stop = "Выбранные замечания больше не проявляются в этом сценарии."
    return current, dict(rounds=rounds, stop=stop, files=changes(project, current), replay=run,
                         before=metrics(initial), after=metrics(run))
