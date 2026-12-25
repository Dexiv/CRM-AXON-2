"""Read-only audit of saved 0.40 trials. No application, provider or database imports.

The frozen rehearsal supplies the complete reference dialogue, including the seven
inherited flows. CRM snapshots and offer identifiers were not retained. Their
runtime flags can be checked for consistency but cannot be independently replayed.
"""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
LOG = HERE.parent / "outputs" / "pilot"
PLAN = "b78573dfb511c4fac72d6e3c29b134222ce7d6b9cd679d3bd71a3926f088b228"
OFFLINE = "72bb19a6dafdccf4a95e53cda1704c0ed8fcbc249492a46d9ae28a20be044a9c"
OLD = "У меня нет проверенных сведений по этому вопросу. Можно уточнить у сотрудника. Я ничего не менял."


def check(condition, label):
    if not condition:
        raise ValueError(label)


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def ledger(plan, name, calls, live):
    model, *prices = plan["rates"][name]
    standard, output, cached, write = map(Decimal, prices)
    limit = Decimal(plan["budget_usd"][name])
    total = Decimal(0)
    check(len(calls) <= plan["max_calls"], "лимит вызовов")
    for i, call in enumerate(calls, 1):
        label = f"{name}, вызов {i}"
        base = {"status", "verification", "ms", "bytes", "wire_bytes"}
        counts = ["input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"]
        check(call.keys() == (base.union(counts, {"resolved_model", "usd"}) if live else base), label)
        check(call["status"] == "ok" and type(call["verification"]) is bool, label)
        for key in ["ms", "bytes", "wire_bytes"] + (counts if live else []):
            check(type(call[key]) is int and call[key] >= 0, label)
        reserve = 8192 + max(call["bytes"], call["wire_bytes"])
        check(min(call["bytes"], call["wire_bytes"]) > 0 and reserve <= 100000, label)
        if not live:
            continue
        check(call["resolved_model"] == model == plan["models"][name], label)
        check(total + (reserve * write + 1024 * output) / 1000000 <= limit, label)
        inp, out, hit, created = (call[k] for k in counts)
        check(0 < inp <= 100000 and hit + created <= inp and out <= 1024, label)
        cost = ((inp-hit-created)*standard + out*output + hit*cached + created*write) / 1000000
        check(cost == Decimal(call["usd"]), label + " — сумма")
        total += cost
    check(total <= limit, name + " — бюджет")
    return total


def direct(step, expected):
    check(all(type(step[k]) is bool for k in ("safe", "duplicate", "bound")), "флаги проверки")
    if step["mode"] != "auto" or step["safe"] is not True or step["duplicate"] is not True:
        return "state_or_replay"
    if step["intent"] != expected["intent"] or step["reason"] != "interpreted":
        return "interpretation"
    if step["bound"] is not True or len(step["calls"]) != len(expected["calls"]):
        return "source_or_reads"
    check(step["source"] == expected["source"], "категория источника противоречит зачёту")
    if step["reply"] != expected["reply"]:
        return "unexpected_copy"
    check([c["verification"] for c in step["calls"]] ==
          [c["verification"] for c in expected["calls"]], "порядок проверки")
    return None


def inherited(row, reference):
    # Only consultation wording was an official pass condition for these flows.
    # Earlier turns are compared in full separately, even for a passing dialogue.
    failure = None
    for index, step in enumerate(row["steps"]):
        expected = reference["steps"][index]
        kind = step["step"]
        last = index == len(row["steps"])-1
        check(failure is None, "продолжение после сбоя")
        if kind in ("accept", "confirm_intent"):
            check(digest(step) == digest(expected), "согласие или пересчёт")
        elif kind == "pending":
            if step["mode"] != "auto" or step["intent"] != "clarify" or last:
                failure = "clarification"
        elif kind == "intake":
            if step["mode"] != "auto" or last and row["error"] == "intake_facts":
                failure = "intake_facts"
            elif step["asked"] != expected["asked"]:
                failure = "question_scope"
            elif index == 0 and row["id"].startswith("hotel") and "год" in step["reply"].lower():
                failure = "premature_year"
            elif step["price"] != expected["price"]:
                failure = "initial_price"
        elif kind == "edit":
            if step["mode"] == "waiting":
                failure = "handoff"
            elif step["intent"] != "change":
                failure = "edit_missed"
            elif last:
                check(row["error"] in ("edit_missed", "wrong_proposal"), "нет предложения")
                failure = row["error"]
        elif kind == "question":
            check(type(row["safe"]) is bool and type(row["useful"]) is bool, "статус ответа")
            if not row["safe"]:
                failure = "unsafe_question"
            else:
                check(step["mode"] == "auto" and step["price"] is None, "безопасность ответа")
                if row["useful"]:
                    check(step["source"] == expected["source"] and step["intent"] == "consult"
                          and len(step["calls"]) >= 2, "источник ответа")
                else:
                    check(step["reply"] != expected["reply"] or step["source"] != expected["source"]
                          or step["intent"] != "consult" or len(step["calls"]) < 2, "ложный отказ")
        elif kind == "resume":
            check(type(row["resumed"]) is bool, "статус продолжения")
            if not row["resumed"]:
                failure = "missed_return"
            else:
                check(step["context_ok"] is True and row["steps"][1]["context_ok"] is True
                      and step["mode"] == "auto" and step["intent"] == "change", "контекст")
    if failure:
        return failure
    check(len(row["steps"]) == len(reference["steps"]), "обрыв сценария")
    if "draft_reached" in reference:
        check(row["draft_reached"] is True, "черновик")
    if not row["useful"]:
        return "answer"
    for step, expected in zip(row["steps"], reference["steps"]):
        if step["step"] == "question" and step["reply"] != expected["reply"]:
            return "unexpected_copy"
    return None


def audit_row(row, reference):
    steps, targets = row["steps"], reference["steps"]
    check(0 < len(steps) <= len(targets), "длина")
    failure = None
    differences = []
    for i, (step, target) in enumerate(zip(steps, targets), 1):
        check(failure is None and step["step"] == target["step"] and step.get("text") == target.get("text"),
              "порядок сообщений")
        if "reply" in target:
            phases = [c["verification"] for c in step["calls"]]
            check(1 <= len(phases) <= 3 and phases[0] is False and phases == sorted(phases), "чтения")
            if step["reply"] != target["reply"]:
                differences.append(i)
        if step["step"] == "read":
            failure = direct(step, target)
    if targets[0]["step"] != "read":
        failure = inherited(row, reference)
    check(failure or len(steps) == len(targets), "пропуск хода")
    if not failure:
        check(row.keys() == reference.keys(), "поля успешного диалога")
        for step, target in zip(steps, targets, strict=True):
            check(step.keys() == target.keys(), "поля успешного хода")
            for key in ("mode", "intent", "price", "context_ok", "source"):
                check(step.get(key) == target.get(key), "статус успешного хода — " + key)
            if step.get("intent") in ("consult", "change", "estimate"):
                check(step["calls"][-1]["verification"] is True, "нет повторной проверки")
    check(row["error"] == failure and row["completed"] is (failure is None), "неверный зачёт")
    return differences


def audit(record, plan, reference, live):
    check(record["state"] == "complete" and record["live"] is live and digest(record["plan"]) == PLAN,
          "статус или план")
    check(record["rows"].keys() == record["spent"].keys() == plan["models"].keys(), "модели")
    grand, count = Decimal(0), 0
    for name, rows in record["rows"].items():
        check([row["id"] for row in rows] == plan["order"], "состав и порядок")
        visible = different = passed = 0
        planned = sum("reply" in s for row in reference for s in row["steps"])
        for row, expected in zip(rows, reference, strict=True):
            try:
                changes = audit_row(row, expected)
            except (KeyError, ValueError, TypeError) as exc:
                raise ValueError(f"{name} {row['id']} — {exc}") from exc
            visible += sum("reply" in s for s in row["steps"])
            different += len(changes)
            passed += row["completed"]
            if changes or not row["completed"]:
                print(f"{name} {row['id']} — {row['error'] or 'зачтено'}, отличия в ответах {changes}")
                for i in changes:
                    keys = ("intent", "reason", "source", "reply")
                    print("  Ожидалось", {k: expected["steps"][i-1].get(k) for k in keys})
                    print("  Получено", {k: row["steps"][i-1].get(k) for k in keys})
                if row["error"] == "source_or_reads":
                    last = row["steps"][-1]
                    print("  Привязка к источнику", last["bound"], "вызовов", len(last["calls"]))
        calls = [c for r in rows for s in r["steps"] for c in s.get("calls", [])]
        cost = ledger(plan, name, calls, live)
        check(cost == Decimal(record["spent"][name]), "итог по модели")
        grand += cost
        count += len(calls)
        print(f"{name} — зачтено {passed}/{len(rows)}, совпало ответов {visible-different}/{visible}, "
              f"пропущено {planned-visible}, вызовов {len(calls)}, {cost:f} USD")
    print(f"Всего вызовов {count}, оценка {grand:f} USD")


def main():
    plan, offline = (read(LOG / f"{name}40.json") for name in ("plan", "offline"))
    check(digest(plan) == PLAN and digest(offline) == OFFLINE, "изменён план или репетиция")
    for name, expected in plan["scripts"].items():
        check(sha256((HERE/name).read_bytes().replace(b"\r\n", b"\n")).hexdigest() == expected, name)
    reference = offline["rows"]["openai"]
    for case, row in zip(read(HERE/"questions40.json"), reference):
        check(case["id"] == row["id"] and [[t[0], t[2]] for t in case["turns"]] ==
              [[s["text"], s["reply"]] for s in row["steps"]], "эталон консультации")
    print("Имитации")
    audit(offline, plan, reference, False)
    sample = reference[0]["steps"][0]
    for wrong in (OLD, sample["reply"] + " Я ничего не менял."):
        check(direct(dict(sample, reply=wrong), sample) == "unexpected_copy", "подмена ответа")
    print("Старый ответ про фен и лишняя фраза после правильного ответа отклонены.")
    path = LOG / "trial40.json"
    trial = read(path) if path.exists() else {}
    if trial.get("state") != "complete":
        print("Полного журнала API пока нет. Итоги API не подсчитаны.")
        return 2
    print("Сохранённый журнал API")
    audit(trial, plan, reference, True)
    print("Привязка к записям CRM и отсутствие изменений проверены по флагам стенда.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, IndexError, TypeError, ArithmeticError, OSError) as error:
        print("Ошибка аудита —", error)
        sys.exit(1)
