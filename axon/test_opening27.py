"""3.1.1, 3.1.5, 3.2.3, 3.3.2 — retry a web opening after a lost response."""
from concurrent.futures import ThreadPoolExecutor
from secrets import token_hex
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connections, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings

from . import studio
from .models import Case, Conversation, Customer, Membership, Organization
from .test_api import BASE, command, post

PATH = BASE + "/chats"


def browser():
    client = Client(enforce_csrf_checks=True)
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/csrf").json()["csrf"]
    return client


class OpeningLab:
    @transaction.atomic
    def setup_business(self, slug):
        org = Organization.objects.create(name=slug, slug=slug)
        admin = Membership.objects.create(tenant=org, user=get_user_model().objects.create_user(slug), role="admin")
        for code in ("hotel", "sport"):
            studio.change(org, admin, code, {"action": "create", "revision": 0, "template": code})
            studio.change(org, admin, code, {"action": "publish", "revision": 1})
        return org, admin

    def setUp(self):
        self.org, self.admin = self.setup_business("lab")
        self.browser = browser()
        self.body = {"profile": "hotel", "opening_key": token_hex(32)}

    def counts(self, expected):
        for model in (Customer, Conversation, Case):
            self.assertEqual(model.objects.count(), expected, model)


@override_settings(AXON_FIXTURES=True)
class OpeningTests(OpeningLab, TestCase):
    def test_retry_after_publication_and_second_case(self):
        first = post(self.browser, PATH, self.body).json()
        studio.change(self.org, self.admin, "hotel", {"action": "publish", "revision": 2})
        guest = Client(HTTP_X_CHAT_TOKEN=first["token"])
        path = PATH + "/" + first["id"]
        self.assertEqual(post(guest, path, command("new_case")).status_code, 200)
        self.assertEqual(post(self.browser, PATH, self.body).json(), dict(first, duplicate=True))
        self.assertEqual(Case.objects.count(), 2)
        self.assertEqual(Customer.objects.count(), 1)
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(post(self.browser, PATH, dict(self.body, opening_key=token_hex(32))).json()["version"], 2)

    def test_binding_conflict_denial_and_token_scope(self):
        first = post(self.browser, PATH, self.body).json()
        path = PATH + "/" + first["id"]
        self.assertEqual(self.browser.get(path).status_code, 403)
        self.assertEqual(Client(HTTP_X_CHAT_TOKEN=self.body["opening_key"]).get(path).status_code, 403)
        other = browser()
        changed = dict(self.body, profile="sport")
        for body in (self.body, changed):
            denied = post(other, PATH, body)
            self.assertEqual((denied.status_code, denied.json()), (403, {"error": "denied"}))
        conflict = post(self.browser, PATH, changed)
        self.assertEqual((conflict.status_code, conflict.json()), (409, {"error": "event_collision"}))
        self.counts(1)
        self.setup_business("other")
        second = post(other, "/api/other/chats", changed).json()
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(post(other, "/api/other/chats", changed).json(), dict(second, duplicate=True))
        self.assertEqual(Client(HTTP_X_CHAT_TOKEN=second["token"]).get(path).status_code, 403)
        self.counts(2)

    def test_token_never_renews(self):
        first = post(self.browser, PATH, self.body).json()
        created = Conversation.objects.get().created_at.timestamp()
        with patch("django.core.signing.time.time", return_value=created + 86000):
            self.assertEqual(post(self.browser, PATH, self.body).json()["token"], first["token"])
        with patch("django.core.signing.time.time", return_value=created + 86401):
            self.assertEqual(post(self.browser, PATH, self.body).status_code, 403)
            self.assertEqual(post(self.browser, PATH, dict(self.body, profile="sport")).status_code, 403)
            guest = Client(HTTP_X_CHAT_TOKEN=first["token"])
            self.assertEqual(guest.get(PATH + "/" + first["id"]).status_code, 403)
        self.counts(1)

    def test_rotated_signing_key_cannot_reissue_a_guest_session(self):
        self.assertEqual(post(self.browser, PATH, self.body).status_code, 200)
        with override_settings(SECRET_KEY=token_hex(32)):
            self.assertEqual(post(self.browser, PATH, self.body).status_code, 403)
        self.counts(1)

    def test_strict_input_csrf_and_legacy(self):
        for key in (None, [], 1, str(uuid4()), "A" * 64, "0" * 63, "0" * 65, "g" * 64):
            self.assertEqual(post(self.browser, PATH, dict(self.body, opening_key=key)).status_code, 400)
        self.assertEqual(post(Client(enforce_csrf_checks=True), PATH, self.body).status_code, 403)
        self.assertEqual(post(self.browser, PATH, dict(self.body, event_id="example")).status_code, 400)
        self.counts(0)
        for _ in range(2):
            result = post(self.browser, PATH, {"profile": "hotel"}).json()
            self.assertNotIn("duplicate", result)
        self.counts(2)

    def test_failure_rolls_back_all_rows(self):
        with patch("axon.opening.workflow.status", side_effect=ValueError):
            self.assertEqual(post(self.browser, PATH, self.body).status_code, 400)
        self.counts(0)
        self.assertEqual(post(self.browser, PATH, self.body).status_code, 200)
        self.counts(1)

    def test_binding_is_hashed_unique_complete_and_immutable(self):
        result = post(self.browser, PATH, self.body)
        chat = Conversation.objects.get()
        self.assertNotIn(self.body["opening_key"], result.content.decode())
        self.assertNotEqual(chat.opening_digest, self.body["opening_key"])
        self.assertNotIn(self.browser.cookies[settings.CSRF_COOKIE_NAME].value, chat.opening_browser)
        for digest in (None, chat.opening_digest):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Conversation.objects.create(tenant=self.org, customer=chat.customer, version=chat.version,
                                            opening_digest=digest, opening_browser=token_hex(32))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Conversation.objects.filter(pk=chat.pk).update(opening_browser=token_hex(32))
        self.counts(1)


@override_settings(AXON_FIXTURES=True)
class OpeningRaces(OpeningLab, TransactionTestCase):
    def race(self, profiles):
        barrier = Barrier(len(profiles))

        def send(code):
            try:
                client = Client(enforce_csrf_checks=True, **self.browser.defaults)
                client.cookies.update(self.browser.cookies)
                barrier.wait(timeout=10)
                return post(client, PATH, dict(self.body, profile=code))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(profiles)) as pool:
            results = list(pool.map(send, profiles))
        self.counts(1)
        return results

    def test_simultaneous_retries(self):
        results = self.race(["hotel"] * 4)
        self.assertEqual([r.status_code for r in results], [200] * 4)
        self.assertEqual(len({r.json()["token"] for r in results}), 1)
        self.assertEqual(sum(r.json().get("duplicate", False) for r in results), 3)

    def test_simultaneous_profile_collision(self):
        results = self.race(["hotel", "sport"])
        self.assertCountEqual([r.status_code for r in results], [200, 409])
