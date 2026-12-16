"""Business guidance, portable examples, and the publication boundary."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path

from django.test import SimpleTestCase, TestCase

from . import studio
from .core import instructions, model_transport, process, reasoning
from .core.common import digest
from .extensions import sales
from .models import Conversation, Profile, Submission
from .test_api import BASE, Lab, command, post


def example(code):
    return json.loads((Path(__file__).parent / "examples" / (code + ".json")).read_text("utf-8"))


APPAREL = {"item": "Худи", "size": "M", "color": "Синий", "quantity": 1, "fulfillment": "Самовывоз"}
FLOWERS = {"occasion": "Свадьба", "palette": "Белая", "bouquets": 2,
           "pickup_date": "2027-04-10", "add_card": False}
GUIDANCE = {"instructions": "Задавай по одному короткому вопросу.", "field_guidance": {}}


class InstructionContract(SimpleTestCase):
    def test_questions_are_preapproved_public_prompts_only(self):
        for questions in ({"shipping_address": "Куда?"}, {"missing": "Что?"},
                          {"size": "Какой размер? Какой цвет?"}, {"size": "Цена со скидкой?"},
                          {"size": "Цена 1?"}, {"size": "Ваш телефон?"}):
            config = example("apparel")
            config["assistant"]["questions"] = questions
            with self.subTest(questions=questions), self.assertRaises(ValueError):
                studio.validate("apparel", config)

    def test_no_settings_required_and_modes_do_not_mix(self):
        for service, name, code, public in [
            (process, "general", "desk", "subject"),
            (sales, "hotel", "hotel", "adults"),
            (sales, "sport", "sport", "participants"),
        ]:
            with self.subTest(name=name):
                cfg = service.template(name, code)
                service.validate(code, cfg)
                service.validate(code, {**cfg, "phrases": []})
                settings = {**GUIDANCE, "field_guidance": {public: "Уточни значение, если клиент сомневается."}}
                service.validate(code, {**cfg, "assistant": settings})
                with self.assertRaisesRegex(ValueError, "assistant.*phrases"):
                    service.validate(code, {**cfg, "phrases": [], "assistant": settings})
                with self.assertRaises(ValueError):
                    service.validate(code, {**cfg, "assistant": settings, "tools": []})
                for key in ("contact", "unknown", "phone", "custom_notes"):
                    with self.assertRaises(ValueError):
                        service.validate(code, {**cfg, "assistant": {**settings, "field_guidance": {key: "Текст"}}})

    def test_rejects_unknown_private_and_controlled_fields_even_if_declared(self):
        for key in ("private_note", "custom_color", "contact", "customer_email", "owner", "user_role",
                    "tenant_id", "discount", "price", "stock", "confirmed", "saleTotal", "access_token",
                    "availability", "consent", "submit_action", "phone", "credentials", "assistant",
                    "instructions", "field_guidance", "system_prompt"):
            self.assertFalse(instructions.public_field({"id": key, "title": "Поле"}, set()), key)
        for title in ("Контакт", "Стоимость", "Скидка", "Номер телефона", "Адрес доставки", "API key"):
            self.assertFalse(instructions.public_field({"id": "label", "title": title}, set()), title)
        self.assertTrue(instructions.public_field({"id": "color", "title": "Оттенок"}, set()))
        self.assertFalse(instructions.public_field({"id": "color", "title": "Оттенок"}, {"color"}))
        for code, private in (("florist", "card_note"), ("apparel", "shipping_address")):
            cfg = example(code)
            cfg["assistant"]["field_guidance"][private] = "Попроси клиента ввести данные."
            with self.assertRaises(ValueError):
                process.validate(code, cfg)

    def test_settings_shape_size_and_control_characters(self):
        profile = example("apparel")["profile"]
        for value in (None, {}, True, ["instructions"], {"instructions": "Текст"},
                      {**GUIDANCE, "tools": []}, {**GUIDANCE, "field_guidance": []},
                      {**GUIDANCE, "field_guidance": {"size": "а" * 321}},
                      {**GUIDANCE, "field_guidance": {"size": False}}):
            with self.assertRaises(ValueError):
                instructions.validate(profile, value)
        for value in ("", " ", "Текст ", None, 10, "а" * 2001, "ты\u200bква", "x\x00y", "x\u202ey"):
            with self.assertRaises(ValueError):
                instructions.validate(profile, {**GUIDANCE, "instructions": value})
        instructions.validate(profile, {"instructions": "а" * 2000, "field_guidance": {"size": "б" * 320}})
        instructions.validate(profile, {**GUIDANCE, "instructions": "Спроси дату.\nПример — 2027-12-31."})
        many = {"fields": [{"id": f"field_{i}", "title": "Описание", "type": "text"} for i in range(24)]}
        for text in ("я" * 280, "花" * 180):
            guidance = {field["id"]: text for field in many["fields"]}
            with self.assertRaisesRegex(ValueError, "assistant.size"):
                instructions.validate(many, {**GUIDANCE, "field_guidance": guidance})

    def test_accidental_secrets_and_contacts_are_rejected_without_reflection(self):
        profile = example("florist")["profile"]
        for sample in ("test@example.invalid", "test＠example.invalid", "https://example.invalid/test",
                       "t.me/example", "shop.invalid", "+000 (000) 000-000", "００００００００",
                       "Bearer synthetic", "access_token=demo", "пароль demo", "ключ API demo",
                       "sk-" + "synthetic" * 3, "ghp_" + "example" * 4):
            for value in ({**GUIDANCE, "instructions": "Пример " + sample},
                          {**GUIDANCE, "field_guidance": {"palette": "Пример " + sample}}):
                with self.assertRaises(ValueError) as failure:
                    instructions.validate(profile, value)
                self.assertNotIn(sample, str(failure.exception))

    def test_examples_require_only_data_to_change_branches_and_submit(self):
        for code, facts, key, condition, private in [
            ("apparel", APPAREL, "fulfillment", "Доставка", "shipping_address"),
            ("florist", FLOWERS, "add_card", True, "card_note"),
        ]:
            with self.subTest(code=code):
                config = example(code)
                process.validate(code, config)
                profile = config["profile"]
                state = process.advance(profile, process.start(profile), "fields", {**facts, key: condition})
                self.assertEqual(process.next_step(profile, state)["missing"], [private])
                self.assertNotIn("submit", process.next_step(profile, state)["allowed"])
                state = process.advance(profile, state, "fields", {private: "Учебный пример"})
                self.assertEqual(state.stage, "review")
                state = process.advance(profile, state, "fields", {key: facts[key]})
                self.assertEqual(state.facts, facts)
                self.assertEqual(process.advance(profile, state, "submit", {}).stage, "submitted")

    def test_examples_build_offline_model_input_without_private_facts_or_instruction_privileges(self):
        for code in ("apparel", "florist"):
            cfg = example(code)
            profile, guidance = cfg["profile"], cfg["assistant"]
            private = profile["private"][0]
            context = {"fields": profile["fields"], "private": {private}, "facts": {private: "hidden_demo"},
                       "missing": [f["id"] for f in profile["fields"]], "asked": [private]}
            packet = reasoning.packet("Проверка", context, guidance, date(2026, 12, 13), {})
            # Build a payload only. No provider or HTTP client is invoked.
            body, ids = model_transport._request(packet, "offline")
            envelope = json.loads(body)
            data = json.loads(envelope["input"])
            self.assertEqual(set(ids), guidance["field_guidance"].keys())
            self.assertNotIn(private, envelope["input"])
            self.assertNotIn("hidden_demo", envelope["input"])
            self.assertEqual(data["instructions"], guidance["instructions"])
            self.assertEqual(data["field_guidance"], guidance["field_guidance"])
            self.assertNotIn(guidance["instructions"], envelope["instructions"])


class PublishedInstructions(Lab, TestCase):
    def install(self, code):
        config = example(code)
        studio.change(self.org, self.actor, code, {"action": "create", "template": "general", "revision": 0})
        draft = studio.change(self.org, self.actor, code, {"action": "save", "revision": 1, "config": config})
        self.assertEqual(draft.draft, config)
        self.assertIsNone(draft.active_id)
        published = studio.change(self.org, self.actor, code, {"action": "publish", "revision": 2})
        self.assertEqual(published.active.config, config)
        self.assertEqual(published.active.digest, digest(config))
        self.open(code)
        return published

    def test_guidance_pins_to_the_conversation_and_rolls_back_with_script(self):
        for code in ("apparel", "florist"):
            first = self.install(code).active
            chat_id = self.path.rsplit("/", 1)[1]
            changed = deepcopy(first.config)
            changed["assistant"]["instructions"] = "Спроси о пожеланиях к заказу."
            studio.change(self.org, self.actor, code, {"action": "save", "revision": 3, "config": changed})
            second = studio.change(self.org, self.actor, code, {"action": "publish", "revision": 4}).active
            self.assertNotEqual(second.digest, first.digest)
            self.assertEqual(second.config, changed)
            pinned = Conversation.objects.get(pk=chat_id).version
            self.assertEqual(pinned.config, example(code))
            self.assertEqual(studio.live_config(pinned, second), first.config)
            restored = studio.change(self.org, self.actor, code, {"action": "rollback", "revision": 5, "number": 1})
            self.assertEqual(restored.active.number, 3)
            self.assertEqual(restored.active.config, first.config)

    def test_customer_can_submit_but_cannot_read_or_replace_the_prompt(self):
        original = self.install("apparel")
        url = BASE + "/profiles/apparel"
        modified = deepcopy(original.draft)
        modified["assistant"]["instructions"] = "Другая инструкция."
        self.assertEqual(post(self.admin, url, {"action": "preview", "steps": [APPAREL]}).status_code, 200)
        self.send(command("update", fields={"assistant": modified["assistant"]}, revision=0), 400)
        self.send(command("message", text="Хочу купить", assistant=modified["assistant"]), 400)
        review = self.send(command("update", fields=APPAREL, revision=0))
        self.assertEqual(review["stage"], "review")
        self.send(command("submit", revision=review["revision"]))
        self.assertEqual(Submission.objects.get().snapshot, APPAREL)
        self.assertNotIn(original.draft["assistant"]["instructions"], str(self.guest.get(self.path).json()))
        employee, _ = self.employee("seller")
        for client in (self.guest, employee):
            self.assertEqual(client.get(url).status_code, 403)
            for action in ({"action": "save", "config": modified}, {"action": "publish"}):
                self.assertEqual(post(client, url, {**action, "revision": 3}).status_code, 403)
        self.send(command("save", revision=3, config=modified), 403)
        profile = Profile.objects.get(pk=original.pk)
        self.assertEqual((profile.draft_revision, profile.draft, profile.active_id),
                         (3, original.draft, original.active_id))

    def test_rollback_before_guidance_removes_it(self):
        first = Profile.objects.get(tenant=self.org, code="hotel").active
        self.configure({**first.config, "assistant": GUIDANCE})
        active = Profile.objects.get(tenant=self.org, code="hotel").active
        self.assertEqual(active.config["assistant"], GUIDANCE)
        self.assertNotIn("assistant", studio.live_config(first, active))
        restored = studio.change(self.org, self.actor, "hotel", {"action": "rollback", "number": 1, "revision": 4})
        self.assertNotIn("assistant", restored.active.config)
