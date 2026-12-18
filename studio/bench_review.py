"""Correlate model events with exact source nodes, even after log rotation."""
import ast
from collections import Counter, defaultdict

from .inspection import method
from .project import ProjectError
from .virtual import Limit


class RunReview:
    def __init__(self, project):
        self.calls = defaultdict(list)
        self.periods = {}
        self.observed = {}
        self.inputs = []
        self.writes = {}
        self.outputs = []
        self.conditions = {}
        self.panel_events = []
        self.expected = defaultdict(dict)
        self.ticks = Counter()
        for issue in project.issues:
            node = project.repair_nodes.get(issue["id"])
            if issue["rule"] == "condition":
                self.conditions[node] = issue
            elif issue["rule"] == "period":
                self.periods[issue["timer"]] = issue
            elif issue["rule"] in {"duplicate", "feedback"}:
                # A non-editable feedback candidate still contains the original call.
                call = node.value if isinstance(node, ast.Expr) else node[2]
                self.calls[call].append(issue)

    def begin(self, stimulus=None):
        self.writes.clear()
        if stimulus:
            self.inputs.append(stimulus)

    def note(self, key, finding):
        if key in self.observed:
            self.observed[key]["count"] += 1
        elif len(self.observed) < 200:
            self.observed[key] = dict(finding, count=1)
        else:
            raise Limit("Более 200 разных замечаний. Сократите прогон.")

    def match(self, issue, time, title, detail):
        self.note(issue["id"], dict(issue=issue["id"], path=issue["path"], line=issue["line"],
                  rule=issue["rule"], title=title, detail=detail, time=time,
                  fix=issue.get("fix") or issue.get("benchFix"), advice=issue.get("manual", "")))

    def branch(self, stmt, env, time):
        issue = self.conditions.get(stmt)
        if not issue:
            return
        first, other = stmt.test.values
        value = env.get(first.left.id)
        if type(value) is not str or value in (first.comparators[0].value, other.value):
            return
        self.match(issue, time, issue["title"], f"При {first.left.id} = {value[:80]!r} выбрана первая ветвь. " + issue["detail"])
        if issue.get("benchFix"):
            expected = stmt.orelse[0].value.args[0].value
            self.expected[issue["id"]][len(self.panel_events)] = str(expected)[:180]

    def tick(self, timer, time):
        key = timer["period"]
        self.ticks[key] += 1
        issue = self.periods.get(key)
        if issue and self.ticks[key] >= 3:
            self.match(issue, time, "Частый запуск таймера",
                       f"{timer['name']} срабатывает каждые {timer['interval']:g} с. "
                       "Более редкий опрос увеличит задержку обновления статусов.")
            self.observed[issue["id"]]["count"] = self.ticks[key]

    def hit(self, node, time, feedback=False):
        for issue in self.calls.get(node, ()):
            if issue["rule"] == "feedback":
                if feedback:
                    self.match(issue, time, "Ответ снова запускает опрос", issue["detail"])
            elif method(node) == "SubscribeStatus":
                self.match(issue, time, "Повторная подписка",
                           "Один ответ повторно вызывает обработчик. Сверьте регистрации одного и того же статуса.")
            else:
                self.match(issue, time, "Действие выполнено дважды подряд", issue["detail"])

    def write(self, key, label, value, site, time):
        if len(key) == 3:  # Set, including channel. Keep the order of device commands.
            self.outputs.append((key, value, time))
        else:
            self.panel_events.append((key, value, time))
        previous = self.writes.get(key)
        self.writes[key] = value, site
        if not previous or previous[0] == value:
            return
        old, origin = previous
        self.note(("conflict", key, origin, site), dict(
            issue=None, rule="conflict", title="Значение тут же изменилось", time=time,
            path=site[0], line=site[1], origin=dict(path=origin[0], line=origin[1]),
            detail=f"{label} · {str(old)[:100]} → {str(value)[:100]} в одном обработанном событии.",
            fix=None, advice="Проверьте порядок команд и условия ветвей. Если переход намеренный, оставьте его."))

    def findings(self, limited):
        return [dict(f, fix=None, advice="Сократите прогон и повторите проверку.") if limited else f
                for f in self.observed.values()]


def verify_replay(before, after, issue):
    """Reject changes when the input, effective outputs or diagnostic coverage drift."""
    def problems(run):
        return Counter((f["rule"], f["path"], f["line"]) for f in run.review.observed.values())

    def panel(run):
        return {key: item["value"] for key, item in run.panel.items()}

    if after.limited or before.time != after.time or before.review.inputs != after.review.inputs:
        raise ProjectError("Не удалось повторить те же входные события. Копия не применена.")
    if issue["rule"] == "period":
        key = issue["timer"]
        if not after.review.ticks[key]:
            raise ProjectError("После правки таймер ни разу не сработал. Увеличьте время прогона или уменьшите период.")
        if after.review.ticks[key] >= before.review.ticks[key]:
            raise ProjectError("Число запусков таймера не уменьшилось. Проверьте управление таймером.")
    previous, current = problems(before), problems(after)
    target = issue["rule"], issue["path"], issue["line"]
    if current[target] >= previous[target]:
        raise ProjectError("Выбранное замечание повторилось. Копия не применена.")
    if (after.warnings.keys() - before.warnings.keys() or after.alerts.keys() - before.alerts.keys()
            or current - previous):
        raise ProjectError("Повторный тест выявил новые замечания. Копия не применена.")
    if before.review.outputs != after.review.outputs:
        raise ProjectError("Изменились команды оборудования. Нужна ручная проверка.")
    if issue["rule"] == "condition":
        expected = list(before.review.panel_events)
        changes = before.review.expected[issue["id"]]
        for i, value in changes.items():
            if i >= len(expected):
                raise ProjectError("Не удалось проверить индикацию панели.")
            key, _, time = expected[i]
            expected[i] = key, value, time
        if expected != after.review.panel_events or expected == before.review.panel_events:
            raise ProjectError("Изменение индикации не соответствует предложенной правке.")
        i = next(iter(changes))
        return dict(before=before.review.panel_events[i][1], after=expected[i][1], count=len(changes))
    if panel(before) != panel(after):
        raise ProjectError("Изменилась итоговая индикация панели. Нужна ручная проверка.")
