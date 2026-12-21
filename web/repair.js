"use strict";

function projectIds(loaded) {
  return [loaded?.id, loaded?.original?.id, loaded?.report?.copy?.id, loaded?.engineer?.draft?.copy?.id].filter(Boolean);
}

function repairPanel(loaded) {
  const count = loaded.project.issues.filter((item) => item.fix).length;
  const text = loaded.problem ?? "";
  const period = loaded.repairSeconds ?? "10";
  const active = loaded.original;
  const report = loaded.report;
  return `<section class="panel repairs">
    ${
      active
        ? `<div class="repair-bar"><strong>Открыта исправленная копия</strong>
      <div class="button-group">${button("Скачать ZIP", "repair-current", { small: true, icon: "download" })}
      ${button("Вернуть оригинал", "repair-undo", { small: true })}</div></div>`
        : ""
    }
    <div class="repair-heading"><h2>Автоисправление</h2><span>Доступно · ${count} из ${loaded.project.issues.length}</span></div>
    <div class="repair-bar example-entry"><span>Нужны функции из другого проекта?</span>
      ${button("Сделать по образцу", "alignment-start", { small:true, icon:"diff" })}</div>
    <form id="repair-form">
      <label class="field">Что происходит?
        <input id="problem" maxlength="1000" autocomplete="off" placeholder="Например, у меня в проекте идёт спам" value="${esc(text)}">
      </label>
      <label class="field">Период опроса, с
        <input id="repair-period" type="number" step="any" min="1" max="86400" required value="${esc(period)}">
      </label>
      <button type="submit" class="button button-primary" id="repair-run">${icon("bolt")}Найти и исправить</button>
    </form>
    <div class="repair-presets">${["Спам", "Дубли", "Петля обратной связи", "Все доступные"]
      .map((name) => `<button type="button" data-preset="${name}">${name}</button>`)
      .join("")}</div>
    <p class="prose">Без описания студия применит все доступные исправления в копии. Для опроса можно написать «раз в 2 минуты» вместо периода в поле. Увеличение интервала замедлит обновление статуса.</p>
    ${report ? repairReport(report) : ""}
  </section>`;
}

function repairReport(report) {
  const result = report.copy;
  const line = (item, message) => `<div class="repair-line">
    <strong>${esc(item.title)}</strong><span>${esc(message)}</span>${sourceLink(state.side, item.path, item.line)}</div>`;
  return `<div id="repair-result" role="region" aria-label="Результат автоисправления">
    <div class="repair-heading"><h3>${result ? "Исправленная копия готова" : report.matched ? "Нужна ручная проверка" : "По запросу совпадений нет"}</h3>
      <span>${esc(report.scope)}</span></div>
    <p class="prose">${report.gaps ? "Совпадает действий после переноса" : "По запросу найдено"} · ${report.matched} &nbsp; Выполнено правок · ${report.applied.length} &nbsp; ${result ? `Замечаний в исходнике · ${report.before} &nbsp; В копии · ${report.after}` : `Всего замечаний · ${report.before}`}</p>
    ${report.applied.map((item) => line(item, item.action)).join("")}
    ${report.gaps ? (report.gaps.length ? `<details open><summary>Осталось по образцу · ${report.gaps.length}</summary>
      ${report.gaps.map(gap=>`<p class="prose">${esc(gap)}</p>`).join("")}</details>` : '<p class="prose">Все сопоставленные действия образца найдены в копии. Дополнительные действия проекта сохранены.</p>') : ""}
    ${report.skipped.length ? `<h4>Оставлено для проверки</h4>${report.skipped.map((item) => line(item, item.reason)).join("")}` : ""}
    ${
      result
        ? `<p class="prose">Синтаксис проверен, распознанные модели и подключения сохранены. Проверьте изменения перед загрузкой на оборудование.</p>
      ${diffMarkup(report.files)}
      ${
        report.remaining.length
          ? `<details><summary>В копии осталось замечаний · ${report.after}</summary>
        ${report.remaining.map((x) => `<p class="prose">${esc(x.path)}:${x.line} · ${esc(x.title)} · ${esc(x.detail)}</p>`).join("")}</details>`
          : ""
      }`
        : ""
    }
    <div class="button-group">
      ${result ? button("Скачать исправленный ZIP", "repair-download", { style: "button-primary", icon: "download" }) + button("Проверить на стенде", "bench-copy", {icon:"bolt"}) + button("Открыть копию", "repair-open") : ""}
      ${button("Закрыть результат", "repair-dismiss", { style: "button-text" })}
    </div></div>`;
}

function dismissResult(loaded) {
  if (loaded.report?.copy) release([loaded.report.copy.id]);
  delete loaded.report;
  if (state.page === "review" && current() === loaded) $("#repair-result")?.remove();
}

function runRepair(issue) {
  const loaded = current();
  if (!loaded || state.busy) return;
  const form = $("#repair-form");
  if (!form.reportValidity()) return;
  const text = issue == null ? $("#problem").value : "";
  const seconds = $("#repair-period").valueAsNumber;
  const run = $("#repair-run");
  void busy(async () => {
    dismissResult(loaded);
    run.textContent = "Проверяем копию…";
    run.disabled = true;
    notify();
    try {
      const report = await api("repair", { id: loaded.id, issue, text, seconds });
      if (![state.primary, state.secondary].includes(loaded)) {
        if (report.copy) release([report.copy.id]);
        return;
      }
      loaded.report = report;
      if (report.copy) {
        report.copy.demo = loaded.demo;
        report.copy.explicit = true;
      }
      if (current() === loaded && state.page === "review") {
        render();
        $("#repair-result")?.scrollIntoView({ block: "start" });
      }
    } finally {
      run.disabled = false;
      run.innerHTML = icon("bolt") + "Найти и исправить";
    }
  });
}

function switchCopy(loaded, undo, prepared = null) {
  if (state.busy) return;
  const next = undo ? loaded.original : prepared || loaded.report?.copy;
  if (!next) return;
  if (
    (historyPlans.size ||
      JSON.stringify(state.plan) !== JSON.stringify(freshPlan()) ||
      Object.values(state.drafts).some((draft) => JSON.stringify(draft) !== JSON.stringify(freshPlan()))) &&
    !window.confirm("При смене проекта сбросятся черновики и история планов правок. Продолжить?")
  )
    return;
  const draft = loaded.engineer?.draft?.copy;
  if (draft && draft !== next) release([draft.id]);
  if (loaded.engineer) delete loaded.engineer.draft;
  if (prepared && loaded.report?.copy) dismissResult(loaded);
  if (undo) {
    release([loaded.id, loaded.report?.copy?.id].filter(Boolean));
  } else {
    delete loaded.report;
    next.original = loaded.original || loaded;
    if (loaded.original) release([loaded.id]);
  }
  state[state.side] = next;
  resetDerived();
  state.target = state.side;
  render();
  if (state.page === 'bench') void loadBench();
  window.scrollTo(0, 0);
}

document.addEventListener("submit", (event) => {
  if (event.target.id !== "repair-form") return;
  event.preventDefault();
  runRepair();
});
document.addEventListener("input", (event) => {
  const input = event.target;
  if (input.id === "problem" || input.id === "repair-period") dismissResult(current());
  if (input.id === "problem") current().problem = input.value;
  if (input.id === "repair-period") current().repairSeconds = input.value;
});
document.addEventListener("click", (event) => {
  const b = event.target.closest("button");
  if (!b || state.busy) return;
  const loaded = current();
  const { action, preset, issue } = b.dataset;
  if (preset) {
    dismissResult(loaded);
    $("#problem").value = loaded.problem = preset;
    $("#problem").focus();
  }
  if (action === "bench-copy" && loaded?.report?.copy) {
    const next = loaded.report.copy;
    switchCopy(loaded, false);
    if (current() === next) changePage("bench");
    return;
  }
  if (action === "repair-one") runRepair(Number(issue));
  if (action === "repair-dismiss") dismissResult(loaded);
  if (action === "repair-open" || action === "repair-undo") switchCopy(loaded, action === "repair-undo");
  if (action === "repair-current" || action === "repair-download") {
    const copy = action === "repair-current" ? loaded : loaded.report?.copy;
    if (!copy) return;
    void busy(async () => {
      const blob = await api("repair-export", { id: copy.id }, { binary: true });
      const name = copy.project.name
        .replace(/ · исправлено$/, "")
        .replace(/\.(zip|gs)$/i, "")
        .replace(/[\\/:*?"<>|]+/g, "-");
      download(blob, name + "-исправлено.zip");
    });
  }
});
