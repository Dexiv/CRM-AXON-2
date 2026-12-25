"""0.27. Check connection failures through guest, CRM and diagnostics endpoints."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tools.local import cluster, manage, WIN_BIN
    with cluster(WIN_BIN if os.name == "nt" and WIN_BIN.is_dir() else None) as owner:
        manage(owner, "test", "tests.crm27", "--noinput")
    sys.exit(0)

from django.test import TransactionTestCase, override_settings

from axon.core import openai_provider as api
from axon.models import Audit, Case, CaseEvent, Message, Offer, Operation
from axon.recovery import expire_one
from axon.test_api import BASE, Lab, command, post
from axon.test_opening27 import browser
from axon.test_prompt_flow import proposal
from axon.workflow import Pending


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class CRM27(Lab, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, AXON_MODEL_ORGS=str(self.org.pk),
                                     AXON_OPENAI_MODEL="synthetic", AXON_OPENAI_API_KEY="mock"))
        self.conn = self.enterContext(patch.object(api, "HTTPSConnection")).return_value
        reply = self.conn.getresponse.return_value
        reply.status = 200
        self.quote = "Приедут 2 взрослых"
        reply.read.return_value = json.dumps(proposal(("adults", "2", self.quote))).encode()
        self.event = command("message", text=self.quote)
        self.chat_id = self.path.rsplit("/", 1)[1]

    def report(self):
        return self.admin.get(BASE + "/diagnostics").json()

    def test_recovery_does_not_escalate_or_duplicate_a_turn(self):
        self.conn.connect.side_effect = [ConnectionRefusedError(), None, None]
        outcome = self.send(self.event)
        self.assertTrue(self.send(self.event)["duplicate"])
        self.assertEqual(outcome["mode"], "auto")
        self.assertEqual(Case.objects.get().fields, {"adults": 2})
        self.assertEqual(self.conn.request.call_count, 2)
        self.assertEqual(self.conn.connect.call_count, 3)
        self.assertEqual(Message.objects.filter(author="assistant").count(), 1)
        self.assertEqual(self.report()["handoff_causes"], {})
        usage = Audit.objects.get(topic="model.usage").payload
        self.assertEqual(len(usage["calls"]), 2)
        self.assertEqual([c["code"] for c in usage["checks"]].count("reconnect"), 1)

    def test_two_refusals_have_no_post_and_one_technical_handoff(self):
        self.conn.connect.side_effect = ConnectionRefusedError("private")
        self.assertEqual(self.send(self.event)["mode"], "waiting")
        self.assertTrue(self.send(self.event)["duplicate"])
        self.assertEqual(self.conn.connect.call_count, 2)
        self.conn.request.assert_not_called()
        self.assertEqual(self.report()["handoff_causes"], {"connect_failed": 1})
        self.assertEqual(self.report()["remote"]["calls"], 0)
        self.assertFalse(Audit.objects.filter(topic="model.usage").exists())
        self.assertEqual(CaseEvent.objects.filter(kind="handoff").count(), 1)
        self.assertEqual(Case.objects.get().fields, {})

    def test_late_success_after_takeover_and_new_message_is_discarded(self):
        original = Pending.resolve
        self.conn.connect.side_effect = [TimeoutError(), None, None]

        def late(pending):
            success = original(pending)
            self.assertEqual(success[1].patch, {"adults": 2})
            self.now.return_value += timedelta(seconds=61)
            self.assertTrue(expire_one("lab"))
            self.send(command("take"), client=self.admin)
            self.send(command("message", text="Исправление, нас будет трое."))
            return success

        with patch.object(Pending, "resolve", late):
            result = post(self.guest, self.path, self.event)
            self.assertIn(result.status_code, (200, 409))
        current = Case.objects.get()
        self.assertEqual(current.fields, {})
        self.assertEqual(current.conversation.mode, "human")
        self.assertEqual(Message.objects.filter(author="client").count(), 2)
        self.assertFalse(Message.objects.filter(author="assistant").exists())
        self.assertEqual(CaseEvent.objects.filter(kind="handoff").count(), 1)
        self.assertFalse(Offer.objects.exists())
        self.assertFalse(Operation.objects.exists())

    def test_login_rotates_the_cookie_and_cannot_reopen_a_guest_chat(self):
        # Lab freezes django.utils.timezone.now. Signers use the system clock.
        self.now.return_value = datetime.now(timezone.utc)
        guest = browser()
        data = {"profile": "sport", "opening_key": os.urandom(32).hex()}
        url = BASE + "/chats"
        opened = post(guest, url, data)
        self.assertEqual(opened.status_code, 200)
        before = Case.objects.count()
        user = self.actor.user
        password = os.urandom(24).hex()
        user.set_password(password)
        user.save()
        response = post(guest, "/api/login", dict(username=user.username, password=password))
        self.assertEqual(response.status_code, 200)
        guest.defaults["HTTP_X_CSRFTOKEN"] = response.json()["csrf"]
        self.assertEqual(post(guest, url, data).status_code, 403)
        self.assertEqual(Case.objects.count(), before)
