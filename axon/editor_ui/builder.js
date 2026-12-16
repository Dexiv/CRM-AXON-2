"use strict";
const kinds = {text:"Текст", number:"Целое число", date:"Дата", datetime:"Дата и время", boolean:"Да или нет", choice:"Один вариант"};
const spec = key => (current.general ? flow.fields : current.fields).find(f => f.id === key);
const stepName = i => flow.steps[i].title || "Этап " + (i + 1);
const owner = key => flow.steps.find(s => s.fields.includes(key));
const controls = $("controls");
function identity(prefix) {
  const bytes = crypto.getRandomValues(new Uint8Array(14));
  return prefix + "_" + Array.from(bytes, n => String.fromCharCode(97 + n % 26)).join("");
}
function view(mode) {
  const link = new URL(location.href);
  link.searchParams.set("view", mode);
  history.replaceState(null, "", link);
  $("flowPanel").hidden = mode !== "flow";
  $("questionPanel").hidden = mode === "flow";
  $("showFlow").setAttribute("aria-pressed", mode === "flow");
  $("showQuestions").setAttribute("aria-pressed", mode !== "flow");
}
$("showFlow").onclick = () => view("flow");
$("showQuestions").onclick = () => view("questions");

function refresh(reset = false) {
  const previous = new Map();
  if (!reset) for (const input of $("facts").elements) previous.set(input.name, input.value);
  if (current.general) {
    current.fields = flow.steps.flatMap(s => s.fields).filter(k => !flow.private.includes(k)).map(spec);
    current.conditional = flow.steps.filter(s => s.when).flatMap(s => s.fields);
  }
  const suggested = reset ? "" : $("suggested").value;
  $("facts").replaceChildren();
  $("suggested").replaceChildren(new Option("Без подсказки", ""));
  for (const f of current.fields) {
    factInput(f);
    const input = $("facts").elements.namedItem("fact-" + f.id);
    if (previous.has(input.name)) input.value = previous.get(input.name);
    $("suggested").add(new Option(f.title, f.id));
  }
  $("suggested").value = current.fields.some(f => f.id === suggested) ? suggested : "";
  $("versions").replaceChildren(...current.versions.map(v => {
    const item = node("li", "Версия " + v.number + " · " + new Date(v.created_at).toLocaleString("ru-RU"));
    const restore = button("Открыть", "Открыть настройки версии " + v.number, () => openVersion(v.number));
    restore.disabled = !current.publishable;
    item.append(restore);
    return item;
  }));
  $("history").hidden = !current.versions.length;
  renderList();
  renderFlow();
  update();
}
async function openVersion(number) {
  if (saving || !discard()) return;
  let opened = false;
  saving = true;
  $("workspace").inert = $("profiles").disabled = $("create").disabled = $("exit").disabled = true;
  $("error").hidden = true;
  try {
    const data = await request(target(), {action:"restore", revision:current.revision, number});
    settings = data.settings;
    flow = data.flow;
    openKey = null;
    $("rules").value = settings.instructions;
    refresh(true);
    opened = true;
  } catch (error) { report(error); }
  finally {
    saving = false;
    $("workspace").inert = $("profiles").disabled = $("create").disabled = $("exit").disabled = false;
    status();
    if (opened) {
      $("revision").textContent = "Открыты настройки версии " + number +
        (dirty() ? " · Ещё не сохранены" : " · Совпадают с черновиком");
      $("showFlow").focus();
    }
  }
}

// Only send examples for currently applicable fields. The server checks them again.
function syncBranches() {
  if (!current.general) return;
  const input = key => $("facts").elements.namedItem("fact-" + key);
  let stopped = false;
  for (const s of flow.steps) {
    const parent = s.when && input(s.when.field);
    const active = !stopped && (!s.when || (parent && !parent.disabled && parent.value === String(s.when.equals)));
    for (const key of s.fields) {
      const control = input(key);
      if (!control) continue;
      control.parentElement.hidden = control.disabled = !active;
      if (!active) control.value = "";
      const option = Array.from($("suggested").options).find(o => o.value === key);
      if (option) option.disabled = !active;
      if (!active && $("suggested").value === key) $("suggested").value = "";
    }
    if (active && s.action === "handoff") stopped = true;
  }
}
function highlight(id) {
  let title = "";
  for (const [i, entry] of Array.from($("flowList").children).entries()) {
    const match = flow.steps[i]?.id === id && !!id;
    entry.classList.toggle("current", match);
    if (match) title = stepName(i);
  }
  return title;
}
function moveCandidate(from, to) {
  if (to < 0 || to >= flow.steps.length) return null;
  const list = flow.steps.slice();
  list.splice(to, 0, list.splice(from, 1)[0]);
  const earlier = new Set();
  for (const stage of list) {
    if (stage.when && !earlier.has(stage.when.field)) return null;
    stage.fields.forEach(k => earlier.add(k));
  }
  return list;
}
function conditionText(when) {
  if (!when) return "";
  const value = typeof when.equals === "boolean" ? (when.equals ? "Да" : "Нет") : when.equals;
  return "Если «" + spec(when.field).title + "» — " + value;
}
function renderFlow() {
  const general = current.general;
  $("flowTitle").textContent = general ? flow.title : "Порядок сбора данных";
  $("rename").hidden = !general;
  $("flowHelp").textContent = general ?
    "Ассистент пропустит уже известные данные. По ответу клиента можно уточнить детали или передать заявку сотруднику." :
    "Сгруппируйте вопросы по этапам. Ассистент уточнит только нужные данные. Условия расчёта и обязательные проверки сохранятся.";
  const list = $("flowList");
  list.replaceChildren();
  flow.steps.forEach((s, i) => {
    const locked = current.fixed_steps.includes(s.id);
    const item = node("div", "", "stage");
    const content = node("div", "", "stageBody");
    const top = node("div", "", "stageHead");
    const title = stepName(i);
    item.append(node("span", String(i + 1), "marker"), content);
    top.append(node("h3", title));
    if (!locked) top.append(button("Изменить", "Изменить этап «" + title + "»", () => editStep(i)));
    for (const [delta, label, symbol] of [[-1, "Поднять", "↑"], [1, "Опустить", "↓"]]) {
      const next = moveCandidate(i, i + delta);
      const b = button(symbol, label + " этап «" + title + "»", () => {
        flow.steps = next;
        refresh();
        list.children[i + delta].querySelector("h3").focus();
      }, "shift");
      b.disabled = !next;
      top.append(b);
    }
    top.firstChild.tabIndex = -1;
    content.append(top);
    if (s.when) content.append(node("div", conditionText(s.when), "condition"));
    if (s.action === "handoff") content.append(node("div", "Передать сотруднику", "transfer"));
    else {
      const tags = node("div", "", "tags");
      for (const key of s.fields) {
        const f = spec(key);
        const fixed = current.fixed_fields.includes(key) || current.lists.includes(key) || Object.hasOwn(current.codes, key);
        const name = f.title + (flow.private?.includes(key) ? " · Форма" : "");
        const tag = general && !fixed ? button(name, "Настроить «" + name + "»", () => editField(s, f), "tag") :
          node("span", name, "tag");
        tag.title = [name, kinds[f.type], fixed ? "Защищено" : ""].filter(Boolean).join(" · ");
        tags.append(tag);
      }
      if (general && !locked) tags.append(button("+ Поле", "Добавить поле в «" + title + "»", () => editField(s)));
      content.append(tags);
      if (!s.fields.length) content.append(node("span", "Добавьте поле, чтобы сохранить этап.", "sample"));
      if (locked) content.append(node("span", "Этап с защищённой формой закреплён.", "sample"));
    }
    list.append(item);
  });
  const rest = $("unassigned");
  rest.replaceChildren();
  if (!general) {
    const available = current.fields.filter(f => !owner(f.id));
    if (available.length) {
      rest.append(node("h3", "Без группы"), node("p", "Эти вопросы ассистент задаст по ситуации."));
      const tags = node("div", "", "tags");
      tags.append(...available.map(f => node("span", f.title, "tag")));
      rest.append(tags);
    }
  }
}
function showProblem(message) {
  $("problem").textContent = message;
  $("problem").hidden = false;
}
function dialog(title, submit, remove, submitText = "Применить") {
  const modal = $("designer");
  $("designTitle").textContent = title;
  $("problem").hidden = true;
  $("remove").hidden = !remove;
  $("apply").textContent = submitText;
  const execute = async run => {
    if ($("apply").disabled) return;
    $("apply").disabled = $("cancel").disabled = $("remove").disabled = true;
    try {
      if (await run() !== false) modal.close();
    } catch (e) { showProblem(e.message); }
    finally { $("apply").disabled = $("cancel").disabled = $("remove").disabled = false; }
  };
  modal.oncancel = e => { if ($("apply").disabled) e.preventDefault(); };
  $("cancel").onclick = () => modal.close();
  $("remove").onclick = () => execute(remove);
  $("designForm").onsubmit = e => { e.preventDefault(); execute(submit); };
  modal.showModal();
}
function titleBox(value, caption = "Название") {
  controls.replaceChildren();
  const input = labeled(controls, caption, node("input"), "title");
  input.value = value;
  input.maxLength = 80;
  input.required = true;
  return input;
}
function readTitle(input) {
  const value = input.value.trim();
  if (!/^[\p{L}\p{N}_ ,().№'–-]{1,80}$/u.test(value))
    throw Error("Введите название до 80 символов. Используйте буквы, цифры, пробелы и простую пунктуацию.");
  return value;
}
function dropdown(label, name, pairs, value, parent = controls) {
  const select = labeled(parent, label, node("select"), name);
  for (const [v, text] of pairs) select.add(new Option(text, v));
  if (value !== undefined) select.value = value;
  return select;
}
function checkbox(parent, label, key, checked) {
  const input = labeled(parent, label, node("input"), key);
  input.type = "checkbox";
  input.checked = checked;
  input.parentElement.className = "tick";
  return input;
}
$("create").onclick = () => {
  if (!discard()) return;
  const field = titleBox("", "Название профиля");
  controls.append(node("p", "Начните с одного вопроса. Черновик будет виден администраторам вашей организации."));
  dialog("Новый профиль", async () => {
    const title = readTitle(field);
    const data = await request(builderApi, {title});
    $("profiles").add(new Option(title, data.code));
    profileNames();
    $("profiles").hidden = false;
    view("flow");
    await loadProfile(data.code);
  }, null, "Создать");
};
$("rename").onclick = () => {
  const field = titleBox(flow.title);
  dialog("Название профиля", () => { flow.title = readTitle(field); refresh(); });
};
$("addStep").onclick = () => editStep(flow.steps.length);
function editStep(index) {
  const old = flow.steps[index];
  const title = titleBox(old ? stepName(index) : "", "Название этапа");
  const step = old ? structuredClone(old) : {id:identity("step"), fields:[]};
  const pinned = current.fixed_conditions.includes(step.id);
  let configure;
  if (!current.general) {
    const options = current.fields.filter(f => !owner(f.id) || step.fields.includes(f.id));
    controls.append(node("p", options.length ? "Выберите поля этапа. Чтобы перенести занятое поле, сначала снимите его в другом этапе." :
      "Все поля распределены. Освободите поле в другом этапе."));
    const checks = options.map(f => [f.id, checkbox(controls, f.title, f.id, step.fields.includes(f.id))]);
    configure = () => {
      const selected = checks.filter(([, c]) => c.checked).map(([k]) => k);
      if (!selected.length) throw Error("Выберите хотя бы одно поле.");
      step.fields = [...step.fields.filter(k => selected.includes(k)), ...selected.filter(k => !step.fields.includes(k))];
    };
  } else {
    const possible = flow.steps.slice(0, index).flatMap(s => s.fields).filter(k =>
      !flow.private.includes(k) && ["choice", "boolean"].includes(spec(k).type));
    const condition = dropdown("Когда выполнять", "when", [["", "Всегда"],
      ...possible.map(k => [k, "Зависит от поля «" + spec(k).title + "»"])], step.when?.field || "");
    const values = dropdown("Ответ клиента", "equals", []);
    const action = dropdown("Действие", "action",
      [["collect", "Собрать данные"], ["handoff", "Передать сотруднику"]], step.action || "collect");
    const help = node("p");
    controls.append(help);
    condition.disabled = pinned || !possible.length;
    values.disabled = pinned;
    const explain = () => {
      help.textContent = pinned ? "Условие связано с защищённой формой." :
        !possible.length ? "Для ветвления добавьте на предыдущем этапе поле «Да или нет» или «Один вариант»." :
        action.value === "handoff" ? "Автоматический сбор остановится. Обращение перейдёт в очередь сотрудника." :
        step.fields.length ? "Передача сотруднику доступна для этапа без полей." :
        "После создания этапа добавьте в него поля.";
    };
    condition.onchange = () => {
      const f = spec(condition.value);
      values.parentElement.hidden = !f;
      values.replaceChildren();
      if (f) {
        const choices = f.type === "boolean" ? [["Да", "true"], ["Нет", "false"]] : f.values.map(v => [v, v]);
        for (const [label, value] of choices) values.add(new Option(label, value));
        if (step.when?.field === f.id) values.value = String(step.when.equals);
      }
      action.disabled = pinned || !f || !!step.fields.length;
      if (!f) action.value = "collect";
      explain();
    };
    action.onchange = explain;
    condition.onchange();
    configure = () => {
      step.when = condition.value ? {field:condition.value, equals:spec(condition.value).type === "boolean" ?
        values.value === "true" : values.value} : null;
      if (step.action || action.value === "handoff") step.action = action.value;
    };
  }
  const remove = !old || pinned || (current.general && flow.steps.length === 1) ? null : () => {
    if (current.general && old.fields.length) throw Error("Сначала перенесите или удалите поля этого этапа.");
    if (!confirm("Удалить этап «" + stepName(index) + "»?")) return false;
    flow.steps.splice(index, 1);
    refresh();
  };
  dialog(old ? "Настройка этапа" : "Новый этап", () => {
    step.title = readTitle(title);
    if (flow.steps.some((s, i) => i !== index && stepName(i).toLowerCase() === step.title.toLowerCase()))
      throw Error("Этап с таким названием уже есть.");
    configure();
    flow.steps[index] = step;
    refresh();
  }, remove, old ? "Применить" : "Добавить");
}
function forget(key) {
  settings.question_order = settings.question_order.filter(k => k !== key);
  for (const part of ["questions", "field_guidance", "review_changes"]) delete settings[part][key];
  if (openKey === key) openKey = null;
}
function editField(stage, old) {
  const id = old?.id || identity("field");
  const title = titleBox(old?.title || "", "Название поля");
  const type = dropdown("Тип ответа", "kind", Object.entries(kinds), old?.type || "text");
  const details = node("div");
  controls.append(details);
  function integer(label, name, value, min = -1e9, max = 1e9) {
    const input = labeled(details, label, node("input"), name);
    Object.assign(input, {type:"number", min, max, required:true, value});
    return input;
  }
  let length, low, high, values;
  type.onchange = () => {
    details.replaceChildren();
    if (type.value === "text") length = integer("Максимум символов", "length", old?.max_length ?? 300, 1, 8000);
    if (type.value === "number") {
      low = integer("Минимум", "min", old?.min ?? 1);
      high = integer("Максимум", "max", old?.max ?? 100);
    }
    if (type.value === "choice") {
      values = labeled(details, "Варианты, каждый на новой строке", node("textarea"), "choices");
      values.rows = 4;
      values.required = true;
      values.value = (old?.values || []).join("\n");
    }
  };
  type.onchange();
  const children = flow.steps.filter(s => s.when?.field === id);
  const groups = flow.steps.flatMap((s, i) => s.action === "handoff" || current.fixed_steps.includes(s.id) ||
    children.some(child => flow.steps.indexOf(child) <= i) ? [] : [[s.id, stepName(i)]]);
  const group = dropdown("Этап", "group", groups, stage.id);
  const secure = checkbox(controls, "Только через защищённую форму", "private", flow.private.includes(id));
  if (children.length) {
    type.disabled = secure.disabled = true;
    controls.append(node("p", "От этого поля зависят следующие этапы. Сначала измените их условия."));
  } else controls.append(node("p", "Закрытые поля недоступны ИИ. После сохранения этап с таким полем и его условия будут защищены от редактирования."));
  const remove = !old || children.length ? null : () => {
    if (!confirm("Удалить поле «" + old.title + "» и настройки его вопроса?")) return false;
    stage.fields = stage.fields.filter(k => k !== id);
    flow.fields = flow.fields.filter(f => f.id !== id);
    flow.private = flow.private.filter(k => k !== id);
    forget(id);
    refresh();
  };
  dialog(old ? "Настройка поля" : "Новое поле", () => {
    const field = {id, title:readTitle(title), type:type.value};
    if (flow.fields.some(f => f.id !== id && f.title.toLowerCase() === field.title.toLowerCase()))
      throw Error("Поле с таким названием уже есть.");
    if (type.value === "text") field.max_length = length.valueAsNumber;
    if (type.value === "number") {
      field.min = low.valueAsNumber;
      field.max = high.valueAsNumber;
      if (field.min > field.max) throw Error("Минимум превышает максимум.");
    }
    if (type.value === "choice") {
      field.values = values.value.split("\n").map(v => v.trim()).filter(Boolean);
      if (!field.values.length || field.values.length > 100 ||
          new Set(field.values.map(v => v.toLowerCase())).size !== field.values.length)
        throw Error("Укажите от 1 до 100 разных вариантов.");
      if (children.some(s => !field.values.includes(s.when.equals)))
        throw Error("Этот вариант используется в условии другого этапа.");
    }
    if (old) flow.fields[flow.fields.indexOf(old)] = field;
    else flow.fields.push(field);
    if (!old || group.value !== stage.id) {
      stage.fields = stage.fields.filter(k => k !== id);
      flow.steps.find(s => s.id === group.value).fields.push(id);
    }
    flow.private = flow.private.filter(k => k !== id);
    if (secure.checked) {
      flow.private.push(id);
      forget(id);
    }
    refresh();
  }, remove, old ? "Применить" : "Добавить");
}
view(new URL(location.href).searchParams.get("view") === "questions" ? "questions" : "flow");
start();
