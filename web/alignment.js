"use strict";

function alignmentPanel() {
  const plan = state.alignment;
  const heading = `<div class="repair-heading"><h2>Сделать по образцу</h2><span>Автоисправление</span></div>`;
  if (!state.directionSet)
    return `<section class="panel alignment">${heading}
    <p class="prose">Выберите проект выше. Студия сопоставит сценарии и подберёт недостающие действия.</p></section>`;
  if (!plan)
    return `<section class="panel alignment">${heading}
    ${button("Подобрать действия", "alignment-load", { icon: "diff" })}</section>`;
  if (plan.loading)
    return `<section class="panel alignment">${heading}<p role="status">Сопоставляем сценарии…</p></section>`;
  const rows = plan.groups.flatMap((g) => g.rows);
  const same = rows.filter((r) => r.kind === "same").length;
  const possible = rows.filter((r) => ["add", "replace", "logic"].includes(r.kind));
  const whole = possible.filter((r) => r.kind === "logic").length;
  const options = (items, selected, empty) =>
    `<option value="">${empty}</option>` +
    items
      .map(
        (t) =>
          `<option value="${esc(t.id)}" ${selected === t.id ? "selected" : ""}>${esc(t.label)}${t.path ? " · " + esc(t.path) + " · " + t.line : ""}</option>`,
      )
      .join("");
  const card = (g, i) => {
    const moduleOnly = g.block === "status" || g.block === "timer";
    const target = g.choices.find((t) => t.id === g.selected);
    return `<article class="match-event" data-match-index="${i}">
      <div class="match-head"><div><small>${g.block ? "Перенос целиком" : "Сценарий образца"}</small><h3>${esc(g.label)}</h3>
      ${sourceLink(otherSide(state.target), g.path, g.line)}</div>
      ${
        g.choices.length
          ? `<label class="field">${moduleOnly ? "Модуль для запуска" : "Событие в изменяемом проекте"}
        <select data-match-event="${i}">${options(g.choices, g.selected, moduleOnly ? "Выберите модуль" : "Выберите событие")}</select>
        </label>`
          : ""
      }
      ${target ? sourceLink(state.target, target.path, target.line) : ""}</div>
      ${!g.selected && g.examples.length ? `<p class="prose">${esc(g.examples.join(" → "))}</p>` : ""}
      ${g.reason ? `<p class="prose">${esc(g.reason)}</p>` : ""}
      ${
        g.devices.length
          ? `<div class="match-devices">${g.devices
              .map(
                (d, j) =>
                  `<label class="field">${esc(d.label)} → устройство проекта
        <select data-match-device="${j}" data-group="${i}">${options(d.choices, d.selected, d.choices.length ? "Укажите устройство" : "Нет подходящего устройства")}</select></label>`,
              )
              .join("")}</div>`
          : ""
      }
      ${
        g.period != null && g.rows.some((r) => r.kind === "logic")
          ? `<div class="logic-period">
      <label class="field">Период таймера, с<input type="number" min="1" max="86400" step="any" required data-match-interval="${i}" value="${esc(g.period)}"></label>
      <span>В образце · ${esc(g.originalPeriod)} с. ${g.originalPeriod < 1 ? "Для частого таймера предложено 10 секунд. Проверьте задержку перед переносом." : "Допустимый интервал от 1 секунды до 24 часов."}</span></div>`
          : ""
      }
      ${g.rows
        .map(
          (r) => `<div class="match-row">
        <label>${["add", "replace", "logic"].includes(r.kind) ? `<input type="checkbox" data-match-row="${esc(r.id)}" ${plan.checked.has(r.id) ? "checked" : ""}>` : ""}
          ${esc(r.label)}</label>
        <span>${esc(r.reason || "Добавить")}<code>${esc((r.device ? r.device + "." : "") + r.command)}</code>${r.evidence ? `<small>${esc(r.evidence)}</small>` : ""}</span>
        ${sourceLink(otherSide(state.target), r.path, r.line)}
        ${r.source ? `<details class="logic-code"><summary>Код обработчика · вспомогательных функций ${r.dependencies}</summary><pre class="patch">${esc(r.source)}</pre></details>` : ""}</div>`,
        )
        .join("")}
    </article>`;
  };
  return `<section class="panel alignment">${heading}
    <p class="prose">Образец — <strong>${esc(donorProject().project.name)}</strong>. Изменится копия «${esc(targetProject().project.name)}». Уже совпадает действий · ${same}. Доступно для переноса · ${possible.length}.</p>
    ${whole ? `<div class="logic-guide"><span>Целых обработчиков для переноса · ${whole}. Проверьте устройства и отметьте нужные блоки.</span> ${button("К созданию копии ↓", "alignment-jump", { small:true })}</div>` : ""}
    ${plan.groups.map(card).join("") || '<p class="prose">В образце не найдены обработчики событий. Проверьте раздел «Модули» и ручной перенос логики.</p>'}
    ${
      possible.length
        ? `<div class="match-footer">
      <p class="prose">Простые добавления отмечены заранее. Целые обработчики и замены выбираются отдельно. Прочие действия и подключения сохранятся. Поддержку команд драйвером и наличие страниц панели проверьте перед загрузкой.</p>
      <div class="button-group">${button(`Создать исправленную копию · ${plan.checked.size}`, "alignment-apply", { style: "button-primary", icon: "bolt", attrs: plan.checked.size ? "" : "disabled" })}
      ${whole ? button("Отметить всю логику", "alignment-logic", { style: "button-outline" }) : ""}
      ${button("Снять выбор", "alignment-none", { style: "button-text" })}
      ${button("Выбрать добавления", "alignment-add", { style: "button-text" })}</div></div>`
        : ""
    }
  </section>`;
}

function refreshAlignment() {
  const panel = $(".alignment");
  if (panel) panel.outerHTML = alignmentPanel();
}

async function loadAlignment(previous = null, focusIndex = null) {
  if (!targetProject() || !donorProject() || !state.directionSet) return;
  const plan = {
    id: targetProject().id,
    reference: donorProject().id,
    events: { ...previous?.events },
    devices: { ...previous?.devices },
    intervals: { ...previous?.intervals },
    loading: true,
  };
  state.alignment = plan;
  notify();
  refreshAlignment();
  try {
    const result = await api("alignment", plan);
    if (state.alignment !== plan) return;
    plan.groups = result.groups;
    plan.checked = new Set();
    for (const [i, g] of plan.groups.entries()) {
      const old = previous?.groups[i];
      for (const r of g.rows) {
        const keep =
          old?.selected === g.selected &&
          old?.rows.some((x) => x.id === r.id && x.kind === r.kind && x.device === r.device);
        if (keep ? previous.checked.has(r.id) : r.kind === "add") plan.checked.add(r.id);
      }
    }
    plan.loading = false;
    refreshAlignment();
    if (focusIndex != null) $(`[data-match-index="${focusIndex}"]`)?.scrollIntoView({ block: "nearest" });
  } catch (error) {
    if (state.alignment !== plan) return;
    state.alignment = null;
    refreshAlignment();
    notify(error.message, true);
  }
}

function applyAlignment() {
  const plan = state.alignment;
  if (state.busy || !plan?.checked?.size) return;
  const loaded = targetProject();
  const side = state.target;
  for (const field of document.querySelectorAll("[data-match-interval]")) if (!field.reportValidity()) return;
  const { id, reference, events, devices, intervals } = plan;
  if (loaded.id !== id || donorProject()?.id !== reference) return;
  void busy(async () => {
    notify("Создаём копию и проверяем выбранные действия…");
    const report = await api("align", {
      id,
      reference,
      events,
      devices,
      intervals,
      selected: [...plan.checked],
    });
    if (state.alignment !== plan || loaded !== targetProject()) {
      release([report.copy.id]);
      notify();
      return;
    }
    dismissResult(loaded);
    report.copy.demo = loaded.demo;
    report.copy.explicit = true;
    loaded.report = report;
    state.side = side;
    state.issueFilter = "";
    changePage("review");
    $("#repair-result")?.scrollIntoView({ block: "start" });
  });
}

document.addEventListener("change", (event) => {
  const input = event.target;
  const { matchEvent, matchDevice, matchRow, group } = input.dataset;
  const plan = state.alignment;
  if (!plan || plan.loading) return;
  const i = input.dataset.matchInterval;
  if (i !== undefined) {
    if (!input.reportValidity()) return;
    plan.intervals[plan.groups[i].id] = input.valueAsNumber;
    void loadAlignment(plan, i);
  }
  if (matchEvent !== undefined) {
    const g = plan.groups[matchEvent];
    plan.events[g.id] = input.value;
    for (const d of g.devices) delete plan.devices[d.key];
    void loadAlignment(plan, matchEvent);
  }
  if (matchDevice !== undefined) {
    plan.devices[plan.groups[group].devices[matchDevice].key] = input.value;
    void loadAlignment(plan, group);
  }
  if (matchRow) {
    if (input.checked) plan.checked.add(matchRow);
    else plan.checked.delete(matchRow);
    const run = $('[data-action="alignment-apply"]');
    run.disabled = !plan.checked.size;
    run.innerHTML = icon("bolt") + "Создать исправленную копию · " + plan.checked.size;
  }
});

document.addEventListener("click", (event) => {
  const action = event.target.closest("[data-action]")?.dataset.action;
  if (!action?.startsWith("alignment-") || state.busy) return;
  if (action === "alignment-start") {
    if (!state.primary || !state.secondary) {
      changePage("overview");
      notify("Добавьте второй проект и откройте «Сравнение».");
      return;
    }
    state.directionSet = false;
    state.alignment = null;
    changePage("compare");
  }
  if (action === "alignment-load") void loadAlignment();
  if (action === "alignment-jump") $(".match-footer")?.scrollIntoView({ block: "center" });
  if (action === "alignment-apply") applyAlignment();
  if (action === "alignment-logic") {
    const plan = state.alignment;
    for (const g of plan.groups) for (const row of g.rows) if (row.kind === "logic") plan.checked.add(row.id);
    refreshAlignment();
  }
  if (action === "alignment-none" || action === "alignment-add") {
    const plan = state.alignment;
    plan.checked.clear();
    if (action === "alignment-add")
      for (const g of plan.groups) for (const row of g.rows) if (row.kind === "add") plan.checked.add(row.id);
    refreshAlignment();
  }
});
