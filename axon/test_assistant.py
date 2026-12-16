"""No network, Django, databases or model credentials required."""
import json
from unittest import TestCase
from unittest.mock import Mock

from .core import process
from .lab.assistant import interpret, local_provider


FIELDS = [
    {"id": "count", "title": "Штук", "type": "number", "min": 1, "max": 20},
    {"id": "size", "title": "Размер", "type": "choice", "values": ["S", "M", "XL"]},
    {"id": "day", "title": "Дата", "type": "date"},
    {"id": "when", "title": "Начало", "type": "datetime"},
]


def turn(text, provider=local_provider, **overrides):
    params = dict(turn_id="t1", text=text, fields=FIELDS, facts={}, missing=["count"], private=set())
    return interpret(provider, **(params | overrides))


def answer(key="count", value=2, span=None):
    return {"turn_id": "t1", "intent": "update", "changes": [
        {"field": key, "value": value, "span": [0, 1] if span is None else span}]}


class AssistantTests(TestCase):
    def test_general_intake_correction_and_private_branch(self):
        config = process.template("general", "desk")
        process.validate("desk", config)
        p = config["profile"]
        state = process.start(p)

        def read(text):
            return turn(text, fields=p["fields"], facts=state.facts,
                        missing=process.next_step(p, state)["missing"], private=set(p["private"]))

        text = "Тема: Доставка; Перезвонить: да"
        result = read(text)
        self.assertEqual(result.patch, {"subject": "Доставка", "callback": True})
        self.assertEqual(text[slice(*result.spans["subject"])], "Доставка")
        state = process.advance(p, state, "fields", result.patch)
        self.assertEqual(process.next_step(p, state)["missing"], ["phone"])
        self.assertEqual(read("Телефон: 123").patch, {})
        state = process.advance(p, state, "fields", {"phone": "private"})
        correction = read("Исправьте Перезвонить на нет")
        self.assertEqual(correction.patch, {"callback": False})
        state = process.advance(p, state, "fields", correction.patch)
        self.assertEqual(state.facts, {"subject": "Доставка", "callback": False})
        self.assertEqual(state.stage, "review")
        self.assertEqual(read("да").intent, "clarify")
        self.assertEqual(read("Согласен отправить").patch, {})
        self.assertEqual(read("Позовите менеджера").intent, "handoff")

    def test_general_rejects_conflicting_or_mistyped_turn_in_full(self):
        p = process.template("general", "desk")["profile"]
        for text in ("Тема: отчёт; Перезвонить: 2", "Перезвонить: да, Перезвонить: нет",
                     "Измените тему на А; Измените тему на Б", "Тема: А, исправьте тему на Б",
                     "Исправьте тему на А и тему на Б",
                     "Тема: отчёт; status: done", "Тема: вопрос; Телефон: 123"):
            with self.subTest(text=text):
                result = turn(text, fields=p["fields"], private={"phone"}, missing=["callback"])
                self.assertEqual((result.intent, result.patch), ("clarify", {}))
        self.assertEqual(turn("нет", fields=p["fields"], private={"phone"},
                              missing=["callback"]).patch, {"callback": False})

    def test_typed_named_inputs_without_domain_logic(self):
        result = turn("Штук: 2, размер=xl; Дата: 2028-02-29\nНачало: 2028-02-29T08:00:00+06:00")
        self.assertEqual(result.patch, {"count": 2, "size": "XL", "day": "2028-02-29",
                                        "when": "2028-02-29T08:00:00+06:00"})
        self.assertEqual(turn("Измените Штук на три", facts=result.patch, missing=[]).patch, {"count": 3})
        self.assertEqual(turn(" XL ", missing=["size"]).patch, {"size": "XL"})
        self.assertEqual(turn("двое").patch, {"count": 2})
        self.assertEqual(turn("2", missing=["count", "size"]).intent, "clarify")

    def test_ambiguity_and_limits(self):
        for text in ("2 или 3", "А если 2?", "не 2", "Штук: 1.2", "21", "0", "Штук: 2; Штук: 3",
                     "Штук: 2; Размер: XS", "Дата: 2027-02-29", "Сделай скидку", "Не нужен менеджер"):
            with self.subTest(text=text):
                proposal = turn(text)
                self.assertEqual((proposal.intent, proposal.patch, proposal.attempts), ("clarify", {}, 1))
        for text in ("", " ", "x" * 8001):
            with self.assertRaises(ValueError):
                turn(text)
        self.assertEqual(turn("x" * 8000).intent, "clarify")

    def test_explicit_request_has_priority_and_bypasses_model(self):
        provider = Mock()
        for text in ("Оператор", "Хочу поговорить с менеджером", "Можно связаться с сотрудником?"):
            result = turn(text, provider)
            self.assertEqual((result.intent, result.reason), ("handoff", "human_requested"))
        provider.assert_not_called()

    def test_private_and_server_fields_cannot_be_read_or_written(self):
        for key in ("secret_note", "price", "custom_discount", "consent", "status", "role", "entitlements"):
            forbidden = dict(FIELDS[0], id=key, title="Скрыто")
            provider = Mock(return_value=answer(key))
            result = turn("2", provider, fields=[*FIELDS, forbidden], facts={key: 11, "size": "S"},
                          private={"secret_note"}, missing=["count", key])
            self.assertEqual((result.intent, result.patch, result.attempts), ("handoff", {}, 3))
            for call in provider.call_args_list:
                context = call.args[0]
                self.assertNotIn(key, json.dumps(context))
                self.assertEqual(context["facts"], {"size": "S"})
                self.assertEqual(context["missing"], ["count"])

    def test_explicit_private_assignment_stays_local(self):
        p = process.template("general", "desk")["profile"]
        provider = Mock()
        result = turn("Тема: Тест; Телефон: 123", provider, fields=p["fields"], private={"phone"})
        self.assertEqual((result.intent, result.patch, result.reason), ("clarify", {}, "private_field"))
        provider.assert_not_called()

    def test_provider_evidence_uses_original_unicode_offsets(self):
        text = "📦 Нужно три"
        result = turn(text, Mock(return_value=answer(value=3, span=[8, 11])))
        self.assertEqual(result.patch, {"count": 3})
        self.assertEqual(text[slice(*result.spans["count"])], "три")

    def test_invalid_structure_bounds_and_evidence_never_yield_a_partial_patch(self):
        pair = answer()["changes"] + answer()["changes"]
        for raw in (None, {}, answer() | {"reply": "Готово"}, answer() | {"turn_id": "old"},
                    answer() | {"intent": "submit"}, answer() | {"intent": "clarify"},
                    answer() | {"changes": pair}, answer() | {"changes": [None]},
                    answer() | {"changes": [pair[0] | {"price": 2}]},
                    answer("unknown"), answer(value=True), answer(value=3), answer(value="2"),
                    answer(span=[-1, 1]), answer(span=[0, 2]), answer(span=[False, 1])):
            with self.subTest(raw=raw):
                provider = Mock(return_value=raw)
                result = turn("2", provider)
                self.assertEqual((result.intent, result.reason, result.patch), ("handoff", "invalid_response", {}))
                self.assertEqual(provider.call_count, 3)

    def test_no_substring_or_cross_field_price_substitution(self):
        for text, span in [("12", [1, 2]), ("-2", [1, 2]), ("2.5", [0, 1]), ("2%", [0, 1]),
                           ("2 или 3", [0, 1]), ("Штук: 3; Другое: 2", [17, 18])]:
            self.assertEqual(turn(text, Mock(return_value=answer(span=span))).patch, {})
        spec = dict(FIELDS[0], id="other", title="Другое")
        text = "Штук: 3; Другое: 2"
        swapped = answer(span=[text.index("2"), len(text)])
        swapped["changes"] += answer("other", 3, [6, 7])["changes"]
        self.assertEqual(turn(text, Mock(return_value=swapped), fields=[*FIELDS, spec]).patch, {})

    def test_two_repairs_use_clean_context_then_accept(self):
        calls = []

        def provider(context):
            calls.append((context["attempt"], context["error"]))
            self.assertEqual(context["fields"][0]["max"], 20)
            context["fields"][0]["max"] = 99
            return answer(value=99) if context["attempt"] < 3 else answer()

        result = turn("2", provider)
        self.assertEqual(calls, [(1, None), (2, "value"), (3, "value")])
        self.assertEqual((result.intent, result.patch, result.attempts), ("update", {"count": 2}, 3))
        self.assertEqual(FIELDS[0]["max"], 20)

    def test_provider_failure_stops_immediately_without_exception_details(self):
        provider = Mock(side_effect=TimeoutError("private provider details"))
        result = turn("2", provider)
        self.assertEqual((result.intent, result.reason, result.attempts), ("handoff", "provider_error", 1))
        self.assertNotIn("private", repr(result))
        provider.assert_called_once()
