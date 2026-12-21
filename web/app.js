"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const svg = {
  grid: `<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>`,
  module: `<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18m-9 0v11"/>`,
  diff: `<path d="M5 6h13m-4-4 4 4-4 4M19 18H6m4-4-4 4 4 4"/>`,
  edit: `<path d="M4 20h4L20 8l-4-4L4 16v4Zm10-14 4 4m-7 10h9"/>`,
  folder: `<path d="M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>`,
  archive: `<path d="M4 4h16v5H4zm2 5v10h12V9m-8 4h4"/>`,
  plus: `<path d="M12 5v14M5 12h14"/>`,
  arrow: `<path d="M4 12h15m-6-6 6 6-6 6"/>`,
  device: `<rect x="3" y="5" width="18" height="13" rx="2"/><path d="M8 21h8m-4-3v3M7 9h4"/>`,
  code: `<path d="m8 6-6 6 6 6m8-12 6 6-6 6m-2-16-4 20"/>`,
  bolt: `<path d="m14 2-9 12h6l-1 8 9-12h-6Z"/>`,
  book: `<path d="M3 4h7l2 2 2-2h7v15h-7l-2 2-2-2H3zm9 2v15"/>`,
  download: `<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>`,
};
const icon = (name) => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${svg[name] || ""}</svg>`;
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[char]);
const nav = {
  room: ["Макетная", "grid"],
  studio: ["Режиссёрская", "bolt"],
  atlas: ["Атлас", "book"],
  overview: ["Проекты", "folder"],
  map: ["Карта проекта", "module"],
  bench: ["Стенд", "bolt"],
  review: ["Диагностика", "code"],
  compare: ["Сравнение", "diff"],
  change: ["Правки", "edit"],
};
const freshPlan = () => ({
  actions: [], periods: {}, handler: "", statement: "", replace: false, requirementsReady: false,
  text: "", method: "", device: "", model: "", driver: "", compatible: false, changeConnection: false,
  fields: {}, comments: false, selections: [], commandId: "", commandValue: "", commandConfirmed: false,
});
const initialPage = location.hash.slice(1);
const state = {
  page: Object.hasOwn(nav, initialPage) ? initialPage : "room",
  target: "primary", drafts: {}, directionSet: false, issueFilter: "",
  side: "primary", primary: null, secondary: null, tab: "wiring", filter: "",
  plan: freshPlan(), options: { drivers: [], commandNames: [], commandTargets: [] },
  comparison: null, compareTab: "differences", preview: null, pickerSide: "primary", busy: false,
};
const slotLabel = (side) => side === "primary" ? "Основной проект" : "Проект для сравнения";
const current = () => state[state.side] || state.primary || state.secondary;
const projects = () => ({ primary: state.primary?.id, secondary: state.secondary?.id });
const fileUrl = (route, query) => `/api/${route}?${new URLSearchParams(query)}`;
const button = (label, action, opts = {}) =>
  `<button type="button" class="button ${opts.style || "button-outline"}${opts.small ? " small" : ""}" data-action="${esc(action)}" ${opts.attrs || ""}>${opts.icon ? icon(opts.icon) : ""}${esc(label)}</button>`;
const sourceLink = (side, path, line) =>
  `<button type="button" class="location" data-action="source" data-side="${side}" data-path="${esc(path)}" data-line="${line || 1}">${esc(path)}:${line || 1}</button>`;
const optionsFor = (items, selected, title) =>
  `<option value="">${esc(title)}</option>` + items.map(([value, name]) =>
    `<option value="${esc(value)}"${value === selected ? " selected" : ""}>${esc(name)}</option>`).join("");
const clearPreview = () => {
  state.preview = null;
  const previous = $("#preview");
  if (previous) previous.remove();
  const exportButton = $('[data-action="export"]');
  if (exportButton) exportButton.disabled = true;
};

function notify(message = "", error = false) {
  const box = $("#status");
  box.hidden = !message;
  box.classList.toggle("error", !!error);
  box.textContent = message;
  if (message && error) box.scrollIntoView({ block: "nearest" });
}

async function api(route, data, config = {}) {
  let response;
  try {
    response = await fetch(`/api/${route}`, {
      method: "POST",
      headers: { "X-Studio-Request": "1", ...(config.headers || (config.body ? {} : { "Content-Type": "application/json" })) },
      body: config.body || JSON.stringify(data || {}),
    });
  } catch {
    throw new Error("Нет связи с программой. Проверьте окно запуска и откройте в браузере адрес 127.0.0.1 с указанным в нём портом.");
  }
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw new Error(problem.error || "Студия не ответила. Проверьте окно запуска.");
  }
  return config.binary ? response.blob() : response.json();
}

function download(blob, name) {
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = href;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(href), 4000);
}

function changePage(page) {
  if (!Object.hasOwn(nav, page)) return;
  if (state.page !== page) window.scrollTo(0, 0);
  state.page = page;
  location.hash = page;
  notify();
  render();
  if (page === "bench") void loadBench();
  if (page === "compare") void loadComparison();
  if (page === "change") void loadOptions();
}

function chrome() {
  document.body.dataset.page = state.page;
  $("#docs").disabled = !current();
  $("#engineer-open").disabled = !current() || state.busy;
  $("#open-project").textContent = current() && !current().demo ? "Проекты" : "Открыть проект";
  $("#open-project").setAttribute("aria-current", state.page === "overview" ? "page" : "false");
  $("#nav").innerHTML = Object.entries(nav).filter(([id]) => id !== "overview").map(([id, [label]]) =>
    `<a href="#${id}" data-page="${id}"${state.page === id ? ' aria-current="page"' : ""}>${label}</a>`).join("");
}

function title(label, heading, subtitle = "", actions = "") {
  return `<div class="page-title"><div><p class="eyebrow">${esc(label)}</p><h1>${esc(heading)}</h1>
    ${subtitle ? `<p>${esc(subtitle)}</p>` : ""}</div>${actions ? `<div class="button-group">${actions}</div>` : ""}</div>`;
}

function empty(titleText, message, action = "") {
  return `<div class="panel empty"><h2>${esc(titleText)}</h2><p class="prose">${esc(message)}</p>
    ${action ? `<div class="button-group">${action}</div>` : ""}</div>`;
}

const reportButton = (project) => `<a class="button button-outline small" href="${esc(fileUrl("report", { id: project.id }))}" download>${icon("download")} Скачать описание</a>`;

function uploadCard(side) {
  const project = state[side]?.project;
  const first = side === "primary";
  return `<article class="panel upload${!first && !project ? " empty-secondary" : ""}" id="upload-${side}">
    <div class="upload-heading"><span class="tile-icon">${icon(first ? "folder" : "diff")}</span>
      ${project ? `<span class="pill">Файлов · ${project.fileCount}</span>` : ""}</div>
    <h3>${slotLabel(side)}</h3>
    <p class="muted wrap">${esc(project?.name || (first ? "Откройте исходники проекта Extron Global Scripter." : "Добавьте второй проект, чтобы сравнить функции и выбрать, что перенести."))}</p>
    <div class="button-group">
      ${button("Выбрать папку", "pick-folder", { style: first ? "button-primary" : "button-outline", icon: "folder", small: true, attrs: `data-side="${side}"` })}
      ${button("Открыть архив", "pick-archive", { icon: "archive", small: true, attrs: `data-side="${side}"` })}
      ${project ? button("На макет", "pick-project", { small: true, attrs: `data-side="${side}"` }) : ""}
      ${project ? button("Убрать", "remove-project", { style: "button-text", small: true, attrs: `data-side="${side}"` }) : ""}
    </div>
  </article>`;
}

function overview() {
  const active = current();
  const project = active?.project;
  return title("Extron Global Scripter", "Рабочие проекты",
    "Откройте папку исходников, ZIP или читаемый архив .gs. Нажмите «На макет», чтобы выбрать активный проект.",
    button("Демо-проекты", "demo", { icon: "bolt" })) + `
  <div class="grid">${uploadCard("primary")}${uploadCard("secondary")}</div>
  ${project ? `<div class="section-title"><div><h2>Сводка проекта</h2><p class="wrap">${esc(project.name)}</p></div>${reportButton(active)}</div>
    <div class="stats">${[[project.modules.length, "Модули"], [project.devices.length, "Устройства и элементы"], [project.eventCount, "Обработчики"], [project.blocks.length, "Блоки логики"]].map(([value, label]) =>
      `<div class="panel stat"><strong>${value}</strong><span>${label}</span></div>`).join("")}</div>
    <div class="panel"><h3>Как устроен проект</h3><p class="prose">${esc(project.summary)}</p>
      <p class="entryline">Точка входа · ${esc(project.entryPoints.join(", ") || "main.py не найден")}</p></div>` : ""}
  `;
}

function deviceCard(device, side) {
  return `<article class="record">
    <span class="pill">${esc(device.kind)}</span><h3 class="wrap">${esc(device.name)}</h3>
    <p class="muted wrap">${esc(device.model !== "Не задано" ? `Модель · ${device.model}` : device.constructor)}</p>
    <dl>${device.fields.map((field) => `<dt>${esc(field.name)}</dt><dd>${esc(field.value)}</dd>`).join("")}</dl>
    ${device.dynamic ? `<p class="muted">Часть параметров определяется при запуске.</p>` : ""}
    <div class="button-group">${sourceLink(side, device.path, device.line)}
      ${side === "primary" ? button("Подготовить правку", "edit-device", { style: "button-text", small: true, attrs: `data-id="${esc(device.id)}"` }) : ""}
    </div>
  </article>`;
}

function logicCard(block, side) {
  const steps = block.triggers.length ? block.triggers.map((trigger) => trigger.text) : [];
  if (block.actions.length) steps.push(...block.actions.slice(0, 3).map((action) => action.text));
  return `<details class="record">
    <summary>${esc(block.name)} <span class="pill">${esc(block.kind)}</span></summary>
    ${steps.length ? `<div class="trace">${steps.map((step, index) => `${index ? '<span class="node-arrow" aria-hidden="true">→</span>' : ""}<span class="node-label">${esc(step)}</span>`).join("")}</div>` : ""}
    <p>${esc(block.summary)}</p>
    ${block.doc ? `<p class="muted">${esc(block.doc)}</p>` : ""}
    ${block.actions.length ? `<ol>${block.actions.map((action) => `<li>${esc(action.text)} ${sourceLink(side, block.path, action.line)}</li>`).join("")}</ol>` : ""}
    ${sourceLink(side, block.path, block.line)}
  </details>`;
}

function mapResults() {
  const loaded = current();
  if (!loaded) return "";
  const project = loaded.project;
  const side = loaded === state.primary ? "primary" : "secondary";
  const filter = state.filter.toLocaleLowerCase("ru").trim();
  const match = (fields) => fields.join(" ").toLocaleLowerCase("ru").includes(filter);
  if (state.tab === "wiring") return wiringMap(project, match);
  if (state.tab === "links") return moduleMap(project, match);
  if (state.tab === "route") return commandMap(project, match);
  if (state.tab === "library") return libraryMap(match);
  if (state.tab === "flow") {
    const results = [...project.blocks].sort((a, b) => Number(!!b.triggers.length) - Number(!!a.triggers.length))
      .filter((block) => match([block.name, block.path, block.kind, block.summary]));
    return results.length ? `<div class="list">${results.map((block) => logicCard(block, side)).join("")}</div>` :
      empty("Блоки не найдены", "Попробуйте другое название или посмотрите список модулей.");
  }
  if (state.tab === "devices") {
    const results = project.devices.filter((device) =>
      match([device.name, device.path, device.model, device.kind, ...device.fields.map((item) => item.value)]));
    return results.length ? `<div class="list row-list">${results.map((device) => deviceCard(device, side)).join("")}</div>` :
      empty("Подключения не найдены", "Проверьте фильтр или посмотрите исходники проекта.");
  }
  const modules = project.modules.filter((module) => match([module.path, module.doc, ...module.imports.map((item) => item.name)]));
  const warnings = project.warnings.filter((warning) => match([warning.path, warning.message]));
  const assets = project.otherFiles.filter((path) => match([path]));
  const results = [
    ...modules.map((module) => `<details class="record">
      <summary>${esc(module.path)} <span class="pill">${module.blocks} блок(ов)</span></summary>
      <p class="muted">Строк: ${module.lines} · Подключений и элементов: ${module.devices}</p>
      ${module.doc ? `<p>${esc(module.doc)}</p>` : ""}
      ${module.imports.length ? `<p>Зависимости</p><ul>${module.imports.map((item) => `<li>${esc(item.name)} ${sourceLink(side, module.path, item.line)}</li>`).join("")}</ul>` : ""}
      ${sourceLink(side, module.path, 1)}</details>`),
    ...warnings.map((warning) => `<article class="record"><span class="pill">Ошибка разбора</span>
      <h3 class="wrap">${esc(warning.path)}</h3><p class="wrap">${esc(warning.message)}</p></article>`),
    ...assets.map((path) => `<div class="record wrap"><span class="pill">Ресурс</span> ${esc(path)}</div>`),
  ];
  return results.length ? `<div class="list">${results.join("")}</div>` : empty("Файлы не найдены", "Попробуйте другой запрос.");
}

function mapView() {
  const project = current();
  if (!project) return title("Студия", "Карта проекта") + empty("Откройте проект", "После загрузки здесь появятся блоки логики, модули и подключения.",
    button("Выбрать проект", "focus-upload", { style: "button-primary", icon: "folder" }));
  const tabs = [["wiring", "Схема подключений"], ["links", "Связи модулей"], ["route", "Путь команды"],
    ["library", "Библиотека"], ["flow", "Логика и события"], ["devices", "Подключения"], ["modules", "Модули и ресурсы"]];
  return title("Карта проекта", project.project.name, "", reportButton(project)) +
    `<div class="tabs">${tabs.map(([id, label]) => button(label, "map-tab", { small: true, attrs: `data-id="${id}" aria-pressed="${state.tab === id}"` })).join("")}
    <label class="search"><input type="search" aria-label="Поиск по карте" placeholder="Поиск по карте" id="map-filter" value="${esc(state.filter)}"></label></div>
    ${project.project.warnings.length && state.tab !== "modules" ? `<p class="notice">Некоторые исходники пропущены при разборе. Подробнее на вкладке «Модули и ресурсы».</p>` : ""}
    <div id="map-results">${mapResults()}</div>`;
}

function compareView() {
  const heading = title("Два проекта", "Сравнение", "Посмотрите, какие модули, команды, события и устройства встречаются в каждой версии.");
  if (!state.primary || !state.secondary) return heading + empty("Нужны два проекта", "Добавьте основной проект и проект для сравнения.",
    button("Открыть рабочие проекты", "focus-upload", { style: "button-primary", icon: "folder" }));
  if (!state.comparison) return heading + empty("Готовим сравнение", "Сопоставляем обнаруженные возможности.");
  const match = state.comparison;
  const priority = (item) => item.kind === "Логика" ? 0 : item.kind === "Интервал" ? 1 : 2;
  const renderItem = (item, side) => `<div class="record"><span class="pill">${esc(item.kind)}</span> <strong class="wrap">${esc(item.title)}</strong>
    ${item.locations.slice(0, 3).map((loc) => sourceLink(side, loc.path, loc.line)).join("")}
    ${state.directionSet && side === otherSide(state.target) && item.kind === "Модуль" && !item.locations[0].path.endsWith("main.py") ?
      button("Выбрать модуль для переноса", "transfer-module", { style: "button-text", small: true, attrs: `data-id="${esc(item.locations[0].path)}"` }) : ""}</div>`;
  const columns = [["first", "primary", "Только в основном"], ["second", "secondary", "Только во втором"]];
  return heading + directionControl() + alignmentPanel() + `<div class="tabs">
    ${button(`Различия · ${match.first.length + match.second.length}`, "compare-tab", { small: true, attrs: `data-id="differences" aria-pressed="${state.compareTab === "differences"}"` })}
    ${button(`Совпадения · ${match.common.length}`, "compare-tab", { small: true, attrs: `data-id="common" aria-pressed="${state.compareTab === "common"}"` })}
    ${state.directionSet ? button("Перенести логику", "open-change", { small: true, icon: "arrow", style: "button-primary" }) : ""}</div>
    ${(state.primary.project.warnings.length || state.secondary.project.warnings.length) ?
      `<p class="notice">Сравнение частичное. В одном из проектов есть пропущенные исходники.</p>` : ""}
    ${state.compareTab === "common" ?
      `<div class="panel"><div class="compare-title"><h2>Есть в обоих проектах</h2><span class="pill">${match.common.length}</span></div>
        <div class="list row-list">${match.common.map(({ first, second }) => `<div class="record"><span class="pill">${esc(first.kind)}</span> <strong class="wrap">${esc(first.title)}</strong>
          <p>Основной${sourceLink("primary", first.locations[0].path, first.locations[0].line)}</p>
          <p>Второй${sourceLink("secondary", second.locations[0].path, second.locations[0].line)}</p></div>`).join("") || '<p class="prose">Совпадений не найдено.</p>'}</div></div>` :
      `<div class="grid compare-grid">${columns.map(([key, side, label]) => `<section class="panel"><div class="compare-title"><h2>${label}</h2><span class="pill">${match[key].length}</span></div>
        <p class="prose wrap">${esc(state[side].project.name)}</p>
        <div class="list fields">${[...match[key]].sort((a,b) => priority(a) - priority(b)).map((item) => renderItem(item, side)).join("") || '<p class="prose">Уникальных возможностей не обнаружено.</p>'}</div>
      </section>`).join("")}</div>`}`;
}

function changeView() {
  const titleHtml = title("Мастер проекта", "Правки", targetProject() ? `Изменяемый проект · ${targetProject().project.name}` : "Откройте проект для редактирования.");
  if (!targetProject()) return titleHtml + empty("Откройте основной проект", "Студии нужны исходники, чтобы подготовить правки.",
    button("Рабочие проекты", "focus-upload", { style: "button-primary", icon: "folder" }));
  const plan = state.plan;
  const device = targetProject().project.devices.find((item) => item.id === plan.device);
  const transferable = donorProject()?.project.blocks.filter((item) => item.transferable) || [];
  const modules = donorProject()?.project.modules.filter((item) => !/(^|\/)main\.py$/.test(item.path)) || [];
  const targets = targetProject().project.modules.map((item) => [item.path, item.path]);
  const driverChoices = state.options.drivers.map((item) => [item.id, `${item.model} · ${item.driver} (${item.side === "primary" ? "целевой" : "образец"})`]);
  const mapping = state.options.commandTargets.find((item) => item.id === plan.commandId);
  return titleHtml + `<div class="plan">
    ${directionControl()}
    ${planHistory()}
    ${assistantEditor(plan)}
    ${requirementsView(plan)}
    ${periodEditor(targetProject().project, plan)}
    ${actionEditor(targetProject().project, plan)}
    <section class="panel">
      <h2>Оборудование и подключение</h2>
      <div class="fields">
        <label class="field">Устройство
          <select id="device">${optionsFor(targetProject().project.devices
            .filter((item) => !["Button", "Knob", "Slider", "Level", "Label"].includes(item.family))
            .map((item) => [item.id, `${item.name} · ${item.kind} · ${item.path}:${item.line}`]), plan.device, "Выберите устройство")}</select>
        </label>
      </div>
      ${device ? `<div class="record inner-record"><h3>Текущее подключение</h3>
        <dl><dt>Тип</dt><dd>${esc(device.kind)}</dd><dt>Модель</dt><dd>${esc(device.model)}</dd>
          ${device.fields.map((field) => `<dt>${esc(field.name)}</dt><dd>${esc(field.value)}</dd>`).join("")}</dl>
        ${sourceLink(state.target, device.path, device.line)}</div>
        <div class="fields two">
          <label class="field">Новая модель<input id="plan-model" type="text" maxlength="160" value="${esc(plan.model)}" placeholder="Введите обозначение модели"></label>
          <label class="field">Способ управления из задания<input id="plan-method" type="text" maxlength="100" value="${esc(plan.method)}" placeholder="Например, TCP или RS-232"></label>
        </div>
        ${plan.method ? `<p class="prose">Сверьте способ управления из задания с текущим подключением. Студия сохраняет тип интерфейса при выборе драйвера.</p>` : ""}
        <label class="field">Драйвер, использованный с этой моделью<select id="plan-driver">${optionsFor(driverChoices, plan.driver, "Оставить текущий драйвер")}</select></label>
        <div class="fields">
          <label class="choice"><input id="plan-compatible" type="checkbox"${plan.compatible ? " checked" : ""}>Я проверил, что текущий драйвер поддерживает новую модель</label>
          <label class="choice"><input id="plan-connection" type="checkbox"${plan.changeConnection ? " checked" : ""}>Изменить параметры подключения</label>
          ${plan.changeConnection ? `<div class="fields two">${device.fields.filter((field) => field.editable).map((field) =>
            `<label class="field">${esc(field.name)}<input data-field="${esc(field.name)}" type="text" maxlength="160"
              placeholder="${esc(field.value)}" value="${esc(plan.fields[field.name] || "")}"></label>`).join("") ||
            '<p class="prose">В этом интерфейсе параметры вычисляются или отсутствуют.</p>'}</div>
            <p class="prose">Пустые поля сохраняют исходные значения.</p>` : ""}
        </div>` : plan.model || plan.method ? `<p class="notice">Распознано${plan.model ? ` · модель ${esc(plan.model)}` : ""}${plan.method ? ` · управление ${esc(plan.method)}` : ""}. Выберите устройство, чтобы проверить подключение.</p>` : ""}
    </section>
    <section class="panel"><h2>Функционал</h2>
      <p class="prose">Выберите модуль или функцию из проекта-образца, либо замените команду в целевом проекте.</p>
      ${donorProject() ? `<details${plan.selections.length ? " open" : ""}><summary>Перенос из проекта-образца · ${plan.selections.length} выбрано</summary>
        <div class="fields">
          ${modules.map((module) => `<label class="choice"><input type="checkbox" data-module="${esc(module.path)}"${plan.selections.some((item) => item.type === "module" && item.id === module.path) ? " checked" : ""}>Модуль · ${esc(module.path)}</label>`).join("")}
          ${transferable.map((block) => {
            const item = plan.selections.find((selection) => selection.type === "function" && selection.id === block.id);
            const handlers = targetProject().project.blocks.filter((entry) => entry.path === item?.target && entry.kind === "обработчик" && entry.transferable);
            const argumentsForCall = targetProject().project.devices.filter((entry) => entry.path === item?.target && entry.moduleLevel);
            return `<div><label class="choice"><input type="checkbox" data-function="${esc(block.id)}"${item ? " checked" : ""}>Функция · ${esc(block.name)} (${esc(block.path)}:${block.line})</label>
              ${item ? `<div class="fields">
                <label class="field">Модуль назначения<select data-target="${esc(block.id)}">${optionsFor(targets, item.target, "Выберите модуль")}</select></label>
                ${handlers.length ? `<label class="field">Вызывать в начале обработчика<select data-activate="${esc(block.id)}">${optionsFor(handlers.map((entry) =>
                  [entry.id, `${entry.name} · ${entry.triggers.map((trigger) => trigger.text).join(", ")}`]), item.activate, "Только добавить функцию")}</select></label>` : ""}
                ${item.activate ? `<label class="field">Передать в функцию<select data-argument="${esc(block.id)}">${optionsFor(argumentsForCall.map((entry) =>
                  [entry.name, `${entry.name} · ${entry.kind}`]), item.argument, block.requiredArgs ? "Выберите устройство" : "Без аргументов")}</select></label>` : ""}
              </div>` : ""}</div>`;
          }).join("")}
          <p class="prose">Перенос проверяет зависимости. Импорт и вызов отдельного модуля подключаются в исходниках проекта.</p>
        </div>
      </details>` : `<p class="entryline">Добавьте проект-образец для переноса функций и модулей.</p>`}
      <details${plan.commandId ? " open" : ""}><summary>Ручная замена имени команды</summary><div class="fields">
        <label class="field">Вызов в целевом проекте<select id="command-from">${optionsFor(state.options.commandTargets.map((item) =>
          [item.id, `${item.call} → ${item.command} · ${item.path}:${item.line}`]), plan.commandId, "Выберите вызов")}</select></label>
        ${mapping ? commandAdvice(targetProject().project.assistant[mapping.id],state.target) : ""}
        <label class="field">Все имена из проектов · совместимость не подтверждена<select id="command-to">${optionsFor(state.options.commandNames.map((name) =>
          [name, name]), plan.commandValue, "Выберите команду")}</select></label>
        ${mapping ? `<label class="choice"><input type="checkbox" id="command-confirm"${plan.commandConfirmed ? " checked" : ""}>Я проверил, что устройство принимает новую команду с текущими аргументами</label>` : ""}
      </div></details>
    </section>
    <section class="panel"><h2>Комментарии к коду</h2>
      <p class="prose">Добавьте пояснения к функциям, классам и обработчикам в исходники целевого проекта.</p>
      <div class="fields"><label class="choice"><input id="plan-comments" type="checkbox"${plan.comments ? " checked" : ""}>Добавить русские комментарии</label></div>
    </section>
    <div class="panel plan-actions">
      <p class="muted">Копия «${esc(targetProject().project.name)}» · ZIP</p>
      <div class="button-group">${button("Показать изменения", "preview", { style: "button-primary", icon: "diff" })}
      ${button("Скачать копию", "export", { icon: "download", attrs: state.preview ? "" : "disabled" })}</div>
    </div>
    ${previewMarkup()}
  </div>`;
}

function diffMarkup(files) {
  return `<div class="list fields">${files.map((file, index) => `<details class="record"${index === 0 ? " open" : ""}>
      <summary>${esc(file.path)} <span class="pill">${esc(file.mode)}</span></summary>
      <pre class="patch" tabindex="0">${file.diff.split("\n").map((line) => `<span class="${line.startsWith("+") ? "plus" :
        line.startsWith("-") ? "minus" : line.startsWith("@@") ? "context" : ""}">${esc(line) || " "}</span>`).join("")}</pre>
      ${file.truncated ? `<p class="muted">Показаны первые 450 строк правок к файлу.</p>` : ""}
    </details>`).join("")}</div>`;
}

function previewMarkup() {
  if (!state.preview) return "";
  return `<section id="preview" class="panel"><h2>Предварительный просмотр</h2>
    <p class="prose">Копия «${esc(state.preview.target)}» · Изменено файлов · ${state.preview.files.length}</p>
    ${state.preview.preserved ? '<p class="notice">Объявления устройств, модели и параметры подключения сверены и сохранены.</p>' : ""}
    <details class="after-review"><summary>Замечания после правок · ${state.preview.before} → ${state.preview.issues.length}</summary>
      ${state.preview.issues.map(issue=>`<p class="prose">${esc(issue.path)}:${issue.line} · ${esc(issue.title)} · ${esc(issue.detail)}</p>`).join("")}
    </details>
    ${diffMarkup(state.preview.files)}</section>`;
}

function render() {
  stopPlayback();
  chrome();
  const views = { room: roomView, studio: studioView, atlas: atlasView, overview, map: mapView,
    bench: benchView, review: reviewView, compare: compareView, change: changeView };
  $("#view").innerHTML = views[state.page]();
  paintView();
}

function resetDerived() {
  resetVisuals();
  state.target = state.primary ? "primary" : "secondary";
  state.directionSet = false;
  state.drafts = {};
  state.issueFilter = "";
  state.tab = "wiring";
  historyPlans.clear();
  collectLibrary();
  state.filter = "";
  state.plan = freshPlan();
  state.options = { drivers: [], commandTargets: [], commandNames: [] };
  state.comparison = null;
  state.alignment = null;
  state.compareTab = "differences";
  state.preview = null;
}

function release(ids) {
  if (ids.length) void api("release", { ids }).catch(() => undefined);
}

async function busy(work) {
  if (state.busy) return;
  state.busy = true;
  chrome();
  try {
    await work();
  } catch (error) {
    notify(error.message, true);
  } finally {
    state.busy = false;
    chrome();
  }
}

async function upload(input, folder) {
  const selected = [...input.files];
  input.value = "";
  if (!selected.length) return;
  const side = state.pickerSide;
  const files = folder ? selected.filter((item) => !item.webkitRelativePath.split("/").slice(1)
    .some((part) => [".git", "__pycache__", ".venv", "node_modules", "__MACOSX"].includes(part))) : selected;
  if (!files.length) {
    notify("В выбранной папке нет файлов проекта.", true);
    return;
  }
  const name = folder ? files[0].webkitRelativePath.split("/")[0] : files[0].name;
  if (files.reduce((size, item) => size + item.size, 0) > 48 * 1024 * 1024 || files.length > 4000) {
    notify("Выбрано больше 48 МБ или 4 000 файлов. Откройте папку с исходниками проекта.", true);
    return;
  }
  await busy(async () => {
    notify(`Анализируем «${name}»…`);
    let body = files[0];
    if (folder) {
      body = new FormData();
      body.append("paths", JSON.stringify(files.map((item) => item.webkitRelativePath.split("/").slice(1).join("/"))));
      files.forEach((item, index) => body.append(`file${index}`, item, "source"));
    }
    const loaded = await api("upload", null, { body, headers: { "X-Project-Name": encodeURIComponent(name) } });
    if (state[side]) release(projectIds(state[side]));
    const other = side === "primary" ? "secondary" : "primary";
    if (state[other]?.demo && !state[other].explicit) {
      release(projectIds(state[other]));
      state[other] = null;
    }
    state[side] = loaded;
    state.side = side;
    resetDerived();
    changePage("room");
  });
}

async function loadComparison() {
  if (state.comparison || !state.primary || !state.secondary) return;
  const ids = projects();
  try {
    const data = await api("compare", ids);
    const latest = projects();
    if (ids.primary !== latest.primary || ids.secondary !== latest.secondary) return;
    state.comparison = data;
    if (state.page === "compare") render();
  } catch (error) {
    if (state.page === "compare") notify(error.message, true);
  }
}

async function loadOptions() {
  if (!targetProject()) return;
  const request = { ...editProjects(), device: state.plan.device };
  try {
    const result = await api("options", request);
    const latest = editProjects();
    if (request.primary !== latest.primary || request.secondary !== latest.secondary || request.device !== state.plan.device) return;
    state.options = result;
    if (state.page === "change") {
      const active = document.activeElement;
      const period = active.closest("[data-timer]")?.dataset.timer;
      const field = active.id;
      render();
      if (period) scrollToPeriod(period);
      else if (field) document.getElementById(field)?.focus({ preventScroll: true });
    }
  } catch (error) {
    if (state.page === "change") notify(error.message, true);
  }
}

function buildPlan() {
  const plan = state.plan;
  const result = { comments: plan.comments, transfer: plan.selections };
  if (plan.suggestion) {
    result.suggestion = plan.suggestion;
    result.preserve = true;
  }
  if ((plan.model || plan.driver || plan.changeConnection) && !plan.device) throw new Error("Выберите устройство для правки.");
  if (plan.device && (plan.model || plan.driver || plan.changeConnection)) {
    const fields = plan.changeConnection ? Object.fromEntries(Object.entries(plan.fields).filter(([, value]) => value.trim())) : {};
    result.device = { id: plan.device, model: plan.model, driver: plan.driver, compatible: plan.compatible, fields, method: plan.method };
  }
  if (plan.commandId || plan.commandValue) {
    if (!plan.commandId || !plan.commandValue || !plan.commandConfirmed) {
      throw new Error("Для замены команды выберите вызов, новую команду и подтвердите совместимость аргументов.");
    }
    result.commands = [{ id: plan.commandId, value: plan.commandValue }];
    result.preserve = true;
  }
  buildLogic(plan, result);
  return result;
}

function selectedTransfer(type, id, checked) {
  const previous = state.plan.selections.find((item) => item.id === id && item.type === type);
  state.plan.selections = state.plan.selections.filter((item) => item.id !== id || item.type !== type);
  if (checked) state.plan.selections.push(previous || { type, id, target: "" });
  clearPreview();
}

async function openSource(button) {
  const loaded = state[button.dataset.side];
  if (!loaded) return;
  const path = button.dataset.path;
  const selectedLine = Number(button.dataset.line);
  const dlg = $("#source-dialog");
  $("#source-title").textContent = path;
  const preview = $("#source-code");
  preview.textContent = "Загружаем исходник…";
  dlg.showModal();
  try {
    const response = await fetch(fileUrl("source", { id: loaded.id, path }));
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    const spam = new Set(loaded.project.issues.filter(item => item.kind === "spam" && item.path === path).map(item => item.line));
    preview.innerHTML = data.code.split(/\r\n|\n|\r/).map((line, index) =>
      `<span class="${index + 1 === selectedLine ? "current" : ""} ${spam.has(index + 1) ? "spam-line" : ""}"><span class="lineno" aria-hidden="true">${index + 1}</span>${esc(line) || " "}</span>`).join("");
    $(".current", preview)?.scrollIntoView({ block: "center" });
    preview.focus({ preventScroll: true });
  } catch (error) {
    preview.textContent = error.message;
  }
}

function focusUpload(side = "primary") {
  changePage("overview");
  const card = $(`#upload-${side}`);
  card?.scrollIntoView({ block: "nearest" });
  $('[data-action="pick-folder"]', card)?.focus({ preventScroll: true });
}

function chooseDevice(id) {
  if (state.plan.device && state.plan.device !== id) {
    Object.assign(state.plan, { model: "", method: "", fields: {} });
  }
  Object.assign(state.plan, { device: id, driver: "", compatible: false, changeConnection: false });
  state.options.drivers = [];
  clearPreview();
  void loadOptions();
}

async function loadDemo(explicit) {
  notify("Открываем демонстрационные проекты…");
  const demo = await api("demo");
  release([...projectIds(state.primary), ...projectIds(state.secondary)]);
  state.primary = { ...demo.primary, demo: true, explicit };
  state.secondary = { ...demo.secondary, demo: true, explicit };
  state.side = "primary";
  resetDerived();
  if (explicit) changePage("room");
  else {
    notify();
    render();
    if (state.page === "compare") await loadComparison();
    if (state.page === "bench") await loadBench();
  }
}

$("#folder").addEventListener("change", (event) => void upload(event.target, true));
$("#archive").addEventListener("change", (event) => void upload(event.target, false));

window.addEventListener("hashchange", () => {
  const page = location.hash.slice(1);
  if (!page || page !== state.page) changePage(page || "room");
});

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const { action, side, id } = button.dataset;
  switch (action) {
    case "atlas-pdf":
      void busy(async () => {
        const loaded = current();
        const name = $(".atlas-cover h1").textContent.replace(/[\\/:*?"<>|]+/g, "-");
        button.disabled = true;
        button.textContent = "Готовим PDF…";
        notify();
        try {
          const blob = await api("atlas", { id: loaded.id, side: state.side, demo: loaded.demo }, { binary: true });
          download(blob, `Атлас — ${name}.pdf`);
        } finally {
          button.disabled = false;
          button.innerHTML = `${icon("download")} Скачать PDF`;
        }
      });
      break;
    case "demo":
      void busy(() => loadDemo(true));
      break;
    case "pick-project":
      if (state[side]) {
        state.side = side;
        state.filter = "";
        resetVisuals();
        changePage("room");
      } else {
        focusUpload(side);
      }
      break;
    case "focus-upload":
      focusUpload();
      break;
    case "open-change":
      changePage("change");
      break;
    case "pick-folder":
    case "pick-archive":
      if (state.busy) return;
      state.pickerSide = side;
      $(action === "pick-folder" ? "#folder" : "#archive").click();
      break;
    case "remove-project":
      if (state.busy) return;
      release(projectIds(state[side]));
      state[side] = null;
      state.side = state.primary ? "primary" : "secondary";
      resetDerived();
      render();
      notify("Проект убран из текущего сеанса.");
      break;
    case "map-tab":
      state.tab = id;
      state.filter = "";
      render();
      $(`[data-action="map-tab"][data-id="${id}"]`)?.focus();
      break;
    case "compare-tab":
      state.compareTab = id;
      render();
      $(`[data-action="compare-tab"][data-id="${id}"]`)?.focus();
      break;
    case "source":
      void openSource(button);
      break;
    case "edit-device":
      setTarget(state.side);
      if (state.plan.device !== id) chooseDevice(id);
      changePage("change");
      break;
    case "transfer-module":
      selectedTransfer("module", id, true);
      changePage("change");
      notify("Модуль добавлен в план правок.");
      break;
    case "parse":
      void busy(async () => {
        if (!state.plan.text.trim()) throw new Error("Опишите, что нужно изменить.");
        const draft = state.plan;
        const text = draft.text;
        const result = await api("parse", { text });
        if (state.plan !== draft || draft.text !== text) return;
        draft.requirementsReady = true;
        if (result.model) state.plan.model = result.model;
        if (result.method) state.plan.method = result.method;
        Object.assign(state.plan.fields, result.fields);
        clearPreview();
        render();
        notify(result.model || result.method || Object.keys(result.fields).length ?
          "Распознанные параметры заполнены. Проверьте их перед правкой." :
          "Проверьте предложенный план под описанием задачи.");
      });
      break;
    case "preview":
      void busy(async () => {
        notify();
        const plan = buildPlan();
        const ids = editProjects();
        const result = await api("preview", { ...ids, plan });
        if (JSON.stringify(plan) !== JSON.stringify(buildPlan()) || ids.primary !== targetProject()?.id ||
            ids.secondary !== donorProject()?.id) return;
        state.preview = result;
        rememberPlan();
        render();
        $("#preview")?.scrollIntoView({ block: "nearest" });
      });
      break;
    case "export":
      void busy(async () => {
        if (!state.preview) return;
        const plan = buildPlan();
        const name = targetProject().project.name;
        const blob = await api("export", { ...editProjects(), plan }, { binary: true });
        download(blob, `${name.replace(/[\\/:*?"<>|]+/g, "-")}-edited.zip`);
        notify("Изменённая копия выгружена.");
      });
      break;
  }
});

document.addEventListener("input", (event) => {
  const input = event.target;
  const key = { "plan-text": "text", "plan-model": "model", "plan-method": "method" }[input.id];
  if (input.id === "map-filter") {
    state.filter = input.value;
    $("#map-results").innerHTML = mapResults();
  } else if (key) {
    state.plan[key] = input.value;
    if (key !== "text") clearPreview();
  } else if (input.dataset.field) {
    state.plan.fields[input.dataset.field] = input.value;
    clearPreview();
  }
});

document.addEventListener("change", (event) => {
  const input = event.target;
  const plan = state.plan;
  switch (input.id) {
    case "device": chooseDevice(input.value); render(); break;
    case "plan-driver": {
      plan.driver = input.value;
      const choice = state.options.drivers.find((item) => item.id === plan.driver);
      if (choice) plan.model = choice.model;
      clearPreview();
      render();
      break;
    }
    case "plan-compatible": plan.compatible = input.checked; clearPreview(); break;
    case "plan-connection": plan.changeConnection = input.checked; clearPreview(); render(); break;
    case "plan-comments": plan.comments = input.checked; clearPreview(); break;
    case "command-from": plan.commandId = input.value; plan.commandValue = ""; plan.suggestion = null; plan.commandConfirmed = false; clearPreview(); render(); break;
    case "command-to": plan.commandValue = input.value; plan.commandConfirmed = false; clearPreview(); render(); break;
    case "command-confirm": plan.commandConfirmed = input.checked; clearPreview(); break;
    default:
      if (input.dataset.module) selectedTransfer("module", input.dataset.module, input.checked);
      if (input.dataset.function) {
        selectedTransfer("function", input.dataset.function, input.checked);
        render();
      }
      if (input.dataset.target || input.dataset.activate || input.dataset.argument) {
        const key = input.dataset.target ? "target" : input.dataset.activate ? "activate" : "argument";
        const item = plan.selections.find((entry) => entry.type === "function" && entry.id === input.dataset[key]);
        if (item) {
          item[key] = input.value;
          if (key === "target") item.activate = "";
          if (key !== "argument") item.argument = "";
        }
        clearPreview();
        if (key !== "argument") render();
      }
  }
});

render();
if (["room", "studio", "atlas", "review", "map", "compare", "bench"].includes(state.page)) void busy(() => loadDemo(false));
