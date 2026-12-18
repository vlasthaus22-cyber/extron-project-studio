"use strict";

const otherSide = (side) => (side === "primary" ? "secondary" : "primary");
const targetProject = () => state[state.target];
const donorProject = () => state[otherSide(state.target)];
const editProjects = () => ({ primary: targetProject()?.id, secondary: donorProject()?.id });
const issueLabels = { error: "Ошибка", spam: "Возможный спам", check: "Проверить" };

function setTarget(side) {
  if (!state[side]) return;
  if (state.target !== side) {
    state.alignment = null;
    state.drafts[state.target] = state.plan;
    state.plan = state.drafts[side] || freshPlan();
    state.target = side;
    state.options = { drivers: [], commandNames: [], commandTargets: [], actions: [] };
    clearPreview();
  }
  state.side = side;
  state.directionSet = true;
  resetVisuals();
}

function directionControl() {
  if (!state.primary || !state.secondary) return "";
  return `<section class="panel direction">
    <h2>Какой проект изменить?</h2>
    <div class="grid">${["primary", "secondary"]
      .map(
        (
          side,
        ) => `<button type="button" class="direction-choice" data-target-side="${side}" aria-pressed="${state.directionSet && state.target === side}">
      <strong>${side === "primary" ? "Первый" : "Второй"} · ${esc(state[side].project.name)}</strong>
      <span>По образцу «${esc(state[otherSide(side)].project.name)}»</span>
      </button>`,
      )
      .join("")}</div>
    ${state.directionSet ? `<p class="prose">Изменения попадут в копию «${esc(targetProject().project.name)}». При переносе логики студия сверит объявления оборудования до и после правки.</p>` : ""}
    </section>`;
}

function reviewLink(project) {
  const count = project.issues.length;
  const spam = project.issues.filter((item) => item.kind === "spam").length;
  return `<a class="review-link ${count ? "has-issues" : ""}" href="#review">Диагностика · ${count}${spam ? ` · Возможный спам · ${spam}` : ""} ↗</a>`;
}

function issueRows(issues, side, actionable = false) {
  return (
    issues
      .map(
        (item) => `<div class="issue ${item.kind}">
      <small>${issueLabels[item.kind]}</small>
      <div><strong>${esc(item.title)}</strong><p>${esc(item.detail)}</p>
      ${sourceLink(side, item.path, item.line)}
      ${actionable && item.manual ? `<p>Вручную · ${esc(item.manual)}</p>` : ""}</div>
      ${actionable && (item.timer || item.fix) ? `<div class="issue-tools">
        ${item.fix ? button("Исправить", "repair-one", {small:true, attrs:`data-issue="${item.id}" title="${esc(item.fix)}"`}) : ""}
        ${item.timer ? button("Настроить период", "tune", { small: true, attrs: `data-period="${esc(item.timer)}"` }) : ""}
      </div>` : ""}
    </div>`,
      )
      .join("") || `<p class="prose">По доступным проверкам замечаний нет.</p>`
  );
}

function periodText(timer) {
  if (timer.seconds === null) return `${timer.expr} · вычисляется`;
  const minutes = timer.seconds > 0 && timer.seconds % 60 === 0 ? ` · ${timer.seconds / 60} мин` : "";
  return `${timer.seconds} с${minutes}`;
}

function reviewView() {
  if (!current()) return noProject();
  const project = current().project;
  const filter = state.issueFilter;
  const items = project.issues.filter((issue) => !filter || issue.kind === filter);
  const switcher =
    state.primary && state.secondary
      ? ["primary", "secondary"]
          .map(
            (side) =>
              `<button class="button button-outline small" data-review-side="${side}" aria-pressed="${state.side === side}">${side === "primary" ? "Первый" : "Второй"} проект</button>`,
          )
          .join("")
      : "";
  return `${title("Проверка кода", "Диагностика", project.name, switcher)}
  <div class="plan">
    ${repairPanel(current())}
    <section class="panel">
      <h2>${current().original ? "Замечания в открытой копии" : "Замечания в исходном проекте"}</h2>
      <div class="tabs">${[["", "Все"], ...Object.entries(issueLabels)].map(([key, label]) => `<button class="button button-outline small" data-filter="${key}" aria-pressed="${key === filter}">${label} · ${project.issues.filter((i) => !key || i.kind === key).length}</button>`).join("")}</div>
      ${issueRows(items, state.side, true)}
      <p class="prose">Студия отмечает повторные команды, постоянные циклы без видимой паузы и обмен по таймеру с периодом меньше секунды. Оценка основана на коде. Реальная частота зависит от условий выполнения.</p>
    </section>
    <section class="panel"><h2>Таймеры и задержки</h2>
      ${
        project.periods
          .map(
            (timer) => `<div class="period-row"><div>
        <strong>${esc(timer.callback)}</strong> · ${timer.family === "Timer" ? "повтор" : "задержка"} · ${esc(periodText(timer))}
        <p class="prose">${esc(timer.commands.join(", ") || "Прямые команды обмена не найдены")}</p>
        ${sourceLink(state.side, timer.path, timer.line)}</div>
        ${timer.editable ? button("Изменить интервал", "tune", { attrs: `data-period="${esc(timer.id)}"` }) : ""}</div>`,
          )
          .join("") || '<p class="prose">Вызовов Timer и Wait не найдено.</p>'
      }
    </section>
    <section class="panel"><h2>Что нужно добавить?</h2><p class="prose">Чтобы сопоставить требования с кодом, опишите задачу или загрузите список функций в мастере правок.</p>
    ${button("Составить план", "requirements", { style: "button-text" })}</section>
  </div>`;
}

const featureRules = [
  ["AudioMute", /audiomute|мьют|заглуш|(?:включ|выключ|отключ|убрать|без)\S*\s+звук/iu],
  ["Volume", /volume|громк|уровень звука/iu],
  ["Power", /power|питани|(?:включ|выключ|отключ).{0,15}(?:экран|проектор)/iu],
  ["Input", /\binput\b|hdmi|выбор вход|источник|переключ.{0,12}вход/iu],
  ["ShowPage", /showpage|страниц/iu],
  ["ShowPopup", /showpopup|всплывающ|откры.{0,12}окн/iu],
  ["Update", /\bupdate\b|статус|опрос|запрос.{0,12}состоян/iu],
  ["SubscribeStatus", /subscribestatus|подписк/iu],
  ["WriteStatus", /writestatus|запис.{0,12}статус/iu],
];

function requestedValue(feature, line) {
  if (feature === "Input") return line.match(/hdmi\s*\d+/i)?.[0];
  if (feature === "Volume") return line.match(/(?:volume|громк\p{L}*)\D{0,12}(\d+)/iu)?.[1];
  if (feature === "Power" || feature === "AudioMute") {
    const off = /выключ|отключ|убрать|без звук/iu.test(line);
    const on = /включ/iu.test(line);
    if (off !== on) return (feature === "Power" ? on : off) ? "On" : "Off";
    return line.match(/\b(on|off)\b/i)?.[0];
  }
}

function matchAction(project, feature, argument) {
  const key = feature.toLowerCase();
  const normalize = (value) => String(value).toLowerCase().replace(/\s/g, "");
  for (const block of project?.blocks || []) {
    const action = block.actions.find((item) => {
      if (argument && normalize(item.argument) !== normalize(argument)) return false;
      if (["power", "input", "audiomute", "volume"].includes(key) && item.method !== "Set") return false;
      return [item.command, item.method, item.callee].some((value) => value?.toLowerCase() === key);
    });
    if (action) return { path: block.path, line: action.line, text: action.text, column: action.column };
    if (!argument && block.name.toLowerCase() === key) return block;
  }
}

function featurePlan(text) {
  const project = targetProject().project;
  const donor = donorProject()?.project;
  const results = [];
  const names = new Set();
  for (const p of [project, donor]) {
    for (const block of p?.blocks || []) {
      if (block.transferable) names.add(block.name);
      for (const action of block.actions) if (action.command) names.add(action.command);
    }
  }
  for (const line of text
    .split(/[\n;]+|[.!?]\s+/)
    .map((s) => s.trim())
    .filter(Boolean)) {
    const features = new Set(featureRules.filter(([, rule]) => rule.test(line)).map(([key]) => key));
    const tokens = new Set(line.toLowerCase().split(/[^\p{L}\d_]+/u));
    for (const name of names) if (tokens.has(name.toLowerCase())) features.add(name);
    if (features.has("Update") && !/включ|отключ|выключ/iu.test(line)) features.delete("Power");
    const time = [
      ...line.matchAll(/(\d+(?:[.,]\d+)?)\s*(мин\p{L}*|сек\p{L}*|с|час\p{L}*|min|sec)(?!\p{L})/giu),
    ].at(-1);
    if (time) {
      const unit = time[2].toLowerCase();
      const seconds =
        Number(time[1].replace(",", ".")) *
        (/^(мин|min)/.test(unit) ? 60 : unit.startsWith("час") ? 3600 : 1);
      const timers = project.periods.filter((t) => t.editable && t.family === "Timer");
      const related = timers.filter(
        (t) =>
          tokens.has(t.callback.toLowerCase()) ||
          t.commands.some((c) => /\.(Update|WriteStatus|Send|SetState|SetText)$/.test(c)),
      );
      results.push({
        name: `Период · ${seconds} с`,
        detail: related.length
          ? "Выберите нужный таймер. Студия заменит интервал только в этом вызове."
          : "Проверьте, где в проекте запускается опрос. Подходящий таймер однозначно определить не удалось.",
        timers: related,
        seconds,
      });
    }
    for (const feature of features) {
      const desired = requestedValue(feature, line);
      const existing = matchAction(project, feature, desired),
        source = matchAction(donor, feature, desired);
      const option = state.options.actions?.find(
        (item) => source && item.id === `${source.path}:${source.line}:${source.column}`,
      );
      const message = existing
        ? `В целевом проекте есть «${existing.text || existing.name}». Проверьте запуск и аргументы.`
        : source
          ? `Найдено в образце · ${option?.command || source.text || source.name}. ${option ? "Выберите местный обработчик и устройство для команды." : "Изучите зависимости и выберите функцию для переноса."}`
          : "Совпадений нет. Уточните команду драйвера, её параметры и событие запуска.";
      results.push({
        name: desired ? `${feature} → ${desired}` : feature,
        detail: message,
        source: existing || source,
        side: existing ? state.target : otherSide(state.target),
        action: option && !existing ? option : null,
      });
    }
    if (!features.size && !time)
      results.push({
        name: line,
        detail:
          "Функция не распознана. Укажите имя команды, обработчика или поддерживаемого действия, например «громкость».",
      });
  }
  return results;
}

function requirementsView(plan) {
  const rows = plan.requirementsReady ? featurePlan(plan.text) : [];
  return `<section class="panel" id="requirements"><h2>Требуемый функционал</h2>
    <div class="fields">
    <label class="field">Описание задачи или список функций
      <textarea id="plan-text" maxlength="16000" placeholder="Например, добавить отключение звука. Опрос статуса питания раз в 3 минуты.">${esc(plan.text)}</textarea>
    </label>
    <div class="button-group">${button("Составить план", "parse", { icon: "code", small: true })}
      <label class="button button-outline small">Загрузить TXT или MD<input id="requirements-file" type="file" accept=".txt,.md" hidden></label>
    </div></div>
    <div id="advice">${rows
      .map(
        (row) => `<div class="advice"><strong>${esc(row.name)}</strong><p class="prose">${esc(row.detail)}</p>
      ${row.source ? sourceLink(row.side, row.source.path, row.source.line) : ""}
      ${row.action ? button("Добавить к переносу", "suggest-action", { style: "button-text", attrs: `data-id="${esc(row.action.id)}"` }) : ""}
      ${(row.timers || []).map((timer) => button(`${timer.callback} · ${periodText(timer)} → ${row.seconds} с`, "suggest-period", { style: "button-text", attrs: `data-period="${esc(timer.id)}" data-seconds="${row.seconds}"` })).join("")}
    </div>`,
      )
      .join("")}</div>
  </section>`;
}

function periodEditor(project, plan) {
  if (!project.periods.length) return "";
  return `<section class="panel" id="timing"><h2>Интервалы и статусы</h2>
    <p class="prose">Заполните только изменяемые периоды. Общая константа в других вызовах сохранится. Интервал влияет на весь обработчик.</p>
    ${project.periods
      .map((timer) => {
        const edit = plan.periods[timer.id] || {};
        return `<div class="period-row" data-timer="${esc(timer.id)}"><div><strong>${esc(timer.callback)}</strong> · ${timer.family} · ${esc(periodText(timer))}
        <p class="prose">${esc(timer.commands.join(", "))}</p>${sourceLink(state.target, timer.path, timer.line)}</div>
        ${
          timer.editable
            ? `<div class="duration"><input aria-label="Новый период ${esc(timer.callback)}" placeholder="Как сейчас" inputmode="decimal" type="text" data-duration value="${esc(edit.value)}">
        <select aria-label="Единица времени" data-unit>${[
          [1, "секунды"],
          [60, "минуты"],
          [3600, "часы"],
        ]
          .map(([n, label]) => `<option value="${n}" ${edit.unit === n ? "selected" : ""}>${label}</option>`)
          .join("")}</select></div>`
            : ""
        }</div>`;
      })
      .join("")}</section>`;
}

function actionEditor(target, plan) {
  const actions = state.options.actions || [];
  if (!donorProject() || !actions.length) return "";
  const handlers = target.blocks.filter((b) => b.transferable && b.triggers.length);
  const handler = handlers.find((item) => item.id === plan.handler);
  const devices = target.devices.filter((d) => d.moduleLevel && d.path === handler?.path);
  return `<section class="panel" id="adapt"><h2>Действия по образцу</h2>
    <p class="prose">Отметьте отдельные команды из «${esc(donorProject().project.name)}» в порядке выполнения. Для каждой выберите устройство из «${esc(target.name)}». Условия и циклы образца в этот перенос не входят.</p>
    <div class="fields two">
      <label class="field">Событие в изменяемом проекте<select id="activation">${optionsFor(
        handlers.map((b) => [b.id, `${b.name} · ${b.triggers[0].text} · ${b.path}`]),
        plan.handler,
        "Выберите обработчик",
      )}</select></label>
      <label class="field">Способ изменения<select id="insertion"><option value="add">Добавить в начало</option>
        ${(handler?.actions || [])
          .filter((action) => action.statement)
          .map(
            (action) =>
              `<option value="${esc(action.statement)}" ${plan.statement === action.statement ? "selected" : ""}>Заменить строку ${action.line} · ${esc(action.text)}</option>`,
          )
          .join("")}
        <option value="replace" ${plan.replace ? "selected" : ""}>Заменить простые команды обработчика</option></select></label>
    </div>
    ${handler ? `<p class="prose">Сейчас · ${esc(handler.summary)}</p>${sourceLink(state.target, handler.path, handler.line)}` : ""}
    <div class="command-list">${actions
      .map((action) => {
        const index = plan.actions.findIndex((a) => a.id === action.id);
        const chosen = plan.actions[index];
        return `<div class="period-row"><div><label class="choice"><input type="checkbox" data-command="${esc(action.id)}" ${chosen ? "checked" : ""}>
        ${chosen ? `${index + 1}. ` : ""}${esc(action.receiver)}.${esc(action.command)}</label>
        ${sourceLink(otherSide(state.target), action.path, action.line)}</div>
        ${
          chosen
            ? `<select aria-label="Устройство для ${esc(action.command)}" data-binding="${esc(action.id)}">${optionsFor(
                devices.map((d) => [d.name, `${d.name} · ${d.kind}`]),
                chosen.device,
                handler ? "Выберите устройство" : "Сначала выберите обработчик",
              )}</select>`
            : ""
        }
      </div>`;
      })
      .join("")}</div>
    <p class="prose">Перед выгрузкой проверьте поддержку выбранных команд драйвером, имена страниц и параметры.</p>
  </section>`;
}

function buildLogic(plan, result) {
  const periods = {};
  for (const [id, edit] of Object.entries(plan.periods)) {
    if (!edit.value.trim()) continue;
    const value = Number(edit.value.replace(",", ".")) * edit.unit;
    if (!Number.isFinite(value) || value <= 0) throw new Error("Интервал должен быть положительным числом.");
    periods[id] = value;
  }
  if (Object.keys(periods).length) result.periods = periods;
  if (plan.actions.length) {
    if (!plan.handler || plan.actions.some((item) => !item.device))
      throw new Error("Выберите обработчик и целевое устройство для каждой команды.");
    result.actions = {
      handler: plan.handler,
      selected: plan.actions,
      replace: plan.replace,
      statement: plan.statement,
    };
  }
  if (result.actions || result.transfer.length || result.periods) result.preserve = true;
}

function scrollToPeriod(id) {
  const row = [...document.querySelectorAll("[data-timer]")].find((el) => el.dataset.timer === id);
  if (!row) return;
  row.scrollIntoView({ block: "center" });
  $("[data-duration]", row)?.focus({ preventScroll: true });
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  const { targetSide, reviewSide, filter, action, period, id, seconds } = button.dataset;
  if (targetSide) {
    setTarget(targetSide);
    render();
    if (state.page === "compare") void loadAlignment();
    if (state.page === "change") void loadOptions();
  }
  if (reviewSide) {
    state.side = reviewSide;
    resetVisuals();
    state.issueFilter = "";
    render();
  }
  if (filter !== undefined) {
    state.issueFilter = filter;
    render();
  }
  if (action === "tune" || action === "requirements") {
    setTarget(state.side);
    changePage("change");
    if (period) scrollToPeriod(period);
  }
  if (action === "suggest-action") {
    if (!state.plan.actions.some((item) => item.id === id)) state.plan.actions.push({ id, device: "" });
    clearPreview();
    render();
    $("#adapt")?.scrollIntoView({ block: "center" });
  }
  if (action === "suggest-period") {
    state.plan.periods[period] = { value: seconds, unit: 1 };
    clearPreview();
    render();
    scrollToPeriod(period);
  }
});

document.addEventListener("input", (event) => {
  const input = event.target;
  if (input.id === "plan-text") {
    state.plan.requirementsReady = false;
    $("#advice").replaceChildren();
  }
  if (input.matches("[data-duration],[data-unit]")) {
    const row = input.closest("[data-timer]");
    state.plan.periods[row.dataset.timer] = {
      value: $("[data-duration]", row).value,
      unit: Number($("[data-unit]", row).value),
    };
    clearPreview();
  }
});

document.addEventListener("change", async (event) => {
  const input = event.target;
  const plan = state.plan;
  if (input.id === "requirements-file") {
    const file = input.files[0];
    input.value = "";
    if (!file) return;
    try {
      if (file.size > 64000) throw new Error("Загрузите файл до 16 000 символов.");
      const text = await file.text();
      if (text.length > 16000 || text.includes("\0"))
        throw new Error("Нужен текстовый файл UTF-8 до 16 000 символов.");
      if (plan !== state.plan || state.page !== "change") return;
      plan.text = text;
      plan.requirementsReady = true;
      clearPreview();
      render();
    } catch (error) {
      notify(error.message, true);
    }
    return;
  }
  if (input.id === "activation") {
    plan.handler = input.value;
    plan.statement = "";
    plan.replace = false;
    for (const action of plan.actions) action.device = "";
  } else if (input.id === "insertion") {
    plan.replace = input.value === "replace";
    plan.statement = ["add", "replace"].includes(input.value) ? "" : input.value;
  } else if (input.dataset.command) {
    plan.actions = plan.actions.filter((item) => item.id !== input.dataset.command);
    if (input.checked) plan.actions.push({ id: input.dataset.command, device: "" });
  } else if (input.dataset.binding) {
    plan.actions.find((item) => item.id === input.dataset.binding).device = input.value;
    clearPreview();
    return;
  } else return;
  clearPreview();
  render();
});
