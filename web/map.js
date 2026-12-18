"use strict";
const historyPlans = new Map(),
  library = new Map(),
  graph = {};
function resetMap() {
  Object.assign(graph, { module: "", scenario: 0, step: 0, simulation: false });
}
resetMap();

function fieldOrigin(d, label, side) {
  const ref = d.origins?.[label],
    note = d.reasons?.[label];
  if (note) return `<small class="provenance">${esc(note)}</small>`;
  if (!ref) return "";
  if (ref.config) return `<small class="provenance">Конфигурация · ${esc(ref.path)}</small>`;
  if (ref.path === d.path && ref.line === d.line) return "";
  return `<small class="provenance">${sourceLink(side, ref.path, ref.line)}</small>`;
}
function deviceTitle(d) {
  return (
    d.manualModel ||
    (d.model !== "Не задано" ? d.model : fieldValue(d, "Название") || fieldValue(d, "Псевдоним") || d.kind)
  );
}
function connection(d) {
  return (
    ["Адрес", "Протокол", "Порт", "Номер", "IR-файл"]
      .map((key) => fieldValue(d, key))
      .filter(Boolean)
      .join(" · ") ||
    fieldValue(d, "Псевдоним") ||
    d.family
  );
}
function mapLayout(body, detail) {
  return `<div class="map-spread"><section class="map-desk">${body}</section><aside class="map-info">${detail}</aside></div>`;
}
function jump(label, key, id, attrs = "") {
  return `<button type="button" class="map-jump" data-${key}="${esc(id)}" ${attrs}>${esc(label)}</button>`;
}
function wireIcon(family) {
  const shapes = {
    UIDevice: "M3 4H37V27H3Z M7 8H33V23H7Z M16 31H24",
    ProcessorDevice:
      "M2 14L10 6H38L30 14Z M2 14V27H30V14 M30 27V14 M30 27L38 19V6 M6 20H15M21 20H23M26 20H27",
    IRInterface: "M3 10H37V27H3Z M9 15H16M9 19H16 M31 18a5 5 0 1 1-10 0a5 5 0 1 1 10 0",
    control: "M7 5H33V29H7Z M13 11H27V23H13Z",
    port: "M2 17H11L23 7M23 17H38M8 24H32M8 28H32",
    display: "M2 3H38V25H2Z M20 25V30M12 30H28M12 17L18 11M20 17L26 11",
  };
  const path =
    shapes[family] ||
    (panelControls.has(family) ? shapes.control : family.includes("Ethernet") ? shapes.display : shapes.port);
  return `<svg aria-hidden="true" viewBox="0 0 40 34"><path d="${path}"/></svg>`;
}
function wiringMap(p, match) {
  const byId = new Map(p.devices.map((d) => [d.id, d]));
  const list = p.devices.filter((d) =>
    match([d.name, d.kind, d.driver, deviceTitle(d), d.path, ...d.fields.map((f) => f.value)]),
  );
  const d = list.find((x) => x.id === visual.device) || list.find(isScreen) || list[0];
  if (!d) return empty("Устройства не найдены", "Проверьте поиск, исходники и сообщения диагностики.");
  const groups = new Map();
  for (const x of list) {
    const channel = fieldValue(x, "Контроллер") || fieldValue(x, "Панель");
    const network = fieldValue(x, "Адрес") || x.family.includes("Ethernet");
    const key = x.parentId || (network ? "network" : "path:" + x.path + ":" + channel);
    if (!groups.has(key)) groups.set(key, { parent: byId.get(x.parentId), channel, network, items: [] });
    groups.get(key).items.push(x);
  }
  const rows = [...groups.values()]
    .map(({ parent, channel, network, items }) => {
      const label = network ? "Сеть" : channel || "Проект";
      const caption = network ? "Логическая связь" : channel ? "Связь не подтверждена" : items[0].path;
      return `<div class="wire-row ${items.includes(d) ? "chosen" : ""} ${network ? "net" : ""}">
      ${
        parent
          ? `<button data-object="${esc(parent.id)}">${wireIcon(parent.family)}<strong>${esc(deviceTitle(parent))}</strong><small>${esc(parent.name)}</small></button>`
          : `<div>${wireIcon("port")}<strong>${esc(label)}</strong><small>${esc(caption)}</small></div>`
      }
      <i></i><section>${items
        .map(
          (x) => `<button data-object="${esc(x.id)}" aria-pressed="${x === d}">${wireIcon(x.family)}<span>
        <small>${esc(x.kind)} · ${esc(x.name)}</small><strong>${esc(deviceTitle(x))}</strong>
        <small>${esc(connection(x))}</small></span></button>`,
        )
        .join("")}</section></div>`;
    })
    .join("");
  const uses = p.scenarios
    .map((scenario, i) => {
      const step = scenario.steps.findIndex((s) => stepMatches(s, d));
      return step < 0 ? "" : jump(scenarioName(scenario) + " ↗", "route", i, `data-index="${step}"`);
    })
    .join("");
  return mapLayout(
    `<h2>Оборудование</h2><p class="map-caption">Пунктир обозначает сеть. Связи показаны по данным проекта.</p>${rows}`,
    `<div class="mini">${esc(d.kind)}</div><h2>${esc(deviceTitle(d))}</h2>
    <p class="map-caption">${esc(d.name)} · ${esc(d.driver)}</p>${deviceDetails(d, state.side)}
    ${d.conflicts.map((c) => `<p class="notice">${esc(c)}</p>`).join("")}
    ${
      !panelControls.has(d.family)
        ? `<details><summary>Уточнить модель</summary>
      <label class="field">Для описания и PDF в этом сеансе<input id="manual-model" maxlength="160" value="${esc(d.manualModel)}" placeholder="Например, модель датчика"></label>
      <p class="map-caption">Пустое поле уберёт уточнение. Код и драйвер сохранятся.</p>
      ${jump("Сохранить уточнение", "annotate", d.id)}</details>`
        : ""
    }
    ${jump("На макет ↗", "room-id", d.id)}${jump("Модуль · " + d.path + " ↗", "module-link", d.path)}
    ${uses ? `<h4>Путь команды</h4>${uses}` : ""}
    ${!panelControls.has(d.family) ? button("Открыть правки", "edit-device", { attrs: `data-id="${esc(d.id)}"` }) : ""}`,
  );
}

function moduleMap(p, match) {
  const all = p.modules.filter((m) => match([m.path, m.doc, ...m.imports.map((x) => x.name)]));
  const m =
    all.find((x) => x.path === graph.module) || all.find((x) => p.entryPoints.includes(x.path)) || all[0];
  if (!m) return empty("Модули не найдены", "Посмотрите раздел «Модули и ресурсы».");
  const incoming = p.modules.filter((x) => x.links.some((link) => link.path === m.path));
  const branches = (list) =>
    list.map((x) => jump(x.path, "module-link", x.path)).join("") || "<span>Нет локальных связей</span>";
  return mapLayout(
    `<h2>Связи модулей</h2>
    <label class="field">Выбранный модуль<select id="module-focus">${all.map((x) => `<option ${x === m ? "selected" : ""}>${esc(x.path)}</option>`).join("")}</select></label>
    <div class="module-tree"><small>Кто импортирует</small><div>${branches(incoming)}</div><i>↓</i>
    <strong>${esc(m.path)}</strong><i>↓</i><small>Что импортирует</small><div>${branches(m.links)}</div></div>
    <h4>Устройства модуля</h4>${
      p.devices
        .filter((d) => d.path === m.path)
        .map((d) => jump(d.name + " · " + deviceTitle(d) + " ↗", "object", d.id))
        .join("") || "Нет объявлений"
    }`,
    `<div class="mini">Python · ${m.lines} строк</div><h2>${esc(m.path)}</h2>
    ${p.scenarios.map((s, i) => (s.steps.some((x) => x.path === m.path) ? jump(scenarioName(s) + " ↗", "route", i) : "")).join("")}
    ${moduleDetails(p, m)}`,
  );
}

function commandAdvice(record, side) {
  if (!record) return "";
  return `<div class="advice"><strong>${esc(record.before)}</strong>${sourceLink(side, record.path, record.line)}
    ${record.scenarios.length ? `<small>Затрагивает · ${esc(record.scenarios.join(", "))}</small>` : ""}
    ${record.options
      .map(
        (x, i) => `<div class="proposal"><strong>${esc(x.label)}</strong><code>${esc(x.after)}</code>
      <p>${esc(x.impact)}</p><small>${esc(x.evidence)}</small>${sourceLink(side, x.path, x.line)}
      ${jump("В план правок →", "proposal", record.id, `data-index="${i}" data-project="${side}"`)}</div>`,
      )
      .join("")}
    ${record.options.length ? "" : "<p>Для этого вызова нет подтверждённого варианта замены.</p>"}
    ${record.notes.map((n) => `<p>${esc(n)}</p>`).join("")}</div>`;
}

function simulation(s, n) {
  const values = new Map(),
    alerts = new Set();
  for (const step of s.steps.slice(0, n + 1)) {
    const target = step.receiver || step.callee;
    if (step.method === "Set" && step.command) {
      const key = target + " · " + step.command;
      if (values.has(key) && values.get(key) !== step.argument) alerts.add("Повторная смена " + key);
      values.set(key, step.argument || "значение неизвестно");
    } else if (step.method === "Update") values.set(target + " · запрос " + step.command, "ожидание ответа");
    else if (step.method && step.method !== "event") values.set(target + " · " + step.method, step.text);
    else if (!step.method) alerts.add("Вызов не раскрыт · " + step.callee);
  }
  return `<div class="sim"><strong>После шага ${n + 1}</strong>
    ${[...values].map(([k, v]) => `<div>${esc(k)} → ${esc(v)}</div>`).join("") || "<div>Ожидание первой команды</div>"}
    ${[...alerts].map((x) => `<p>${esc(x)}</p>`).join("")}
    <small>Показаны запрошенные состояния. Ветвления и ответы оборудования не исполняются.</small>
    ${jump(n + 1 < s.steps.length ? "Следующий шаг →" : "Сначала ↺", "trace", n + 1 < s.steps.length ? n + 1 : 0)}</div>`;
}
function commandMap(p, match) {
  const list = p.scenarios
    .map((s, i) => [s, i])
    .filter(([s]) => match([s.name, scenarioName(s), s.path, ...s.steps.map((x) => x.text)]));
  if (!list.length) return empty("Сценарии не найдены", "Проверьте поиск и обработчики проекта.");
  const [s, i] = list.find(([, idx]) => idx === graph.scenario) || list[0];
  const n = Math.min(graph.step, s.steps.length - 1),
    step = s.steps[n];
  const record = p.assistant[`${step.path}:${step.line}:${step.column}`];
  const dev = p.devices.find((d) => stepMatches(step, d));
  const timer = p.periods.find(
    (t) => t.path === s.path && t.callback === s.name && t.line === s.steps[0].line,
  );
  const links = p.modules.filter((m) => s.steps.some((x) => x.path === m.path));
  const route = `<h2>Путь команды</h2><label class="field">Сценарий<select id="route-focus">
    ${list.map(([x, j]) => `<option value="${j}" ${j === i ? "selected" : ""}>${esc(scenarioName(x))} · ${esc(x.path)}</option>`).join("")}</select></label>
    <div class="trace-list" data-scenario="${i}">${s.steps
      .map(
        (x, j) => `<button data-trace="${j}" aria-pressed="${j === n}">
    <b>${String(j + 1).padStart(2, "0")}</b><span>${esc(actionTitle(x))}<small>${esc(x.receiver || x.callee)} · ${esc(x.path)}:${x.line}</small></span></button>`,
      )
      .join("")}</div>
    ${s.limited ? "<small>Первые 300 шагов</small>" : ""}
    ${jump("Открыть на стенде →", "bench-route", i)}
    ${jump(graph.simulation ? "Завершить проверку" : "Разобрать по шагам →", "sim", "")}
    ${jump("В Режиссёрскую ↗", "play-route", i, `data-index="${n}"`)}`;
  const detail = `<div class="mini">Шаг ${n + 1} из ${s.steps.length}</div><h2>${esc(actionTitle(step))}</h2>
    <p>${esc(actionDescription(step))}</p>${sourceLink(state.side, step.path, step.line)}
    ${graph.simulation ? simulation(s, n) : ""}
    ${dev ? jump(deviceTitle(dev) + " · " + connection(dev) + " ↗", "object", dev.id) : ""}
    ${
      timer
        ? `<div class="proposal">Интервал · ${esc(periodText(timer))}
      ${timer.editable ? jump("Настроить период ↗", "action", "tune", `data-period="${esc(timer.id)}"`) : ""}
      ${timer.family === "Timer" && timer.seconds > 0 && timer.seconds < 10 ? `${jump("Раз в 10 с · " + (60 / timer.seconds).toFixed(1) + " → 6 запусков/мин", "slower", timer.id)}<small>Замедлит весь обработчик. Статус может запаздывать.</small>` : ""}</div>`
        : ""
    }
    ${(record?.feedback||[]).map(index=>jump("При ответе · "+scenarioName(p.scenarios[index])+" ↗","route",index)).join("")}
    ${commandAdvice(record, state.side)}
    ${links.map((x) => jump(x.path + " ↗", "module-link", x.path)).join("")}`;
  return mapLayout(route, detail);
}
function collectLibrary() {
  for (const loaded of [state.primary, state.secondary]) {
    if (!loaded) continue;
    for (const d of loaded.project.devices) {
      if (panelControls.has(d.family)) continue;
      const model = d.manualModel || d.model;
      const id = JSON.stringify([d.driver, model]);
      if (!library.has(id)) library.set(id, { driver: d.driver, model, kind: d.kind, commands: new Set() });
      d.capabilities.forEach((x) => library.get(id).commands.add(x.method + " · " + x.command));
    }
  }
}
function libraryMap(match) {
  collectLibrary();
  return `<section class="catalog"><h2>Библиотека оборудования</h2><p class="map-caption">Модели, драйверы и замеченные команды за этот сеанс. Совместимость проверяйте по конкретному драйверу.</p>
    ${jump("Оставить только открытые проекты", "clear-library", "")}
    <div class="grid">${
      [...library.values()]
        .filter((x) => match([x.driver, x.model, x.kind, ...x.commands]))
        .map(
          (x) => `<article>
      <small>${esc(x.kind)}</small><h3>${esc(x.model === "Не задано" ? "Модель не определена" : x.model)}</h3><div>${esc(x.driver)}</div>
      <p>${esc([...x.commands].join(" / ") || "Команды не найдены")}</p></article>`,
        )
        .join("") || "Нет совпадений"
    }</div></section>`;
}
function rememberPlan() {
  const id = targetProject().id;
  const entries = historyPlans.get(id) || [];
  const snapshot = JSON.stringify(state.plan);
  if (entries[0]?.snapshot === snapshot) return;
  entries.unshift({
    snapshot,
    time: new Date().toLocaleTimeString("ru"),
    files: state.preview.files.map((x) => x.path).join(", "),
  });
  historyPlans.set(id, entries.slice(0, 10));
}
function planHistory() {
  const list = historyPlans.get(targetProject().id) || [];
  if (!list.length) return "";
  return `<details class="panel"><summary>История планов · ${list.length}</summary>
    <p class="prose">Выбор заменит текущий план. Перед скачиванием снова проверьте изменения.</p>
    ${list.map((x, i) => jump(x.time + " · " + x.files + " · восстановить", "plan-index", i)).join("")}
    ${jump("Вернуться к исходному проекту", "plan-index", -1)}</details>`;
}
function assistantEditor(plan) {
  const p = targetProject().project;
  const records = Object.values(p.assistant);
  if (!records.length) return "";
  const record = p.assistant[plan.suggestion?.id || plan.inspect];
  const selected = record?.options[plan.suggestion?.index];
  return `<section class="panel" id="assistant"><h2>Помощник по командам</h2>
    <label class="field">Вызов и его источник<select id="inspect-command">${optionsFor(
      records.map((x) => [x.id, x.before + " · " + x.path + ":" + x.line]),
      record?.id,
      "Выберите вызов",
    )}</select></label>
    ${
      selected
        ? `<div class="proposal"><strong>В плане · ${esc(selected.label)}</strong><code>${esc(record.before)} → ${esc(selected.after)}</code>
      <p>${esc(selected.impact)}</p>${jump("Убрать из плана", "remove-proposal", "")}</div>`
        : commandAdvice(record, state.target)
    }
    <p class="prose">Один выбранный вариант заменяет предыдущую рекомендацию. Сверьте аргументы и поддержку модели до выгрузки.</p></section>`;
}

function showMap(tab) {
  state.tab = tab;
  state.filter = "";
  render();
}
document.addEventListener("change", (e) => {
  const input = e.target;
  if (input.id === "module-focus") {
    graph.module = input.value;
    render();
  }
  if (input.id === "route-focus") {
    Object.assign(graph, { scenario: +input.value, step: 0 });
    render();
  }
  if (input.id === "inspect-command") {
    Object.assign(state.plan, { inspect: input.value, suggestion: null });
    clearPreview();
    render();
  }
});
document.addEventListener("click", (e) => {
  const b = e.target.closest("button,a");
  if (!b) return;
  const t = b.dataset;
  if ("wiring" in t) {
    state.tab = "wiring";
    state.filter = "";
  }
  if (t.object) {
    visual.device = t.object;
    showMap("wiring");
    const info = $(".map-info");
    if (info && window.innerWidth <= 850) info.scrollIntoView({ block: "start" });
  }
  if (t.roomId) {
    visual.device = t.roomId;
    changePage("room");
  }
  if (t.moduleLink) {
    graph.module = t.moduleLink;
    showMap("links");
  }
  if (t.route != null) {
    Object.assign(graph, { scenario: +t.route, step: +t.index || 0, simulation: false });
    showMap("route");
  }
  if (t.trace != null || "sim" in t) {
    graph.scenario = +$(".trace-list").dataset.scenario;
    if (t.trace != null) graph.step = +t.trace;
    else graph.simulation = !graph.simulation;
    render();
  }
  if (t.playRoute != null) {
    visual.scenario = +t.playRoute;
    visual.step = +t.index;
    changePage("studio");
  }
  if (t.annotate)
    void busy(async () => {
      const loaded = current(),
        model = $("#manual-model").value;
      const result = await api("annotate", { id: loaded.id, device: t.annotate, model });
      loaded.project.devices.find((d) => d.id === t.annotate).manualModel = result.model;
      if (current() === loaded) render();
    });
  if ("clearLibrary" in t) {
    library.clear();
    render();
  }
  if (t.proposal || t.slower) {
    setTarget(t.project || state.side);
    if (t.proposal)
      Object.assign(state.plan, {
        suggestion: { id: t.proposal, index: +t.index },
        inspect: t.proposal,
        commandId: "",
        commandValue: "",
        commandConfirmed: false,
      });
    else state.plan.periods[t.slower] = { unit: 1, value: "10" };
    clearPreview();
    changePage("change");
    if (t.slower) scrollToPeriod(t.slower);
    else $("#assistant")?.scrollIntoView({ block: "center" });
  }
  if ("removeProposal" in t) {
    state.plan.suggestion = null;
    clearPreview();
    render();
  }
  if (t.planIndex != null) {
    const row = historyPlans.get(targetProject().id)[+t.planIndex];
    state.plan = row ? JSON.parse(row.snapshot) : freshPlan();
    state.options.drivers = [];
    clearPreview();
    render();
    void loadOptions();
  }
});
