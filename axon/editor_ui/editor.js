"use strict";
const $ = id => document.getElementById(id);
const api = "/api/" + encodeURIComponent(location.pathname.split("/")[2]) + "/editor";
let csrf, current, settings, code, openKey, ticket = 0, timer, saving = false;
const builderApi = api.replace(/editor$/, "builder");
let flow;
const dirty = () => current && (JSON.stringify(current.settings) !== JSON.stringify(settings) ||
  JSON.stringify(current.flow) !== JSON.stringify(flow));
const target = () => builderApi + "/" + encodeURIComponent(code);

function node(name, text, className) {
  const item = document.createElement(name);
  if (text) item.textContent = text;
  if (className) item.className = className;
  return item;
}
function button(text, label, run, className = "text") {
  const b = node("button", text, className);
  b.type = "button";
  b.ariaLabel = label;
  b.title = label;
  b.onclick = run;
  return b;
}
function labeled(parent, caption, input, name) {
  const label = node("label", caption);
  input.name = name;
  input.autocomplete = "off";
  label.append(input);
  parent.append(label);
  return input;
}
function errorMessage(data) {
  if (data.error === "stale_draft") return "Профиль уже изменён в другом окне. Скопируйте свои правки и обновите страницу.";
  if (data.error === "denied") return "Проверьте данные входа и права администратора организации.";
  const issue = data.detail || "";
  if (issue === "model.unsafe_metadata") return "Проверьте открытые варианты ответа и подсказки. Уберите контакты и чувствительные данные.";
  if (issue === "model.payload") return "Описание заявки не помещается в запрос к ИИ. Сократите поля, варианты или инструкции.";
  if (issue === "builder.hidden") return "Есть изменения за пределами редактора. Проверьте полный профиль.";
  if (issue === "builder.protected") return "Нельзя изменить закрытый этап или условие, от которого он зависит.";
  if (issue === "builder.private_required") return "Чувствительное поле нужно собирать через защищённую форму.";
  if (issue === "builder.title" || issue === "title") return "Проверьте название. Допустимы буквы, цифры, пробелы и простая пунктуация.";
  if (issue === "steps") return "Добавьте от одного до 32 этапов.";
  if (issue === "fields") return "Добавьте от одного до 100 полей.";
  const step = issue.match(/steps\[(\d+)\]/);
  if (step) {
    const name = "Этап " + (Number(step[1]) + 1) + ". ";
    if (issue.endsWith(".unreachable")) return name + "До него нельзя дойти после передачи сотруднику. Измените условие или порядок.";
    if (issue.endsWith(".fields")) return name + "Выберите хотя бы одно свободное поле.";
    if (issue.endsWith(".title")) return name + "Проверьте название и уберите повторы.";
    return name + "Проверьте условие и порядок этапов.";
  }
  if (issue.startsWith("fields[")) return "Проверьте название, тип и варианты поля. Названия и варианты не должны повторяться.";
  if (issue.includes("questions") || issue === "unsafe_question")
    return "Проверьте вопросы. Нужен один вопросительный знак в конце. Уберите контакты, цифры и обещания условий.";
  if (issue.includes("assistant.size")) return "Сократите инструкцию и подсказки. Превышен общий объём профиля.";
  if (issue.includes("assistant.")) return "Проверьте инструкцию и подсказки. Уберите личные данные, ссылки и лишние пробелы.";
  if (issue === "editor.unseen_changes") return "Сначала проверьте остальные изменения полного профиля.";
  return "Проверьте поля и их совместимость с выбранным профилем.";
}
async function request(url, body) {
  const options = {cache: "no-store", credentials: "same-origin"};
  if (body) Object.assign(options, {method: "POST", headers: {"Content-Type": "application/json",
    "X-CSRFToken": csrf}, body: JSON.stringify(body)});
  let response;
  try { response = await fetch(url, options); }
  catch { throw Error("Нет связи с сервером. Проверьте соединение и повторите попытку."); }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const err = Error(response.status === 403 && !data.error ? "Сессия завершилась. Войдите заново." : errorMessage(data));
    err.status = response.status;
    throw err;
  }
  return data;
}
function report(err) {
  $("error").textContent = err.message;
  $("error").hidden = false;
  $("error").focus();
}
function status() {
  const changed = dirty();
  $("revision").textContent = (current.active ? "Версия " + current.active : "Нет активной версии") +
    " · " + (changed ? "Есть несохранённые правки" : current.published ? "Настройки опубликованы" :
    "Черновик " + current.revision + " сохранён");
  $("save").disabled = !changed || saving || !current.publishable;
  $("publish").disabled = changed || saving || !current.publishable || current.published;
  $("blocked").hidden = current.publishable;
  $("reset").disabled = !settings.question_order.length;
  $("addStep").disabled = flow.steps.length >= 32;
}
function update() {
  status();
  queuePreview();
}
function syncText(input, key, field) {
  input.value = settings[field][key] || "";
  input.oninput = () => {
    if (input.value.trim()) settings[field][key] = input.value.trim();
    else delete settings[field][key];
    update();
  };
}
function modifyOrder(key, position) {
  const list = settings.question_order.filter(k => k !== key);
  if (position >= 0) list.splice(position, 0, key);
  settings.question_order = list;
  renderList();
  update();
  $("toggle-" + key).focus();
}
function row(field, index) {
  const key = field.id, title = field.title;
  const entry = node("div", "", "entry");
  const head = node("div", "", "row");
  entry.append(head);
  if (index >= 0) head.append(node("span", String(index + 1), "number"));
  const edit = button(title, "Настроить поле «" + title + "»", () => {
    openKey = openKey === key ? null : key;
    renderList();
    $("toggle-" + key).focus();
  }, "edit");
  edit.id = "toggle-" + key;
  edit.setAttribute("aria-expanded", String(openKey === key));
  const sample = node("span", settings.questions[key] || "Стандартный вопрос", "sample");
  edit.append(sample);
  if (current.conditional.includes(key)) edit.append(node("span", "Только по условию", "sample"));
  if (settings.review_changes[key]) edit.append(node("span", "Проверка сотрудником", "sample"));
  head.append(edit);
  if (index < 0) {
    head.append(button("В приоритет", "В приоритет · " + title, () => modifyOrder(key, settings.question_order.length)));
  } else {
    const up = button("↑", "Поднять · " + title, () => modifyOrder(key, index - 1), "shift");
    const down = button("↓", "Опустить · " + title, () => modifyOrder(key, index + 1), "shift");
    up.disabled = index === 0;
    down.disabled = index === settings.question_order.length - 1;
    head.append(up, down, button("×", "Снять приоритет · " + title, () => modifyOrder(key, -1), "shift"));
  }
  if (openKey === key) {
    entry.classList.add("open");
    const options = node("div", "", "options");
    const q = labeled(options, "Вопрос клиенту", node("input"), "question-" + key);
    q.maxLength = 180;
    q.placeholder = "Оставьте пустым для стандартного вопроса…";
    syncText(q, key, "questions");
    q.addEventListener("input", () => sample.textContent = settings.questions[key] || "Стандартный вопрос");
    const help = labeled(options, "Как ИИ распознаёт значение", node("textarea"), "meaning-" + key);
    help.rows = 3;
    help.maxLength = 320;
    syncText(help, key, "field_guidance");
    const review = labeled(options, "Когда передать исправление сотруднику", node("select"), "review-" + key);
    review.add(new Option("Без дополнительной передачи", ""));
    review.add(new Option("При явной замене значения в сообщении", "changed"));
    if (current.lists.includes(key)) review.add(new Option("При замене списка на более короткий", "shorter_list"));
    review.value = settings.review_changes[key] || "";
    review.onchange = () => {
      if (review.value) settings.review_changes[key] = review.value;
      else delete settings.review_changes[key];
      renderList();
      document.getElementsByName("review-" + key)[0].focus();
      update();
    };
    entry.append(options);
  }
  return entry;
}
function renderList() {
  const map = new Map(current.fields.map(f => [f.id, f]));
  const order = settings.question_order;
  $("priorities").replaceChildren(...order.map((key, index) => row(map.get(key), index)));
  $("other").replaceChildren(...current.fields.filter(f => !order.includes(f.id)).map(f => row(f, -1)));
  $("autoHelp").textContent = order.length === current.fields.length ?
    "Все доступные поля в приоритете." : "Нажмите на поле, чтобы изменить вопрос и условия передачи сотруднику.";
}
function factInput(f) {
  const select = ["boolean", "choice"].includes(f.type);
  const input = labeled($("facts"), f.title, node(select ? "select" : "input"), "fact-" + f.id);
  if (select) {
    input.add(new Option("Не указано", ""));
    const options = f.type === "boolean" ? [["Да", "true"], ["Нет", "false"]] : f.values.map(v => [v, v]);
    for (const [label, value] of options) input.add(new Option(label, value));
  } else {
    input.type = ["date", "number"].includes(f.type) ? f.type : "text";
    if (f.min !== undefined) input.min = f.min;
    if (f.max !== undefined) input.max = f.max;
    if (f.max_length) input.maxLength = f.max_length;
    if (current.lists.includes(f.id)) input.placeholder = "Числа через запятую…";
    const codes = current.codes[f.id];
    if (Array.isArray(codes)) input.parentElement.append(node("span", "Особые значения — " + codes.join(", "), "sample"));
    if (f.type === "datetime") input.placeholder = "2027-01-10T12:00:00+06:00…";
  }
  input.oninput = queuePreview;
}
function queuePreview() {
  clearTimeout(timer);
  const id = ++ticket;
  $("reply").textContent = "Проверяем…";
  $("why").textContent = "";
  highlight();
  syncBranches();
  if (!current.publishable) {
    $("reply").textContent = $("blocked").textContent;
    return;
  }
  $("retry").hidden = true;
  timer = setTimeout(async () => {
    try {
      const facts = Object.create(null);
      for (const field of current.fields) {
        const input = $("facts").elements.namedItem("fact-" + field.id);
        if (input.disabled) continue;
        if (!input.validity.valid) throw Error("Проверьте значение поля «" + field.title + "».");
        const v = input.value.trim();
        if (v) facts[field.id] = field.type === "number" ? Number(v) : field.type === "boolean" ? v === "true" : v;
      }
      const data = await request(target(), {action: "check", revision: current.revision,
        settings, flow, facts, suggested: $("suggested").value});
      if (id !== ticket) return;
      $("reply").textContent = data.handoff ? "Передам обращение сотруднику." : data.reply ||
        (data.secure ? "Следующий шаг требует защищённой формы." : "Для этого шага все данные собраны.");
      const field = current.fields.find(f => f.id === data.asked);
      $("why").textContent = [highlight(data.step), field?.title,
        data.handoff ? "Дальше отвечает сотрудник" : ""].filter(Boolean).join(" · ");
    } catch (err) {
      if (id !== ticket) return;
      $("reply").textContent = err.message;
      $("retry").hidden = false;
    }
  }, 300);
}
async function loadProfile(next) {
  ++ticket;
  clearTimeout(timer);
  $("error").hidden = true;
  $("profiles").disabled = $("create").disabled = $("exit").disabled = true;
  $("workspace").hidden = true;
  try {
    current = await request(builderApi + "/" + encodeURIComponent(next));
    code = next;
    openKey = null;
    settings = structuredClone(current.settings);
    flow = structuredClone(current.flow);
    const link = new URL(location.href);
    link.searchParams.set("profile", code);
    history.replaceState(null, "", link);
    $("profiles").value = code;
    $("rules").value = settings.instructions;
    refresh(true);
    $("workspace").hidden = false;
  } catch (err) { report(err); }
  finally { $("profiles").disabled = $("create").disabled = $("exit").disabled = false; }
}
function profileNames() {
  const options = Array.from($("profiles").options);
  for (const option of options) option.dataset.name ??= option.textContent;
  for (const option of options) {
    const name = option.dataset.name;
    const duplicate = options.some(o => o !== option && o.dataset.name.toLowerCase() === name.toLowerCase());
    option.textContent = duplicate ? name + " · " + option.value.slice(-8) : name;
  }
}
async function start() {
  $("error").hidden = true;
  try {
    csrf = (await request("/api/csrf")).csrf;
    const data = await request(api);
    $("login").hidden = true;
    $("exit").hidden = false;
    $("company").textContent = data.name;
    $("create").hidden = false;
    if (!data.profiles.length) return;
    $("profiles").replaceChildren(...data.profiles.map(p => new Option(p.title, p.code)));
    profileNames();
    $("profiles").hidden = false;
    const candidate = new URLSearchParams(location.search).get("profile");
    await loadProfile(data.profiles.find(p => p.code === candidate)?.code || data.profiles[0].code);
  } catch (err) {
    if (err.status === 403) $("login").hidden = false;
    else report(err);
  } finally { $("startup").hidden = true; }
}
async function write(action) {
  if (saving) return;
  saving = true;
  $("error").hidden = true;
  $("workspace").inert = $("profiles").disabled = $("create").disabled = $("exit").disabled = true;
  const button = $(action), label = button.textContent;
  button.textContent = "Сохраняем…";
  clearTimeout(timer);
  ++ticket;
  try {
    const body = {action, revision: current.revision};
    if (action === "save") Object.assign(body, {settings, flow});
    current = await request(target(), body);
    settings = structuredClone(current.settings);
    flow = structuredClone(current.flow);
    if (current.general) {
      $("profiles").selectedOptions[0].dataset.name = flow.title;
      profileNames();
    }
    refresh();
  } catch (err) { report(err); }
  finally {
    saving = false;
    $("workspace").inert = $("profiles").disabled = $("create").disabled = $("exit").disabled = false;
    button.textContent = label;
    update();
  }
}
$("rules").oninput = () => { settings.instructions = $("rules").value.trim(); update(); };
$("facts").onsubmit = e => e.preventDefault();
$("suggested").onchange = queuePreview;
$("retry").onclick = queuePreview;
$("clear").onclick = () => { $("facts").reset(); $("suggested").value = ""; queuePreview(); };
$("reset").onclick = () => { settings.question_order = []; renderList(); update(); };
$("save").onclick = () => write("save");
$("publish").onclick = () => {
  $("confirmation").returnValue = "";
  $("confirmCopy").textContent = "Новые диалоги в профиле «" + $("profiles").selectedOptions[0].textContent +
    "» получат эти настройки. Открытые диалоги сохранят прежнюю версию.";
  $("confirmation").showModal();
};
$("confirmation").onclose = () => { if ($("confirmation").returnValue === "yes") write("publish"); };
function discard() { return !dirty() || confirm("Отменить несохранённые изменения и перейти дальше?"); }
$("profiles").onchange = () => {
  if (discard()) loadProfile($("profiles").value);
  else $("profiles").value = code;
};
$("login").onsubmit = async e => {
  e.preventDefault();
  const btn = $("login").querySelector("button");
  btn.disabled = true;
  try {
    csrf = (await request("/api/login", Object.fromEntries(new FormData($("login"))))).csrf;
    $("login").reset();
    await start();
    if (!$("login").hidden) report(Error("Нет доступа к этой организации. Войдите как администратор."));
  } catch (err) { report(err); }
  finally { btn.disabled = false; }
};
$("exit").onclick = async () => {
  if (!discard()) return;
  try { await request("/api/logout", {}); current = null; location.reload(); }
  catch (err) { report(err); }
};
window.addEventListener("beforeunload", e => {
  if (dirty() || saving) { e.preventDefault(); e.returnValue = ""; }
});

