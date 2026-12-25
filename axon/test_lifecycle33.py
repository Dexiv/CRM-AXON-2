"""3.1.1–2, 3.2.1–6. Two web sales journeys over loopback HTTP and PostgreSQL.

The catalogue and model replies are synthetic. Completion means a processed CRM
request and provides no evidence of a reservation or a place in a class.
"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import secrets
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import LiveServerTestCase, override_settings

from tools.smoke import Browser
from .core import openai_provider
from .models import Audit, Case, CaseEvent, DealTransition, Membership, Operation, Organization
from .test_api import BASE, NOW, accept, command
from .test_prompt_flow import proposal


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False,
                   STATIC_URL="/static/", MEDIA_URL="/media/",
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
                   SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False, SECURE_SSL_REDIRECT=False)
class WebLifecycle(LiveServerTestCase):
    host = "127.0.0.1"

    def staff(self, role):
        password = secrets.token_urlsafe(24)
        user = get_user_model().objects.create_user(username=role, password=password)
        Membership.objects.create(tenant=self.org, user=user, role=role)
        browser = Browser(self.server_thread.port)
        login = browser.send("login", "/api/login", dict(username=role, password=password))
        browser.csrf = login["csrf"]
        return browser

    def start(self, profile):
        self.enterContext(patch("django.utils.timezone.now", return_value=NOW))
        # Keyed openings sign the creation time, Django checks a separate clock.
        self.enterContext(patch("django.core.signing.time")).time.return_value = NOW.timestamp()
        self.org = Organization.objects.create(slug="lab", name="Lab")
        self.enterContext(patch.dict("os.environ", AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="synthetic"))
        self.model = self.enterContext(patch.object(openai_provider, "_post"))
        self.admin = self.staff("admin")
        self.employee = self.staff("employee")
        url = f"{BASE}/profiles/{profile}"
        draft = self.admin.send("create", url, dict(action="create", revision=0, template=profile))
        graph = Path(__file__).with_name("examples") / "pipeline.json"
        draft["config"]["pipeline"] = json.loads(graph.read_text(encoding="utf-8"))
        saved = self.admin.send("save", url, dict(action="save", revision=draft["revision"], config=draft["config"]))
        self.admin.send("publish", url, dict(action="publish", revision=saved["revision"]))
        self.guest = Browser(self.server_thread.port)
        self.peer = Browser(self.server_thread.port)
        opening = dict(profile=profile, opening_key=secrets.token_hex(32))
        chat = self.guest.send("open", BASE + "/chats", opening)
        replay = self.guest.send("retry", BASE + "/chats", opening)
        self.assertEqual(replay, chat | {"duplicate": True})
        self.chat = BASE + "/chats/" + chat["id"]
        self.token = chat["token"]
        self.case_id = chat["case_id"]
        self.deal = f"{BASE}/cases/{self.case_id}/deal"

    def send(self, body=None, *, browser=None):
        return (browser or self.guest).send("chat", self.chat, body, self.token)

    @staticmethod
    def transition(source, target):
        return dict(event_id=str(uuid4()), to=target, expected_revision=source["revision"],
                    expected_case_revision=source["case_revision"])

    def say(self, text, *facts):
        self.model.reset_mock()
        self.model.return_value = proposal(*facts)
        result = self.send(command("message", text=text))
        self.assertEqual(result["mode"], "auto", result)
        self.assertTrue(self.model.called)
        return result

    def correct(self, old, text, *facts):
        # Keep the correction in flight while another tab sees the old quote.
        seen, release = Event(), Event()

        def blocked(*args, **kwargs):
            seen.set()
            if not release.wait(10):
                raise AssertionError("correction not released")
            return proposal(*facts)

        initial = self.admin.send("lead", self.deal)
        review = self.transition(initial, "review")
        self.model.reset_mock()
        self.model.side_effect = blocked
        event = command("message", text=text)
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.send, event, browser=self.peer)
            try:
                self.assertTrue(seen.wait(5))
                interim = self.send()
                self.assertTrue(interim["interpreting"])
                self.assertIsNone(interim["offer"])
                for action in (accept(old), command("message", text="Ещё одно изменение")):
                    with self.assertRaisesRegex(RuntimeError, "chat: HTTP 409"):
                        self.send(action)
                with self.assertRaisesRegex(RuntimeError, "deal: HTTP 409"):
                    self.admin.send("deal", self.deal, review)
            finally:
                release.set()
            updated = result.result()
        self.model.side_effect = None
        self.assertEqual(updated["mode"], "auto", updated)
        calls = self.model.call_count
        self.assertTrue(self.send(event)["duplicate"])
        self.assertEqual(self.model.call_count, calls)
        fresh = updated["offer"]
        self.assertNotEqual(old["id"], fresh["id"])
        self.assertEqual(self.send()["offer"], fresh)
        with self.assertRaisesRegex(RuntimeError, "chat: HTTP 409"):
            self.send(accept(old))
        with self.assertRaisesRegex(RuntimeError, "deal: HTTP 409"):
            self.admin.send("deal", self.deal, review)
        self.assertFalse(Operation.objects.exists())
        self.assertFalse(CaseEvent.objects.filter(kind="consent").exists())
        self.assertNotIn("contact", self.send()["fields"])
        return fresh

    def manual_confirmation(self, fresh):
        url = f"{BASE}/cases/{self.case_id}/confirmation"
        before = self.send()
        deal = self.admin.send("deal", self.deal)
        snapshot = self.admin.send("confirmation", url)
        self.assertTrue(snapshot["submitted"])
        self.assertTrue(snapshot["simulation"])
        self.assertEqual(snapshot["offer_id"], fresh["id"])
        self.assertEqual(snapshot["operations"], [])
        approval = command("confirm", offer_id=fresh["id"], reference="DEMO-33",
                           reason="Сверено с учебным журналом",
                           expected_case_revision=snapshot["case_revision"],
                           expected_deal_revision=snapshot["deal_revision"])
        for payload in (None, approval):
            with self.assertRaisesRegex(RuntimeError, "mixed: HTTP 403"):
                self.admin.send("mixed", url, payload, token=self.token)
            with self.assertRaisesRegex(RuntimeError, "employee: HTTP 403"):
                self.employee.send("employee", url, payload)
        for key in ("expected_case_revision", "expected_deal_revision"):
            with self.assertRaisesRegex(RuntimeError, "stale: HTTP 409"):
                self.admin.send("stale", url, approval | {key: approval[key] - 1})
        self.assertEqual(self.admin.send("confirmation", url), snapshot)
        accepted = self.admin.send("confirm", url, approval)
        self.assertFalse(accepted["duplicate"])
        self.assertEqual(self.admin.send("retry", url, approval), accepted | {"duplicate": True})
        manual = Operation.objects.get(kind="manual_confirm")
        expected = dict(id=str(manual.pk), offer_id=fresh["id"], kind="manual_confirm", state="succeeded")
        self.assertEqual(accepted["operation_id"], expected["id"])
        self.assertEqual(accepted["operations"], [expected])
        self.assertEqual(self.admin.send("confirmation", url)["operations"], [expected])
        self.assertEqual(manual.receipt, "fixture:DEMO-33")
        self.assertEqual(Audit.objects.get(topic="confirmation.confirm").payload["reason"], approval["reason"])
        self.assertEqual(self.admin.send("deal", self.deal), deal)
        self.assertEqual(self.send(), before)

    def finish(self, fresh, fields, subject):
        self.assertEqual(self.send()["fields"], fields)
        lead = self.admin.send("lead", self.deal)
        review = self.admin.send("review", self.deal, self.transition(lead, "review"))
        self.assertFalse(review["submission_verified"])
        premature = self.transition(review, "processed")
        with self.assertRaisesRegex(RuntimeError, "deal: HTTP 409"):
            self.admin.send("deal", self.deal, premature)

        event = accept(fresh)
        start = Barrier(2)

        def confirm(browser):
            start.wait(timeout=5)
            return self.send(event, browser=browser)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(confirm, [self.guest, self.peer]))
        accepted, replay = sorted(responses, key=lambda r: r.get("duplicate", False))
        self.assertTrue(replay["duplicate"])
        self.assertEqual(accepted["stage"], "requested")
        self.assertIn(f"Подтверждения {subject} пока нет", accepted["reply"])
        self.manual_confirmation(fresh)
        with self.assertRaisesRegex(RuntimeError, "chat: HTTP 409"):
            self.send(accept(fresh))
        with self.assertRaisesRegex(RuntimeError, "deal: HTTP 409"):
            self.admin.send("deal", self.deal, premature)
        self.model.reset_mock()
        self.send(command("handoff"))
        self.employee.send("take", self.chat, command("take"))
        self.assertNotIn("reply", self.send(command("message", text="Кто проверит заявку?")))
        self.employee.send("reply", self.chat, command("reply", text="Я проверю вашу заявку."))
        before = self.send()
        self.assertEqual(before["messages"][-1]["author"], "employee")
        self.assertEqual(before["fields"], fields | event["fields"])
        current = self.employee.send("review", self.deal)
        self.assertTrue(current["submission_verified"])
        decision = self.transition(current, "processed")
        closed = self.employee.send("process", self.deal, decision)
        self.assertEqual(closed["kind"], "completed")
        self.assertTrue(self.employee.send("repeat", self.deal, decision)["duplicate"])
        self.assertEqual(self.send(), before)
        self.model.assert_not_called()

        case = Case.objects.get()
        self.assertEqual((str(case.pk), case.stage, case.assignee.role), (self.case_id, "requested", "employee"))
        consent = CaseEvent.objects.get(kind="consent")
        self.assertEqual(Operation.objects.count(), 2)
        operation = Operation.objects.get(kind="request")
        self.assertEqual((operation.kind, operation.state, operation.receipt), ("request", "succeeded", self.case_id))
        self.assertEqual(str(operation.pk), accepted["operation"])
        self.assertEqual(consent.payload, {"offer_id": fresh["id"]})
        self.assertEqual(str(operation.offer_id), fresh["id"])
        self.assertEqual(operation.offer.evidence["source"], "fixture")
        self.assertEqual(operation.offer.evidence["calculation"], fresh["calculation"])
        self.assertEqual(DealTransition.objects.get(target="processed").evidence,
                         {"type": "submitted", "record": str(operation.pk), "event": str(consent.pk)})
        self.assertEqual([row["target"] for row in closed["history"]], ["processed", "review"])
        detail = self.employee.send("detail", self.chat)
        self.assertEqual(len(detail["offer_history"]), 2)
        card = self.employee.send("customer", BASE + "/customers/" + detail["customer"])
        self.assertEqual([(c["case_id"], c["deal_stage"]) for c in card["cases"]], [(self.case_id, "processed")])

    def test_hotel_move_dates_and_choose_category(self):
        self.start("hotel")
        self.say("Два взрослых, без детей, один номер", ("adults", "2", "Два взрослых"),
                 ("children_ages", "none", "без детей"), ("rooms", "1", "один номер"))
        old = self.say("С 2027-03-05 по 2027-03-07", ("check_in", "2027-03-05", "2027-03-05"),
                       ("check_out", "2027-03-07", "2027-03-07"))["offer"]
        fresh = self.correct(old, "Нужен Twin с 2027-03-10 по 2027-03-13", ("category", "Twin", "Twin"),
                             ("check_in", "2027-03-10", "2027-03-10"), ("check_out", "2027-03-13", "2027-03-13"))
        self.assertEqual((old["total"], fresh["total"], fresh["currency"]), ("10000.00", "15000.00", "KGS"))
        fields = dict(rooms=1, adults=2, children_ages="none", category="Twin",
                      check_in="2027-03-10", check_out="2027-03-13")
        self.assertEqual({k: fresh["calculation"][k] for k in fields}, fields)
        self.finish(fresh, fields, "бронирования")

    def test_sport_switch_from_class_to_membership_and_change_party(self):
        self.start("sport")
        self.say("На занятие по йоге вдвоём", ("service", "yoga", "йоге"),
                 ("kind", "class", "занятие"), ("participants", "2", "вдвоём"))
        old = self.say("slot-1", ("session_id", "slot-1", "slot-1"))["offer"]
        self.assertEqual(old["calculation"]["session"], "slot-1")
        fresh = self.correct(old, "Лучше абонемент, нас трое", ("kind", "membership", "абонемент"),
                             ("participants", "3", "нас трое"))
        self.assertEqual((old["total"], fresh["total"], fresh["currency"]), ("1000.00", "9000.00", "KGS"))
        self.assertEqual(fresh["rate_id"], "yoga-membership")
        self.assertIsNone(fresh["calculation"]["session"])
        self.assertEqual(fresh["calculation"]["quantity"], 3)
        self.finish(fresh, dict(service="yoga", kind="membership", participants=3), "записи")
