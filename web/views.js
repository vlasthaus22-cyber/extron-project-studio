"use strict";

const panelControls = new Set(["Button", "Knob", "Slider", "Level", "Label"]);
const playback = { timer: 0, frame: 0, started: 0 };
const visual = { device: "", scenario: 0, step: 0 };

function resetVisuals() {
  Object.assign(visual, { device: "", scenario: 0, step: 0 });
}

function deviceGroup(device) {
  if (device.family === "UIDevice" || panelControls.has(device.family)) return 0;
  if (device.family === "ProcessorDevice") return 1;
  return 2;
}

function isScreen(device) {
  return device && /screen|display|projector|monitor|экран|проектор/i.test(`${device.name} ${device.model}`);
}

function fieldValue(device, name) {
  return device?.fields.find((field) => field.name === name)?.value;
}

function roomData(project) {
  const groups = [[], [], []];
  for (const device of project.devices) groups[deviceGroup(device)].push(device);
  const screens = groups[2].find(isScreen);
  const selected =
    project.devices.find((item) => item.id === visual.device) ||
    screens ||
    groups[2][0] ||
    groups[0][0] ||
    groups[1][0];
  const active = selected ? deviceGroup(selected) : -1;
  const display = isScreen(active === 2 ? selected : screens || groups[2][0]);
  return { groups, selected, active, display };
}

function scenarioName(scenario) {
  const names = { start_meeting: "Начало встречи", power_off: "Выключение", audio_off: "Отключение звука" };
  return current().demo && Object.hasOwn(names, scenario.name) ? names[scenario.name] : scenario.name;
}

function actionTitle(step) {
  if (step.method === "event") {
    if (step.text.endsWith(" · нажатие")) return "Нажатие кнопки";
    return step.text;
  }
  if (step.method === "Set") {
    if (step.command === "Power" && step.argument === "On") return "Включение питания";
    if (step.command === "Power" && step.argument === "Off") return "Выключение питания";
    if (step.command === "Input") return `Выбор входа ${step.argument}`;
    if (step.command === "Volume") return `Громкость ${step.argument}`;
  }
  return step.text.split(" · ")[0];
}

function actionDescription(step) {
  if (step.method === "event") return `Запуск обработчика по событию «${step.text}».`;
  if (step.method === "Set" && step.receiver) {
    const name = step.receiver;
    if (step.command === "Power" && ["On", "Off"].includes(step.argument)) {
      return `Программа отправляет устройству «${name}» команду ${step.argument === "On" ? "включения" : "выключения"} питания.`;
    }
    if (step.command === "Input" && step.argument) {
      return `Программа выбирает вход «${step.argument}» на устройстве «${name}».`;
    }
    return `Программа передаёт устройству «${step.receiver}» команду ${step.command || "Set"}${step.argument ? ` со значением «${step.argument}»` : ""}.`;
  }
  return step.text;
}

function stepMatches(step, device) {
  return step.receiver === device.name && step.receiverPath === device.path;
}

function relatedScenario(project, device) {
  return project.scenarios.find((scenario) => scenario.steps.some((step) => stepMatches(step, device)));
}

function deviceDetails(device, side) {
  return `<dl class="spec">${device.fields.map((field) => `<div><dt>${esc(field.name)}</dt><dd>${esc(field.value)}</dd></div>`).join("")}
    <div><dt>Источник</dt><dd>${sourceLink(side, device.path, device.line)}</dd></div></dl>`;
}

function noProject() {
  return `<div class="fallback">${empty(
    "Откройте проект",
    "Выберите папку с исходниками или архив Global Scripter.",
    button("Рабочие проекты", "focus-upload", { style: "button-primary" }),
  )}</div>`;
}

function roomView() {
  const loaded = current();
  if (!loaded) return noProject();
  const project = loaded.project;
  const { groups, selected, active, display } = roomData(project);
  const labels = ["Панель", "Контроллер", display ? "Экран" : "Устройства"];
  const pins = groups
    .map((group, i) => {
      if (!group.length) return "";
      const count = group.filter((device) => !panelControls.has(device.family)).length;
      return `<button class="pin" data-group="${i}" aria-pressed="${i === active}">${labels[i]}${count > 1 ? ` · ${count}` : ""}</button>`;
    })
    .join("");
  const scenario = selected && relatedScenario(project, selected);
  const action = scenario?.steps.find((step) => stepMatches(step, selected));
  const title = selected?.model && selected.model !== "Не задано" ? selected.model : selected?.kind;
  const editable = loaded === state.primary && selected && !panelControls.has(selected.family);
  return `<div class="room visual">
    <div class="stage">
      <canvas class="c" aria-hidden="true"></canvas>
      <div class="maptitle"><h1 title="${esc(project.name)}">${esc(project.name.replace(/ · демо$/, ""))}</h1>
      <p>${loaded.demo ? "Демопроект" : slotLabel(state.side)} · Условная расстановка</p></div>
      ${pins}
      <div class="mapbottom"><a href="#map">Карта проекта ↗</a><span>Модулей · ${project.modules.length} &nbsp; Обработчиков · ${project.eventCount}</span></div>
    </div>
    <aside class="inspector">
      ${
        selected
          ? `<div>
        <div class="mini">${esc(labels[active])} · Подключение</div>
        <h2>${esc(title)}</h2>
        <label class="picker">Объект в проекте
          <select id="device-pick">${project.devices
            .map(
              (device) =>
                `<option value="${esc(device.id)}" ${device === selected ? "selected" : ""}>${esc(device.name)} · ${esc(device.kind)} · ${esc(device.path)}:${device.line}</option>`,
            )
            .join("")}</select>
        </label>
      </div>
      ${deviceDetails(selected, state.side)}
      ${action ? `<div><h3>${esc(scenarioName(scenario))}</h3><p>${esc(actionDescription(action))}</p></div>` : ""}
      ${editable ? `<button class="primary" data-action="edit-device" data-id="${esc(selected.id)}">${active === 2 && display ? "Заменить экран" : "Изменить подключение"} <span class="arr">↗</span></button>` : ""}
      `
          : `<div><h2>Оборудование не распознано</h2><p>Проверьте модули и сообщения о разборе в карте проекта.</p></div>`
      }
      ${project.warnings.length ? `<a href="#map" data-warnings>Ошибки разбора · ${project.warnings.length}</a>` : ""}
      <a class="alt" href="#studio" data-related>${scenario ? "Как работает сценарий" : "Сценарии проекта"} →</a>
    </aside>
  </div>`;
}

function selectedScenario() {
  return current()?.project.scenarios[visual.scenario];
}

function sceneData(project, scenario) {
  const step = scenario.steps[visual.step];
  const findReceiver = (item) => project.devices.find((device) => stepMatches(item, device));
  const receiving = findReceiver(step);
  const trigger = findReceiver(scenario.steps[0]);
  const destination = scenario.steps.find((item) => {
    const device = findReceiver(item);
    return device && deviceGroup(device) === 2;
  });
  const output =
    receiving && deviceGroup(receiving) === 2 ? receiving : destination && findReceiver(destination);
  const processors = project.devices.filter((item) => item.family === "ProcessorDevice");
  const processor = processors.length === 1 ? processors[0] : null;
  const input = receiving && deviceGroup(receiving) === 0 ? receiving : trigger;
  const active = receiving ? deviceGroup(receiving) : step.method === "event" ? 0 : 1;
  const caption = step.command || (step.method === "event" ? "Событие" : step.method);
  return {
    active,
    caption,
    reverse: active === 0 ? step.method !== "event" : step.method === "event",
    output: step.command === "Input" ? step.argument : "",
    off: step.command === "Power" && step.argument === "Off",
    button: Number(fieldValue(trigger, "Номер")) - 1,
    nodes: [
      [input?.kind || "Запуск", input?.name || scenario.steps[0].text, input],
      [processor?.kind || "Логика проекта", processor?.name || scenario.path, processor],
      [isScreen(output) ? "Экран" : output?.kind || "Результат",
        fieldValue(output, "Адрес") || output?.name || step.receiver || step.method || scenario.name, output],
    ],
  };
}

function studioView() {
  const loaded = current();
  if (!loaded) return noProject();
  const project = loaded.project;
  const scenario = selectedScenario();
  if (!scenario)
    return `<div class="fallback"><h1>Режиссёрская</h1>
    <p>В проекте «${esc(project.name)}» не найдены обработчики или команды для показа.</p>
    <a href="#map">Изучить модули →</a></div>`;
  const step = scenario.steps[visual.step];
  const scene = sceneData(project, scenario);
  return `<div class="studio visual">
    <div class="studiotop">
      <div><div class="mini">${esc(project.name)} · Логика проекта</div><h1>${esc(scenarioName(scenario))}</h1></div>
      <label class="picker">Сценарий
        <select id="scene-pick">${project.scenarios
          .map(
            (entry, index) =>
              `<option value="${index}" ${entry === scenario ? "selected" : ""}>${esc(scenarioName(entry))} · ${esc(entry.path)}</option>`,
          )
          .join("")}</select>
      </label>
    </div>
    <div class="stage"><canvas class="c" aria-hidden="true"></canvas>
      ${scene.nodes
        .map(
          ([name, value, device], i) =>
            `<button class="machine" data-machine="${i}" ${device ? "" : "disabled"} aria-pressed="${scene.active === i}">
            <span>${esc(name)}</span><span class="mini">${esc(value)}</span>
        </button>`,
        )
        .join("")}
    </div>
    <div class="stepdesk">
      <button class="play" aria-pressed="${!!playback.timer}"><span class="playmark"></span>
      <span><b>${playback.timer ? "Пауза" : "Запустить показ"}</b><span class="mini">Шаг ${visual.step + 1} из ${scenario.steps.length}</span></span></button>
      <div class="tracks">${scenario.steps
        .map(
          (item, index) =>
            `<button data-step="${index}" aria-pressed="${index === visual.step}">${esc(actionTitle(item))}
          <span>${esc(item.command ? [item.command, item.argument].filter(Boolean).join(" → ") : item.callee || item.receiver || "Событие")}</span></button>`,
        )
        .join("")}</div>
    </div>
    <div class="explain"><div>${esc(actionDescription(step))}
      <p>Порядок по коду. Условия и циклы могут изменить ход выполнения.${scenario.limited ? " Показаны первые 300 шагов." : ""}</p></div>
      ${sourceLink(state.side, step.path, step.line)}</div>
  </div>`;
}

function paintView() {
  if (!$(".visual canvas")) return;
  if (state.page === "room") {
    const { groups, active, display } = roomData(current().project);
    drawRoom(active, groups, display);
  } else if (state.page === "studio") {
    cancelAnimationFrame(playback.frame);
    drawStudio(sceneData(current().project, selectedScenario()));
  }
}

function stopPlayback() {
  clearInterval(playback.timer);
  playback.timer = 0;
  cancelAnimationFrame(playback.frame);
}

function showStep(index) {
  visual.step = index;
  playback.started = performance.now();
  const focused = document.activeElement;
  const selector = focused.matches(".play")
    ? ".play"
    : focused.hasAttribute("data-step")
      ? `[data-step="${index}"]`
      : null;
  $("#view").innerHTML = studioView();
  paintView();
  const track = $(".tracks");
  const currentStep = $(".tracks [aria-pressed=true]");
  track.scrollLeft = currentStep.offsetLeft - (track.clientWidth - currentStep.clientWidth) / 2;
  if (selector) $(selector).focus({ preventScroll: true });
}

function togglePlayback() {
  const last = selectedScenario().steps.length - 1;
  if (playback.timer) {
    stopPlayback();
    showStep(visual.step);
    return;
  }
  playback.timer = setInterval(() => {
    if (visual.step === last) stopPlayback();
    showStep(playback.timer ? visual.step + 1 : last);
  }, 2300);
  showStep(visual.step === last ? 0 : visual.step);
}

function scenarioDetails(scenario, side, activeStep = -1) {
  return `<ol>${scenario.steps.map((step, index) => `<li ${index === activeStep ? 'aria-current="step"' : ""}>${esc(actionDescription(step))} ${sourceLink(side, step.path, step.line)}</li>`).join("")}</ol>
    ${scenario.limited ? "<p>Показаны первые 300 шагов.</p>" : ""}`;
}

function deviceUsage(project, device) {
  const mentions = [];
  for (const scenario of project.scenarios) {
    const steps = scenario.steps.filter(step => stepMatches(step, device));
    if (!steps.length) continue;
    const actions = steps.map(step => actionTitle(step)).join(" → ");
    mentions.push(`<li><strong>${esc(scenarioName(scenario))}</strong> · ${esc(actions)}</li>`);
  }
  return mentions.length ? `<h3>Участие в сценариях</h3><ul>${mentions.join("")}</ul>` : "";
}

function openDocumentation(device) {
  const loaded = current();
  if (!loaded) return;
  if (playback.timer) {
    stopPlayback();
    showStep(visual.step);
  }
  const project = loaded.project;
  const dialog = $("#documentation");
  const scenario = state.page === "studio" && selectedScenario();
  const selected = device || (state.page === "room" && roomData(project).selected);
  const contextual = selected
    ? `<section><p class="eyebrow">Выбранное устройство</p><h3>${esc(selected.name)} · ${esc(selected.kind)}</h3>
      <p>Модель · ${esc(selected.model)}</p>${deviceDetails(selected, state.side)}${deviceUsage(project, selected)}</section>`
    : scenario
      ? `<section><p class="eyebrow">Текущий сценарий</p><h3>${esc(scenarioName(scenario))}</h3>
      ${scenarioDetails(scenario, state.side, visual.step)}</section>`
      : "";
  dialog.innerHTML = `<div class="dialog-head"><div><p class="eyebrow">Описание проекта</p>
    <h2 id="doc-title">${esc(project.name)}</h2></div>
    <form method="dialog"><button class="button button-outline small">Закрыть</button></form></div>
    <article class="doc-body">${contextual}
      <h3>О проекте</h3><p>${esc(project.summary)}</p>
      ${project.entryPoints.map((path) => sourceLink(state.side, path, 1)).join("")}
      ${project.warnings.map((warning) => `<p>${esc(warning.path)} · ${esc(warning.message)}</p>`).join("")}
      <h3>Сценарии</h3>
      <p>Действия перечислены по коду. Условия и циклы влияют на выполнение.</p>
      ${
        project.scenarios
          .map(
            (item) => `<details><summary>${esc(scenarioName(item))} · ${esc(item.path)}</summary>
        ${scenarioDetails(item, state.side)}</details>`,
          )
          .join("") || "<p>Сценарии не распознаны.</p>"
      }
      <h3>Устройства и подключения</h3>
      ${
        project.devices
          .map(
            (item) => `<details><summary>${esc(item.name)} · ${esc(item.kind)}</summary>
        <p>Модель · ${esc(item.model)}</p>${deviceDetails(item, state.side)}</details>`,
          )
          .join("") || "<p>Устройства не распознаны.</p>"
      }
      <h3>Модули и логика</h3>
      ${project.modules
        .map(
          (module) => `<details><summary>${esc(module.path)}</summary>
        ${sourceLink(state.side, module.path, 1)}<p>${esc(module.doc)}</p>
        <p>${module.imports.map((item) => esc(item.name)).join(", ")}</p>
        ${project.blocks
          .filter((block) => block.path === module.path)
          .map((block) => logicCard(block, state.side))
          .join("")}
        </details>`,
        )
        .join("")}
    </article><footer>${reportButton(loaded)}</footer>`;
  dialog.showModal();
  $(".doc-body").scrollTop = 0;
}

window.addEventListener("resize", paintView);
document.addEventListener("change", (event) => {
  const input = event.target;
  if (input.id === "device-pick") {
    visual.device = input.value;
    render();
    $("#device-pick").focus({ preventScroll: true });
  }
  if (input.id === "scene-pick") {
    visual.scenario = Number(input.value);
    visual.step = 0;
    render();
    $("#scene-pick").focus({ preventScroll: true });
  }
});

document.addEventListener("click", (event) => {
  const target = event.target.closest("button, a");
  if (!target) return;
  if (target.id === "docs") openDocumentation();
  if (target.hasAttribute("data-group")) {
    const { groups } = roomData(current().project);
    const group = groups[target.dataset.group];
    visual.device = (group.find(isScreen) || group[0]).id;
    render();
    $(`[data-group="${target.dataset.group}"]`).focus({ preventScroll: true });
  }
  if (target.hasAttribute("data-related")) {
    const project = current().project;
    const { selected } = roomData(project);
    const scenario = selected && relatedScenario(project, selected);
    visual.scenario = Math.max(0, project.scenarios.indexOf(scenario));
    visual.step = 0;
  }
  if (target.hasAttribute("data-warnings")) {
    state.tab = "modules";
    state.filter = "";
  }
  if (target.hasAttribute("data-machine")) {
    const scene = sceneData(current().project, selectedScenario());
    openDocumentation(scene.nodes[target.dataset.machine][2]);
  }
  if (target.matches(".play")) togglePlayback();
  if (target.hasAttribute("data-step")) {
    stopPlayback();
    showStep(Number(target.dataset.step));
  }
  if (target.dataset.action === "source" && playback.timer) {
    stopPlayback();
    showStep(visual.step);
  }
});
