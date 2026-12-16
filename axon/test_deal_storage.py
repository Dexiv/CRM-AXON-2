"""3.1.1, 3.1.2 and 3.2.3. Review signals and the PostgreSQL journal."""
from uuid import uuid4

from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, override_settings

from .models import DealTransition, Membership, Organization
from .test_api import BASE, HOTEL, accept, command, post
from .test_deal_commands import DealLab, move


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=False)
class ReviewTests(DealLab, TestCase):
    def test_preview_and_live_deal_share_rules_without_persisting_simulated_receipts(self):
        body = dict(action="test_pipeline", revision=4, stage="review", role="admin",
                    fields={"rooms": 1}, submitted=False, unresolved=False)
        live = self.change(move())
        snapshot = self.admin.get(HOTEL).json()
        simulated = post(self.admin, HOTEL, body).json()
        self.assertTrue(simulated["simulation"])
        for key in ("available", "unavailable"):
            self.assertEqual(simulated[key], live[key])
        hypothetical = post(self.admin, HOTEL, dict(body, submitted=True)).json()
        self.assertEqual({opt["to"] for opt in hypothetical["available"]}, {"done", "lost"})
        self.change(move("done", expected_revision=1), status=409)
        self.assertEqual(self.admin.get(HOTEL).json(), snapshot)
        self.counts(1)

    def test_preview_rejects_private_data_bad_versions_and_non_admin_access(self):
        body = dict(action="test_pipeline", revision=4, stage="lead", role="employee",
                    fields={}, submitted=False, unresolved=False)
        employee, _ = self.employee("operator")
        self.assertEqual(post(employee, HOTEL, body).status_code, 403)
        self.assertEqual(post(self.admin, HOTEL, dict(body, revision=3)).status_code, 409)
        for patch in ({"fields": {"contact": "lab@example.invalid"}}, {"submitted": 1},
                      {"fields": {"rooms": False}}, {"role": "guest"}, {"stage": "absent"},
                      {"action_key": "injected"}):
            self.assertEqual(post(self.admin, HOTEL, body | patch).status_code, 400)
        self.counts(0)

    def review(self, expected):
        detail = self.admin.get(self.url).json()
        self.assertEqual(detail["review_required"], "submission_after_loss" if expected else None)
        rows = self.admin.get(BASE + "/cases?deal_review=1&profile=hotel&version=2").json()["cases"]
        self.assertEqual([row["id"] for row in rows], [str(self.case.pk)] if expected else [])
        card = self.admin.get(f"{BASE}/customers/{self.case.conversation.customer_id}").json()
        self.assertIs(card["cases"][0]["deal_review"], expected)
        return detail

    def test_late_acceptance_flags_only_the_latest_loss_without_automatically_reopening(self):
        self.change(move("lost", reason="Не было ответа"))
        self.review(False)
        offer = self.issue()
        self.review(False)
        accepted = self.send(accept(offer))
        status = self.review(True)
        self.assertTrue(status["submission_verified"])
        self.assertEqual((status["stage"], status["revision"]), ("lost", 1))
        self.change(move("lead", reason="Клиент вернулся", expected_revision=1,
                         expected_case_revision=accepted["revision"]))
        self.review(False)
        self.change(move("lost", reason="Отказ после согласования", expected_revision=2,
                         expected_case_revision=accepted["revision"]))
        self.send(command("handoff"))
        self.review(False)
        self.counts(3)

    def test_review_filter_does_not_disclose_queue_or_sibling(self):
        self.change(move("lost", reason="Ожидание завершено"))
        self.send(accept(self.issue()))
        self.send(command("new_case"))
        self.send(command("handoff", case_id=str(self.case.pk)))
        staff, _ = self.employee("queue")
        for flag in ("1", "0"):
            self.assertEqual(staff.get(BASE + "/cases?deal_review=" + flag).json()["cases"], [])
        self.assertTrue(all(row["deal_review"] is None for row in staff.get(BASE + "/cases").json()["cases"]))
        self.send(command("take", case_id=str(self.case.pk)), client=staff)
        rows = staff.get(BASE + "/cases?deal_review=1").json()["cases"]
        self.assertEqual([row["id"] for row in rows], [str(self.case.pk)])
        self.assertEqual((rows[0]["profile"], rows[0]["version"]), ("hotel", 2))

    def test_ambiguous_filter_or_mixed_credentials_are_rejected(self):
        mixed = Client(**self.guest.defaults)
        mixed.cookies.update(self.admin.cookies)
        for url in (BASE + "/cases", f"{BASE}/customers/{self.case.conversation.customer_id}"):
            self.assertEqual(mixed.get(url).status_code, 403)
        for query in ("deal_review=2", "version=1", "deal_stage=lead&deal_stage=lost", "profile=hotel&version=0"):
            self.assertEqual(self.admin.get(BASE + "/cases?" + query).status_code, 400)

    def test_command_reason_and_history_cursor(self):
        for reason in ("   ", [], "a" * 501, None):
            self.change(move("lost", reason=reason), status=400)
        self.change(move("lost"), status=400)
        self.change(move("lost", reason="Причина"))
        self.change(move("lead", expected_revision=1, reason="Новый запрос"))
        result = self.admin.get(self.url + "?before=2").json()
        self.assertEqual(result["stage"], "lead")
        self.assertEqual([row["revision"] for row in result["history"]], [1])
        for query in ("before=-1", "before=2&before=1", "after=2"):
            self.assertEqual(self.admin.get(self.url + "?" + query).status_code, 400)

    def test_database_rejects_cross_tenant_actor_illegal_edges_gaps_and_modifications(self):
        other = Organization.objects.create(name="Other", slug="other")
        foreign = Membership.objects.create(tenant=other, role="admin", user=self.actor.user)
        values = dict(tenant=self.org, case=self.case, actor=self.actor, event_id=uuid4(),
                      source="lead", target="review", target_kind="open", revision=1, case_revision=0)
        for patch in ({"actor": foreign}, {"tenant": other, "actor": foreign},
                      {"target_kind": "lost"}, {"target": "done", "target_kind": "completed"},
                      {"revision": 2}, {"case_revision": 1}):
            with self.subTest(patch=patch), self.assertRaises(IntegrityError), transaction.atomic():
                DealTransition.objects.create(**(values | patch))
        self.change(move())
        with self.assertRaises(IntegrityError), transaction.atomic():
            DealTransition.objects.all().update(reason="Замена")
        with self.assertRaises(IntegrityError), transaction.atomic():
            DealTransition.objects.all().delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            DealTransition.objects.create(**(values | {"revision": 2}))
        self.counts(1)


class DowngradeTests(DealLab, TransactionTestCase):
    def test_rollback_cannot_drop_a_live_deal_journal(self):
        self.change(move())
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        try:
            with self.assertRaisesMessage(DatabaseError, "Cannot downgrade with pipeline data"):
                MigrationExecutor(connection).migrate([("axon", "0010_case_scope")])
        finally:
            MigrationExecutor(connection).migrate(latest)
        self.assertEqual(self.admin.get(self.url).json()["stage"], "review")

