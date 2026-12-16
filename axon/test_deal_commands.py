"""3.1.1–3.1.2, 3.2.3. Staff-only deal commands on a synthetic published profile."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings

from .models import (Audit, Case, CaseEvent, Channel, ChannelThread, DealTransition,
                     Membership, Message, Operation, Organization, Outbox)
from .test_api import BASE, HOTEL, Lab, command, post
from .workflow import Pending


def pipeline():
    def edge(source, target, roles=("admin",)):
        return {"from": source, "to": target, "roles": list(roles), "fields": [],
                "evidence": "submitted" if target == "done" else "none",
                "reason_required": "lost" in (source, target)}

    return {
        "initial": "lead",
        "stages": [
            {"id": "lead", "title": "Новая", "kind": "open"},
            {"id": "review", "title": "Проверка", "kind": "open"},
            {"id": "done", "title": "Обработана", "kind": "completed"},
            {"id": "lost", "title": "Отказ", "kind": "lost"},
        ],
        "transitions": [edge("lead", "review", ("admin", "employee")), edge("lead", "lost"),
                        edge("review", "done"), edge("review", "lost"), edge("lost", "lead")],
    }


def move(target="review", **kwargs):
    return {"event_id": str(uuid4()), "to": target, "expected_revision": 0,
            "expected_case_revision": 0, **kwargs}


def deal_url(case_id):
    return f"{BASE}/cases/{case_id}/deal"


class DealLab(Lab):
    def setUp(self):
        super().setUp()
        config = self.admin.get(HOTEL).json()["config"]
        self.configure({**config, "pipeline": pipeline()})
        self.open()
        self.case = Case.objects.get(conversation_id=self.path.rsplit("/", 1)[1])
        self.url = deal_url(self.case.pk)

    def change(self, data, *, client=None, url=None, status=200):
        response = post(client or self.admin, url or self.url, data)
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def counts(self, expected):
        self.assertEqual(DealTransition.objects.count(), expected)
        self.assertEqual(Audit.objects.filter(topic="deal.transition").count(), expected)
        self.assertEqual(Outbox.objects.filter(topic="deal.changed").count(), expected)


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class DealCommands(DealLab, TestCase):
    def test_chat_memory_and_deals_are_independent_with_two_cases(self):
        first = str(self.case.pk)
        second = self.send(command("new_case"))["case_id"]
        other = deal_url(second)
        initial = self.admin.get(self.url).json()
        self.assertEqual((initial["stage"], initial["revision"], initial["case_revision"]), ("lead", 0, 0))
        self.assertEqual(initial["history"], [])
        self.assertEqual({option["to"] for option in initial["available"]}, {"review", "lost"})
        before = self.guest.get(self.path, {"case_id": first}).json()
        updated = self.change(move())
        self.assertEqual((updated["stage"], updated["revision"], updated["case_revision"]), ("review", 1, 0))
        self.assertEqual(self.guest.get(self.path, {"case_id": first}).json(), before)
        self.assertFalse(CaseEvent.objects.exists())
        self.assertFalse(Message.objects.exists())
        self.assertFalse(Operation.objects.exists())
        self.assertEqual(self.admin.get(other).json()["stage"], "lead")
        self.assertEqual(self.admin.get(other).json()["history"], [])
        reason = "Внутренняя заметка второй заявки"
        self.change(move("lost", reason=reason), url=other)
        self.assertNotContains(self.admin.get(self.url), reason)
        self.assertNotContains(self.guest.get(self.path), reason)
        self.assertNotContains(self.guest.get(self.path, {"case_id": second}), reason)
        self.send(command("handoff", case_id=first))
        self.send(command("take", case_id=second), client=self.admin)
        for url, stage in ((self.url, "review"), (other, "lost")):
            deal = self.admin.get(url).json()
            self.assertEqual((deal["stage"], deal["revision"], deal["case_revision"]), (stage, 1, 2))
            self.assertEqual(len(deal["history"]), 1)
        self.counts(2)

    def test_access_is_checked_before_replaying_a_receipt(self):
        staff, employee = self.employee("operator")
        outsider, _ = self.employee("other")
        self.send(command("handoff"))
        self.assertEqual(staff.get(self.url).status_code, 404)
        self.change(move(expected_case_revision=1), client=staff, status=404)
        self.send(command("take"), client=staff)
        request = move(expected_case_revision=2)
        detail = staff.get(self.url).json()
        self.assertEqual([option["to"] for option in detail["available"]], ["review"])
        self.change(move("lost", reason="Закрытие", expected_case_revision=2), client=staff, status=403)
        self.change(request, client=staff)
        self.assertEqual(DealTransition.objects.get().actor, employee)
        self.change(request, client=outsider, status=404)
        self.change(request, client=self.admin, status=409)
        self.assertTrue(self.change(request, client=staff)["duplicate"])
        Membership.objects.filter(pk=employee.pk).update(enabled=False)
        self.change(request, client=staff, status=403)
        self.counts(1)

    def test_queue_does_not_disclose_deal_stage_by_view_or_filter(self):
        staff, _ = self.employee("operator")
        case_id = str(self.case.pk)
        card = f"{BASE}/customers/{self.case.conversation.customer_id}"
        cases = BASE + "/cases"
        self.change(move())
        self.send(command("handoff"))
        queue = staff.get(cases).json()["cases"]
        self.assertEqual([(item["id"], item["deal_stage"]) for item in queue], [(case_id, None)])
        self.assertEqual(staff.get(cases, {"deal_stage": "review"}).json()["cases"], [])
        self.assertEqual(staff.get(card).status_code, 404)
        self.send(command("take"), client=staff)
        for client in (self.admin, staff):
            rows = client.get(cases, {"deal_stage": "review"}).json()["cases"]
            self.assertEqual([(item["id"], item["deal_stage"]) for item in rows], [(case_id, "review")])
            self.assertEqual(client.get(card).json()["cases"][0]["deal_stage"], "review")
            self.assertEqual(client.get(cases, {"deal_stage": "lead"}).json()["cases"], [])

    def test_preexisting_conversation_stays_disabled_after_publication(self):
        original = Case.objects.exclude(pk=self.case.pk).get()
        path = deal_url(original.pk)
        self.assertFalse(self.admin.get(path).json()["enabled"])
        self.change(move(), url=path, status=409)
        cases = self.admin.get(BASE + "/cases", {"deal_stage": "lead"}).json()["cases"]
        self.assertEqual([row["id"] for row in cases], [str(self.case.pk)])
        self.counts(0)

    def test_guest_token_and_other_organization_cannot_read_or_write(self):
        self.assertEqual(self.guest.get(self.url).status_code, 403)
        self.change(move(), client=self.guest, status=403)
        mixed = Client(**self.guest.defaults)
        mixed.cookies.update(self.admin.cookies)
        self.assertEqual(mixed.get(self.url).status_code, 403)
        self.change(move(), client=mixed, status=403)
        other = Organization.objects.create(slug="other", name="Other")
        Membership.objects.create(tenant=other, user=self.actor.user, role="admin")
        path = self.url.replace("/lab/", "/other/")
        self.assertEqual(self.admin.get(path).status_code, 404)
        self.change(move(), url=path, status=404)
        self.counts(0)

    def test_retry_after_further_moves_and_collisions_across_case_and_chat(self):
        split = command("new_case")
        other = deal_url(self.send(split)["case_id"])
        first = move()
        self.change(move(event_id=split["event_id"]), status=409)
        self.change(first)
        self.change(first, url=other, status=409)
        self.change({**first, "to": "lost", "reason": "Подмена"}, status=409)
        self.send({**split, "event_id": first["event_id"]}, 409)
        self.change(move("lost", expected_revision=1, reason="Вопрос снят"))
        replay = self.change(first)
        self.assertTrue(replay["duplicate"])
        self.assertEqual((replay["revision"], replay["applied_revision"]), (2, 1))
        detail = self.admin.get(self.url).json()
        self.assertEqual((detail["stage"], detail["revision"]), ("lost", 2))
        self.assertEqual(len(detail["history"]), 2)
        self.assertEqual(self.admin.get(other).json()["history"], [])
        self.assertEqual(DealTransition.objects.get(revision=1).case, self.case)
        key = f"{self.case.conversation_id}/{first['event_id']}"
        receipt = Outbox.objects.get(topic="deal.changed", event_key=key)
        self.assertEqual(receipt.conversation_id, self.case.conversation_id)
        self.counts(2)

    def test_wrong_case_or_deal_version_does_not_consume_the_event(self):
        first = move()
        self.send(command("handoff"))
        self.change(first, status=409)
        self.counts(0)
        self.change({**first, "expected_case_revision": 1})
        lost = move("lost", reason="Другая заявка", expected_case_revision=1)
        self.change(lost, status=409)
        self.counts(1)
        self.change({**lost, "expected_revision": 1})
        self.counts(2)

    def test_reopen_returns_to_same_stage_but_invalidates_the_old_command(self):
        earlier = move()
        self.change(move("lost", reason="Клиент отказался"))
        result = self.change(move("lead", expected_revision=1, reason="Клиент вернулся"))
        self.assertEqual((result["stage"], result["revision"]), ("lead", 2))
        self.change(earlier, status=409)
        self.change({**earlier, "expected_revision": 2})
        self.assertEqual(list(DealTransition.objects.order_by("revision").values_list("source", "target")),
                         [("lead", "lost"), ("lost", "lead"), ("lead", "review")])
        self.counts(3)

    def test_new_version_changes_only_new_conversations(self):
        config = self.admin.get(HOTEL).json()["config"]
        graph = config["pipeline"]
        graph["stages"][1]["id"] = "verify"
        for edge in graph["transitions"]:
            for key in ("from", "to"):
                if edge[key] == "review":
                    edge[key] = "verify"
        for data in (dict(action="save", revision=4, config=config), dict(action="publish", revision=5)):
            response = post(self.admin, HOTEL, data)
            self.assertEqual(response.status_code, 200, response.content)
        sibling = deal_url(self.send(command("new_case"))["case_id"])
        for url in (self.url, sibling):
            self.assertEqual(self.change(move(), url=url)["stage"], "review")
        self.open()
        fresh = deal_url(self.guest.get(self.path).json()["case_id"])
        self.assertEqual(self.change(move("verify"), url=fresh)["stage"], "verify")
        self.counts(3)

    def test_versions_are_required_integers_and_client_cannot_assert_authority(self):
        request = move()
        for key in ("expected_revision", "expected_case_revision"):
            self.change({k: v for k, v in request.items() if k != key}, status=400)
            for value in (False, 0.0, "0", None):
                with self.subTest(key=key, value=value):
                    self.change({**request, key: value}, status=400)
        for key in ("actor", "case_id", "source", "evidence", "roles"):
            self.change({**request, key: "forged"}, status=400)
        self.counts(0)
        self.change(request)
        self.counts(1)

    def test_outbox_failure_rolls_back_transition_and_audit(self):
        request = move()
        with patch.object(Outbox.objects, "create", side_effect=ValueError("receipt unavailable")):
            self.change(request, status=400)
        self.counts(0)
        self.assertEqual(self.admin.get(self.url).json()["revision"], 0)
        self.assertEqual(self.change(request)["revision"], 1)
        self.counts(1)

    def test_interrupted_input_still_owns_event_after_handoff(self):
        event = command("message", text="Вопрос о поездке")
        with patch.object(Pending, "resolve", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.send(event)
        self.change(move(), status=409)
        self.send(command("handoff"))
        self.change(move(event_id=event["event_id"], expected_case_revision=1), status=409)
        self.counts(0)
        self.change(move(expected_case_revision=1))
        self.counts(1)

    def test_closed_channel_still_allows_internal_work_without_reopening(self):
        chat = self.case.conversation
        channel = Channel.objects.create(tenant=self.org, account="100", provider="telegram",
                                         profile=chat.version.profile)
        thread = ChannelThread.objects.create(tenant=self.org, conversation=chat, channel=channel, sender="guest")
        reply = self.send(command("close", expected_seq=0), client=self.admin)
        self.assertTrue(reply["closed_at"])
        chat.refresh_from_db()
        epoch = chat.epoch
        sent = list(Message.objects.values_list("id", flat=True))
        self.change(move())
        thread.refresh_from_db()
        chat.refresh_from_db()
        self.assertTrue(thread.closed_at)
        self.assertEqual(chat.epoch, epoch)
        self.assertEqual(list(Message.objects.values_list("id", flat=True)), sent)
        self.counts(1)


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class DealRaces(DealLab, TransactionTestCase):
    def race(self, *jobs):
        barrier = Barrier(len(jobs))

        def submit(job):
            try:
                client = Client()
                client.cookies.update(self.admin.cookies)
                barrier.wait(timeout=15)
                response = post(client, *job)
                return response.status_code, response.json()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(jobs)) as workers:
            return list(workers.map(submit, jobs))

    def test_same_request_concurrently_writes_one_receipt(self):
        request = move()
        results = self.race((self.url, request), (self.url, request))
        self.assertEqual([status for status, _ in results], [200, 200])
        self.assertEqual(sum(bool(body.get("duplicate")) for _, body in results), 1)
        self.counts(1)

    def test_two_commands_based_on_same_version_cannot_both_commit(self):
        results = self.race((self.url, move()), (self.url, move("lost", reason="Нет ответа")))
        self.assertCountEqual([status for status, _ in results], [200, 409])
        winner = next(body for status, body in results if status == 200)
        transition = DealTransition.objects.get()
        self.assertEqual((transition.target, transition.revision), (winner["stage"], 1))
        self.counts(1)

    def test_one_event_cannot_be_committed_on_siblings(self):
        other = deal_url(self.send(command("new_case"))["case_id"])
        request = move()
        results = self.race((self.url, request), (other, request))
        self.assertCountEqual([status for status, _ in results], [200, 409])
        self.counts(1)

    def test_distinct_events_can_advance_both_siblings(self):
        other = deal_url(self.send(command("new_case"))["case_id"])
        results = self.race((self.url, move()), (other, move()))
        self.assertEqual([status for status, _ in results], [200, 200])
        self.assertEqual(DealTransition.objects.filter(revision=1).values("case").distinct().count(), 2)
        self.counts(2)
