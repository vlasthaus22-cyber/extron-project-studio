"use strict";

(() => {
  const box = $("#engineer");
  const offline = document.documentElement.hasAttribute("data-offline");
  if (offline) $("#engineer-open").textContent = "Инженер · офлайн";
  const services = { rules: "Без модели", ollama: "Ollama", openai: "OpenAI" };
  const prompts = ["Найди ошибки и спам в проекте", "Проверь кнопку 1 и питание", "Объясни связи модулей"];
  const counters = { button: "Кнопки", request: "Команды", timer: "Таймеры", status: "Ответы",
    subscription: "Подписки", panel: "Панель", findings: "Замечания", alerts: "Спам", warnings: "Пропуски" };
  const cmd = (key, text, primary = false, extra = "") =>
    `<button type="button" class="button small ${primary ? "button-primary" : "button-outline"}" data-ai="${key}" ${extra}>${esc(text)}</button>`;
  const opts = (items, selected) => Object.entries(items).map(([v, label]) =>
    `<option value="${esc(v)}" ${selected === v ? "selected" : ""}>${esc(label)}</option>`).join("");
  const message = (role, text, mine = false) => `<div class="ai-message ${mine ? "ai-mine" : ""}">
    <small>${esc(role)}</small><p>${esc(text)}</p></div>`;
  const countText = (a, b) => Object.entries(counters).map(([k, v]) =>
    v + " · " + a[k] + (b ? " → " + b[k] : "")).join("   ");
  const stats = (a, b) => `<div class="ai-stats">${Object.entries(counters).map(([k, v]) =>
    `<div>${v}<b>${a[k]}${b ? " → " + b[k] : ""}</b></div>`).join("")}</div>`;
  const events = (r) => [...r.alerts.map(x => x.label + " · " + x.reason + " × " + x.count + " · " + x.path + ":" + x.line),
    ...r.warnings.map(x => x.text + (x.path ? " · " + x.path + ":" + x.line : ""))];
  const more = (rows, label) => rows.length ? `<details><summary>${label} · ${rows.length}</summary>
    ${rows.map(x => `<p>${esc(x)}</p>`).join("")}</details>` : "";
  let owner;
  const session = () => owner.engineer;
  const active = s => box.open && owner === current() && session() === s;
  const script = s => s.turn?.scenario || s.turn?.local;

  function settings(s) {
    if (offline) return `<strong>Закрытый режим</strong>
      <p>Работают локальные правила, виртуальные тесты и исправления. Обращения к моделям отключены.</p>`;
    const using = s.provider !== "rules", cloud = s.provider === "openai";
    return `<section class="ai-settings">
      <label>Режим<select id="ai-provider">${opts({rules:"Автономный разбор",ollama:"На компьютере · Ollama",openai:"Облако · OpenAI"}, s.provider)}</select></label>
      ${using ? `<div class="ai-picker"><label>Модель<input id="ai-model" list="ai-models" autocomplete="off" placeholder="Название модели" maxlength="160" value="${esc(s.model)}"></label>
      <datalist id="ai-models">${(s.models || []).map(x => `<option value="${esc(x)}"></option>`).join("")}</datalist>
      ${cmd("models","Загрузить список")}</div>
      <small>${cloud ? "Список запрашивается у OpenAI без данных проекта. Для чата нужен ключ на сервере студии. Вводить его здесь не нужно." : "Нужна установленная модель Ollama на 127.0.0.1:11434. Для полностью автономной работы отключите облако в Ollama."}</small>
      ${s.models ? `<label>Доступные модели<select id="ai-catalog"><option value="">${s.models.length ? "Выберите из списка" : "Подходящих моделей нет"}</option>${s.models.map(m => `<option ${s.model === m ? "selected" : ""}>${esc(m)}</option>`).join("")}</select></label>` : ""}
      <details ${s.source || s.history ? "open" : ""}><summary>Данные для модели · ${s.source ? "с фрагментом кода" : "без исходников"}</summary>
        <p>Вопрос, имена файлов и устройств, связи, замечания, события и значения статусов. Перед отправкой проверьте содержимое.</p>
        <label>Фрагмент до 80 строк<select id="ai-source"><option value="">Не прикладывать</option>${owner.project.modules.map(x =>
        `<option ${x.path === s.source ? "selected" : ""}>${esc(x.path)}</option>`).join("")}</select></label>
        ${s.source ? `<label>Начать со строки<input id="ai-line" type="number" value="${esc(s.line || 1)}" min="1"></label>` : ""}
        <label class="ai-choice"><input type="checkbox" id="ai-history" ${s.history ? "checked" : ""}>Включить два предыдущих обмена</label>
      </details>` : '<small>Локальные правила и виртуальный стенд. Данные остаются в студии.</small>'}
    </section>`;
  }

  function consent(s) {
    const { preview, request } = s.pending;
    const data = JSON.parse(JSON.parse(preview.body).messages[1].content);
    return `<section class="ai-consent">
      <small>Разовое разрешение</small><h3>${esc(request.model)} · ${esc(preview.destination)}</h3>
      <p>${request.provider === "openai" ? "Запрос уйдёт во внешний сервис. Возможны расходы по тарифу API." : "Запрос получит локальный сервер Ollama."}
      Проверьте имена и значения. Автоматическое скрытие секретов может пропустить данные.</p>
      <p><b>Вопрос</b> · ${esc(data.question)}</p>
      <p>Модулей · ${data.modules.length}. Событий · ${data.events.length}. Статусов · ${data.readings.length}.
      ${data.history?.length ? "Сообщений из истории · " + data.history.length + "." : "Без истории диалога."}</p>
      ${data.fragment ? `<p><b>Фрагмент · ${esc(data.fragment.path)} со строки ${data.fragment.start}</b></p>
        <pre tabindex="0">${esc(data.fragment.code)}</pre>` : "<p>Код не приложен.</p>"}
      ${more(data.modules, "Названия модулей")}
      ${more(data.events.map(x => x.text), "События стенда")}
      ${more(data.history || [], "История")}
      <details><summary>Полный запрос в сервис</summary><pre tabindex="0">${esc(preview.body)}</pre></details>
      <div class="button-group">${cmd("approve","Разрешить и отправить",true)}${cmd("cancel","Отменить")}</div></section>`;
  }

  function result(s) {
    const a = script(s), rec = s.turn.recommended || [];
    const findings = a.run.findings;
    const fixes = findings.filter(f => f.fix);
    return `<section class="ai-result"><h3>${s.turn.scenario ? "Тест модели" : "Локальный прогон"} · ${benchNumber(a.metrics.time)} с</h3>
      <ol>${a.steps.map(x => `<li>${esc(x)}</li>`).join("")}</ol>
      ${stats(a.metrics)}
      ${more(events(a.run), "Повторы и пропуски")}
      ${more(a.run.panel.map(x => x.device + " · " + x.name + " → " + x.value), "Панель оператора")}
      ${more(s.turn.local.links.map(x => x.path + ":" + x.line + " → " + x.target), "Связи модулей")}
      <div class="button-group">${cmd("bench","Открыть прогон на стенде")}
      ${s.turn.scenario ? cmd("original-run","К локальному прогону") : ""}</div>
      ${findings.map(x => `<article><b>${esc(x.title)}</b> ${benchLink(x)}<p>${esc(x.detail)}</p>
        ${x.fix ? `<label class="ai-choice"><input type="checkbox" data-issue-id="${x.issue}" ${s.selection.has(x.issue) ? "checked" : ""}>
          <span>${esc(x.fix)} ${rec.includes(x.issue) ? "<small>Совет модели</small>" : ""}</span></label>` :
          `<p>${esc(x.advice)}</p>`}</article>`).join("")}
      ${fixes.length && !s.draft && !s.pending ? `<form id="ai-repair">
        ${fixes.some(x => x.rule === "period") ? `<label>Период опроса, с<input id="ai-period" type="number" required min="1" max="86400" step="any" value="${esc(s.period)}"></label>` : ""}
        <p>До 8 правок по очереди. После каждой студия проверит копию тем же сценарием.</p>
        <button class="button button-primary">Исправить в копии и повторить тесты</button></form>` : ""}
      </section>`;
  }

  function draft(s) {
    const d = s.draft;
    return `<section class="ai-result ai-draft"><h3>Проверенная копия</h3>
      <p>${esc(d.stop)}</p>${stats(d.before, d.after)}
      ${d.rounds.map((r,i) => `<article><b>${i+1}. ${esc(r.action)}</b> ${benchLink(r)}
        <p>Замечания · ${r.before.findings} → ${r.after.findings}. Команды · ${r.before.request} → ${r.after.request}.</p>
        ${r.indicator ? `<p>Индикация · ${esc(r.indicator.before)} → ${esc(r.indicator.after)}</p>` : ""}</article>`).join("")}
      ${more([...d.replay.findings.map(x => x.title+" · "+x.path+":"+x.line), ...events(d.replay)],"Осталось в прогоне")}
      ${more(d.copy.project.issues.map(x => x.title+" · "+x.path+":"+x.line),"В исходнике копии")}
      <p>Подключения сверены. Перед загрузкой на оборудование проверьте изменения.</p>
      ${diffMarkup(d.files)}
      <div class="button-group">${cmd("open","Открыть копию на стенде",true)}${cmd("zip","Скачать ZIP")}${cmd("report","Отчёт")}${cmd("discard","Отменить правки")}</div>
    </section>`;
  }

  function draw(s, focus = "") {
    if (!active(s)) return;
    const old = $("#ai-thread")?.scrollTop || 0;
    const t = s.turn;
    box.innerHTML = `<header><div><h2 id="engineer-title">${offline ? "Инженер · офлайн" : "ИИ-инженер"}</h2><p>${esc(owner.project.name)}</p></div>
      ${cmd("close","Закрыть")}</header>
      <div id="ai-thread">
      <fieldset ${s.busy || s.pending ? "disabled" : ""}>${settings(s)}</fieldset>
      ${!t ? `<div class="ai-welcome"><h3>Что проверить в проекте?</h3>
          <p>Опишите поведение или выберите задачу. Студия воспроизведёт события без контроллера и укажет строки кода.</p>
          ${prompts.map((q,i) => cmd("prompt",q,false,`data-prompt="${i}"`)).join("")}</div>` : ""}
      ${s.chat.slice(0,-1).map(x => message("Вы",x.q,true)+message(x.by,x.a)).join("")}
      ${t ? message("Вы",t.question,true)+message("Локальная диагностика",t.local.answer) : ""}
      ${t?.answer ? message(t.by+" · рекомендация",t.answer) : ""}
      ${t?.rejected ? message("Сценарий отклонён", t.rejected) : ""}
      ${s.pending ? consent(s) : ""}
      ${s.draft ? draft(s) : ""}
      ${t && !s.draft ? result(s) : ""}
      ${owner.engineerReport ? cmd("previous","Скачать отчёт о создании этой копии") : ""}
      </div>
      <div class="ai-foot">
        <p role="status" id="ai-status" ${s.busy || s.error ? "" : "hidden"}>${esc(s.busy || s.error)}</p>
        <form id="ai-question" ${s.draft || s.pending ? "hidden" : ""}><fieldset ${s.busy || s.pending || s.draft ? "disabled" : ""}>
        ${owner.bench?.actions.length ? `<label class="ai-choice"><input type="checkbox" id="ai-existing" ${s.existing ? "checked" : ""}>Повторить историю стенда · ${owner.bench.actions.length}</label>` : ""}
        <textarea id="ai-text" aria-label="Вопрос инженеру" required maxlength="2000" rows="2" placeholder="Например, почему кнопка 1 не включается?">${esc(s.text)}</textarea>
        <div class="button-group">${t && !s.draft ? cmd("report","Отчёт") + cmd("clear","Очистить") : ""}
        <button class="button button-primary small">${s.provider === "rules" ? "Проверить" : "Просмотр запроса"}</button></div>
        </fieldset></form>
      </div>`;
    $("#ai-thread").scrollTop = old;
    if (focus) box.querySelector(focus)?.scrollIntoView({ block: "start" });
  }

  async function work(s, label, job) {
    if (s.busy || !active(s)) return;
    s.busy = label;
    s.error = "";
    draw(s);
    let focus;
    try {
      focus = await job();
    } catch (error) {
      s.error = error.message;
    } finally {
      s.busy = "";
      draw(s, focus);
    }
  }

  function selectRun(s) {
    const a = script(s);
    s.period = Math.max(1, Math.min(10, Math.floor(a.metrics.time)));
    s.selection = new Set(a.run.findings.filter(x => x.fix).map(x => x.issue));
  }

  function discard(s) {
    if (s.draft) release([s.draft.copy.id]);
    delete s.draft;
  }

  async function ask(s) {
    if (s.pending || s.busy) return;
    const question = s.text.trim();
    if (!question) return;
    if (s.provider !== "rules" && !s.model.trim()) {
      s.error = "Выберите или введите название модели чата.";
      draw(s, ".ai-settings");
      return;
    }
    const request = { id: owner.id, question, actions: s.existing ? owner.bench?.actions : undefined };
    const history = s.history ? s.chat.slice(-2).flatMap(x => [x.q,x.a]) : [];
    await work(s, "Проверяем проект на стенде…", async () => {
      const local = await api("engineer",request);
      if (!active(s)) return;
      s.turn = { question, local };
      s.text = "";
      s.chat.push({q:question, a:local.answer, by:"Локальная диагностика"});
      if (s.chat.length > 10) s.chat.shift();
      selectRun(s);
      if (s.provider === "rules") return ".ai-message:last-of-type";
      Object.assign(request,{provider:s.provider,model:s.model.trim(),history,source:s.source,line:Number(s.line)});
      const { preview } = await api("engineer-ask",request);
      if (active(s)) s.pending = {request,preview};
      return ".ai-consent";
    });
  }

  async function approve(s) {
    if (!s.pending) return;
    const {request,preview} = s.pending;
    delete s.pending;
    await work(s, "Ожидаем ответ модели…", async () => {
      const response = await api("engineer-ask",{...request,ticket:preview.ticket,approve:true});
      const by = services[request.provider]+" · "+request.model;
      Object.assign(s.turn,response,{by});
      Object.assign(s.chat.at(-1),{by,a:response.answer});
      selectRun(s);
      return ".ai-message:last-of-type";
    });
  }

  async function repairSelected(s) {
    if (s.pending || s.draft) return;
    const a = script(s);
    const data = {id:owner.id, actions:a.actions, selected:[...s.selection], seconds:Number(s.period)};
    await work(s,"Исправляем и повторяем сценарий…",async () => {
      const report = await api("engineer-fix",data);
      if (!active(s)) {
        release([report.copy.id]);
        return;
      }
      report.copy.demo = owner.demo;
      report.copy.explicit = true;
      report.copy.bench = {data:report.replay,actions:a.actions,seconds:10,filter:"all"};
      s.draft = report;
      return ".ai-draft";
    });
  }

  function reportText(s) {
    const t = s.turn, a = script(s), d = s.draft;
    const lines = ["Extron Project Studio · Отчёт инженера",owner.project.name,new Date().toLocaleString("ru-RU"),
      "",t.question,t.local.answer,t.by || "",t.answer || "",t.rejected || "",
      "Связи модулей",...t.local.links.map(x => x.path+":"+x.line+" → "+x.target),
      "", "Виртуальный сценарий",...a.steps, countText(a.metrics),
      ...a.run.findings.map(x => x.path+":"+x.line+" · "+x.title+" · "+x.detail+" · "+(x.fix || x.advice)),
      ...events(a.run), ...a.run.panel.map(x => x.device+" · "+x.name+" → "+x.value)];
    if (d) {
      lines.push("", "Проверки копии", ...d.rounds.flatMap((r,i) => [i+1+". "+r.path+":"+r.line+" · "+r.action,
        countText(r.before,r.after), r.indicator ? "Индикация · "+r.indicator.before+" → "+r.indicator.after : ""]),
        d.stop,"Осталось в прогоне",...d.replay.findings.map(x => x.path+":"+x.line+" · "+x.title),...events(d.replay),
        "Диагностика копии", ...d.copy.project.issues.map(x => x.path+":"+x.line+" · "+x.title),
        "Подключения сверены. Точные правки", ...d.files.map(x => x.diff));
    }
    lines.push("", "Виртуальная проверка охватывает только распознанные события. Проверьте проект на оборудовании.");
    return lines.join("\r\n");
  }

  function saveReport(text) {
    download(new Blob(["\uFEFF"+text],{type:"text/plain;charset=utf-8"}),"Отчёт инженера.txt");
  }

  $("#engineer-open").addEventListener("click", () => {
    owner = current();
    if (!owner || state.busy) return;
    const s = owner.engineer ??= {provider:"rules",model:"",source:"",line:1,chat:[],text:"",existing:!!owner.bench?.actions.length};
    box.showModal();
    draw(s);
    $("#ai-text").focus({preventScroll:true});
  });
  box.addEventListener("close", () => {
    if (owner?.engineer) delete owner.engineer.pending;
    box.replaceChildren();
  });
  box.addEventListener("input", e => {
    const s = session(), t = e.target;
    if (t.id === "ai-text") s.text = t.value;
    if (t.id === "ai-model") s.model = t.value;
    if (t.id === "ai-line") s.line = t.value;
    if (t.id === "ai-period") s.period = t.value;
    if (t.id === "ai-existing") s.existing = t.checked;
    if (t.id === "ai-history") s.history = t.checked;
    if (t.dataset.issueId != null) {
      if (t.checked) s.selection.add(Number(t.dataset.issueId));
      else s.selection.delete(Number(t.dataset.issueId));
    }
  });
  box.addEventListener("change", e => {
    const s = session(), t = e.target;
    if (t.id === "ai-provider") {
      Object.assign(s,{provider:t.value,model:"",models:null,source:"",history:false,error:""});
      draw(s,".ai-settings");
    }
    if (t.id === "ai-catalog") $("#ai-model").value = s.model = t.value;
    if (t.id === "ai-source") {
      s.source = t.value;
      s.line = 1;
      draw(s);
    }
  });
  box.addEventListener("submit", e => {
    e.preventDefault();
    if (!active(session()) || session().busy) return;
    if (e.target.id === "ai-repair") void repairSelected(session());
    if (e.target.id === "ai-question") void ask(session());
  });
  box.addEventListener("click", e => {
    const b = e.target.closest("[data-ai]");
    if (!b) return;
    const s = session(), action = b.dataset.ai;
    if (action === "close") return box.close();
    if (!active(s) || s.busy) return;
    if (action === "models") void work(s,"Запрашиваем названия моделей без данных проекта…",async () => {
      s.models = (await api("engineer-models",{provider:s.provider})).models;
      return ".ai-settings";
    });
    if (action === "prompt") {
      $("#ai-text").value = s.text = prompts[Number(b.dataset.prompt)];
      $("#ai-text").focus();
    }
    if (action === "approve") void approve(s);
    if (action === "cancel") {
      s.text = s.pending.request.question;
      delete s.pending;
      draw(s,".ai-settings");
    }
    if (action === "report" && s.turn) saveReport(reportText(s));
    if (action === "previous" && owner.engineerReport) saveReport(owner.engineerReport);
    if (action === "clear") {
      discard(s);
      Object.assign(s,{turn:null,chat:[],error:"",text:"",source:"",history:false});
      draw(s);
    }
    if (action === "discard") {
      discard(s);
      draw(s,".ai-result");
    }
    if (action === "original-run") {
      delete s.turn.scenario;
      selectRun(s);
      draw(s,".ai-result");
    }
    if (action === "bench") {
      const a = script(s);
      owner.bench = {data:a.run,actions:a.actions,seconds:10,filter:"all"};
      box.close();
      changePage("bench");
    }
    if (action === "open" && s.draft) {
      const next = s.draft.copy;
      next.engineerReport = reportText(s);
      switchCopy(owner,false,next);
      if (current() === next) {
        box.close();
        changePage("bench");
      }
    }
    if (action === "zip" && s.draft) {
      void work(s,"Готовим архив…",async () => {
        const blob = await api("repair-export",{id:s.draft.copy.id},{binary:true});
        download(blob,"Проверенная копия.zip");
      });
    }
  });
})();
