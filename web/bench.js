"use strict";

const benchTypes = {
  button: "Событие",
  timer: "Таймер",
  branch: "Логика",
  request: "Команда",
  status: "Ответ",
  read: "Чтение",
  subscription: "Подписка",
  panel: "Панель",
  spam: "Повтор",
  control: "Управление",
  clock: "Время",
  warning: "Проверить",
  debug: "Отладка",
};
const benchFilters = {
  all: "Все",
  request: "Команды",
  status: "Статусы",
  panel: "Панель",
  timer: "Таймеры",
  warning: "Проверить",
};
const benchNumber = (n) => Number(n.toFixed(6)).toLocaleString("ru-RU", { maximumFractionDigits: 6 });
const benchTime = (n) => {
  const part = (j) => String(Math.floor(j)).padStart(2, "0");
  const fraction = Math.round(n * 1e6) % 1e6;
  return (
    [part(n / 3600), part((n / 60) % 60), part(n % 60)].join(":") +
    (fraction ? "." + String(fraction).padStart(6, "0").replace(/0+$/, "") : "")
  );
};
const benchLink = (x) => (x.path ? sourceLink(state.side, x.path, x.line) : "");
const benchName = (data, id) => data.devices.find((d) => d.id === id)?.name || id;
const benchFn = (name) => name.replace(/^_studio_[a-f0-9]{12}_(.*)_[a-f0-9]{5}$/, "$1");
const benchKey = (s) => JSON.stringify([s.device, s.command, s.channel]);
const benchTitle = (data, s) => [benchName(data, s.device), s.command, s.channel].filter(Boolean).join(" · ");

async function loadBench(actions, compare = false) {
  const loaded = current();
  if (!loaded) return;
  const session = (loaded.bench ??= { actions: [], filter: "all", seconds: 10 });
  if (session.loading || (!actions && session.data)) return;
  session.loading = true;
  const visible = () => state.page === "bench" && current() === loaded;
  if (visible()) {
    notify();
    $(".test-bench")?.setAttribute("inert", "");
  }
  try {
    const sequence = actions || session.actions;
    const project = compare ? loaded.original : loaded;
    const data = await api("bench", { id: project.id, actions: sequence });
    if (compare) session.baseline = data;
    else {
      session.data = data;
      session.actions = sequence;
      session.baseline = null;
      if (!sequence.length) session.filter = "all";
      const chosen = data.subscriptions.find((s) => s.handler === session.focus);
      if (chosen) session.key = benchKey(chosen);
    }
  } catch (error) {
    if (visible()) notify((compare ? "Оригинал не смог повторить прогон. " : "") + error.message, true);
  } finally {
    session.loading = false;
    if (visible()) render();
  }
}

function benchEvents(s) {
  const d = s.data;
  const byKey = new Map();
  d.buttons.forEach((b, i) => {
    const entries = byKey.get(b.device) || [];
    entries.push([b, i]);
    byKey.set(b.device, entries);
  });
  return `<section class="bench-section">
    <h2>Кнопки и события <small>${d.counts.button || 0} запусков</small></h2>
    <div class="bench-keys">${
      [...byKey]
        .map(([key, events]) => {
          const dev = d.devices.find((x) => x.id === key);
          const focus = events.some(([b]) => b.handlers.includes(s.focus));
          return `<article class="bench-key ${focus ? "bench-focus" : ""}">
        <div><b>${dev.number ? "№ " + esc(dev.number) + " · " : ""}${esc(dev.name)}</b>${benchLink(dev)}</div>
        <div>${events
          .map(
            ([b, i]) => `<button class="button button-outline small" data-bpress="${i}">
         ${b.event === "Pressed" ? "Нажать" : b.event === "Released" ? "Отпустить" : esc(b.label)} <span>× ${b.count}</span></button>`,
          )
          .join("")}</div></article>`;
        })
        .join("") || '<p class="prose">Доступных событий нет.</p>'
    }</div>
    </section>
    <section class="bench-section"><h2>Таймеры <small>${d.counts.timer || 0} срабатываний</small></h2>
    ${
      d.timers
        .map(
          (t) => `<div class="bench-timer ${t.handler === s.focus ? "bench-focus" : ""}">
      <div><b>${esc(benchFn(t.name))}</b> ${benchLink(t)}</div>
      <span>${t.family === "Timer" ? "каждые" : "один раз через"} ${benchNumber(t.interval)} с · × ${t.count}</span>
      ${t.next == null ? "<small>Остановлен</small>" : `<small>Ещё ${benchNumber(t.next - d.time)} с</small><progress max="${t.interval}" value="${Math.max(0, t.interval - (t.next - d.time))}"></progress>`}
      ${t.next != null && t.next - d.time <= 86400 ? `<button class="button button-text small" data-badvance="${(t.next - d.time).toFixed(6)}">До срабатывания →</button>` : ""}
    </div>`,
        )
        .join("") || '<p class="prose">Периодических вызовов не найдено.</p>'
    }
    </section>`;
}

function benchResponses(s) {
  const d = s.data;
  const opts = d.signals;
  const index = opts.findIndex((x) => benchKey(x) === s.key);
  const selected = index >= 0 ? index : opts.length ? 0 : -1;
  const signal = opts[selected];
  const choose = s.custom || !signal;
  const devices = d.devices.filter((x) =>
    [
      "EthernetClass",
      "SerialClass",
      "SerialOverEthernetClass",
      "EthernetClientInterface",
      "SerialInterface",
    ].includes(x.family),
  );
  const options = opts.map(
    (x, i) =>
      `<option value="${i}" ${!choose && i === selected ? "selected" : ""}>${esc(benchTitle(d, x))}</option>`,
  );
  return `<section class="bench-section"><h2>Ответ устройства</h2>
    ${
      opts.length || devices.length
        ? `<form id="bench-status">
    <label class="field">Устройство и статус<select id="bench-signal">
      ${options.join("")}${devices.length ? `<option value="-1" ${choose ? "selected" : ""}>Другой статус…</option>` : ""}</select></label>
    ${
      choose
        ? `<label class="field">Устройство<select id="bench-device">${devices.map((x) => `<option value="${esc(x.id)}" ${s.device === x.id ? "selected" : ""}>${esc(x.name)} · ${esc(x.path)}</option>`).join("")}</select></label>
    <label class="field">Статус<input type="text" id="bench-command" maxlength="120" required placeholder="Power" value="${esc(s.command)}"></label>
    <label class="field">Канал, если нужен<input type="text" id="bench-channel" placeholder='{"Input":"1"}' value="${esc(s.channel)}"></label>`
        : ""
    }
    <div class="bench-form-row"><label class="field">Значение<input type="text" maxlength="512" id="bench-value" placeholder="On" required value="${esc(s.value ?? "On")}"></label>
    <label class="field">Тип<select id="bench-type">${["Текст", "Число", "Да / нет"].map((x, i) => `<option value="${i}" ${s.type == i ? "selected" : ""}>${x}</option>`).join("")}</select></label></div>
    <div class="bench-form-row"><button type="submit" class="button button-primary">Подать статус</button>
    <button type="button" class="button button-outline small" data-bvalue="On">On</button>
    <button type="button" class="button button-outline small" data-bvalue="Off">Off</button></div></form>`
        : ""
    }
    <label class="bench-echo"><input id="bench-echo" type="checkbox" ${d.echo ? "checked" : ""}> Имитировать ответы на Set и Update</label>
    <p class="prose">Set подтвердит заданное значение, Update вернёт последнее известное. Без имитации ответ нужно подать вручную.</p>
    <h3>Подписки · ${d.subscriptions.length}</h3>
    ${d.subscriptions.map((sub, i) => `<div class="bench-sub ${sub.handler === s.focus ? "bench-focus" : ""}"><button type="button" data-bsub="${i}">${esc(benchTitle(d, sub))} → ${esc(benchFn(sub.name))} · × ${sub.count}</button>${benchLink(sub)}</div>`).join("")}
    </section>`;
}

function benchLog(s) {
  const d = s.data;
  const matches = { status: ["status", "read", "subscription"], warning: ["spam", "warning"] };
  const kinds = matches[s.filter] || [s.filter];
  const rows = d.log.filter((x) => s.filter === "all" || kinds.includes(x.kind)).reverse();
  return `<section class="bench-section bench-log">
    <h2>Журнал событий <small>${d.counts.total || 0} записей</small></h2>
    <div class="bench-filters">${Object.entries(benchFilters)
      .map(
        ([id, label]) => `<button data-bfilter="${id}" aria-pressed="${s.filter === id}">${label}</button>`,
      )
      .join("")}</div>
    ${d.counts.total > d.log.length ? `<p class="prose">Показаны последние ${d.log.length} событий. Счётчики относятся ко всему прогону.</p>` : ""}
    <ol class="bench-lines">${
      rows
        .map(
          (x) => `<li class="log-${x.kind}">
      <time>${benchTime(x.time)}</time><small>${benchTypes[x.kind]}</small><span>${esc(x.text)}</span>${benchLink(x)}</li>`,
        )
        .join("") || "<li>Нет событий. Нажмите кнопку на стенде или продвиньте время.</li>"
    }</ol>
    </section>`;
}

function benchTraffic(d) {
  if (!d.time || !(d.counts.request || d.counts.status)) return "";
  const peak = Math.max(1, ...d.samples.map((x) => Math.max(x.request, x.status)));
  const width = Math.ceil((d.time * 1e6) / 60) / 1e6;
  return `<figure class="bench-traffic">
    <figcaption><span>Команды · ${d.counts.request || 0}</span><span>Ответы · ${d.counts.status || 0}</span>
    <small>Шаг · ${benchNumber(width)} с</small></figcaption>
    <svg class="bench-bars" viewBox="0 0 600 60" preserveAspectRatio="none" role="img" aria-label="Команды и ответы за время прогона">${d.samples
      .map(({ request, status }, i) => {
        const label = `${benchNumber(i * width)}–${benchNumber((i + 1) * width)} с · команд ${request}, ответов ${status}`;
        const h = (request * 60) / peak,
          h2 = (status * 60) / peak;
        return `<g transform="translate(${i * 10},0)"><title>${label}</title><rect width="10" height="60" fill="transparent"/><rect y="${60 - h}" width="4" height="${h}" fill="currentColor"/><rect x="5" y="${60 - h2}" width="4" height="${h2}" fill="#bc3d19"/></g>`;
      })
      .join("")}</svg>
    <div class="bench-axis"><small>0 с</small><small>${benchNumber(d.time)} с</small></div>
  </figure>`;
}

function benchFindings(s) {
  const d = s.data;
  const risks = current().project.issues.filter((i) => i.kind === "spam");
  return `<section class="bench-section" id="bench-details">
    <h2>Возможный спам <small>В прогоне · ${d.alerts.length}</small></h2>
    ${benchTraffic(d)}
    ${
      d.alerts
        .map(
          (x) => `<div class="bench-alert"><strong>${esc(x.label)} ${esc(x.channel)} · × ${x.count}</strong>
      <p>${esc(x.reason)}. Первое предупреждение в ${benchTime(x.time)}. ${benchLink(x)}</p></div>`,
        )
        .join("") ||
      `<p class="prose">${!d.counts.total ? "Запустите проверку, чтобы измерить частоту обмена." : "В просмотренных событиях частых повторов не обнаружено."}</p>`
    }
    <details><summary>Риски в исходнике · ${risks.length}</summary>
      ${risks.map((x) => `<p class="prose">${esc(x.title)} · ${esc(x.detail)} ${benchLink(x)}</p>`).join("")}</details>
    ${
      d.warnings.length
        ? `<details open class="bench-gaps"><summary>Проверено частично · ${d.warnings.length}</summary>
    ${d.warnings.map((x) => `<p class="prose">${esc(x.text)} ${benchLink(x)}</p>`).join("")}</details>`
        : ""
    }
    ${button("Открыть диагностику →", "bench-review", { style: "button-text", small: true })}
    </section>`;
}

function benchReadings(s) {
  const d = s.data;
  return `<section class="bench-section"><h2>Панель оператора</h2>
   <div class="bench-panel">${d.panel.map((x) => `<div><small>${esc(x.device)} · ${esc(x.name)}</small><b>${esc(x.value)}</b></div>`).join("") || "Пока нет изменений индикации."}</div>
   <h3>Запросы и ответы</h3>
   <div class="bench-table"><table><thead><tr><th>Статус</th><th>Задано</th><th>Получено</th><th>Опросы</th><th>Ответы</th></tr></thead>
   <tbody>${d.signals
     .map(
       (x, i) => `<tr>
   <td><button data-bsignal="${i}">${esc(benchTitle(d, x))}</button></td><td>${esc(x.requested ?? "–")}</td>
   <td>${x.known ? esc(x.value ?? "None") : "–"}${x.waiting ? "<small>Ожидание</small>" : ""}</td><td>${x.updates}</td><td>${x.replies}</td></tr>`,
     )
     .join("")}</tbody></table></div>
  </section>`;
}

function benchDiagnosis(s) {
  const d = s.data;
  if (!s.actions.length) return "";
  const fixes = d.findings.filter((x) => x.fix);
  const items = [...fixes, ...d.findings.filter((x) => !x.fix)];
  const row = (x) => `<article class="bench-finding">
    <div><strong>${esc(x.title)}</strong> <small>${benchTime(x.time)} · × ${x.count}</small>
      <p class="prose">${esc(x.detail)} ${x.origin ? benchLink(x.origin) + " → " : ""}${benchLink(x)}</p>
      <p class="prose"><b>${x.fix ? "Предложение" : "Проверить вручную"}</b> · ${esc(x.fix || x.advice)}</p></div>
    ${x.fix ? `<form data-bfix="${x.issue}">
      ${x.rule === "period" ? `<label>Период опроса, с
      <input type="number" name="seconds" value="${Math.max(1, Math.min(10, Math.floor(d.time)))}" min="1" max="86400" step="any" required></label>` : ""}
      <button class="button button-primary">Исправить и повторить тест</button></form>` : ""}
    </article>`;
  return `<section class="bench-section bench-check" aria-label="Разбор прогона">
    <h2>Разбор прогона <small>Замечаний · ${items.length} &nbsp; Можно исправить · ${fixes.length}</small></h2>
    ${items.slice(0, 3).map(row).join("")}
    ${items.length > 3 ? `<details><summary>Ещё замечаний · ${items.length - 3}</summary>${items.slice(3).map(row).join("")}</details>` : ""}
    ${!items.length ? '<p class="prose">В проверенных событиях нет совпадений с правилами исправления.</p>' : ""}
    ${d.alerts.length || d.warnings.length ? `<p class="prose">Сигналов о повторах · ${d.alerts.length}. Пропусков модели · ${d.warnings.length}.
      <button data-bdetails>Подробнее ↓</button></p>` : ""}
    ${fixes.length ? '<small>Изменится только выбранное место в копии. Студия автоматически повторит все шаги прогона.</small>' : ""}
    </section>`;
}

async function fixAndReplay(form) {
  const loaded = current(), s = loaded?.bench;
  if (!s?.data || s.loading || state.busy) return;
  const trigger = form.querySelector("button");
  const seconds = form.elements.namedItem("seconds")?.valueAsNumber;
  const actions = s.actions;
  await busy(async () => {
    trigger.disabled = true;
    trigger.textContent = "Проверяем копию…";
    notify();
    try {
      const report = await api("bench-repair", { id: loaded.id, actions, issue: Number(form.dataset.bfix), seconds });
      if (![state.primary, state.secondary].includes(loaded) || actions !== s.actions) {
        release([report.copy.id]);
        return;
      }
      dismissResult(loaded);
      loaded.report = report;
      Object.assign(report.copy, {
        demo: loaded.demo, explicit: true,
        bench: { ...s, actions, data: report.replay, baseline: null, filter: "all" },
      });
      if (current() === loaded && state.page === "bench") {
        render();
        $("#bench-replay").focus();
        $("#bench-replay").scrollIntoView({ block: "nearest" });
      }
    } finally {
      trigger.disabled = false;
      trigger.textContent = "Исправить и повторить тест";
    }
  });
}

function benchReplay(s) {
  const report = current().report;
  if (!report?.replay || s.actions !== report.copy.bench.actions) return "";
  const d = report.replay, old = s.data;
  const change = report.applied[0];
  return `<section class="bench-section bench-replay" id="bench-replay" tabindex="-1">
    <h2>Повторный тест копии <small>Шагов · ${s.actions.length} &nbsp; ${benchTime(d.time)}</small></h2>
    <p class="prose"><b>${esc(change.action)}</b> ${benchLink(change)}</p>
    <p class="prose">Выбранное замечание устранено. Входные события, команды Set и распознанные подключения сохранены.
      ${report.indicator ? `Индикация · <b>${esc(report.indicator.before)} → ${esc(report.indicator.after)}</b>. Исправлено событий · ${report.indicator.count}.` : "Итоговая индикация совпадает."}</p>
    ${benchBaseline({data: d, baseline: old, actions: s.actions}, true)}
    ${d.findings.length ? `<details open><summary>В копии осталось · ${d.findings.length}</summary>
      ${d.findings.map(x => `<p class="prose">${esc(x.title)} · ${esc(x.path)}:${x.line} · ${esc(x.fix || x.advice)}</p>`).join("")}</details>` : ""}
    ${d.alerts.length || d.warnings.length ? `<details open><summary>Проверить в копии</summary>
      ${[...d.alerts, ...d.warnings].map(x => `<p class="prose">${esc(x.text || x.label + " · " + x.reason)} ${esc(x.path)}:${x.line}</p>`).join("")}</details>` : ""}
    <details><summary>Изменения в коде</summary>${diffMarkup(report.files)}</details>
    <div class="button-group">
      ${button("Открыть проверенную копию", "bench-copy", {style: "button-primary"})}
      ${button("Скачать ZIP", "repair-download", {icon: "download"})}
      ${button("Отменить правку", "bench-discard", {style: "button-text"})}
    </div>
    <p class="prose">Ниже открыт проект до правки. Для следующего исправления в копии откройте её на стенде.</p>
  </section>`;
}

function benchBaseline(s, replay = false) {
  const d = s.data,
    old = s.baseline;
  if (!old) return "";
  const count = (r, k) => (k === "alerts" || k === "findings" ? r[k].length : r.counts[k] || 0);
  const signals = new Map([...old.signals, ...d.signals].map((x) => [benchKey(x), x]));
  const readings = (r, k) => {
    const x = r.signals.find((item) => benchKey(item) === k);
    if (!x) return "нет";
    return `${x.updates} / ${x.replies} · ${x.known ? (x.value ?? "None") : "нет ответа"}`;
  };
  return `<section class="bench-section"><h2>${replay ? "До правки → после" : "Сравнение прогонов · оригинал → копия"}</h2>
   <div class="bench-summary">${Object.entries({
     findings: "Замечания",
     request: "Команды",
     timer: "Таймеры",
     subscription: "Вызовы подписок",
     panel: "Изменения панели",
     alerts: "Риски спама",
   })
     .map(([k, label]) => `<div>${label}<b>${count(old, k)} → ${count(d, k)}</b></div>`)
     .join("")}</div>
   <details ${replay && signals.size <= 5 ? "open" : ""}><summary>Опросы, ответы и последний статус по устройствам</summary>
   ${[...signals].map(([key, x]) => `<p class="prose"><b>${esc(benchTitle(d, x))}</b> · ${esc(readings(old, key))} → ${esc(readings(d, key))}</p>`).join("")}</details>
   <p class="prose">${!replay && s.actions.some((x) => x.type === "test") ? "В минутном прогоне каждый проект использует свои доступные события. " : ""}Длительность · ${benchNumber(old.time)} с и ${benchNumber(d.time)} с. ${old.limited || d.limited || old.warnings.length || d.warnings.length ? "Часть событий не удалось проверить." : ""}</p>
   </section>`;
}

function benchView() {
  const loaded = current();
  if (!loaded) return noProject();
  const heading = title(
    "Проверка без контроллера",
    "Виртуальный стенд",
    loaded.project.name,
    (state.primary && state.secondary
      ? ["primary", "secondary"]
          .map((side) =>
            button(side === "primary" ? "Первый проект" : "Второй проект", "bench-side", {
              small: true,
              attrs: `data-side="${side}" aria-pressed="${state.side === side}"`,
            }),
          )
          .join("")
      : "") +
      (loaded.original
        ? button(loaded.report?.replay ? "Скачать до правки" : "Скачать копию", "repair-current", { small: true, icon: "download" }) +
          button("Вернуть оригинал", "repair-undo", { small: true })
        : ""),
  );
  const session = loaded.bench;
  if (!session?.data)
    return (
      heading +
      empty(
        "Подготовка стенда",
        "Собираем события и таймеры проекта.",
        session?.loading ? "" : button("Загрузить стенд", "bench-retry"),
      )
    );
  const d = session.data;
  const noEvents = !d.buttons.length && !d.timers.length && !d.subscriptions.length;
  const help = noEvents || d.limited ? `<section class="bench-section">
    <h2>${noEvents ? "Нет распознанных кнопок, таймеров или подписок" : "Прогон остановлен по лимиту"}</h2>
    <p class="prose">${noEvents ? "Проверьте, что загружены все модули, включая main.py и объявления устройств. Динамические регистрации и обработчики внутри классов могут быть недоступны на стенде." :
      "Вернитесь на шаг назад и задайте меньший интервал. В диагностике можно проверить частый опрос по коду."}</p>
    ${d.warnings.slice(0,3).map(w => `<p class="prose">${esc(w.text)} ${benchLink(w)}</p>`).join("")}
    ${button("Открыть диагностику", "bench-review", {small:true})}
    </section>` : "";
  return `${heading}<div class="test-bench">
    <div class="bench-console">
    <div><small>Виртуальное время</small><strong id="bench-time">${benchTime(d.time)}</strong></div>
    <div class="bench-speed">
    ${[1, 10, 60].map((sec) => `<button data-badvance="${sec}">+${sec} с</button>`).join("")}
    <form id="bench-forward"><input type="number" aria-label="Продвинуть время на указанное число секунд" id="bench-seconds" value="${esc(session.seconds)}" min="0.000001" max="86400" step="any" required><button>секунд →</button></form></div>
    <div class="bench-run"><button class="button button-primary" data-btest>Прогон на минуту</button>
    <button data-bback ${session.actions.length ? "" : "disabled"}>Шаг назад</button><button data-breset>Сброс</button></div></div>
    <div class="bench-guide"><p>Минутный прогон проверяет события кнопок, подаёт пробные On и Off для питания и отключения звука или видео и продвигает часы на 60 с. Связи с оборудованием нет.</p>
    ${loaded.original ? button("Сравнить с оригиналом", "bench-compare", { small: true, attrs: session.actions.length ? "" : "disabled" }) : ""}</div>
    ${help}
    ${benchReplay(session) || benchDiagnosis(session)}
    ${benchBaseline(session)}
    <div class="bench-grid">
    <div>${benchEvents(session)}${benchResponses(session)}</div>
    <div>${benchFindings(session)}${benchReadings(session)}${benchLog(session)}</div>
    </div>
    <p class="prose">Расчёт по коду. Аппаратные задержки, протоколы и неизвестные функции не воспроизводятся. Метки спама указывают на повторы в один момент, частые серии и запросы из обработчика того же статуса. Для проверки реального обмена нужен стенд с оборудованием.</p>
  </div>`;
}

function benchPush(action) {
  const session = current()?.bench;
  if (!session?.data || session.loading) return;
  if (session.data.limited) return notify("Отмените последний шаг или сбросьте стенд.", true);
  void loadBench([...session.actions, action]);
}
function benchChoose(s, signal) {
  s.key = benchKey(signal);
  s.focus = null;
  s.custom = false;
  render();
  $("#bench-value")?.focus({ preventScroll: true });
  $("#bench-status")?.scrollIntoView({ block: "nearest" });
}
document.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button || state.busy) return;
  const t = button.dataset;
  if (t.benchRoute !== undefined) {
    const loaded = current();
    const s = (loaded.bench ??= { actions: [], filter: "all", seconds: 10 });
    s.focus = loaded.project.scenarios[t.benchRoute]?.id;
    const sub = s.data?.subscriptions.find((entry) => entry.handler === s.focus);
    if (sub) {
      s.key = benchKey(sub);
      s.custom = false;
    }
    changePage("bench");
    return;
  }
  if (state.page !== "bench") return;
  if (t.action === "bench-side") {
    state.side = t.side;
    resetVisuals();
    changePage("bench");
    return;
  }
  if (t.action === "bench-retry") {
    void loadBench();
    return;
  }
  if (t.action === "bench-review") {
    state.issueFilter = "";
    changePage("review");
    return;
  }
  const s = current()?.bench;
  if (!s?.data || s.loading) return;
  if ("bdetails" in t) $("#bench-details")?.scrollIntoView();
  if (t.action === "bench-discard") {
    dismissResult(current());
    render();
  }
  if (t.action === "bench-compare") void loadBench(s.actions, true);
  if (t.bpress != null) benchPush({ type: "button", id: s.data.buttons[t.bpress].id });
  if (t.badvance != null) benchPush({ type: "advance", seconds: Number(t.badvance) });
  if ("btest" in t) benchPush({ type: "test" });
  if ("breset" in t) void loadBench([]);
  if ("bback" in t) void loadBench(s.actions.slice(0, -1));
  if (t.bsignal != null) benchChoose(s, s.data.signals[t.bsignal]);
  if (t.bsub != null) benchChoose(s, s.data.subscriptions[t.bsub]);
  if (t.bfilter) {
    s.filter = t.bfilter;
    $(".bench-log").outerHTML = benchLog(s);
  }
  if (t.bvalue) {
    $("#bench-value").value = s.value = t.bvalue;
    $("#bench-type").value = s.type = "0";
    $("#bench-status").requestSubmit();
  }
});
document.addEventListener("input", (event) => {
  if (state.page !== "bench") return;
  const s = current()?.bench;
  const key = event.target.id.replace(/^bench-/, "");
  if (s && ["seconds", "value", "type", "device", "command", "channel"].includes(key))
    s[key] = event.target.value;
});
document.addEventListener("change", (event) => {
  if (event.target.id === "bench-echo") benchPush({ type: "echo", enabled: event.target.checked });
  if (event.target.id === "bench-signal") {
    const s = current().bench;
    s.custom = event.target.value === "-1";
    s.key = s.custom ? null : benchKey(s.data.signals[Number(event.target.value)]);
    s.focus = null;
    render();
  }
});
document.addEventListener("submit", (event) => {
  if (event.target.matches("form[data-bfix]")) {
    event.preventDefault();
    void fixAndReplay(event.target);
    return;
  }
  if (event.target.id === "bench-forward") {
    event.preventDefault();
    benchPush({ type: "advance", seconds: $("#bench-seconds").valueAsNumber });
  }
  if (event.target.id !== "bench-status") return;
  event.preventDefault();
  const s = current().bench;
  const item = s.data.signals[Number($("#bench-signal").value)];
  const device = item?.device ?? $("#bench-device").value;
  const command = item?.command ?? $("#bench-command").value.trim();
  const channel = item?.channel ?? $("#bench-channel").value.trim();
  let qualifier = null;
  try {
    qualifier = channel ? JSON.parse(channel) : null;
    if (qualifier !== null && (typeof qualifier !== "object" || Array.isArray(qualifier))) throw Error();
  } catch {
    notify('Укажите канал в формате {"Input":"1"} или оставьте поле пустым.', true);
    return;
  }
  let value = $("#bench-value").value;
  if ($("#bench-type").value === "1") {
    value = Number(value.replace(",", "."));
    if (!Number.isFinite(value)) return notify("Укажите число.", true);
  }
  if ($("#bench-type").value === "2") {
    if (!/^(да|нет|true|false|1|0)$/i.test(value)) return notify("Введите «да» или «нет».", true);
    value = /^(да|true|1)$/i.test(value);
  }
  benchPush({ type: "status", device, command, qualifier, value });
});
