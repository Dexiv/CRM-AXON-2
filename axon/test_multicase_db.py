"""3.1.1–3.1.2. Case identity, guest permissions and upgrades on disposable PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import DatabaseError, IntegrityError, connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, override_settings

from .extensions.sales_flow import load, values
from .models import (Audit, Case, CaseEvent, Conversation, Message, Offer, Operation,
                     Organization, Outbox)
from .registry import template
from .test_api import Lab, NOW, STAY, command, post


@override_settings(AXON_FIXTURES=True)
class CaseStorage(Lab, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.first = Case.objects.get()
        self.chat = self.first.conversation
        self.other = Conversation.objects.create(tenant=self.org, customer=self.chat.customer,
                                                 version=self.chat.version)

    def test_positive_local_number_and_immutable_binding_even_without_messages(self):
        self.assertEqual(self.first.number, 1)
        for number in (0, 1):
            with self.subTest(number=number), self.assertRaises(IntegrityError):
                Case.objects.create(tenant=self.org, conversation=self.chat, number=number)
        second = Case.objects.create(tenant=self.org, conversation=self.chat, number=2)
        for change in ({"number": 3}, {"conversation": self.other}):
            with self.subTest(change=change), self.assertRaises(IntegrityError):
                Case.objects.filter(pk=second.pk).update(**change)
        self.assertEqual(Case.objects.create(tenant=self.org, conversation=self.other).number, 1)

    def test_composite_conversation_fk_survives_removal_of_one_to_one(self):
        foreign = Organization.objects.create(slug="foreign", name="Other")
        with self.assertRaises(IntegrityError) as denied:
            Case.objects.create(tenant=foreign, conversation=self.chat, number=2)
        self.assertEqual(denied.exception.__cause__.diag.constraint_name, "scope_conversation_id")

    def test_message_requires_a_local_case_and_keeps_chat_wide_sequence_and_event(self):
        Case.objects.create(tenant=self.org, conversation=self.other, number=2)
        msg = dict(tenant=self.org, conversation=self.chat, author="client", body="Две поездки")
        first = Message.objects.create(**msg, seq=1, event_id="one")
        self.assertEqual(first.case_number, 1)
        with self.assertRaises(IntegrityError) as denied:
            Message.objects.create(**msg, case_number=2, seq=2, event_id="two")
        self.assertEqual(denied.exception.__cause__.diag.constraint_name, "axon_message_case_fk")
        Case.objects.create(tenant=self.org, conversation=self.chat, number=2)
        for seq, event in ((1, "two"), (2, "one")):
            with self.subTest(seq=seq, event=event), self.assertRaises(IntegrityError):
                Message.objects.create(**msg, case_number=2, seq=seq, event_id=event)
        Message.objects.create(**msg, case_number=2, seq=2, event_id="two")
        with self.assertRaises(IntegrityError):
            Message.objects.filter(pk=first.pk).update(case_number=2)

    def test_offer_cannot_be_used_by_a_sibling_case(self):
        self.issue()
        second = Case.objects.create(tenant=self.org, conversation=self.chat, number=2)
        with self.assertRaises(IntegrityError):
            Operation.objects.create(tenant=self.org, case=second, offer=Offer.objects.get(),
                                     kind="request", action_key="second")


@override_settings(AXON_FIXTURES=True)
class CaseAccess(Lab, TestCase):
    @override_settings(AXON_CASES_PER_CHAT=2)
    def test_retries_resolve_to_original_cases_even_at_limit(self):
        quote = command("quote", fields=STAY)
        first = self.send(quote)
        create = command("new_case")
        second = self.send(create)
        self.assertEqual(self.send(command("new_case"), 409)["error"], "case_limit")
        for request, original in ((quote, first), (create, second)):
            retry = self.send(request)
            self.assertTrue(retry["duplicate"])
            self.assertEqual(retry["case_id"], original["case_id"])
        self.assertEqual(self.send(quote | {"action": "new_case", "fields": {}}, 400)["error"],
                         "invalid_input")
        self.assertEqual(self.send(create | {"event_id": quote["event_id"]}, 409)["error"],
                         "event_collision")
        self.assertEqual((Case.objects.count(), Offer.objects.count()), (2, 1))

    def test_failed_receipt_rolls_back_new_case_and_audit(self):
        request = command("new_case")
        with patch.object(Outbox.objects, "create", side_effect=ValueError("receipt unavailable")):
            self.send(request, 400)
        self.assertFalse(Audit.objects.filter(payload__event=request["event_id"]).exists())
        self.assertEqual(Case.objects.count(), 1)
        self.assertEqual(self.send(request)["case_number"], 2)

    def test_staff_with_chat_access_cannot_create_on_behalf_of_the_guest(self):
        employee, _ = self.employee("manager")
        self.send(command("new_case"), 403, self.admin)
        self.send(command("handoff"))
        self.send(command("take"), client=employee)
        self.send(command("new_case"), 403, employee)
        self.assertEqual(Case.objects.count(), 1)
        self.assertFalse(Outbox.objects.filter(payload__action="new_case").exists())

    def test_guest_cannot_select_another_chat_or_reuse_its_token(self):
        previous, outsider = self.guest, Case.objects.get()
        self.open("sport")
        self.send(command("new_case"), 403, previous)
        second = self.send(command("new_case"))
        self.assertEqual(second["case_number"], 2)
        for client in (self.guest, self.admin):
            self.assertEqual(client.get(self.path, {"case_id": outsider.pk}).status_code, 404)
        self.send(command("quote", case_id=str(outsider.pk), fields={"participants": 3}), 404)
        self.assertFalse(CaseEvent.objects.exists())
        self.assertFalse(Case.objects.exclude(fields={}).exists())
        self.send(command("quote", case_id=second["case_id"], fields={"participants": 3}))
        self.assertEqual(Case.objects.get(pk=second["case_id"]).fields, {"participants": 3})

    def test_ambiguous_command_writes_nothing_and_event_cannot_be_retargeted(self):
        first = Case.objects.get()
        second = self.send(command("new_case"))
        request = command("quote", fields=STAY)
        tables = (Message, CaseEvent, Offer, Outbox, Audit)
        before = [table.objects.count() for table in tables]
        self.assertEqual(self.send(request, 409)["error"], "case_required")
        self.assertEqual([table.objects.count() for table in tables], before)
        self.send(request | {"case_id": second["case_id"]})
        conflict = self.send(request | {"case_id": str(first.pk)}, 409)
        self.assertEqual(conflict["error"], "event_collision")
        first.refresh_from_db()
        self.assertEqual((first.fields, first.revision), ({}, 0))
        self.assertEqual(str(Offer.objects.get().case_id), second["case_id"])
        rows = Message.objects.filter(event_id__startswith=request["event_id"] + "/")
        self.assertCountEqual(rows.values_list("author", "case_number"), [("client", 2), ("assistant", 2)])


class CaseCreationRace(Lab, TransactionTestCase):
    def race(self, *requests):
        barrier = Barrier(2)

        def submit(request):
            try:
                guest = Client(**self.guest.defaults)
                barrier.wait(timeout=10)
                reply = post(guest, self.path, request)
                self.assertEqual(reply.status_code, 200, reply.content)
                return reply.json()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            return list(workers.map(submit, requests))

    def test_concurrent_retries_create_one_case_and_one_receipt(self):
        request = command("new_case")
        replies = self.race(request, request)
        second = Case.objects.get(number=2)
        self.assertEqual(Case.objects.count(), 2)
        self.assertEqual(sum(bool(r.get("duplicate")) for r in replies), 1)
        for reply in replies:
            self.assertEqual((reply["case_id"], reply["case_number"]), (str(second.pk), 2))
        for table in (Audit, Outbox):
            receipt = table.objects.get(payload__action="new_case")
            self.assertEqual(receipt.payload["case"], str(second.pk))

    def test_distinct_events_allocate_distinct_numbers_and_retry_uses_original_case(self):
        requests = [command("new_case"), command("new_case")]
        replies = self.race(*requests)
        self.assertCountEqual([reply["case_number"] for reply in replies], [2, 3])
        for request, reply in zip(requests, replies):
            case = Case.objects.get(number=reply["case_number"])
            self.assertEqual(reply["case_id"], str(case.pk))
            repeated = self.send(request)
            self.assertTrue(repeated["duplicate"])
            self.assertEqual(repeated["case_id"], str(case.pk))
        self.assertEqual(Case.objects.count(), 3)


class CaseUpgrade(TransactionTestCase):
    previous = [("axon", "0009_unique_thread_receipt")]

    def test_upgrade_refuses_unassigned_messages_and_preserves_old_history(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        chat = None
        try:
            old = executor.migrate(self.previous).apps

            def create(model_name, **data):
                return old.get_model("axon", model_name).objects.create(**data)

            user = old.get_model("auth", "User").objects.create(username="legacy_missing")
            org = create("Organization", slug="legacy", name="Synthetic")
            actor = create("Membership", tenant=org, user=user, role="admin")
            profile = create("Profile", tenant=org, code="hotel")
            version = create("ProfileVersion", tenant=org, profile=profile, published_by=actor,
                             number=1, config=template("hotel", "hotel"), digest="fixture")
            customer = create("Customer", tenant=org, name="Гость")
            chat = create("Conversation", tenant=org, customer=customer, version=version)
            message = create("Message", tenant=org, conversation=chat, seq=1, event_id="orphan/client",
                             author="client", body="Сообщение без заявки")
            with self.assertRaises(IntegrityError) as failure:
                MigrationExecutor(connection).migrate(latest)
            self.assertEqual(failure.exception.__cause__.diag.constraint_name, "axon_message_case_fk")
            self.assertNotIn(("axon", "0010_case_scope"), MigrationExecutor(connection).loader.applied_migrations)
            self.assertEqual(old.get_model("axon", "Message").objects.get(pk=message.pk).body, message.body)
            self.assertFalse(old.get_model("axon", "Case").objects.filter(conversation=chat).exists())
        finally:
            # Repair only this test fixture to restore the schema for the next test.
            if chat is not None:
                old.get_model("axon", "Case").objects.get_or_create(tenant=org, conversation=chat)
            MigrationExecutor(connection).migrate(latest)

    def test_upgrade_preserves_history_and_downgrade_refuses_to_merge_cases(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        try:
            old = executor.migrate(self.previous).apps
            user = old.get_model("auth", "User").objects.create(username="legacy")

            def create(model_name, **data):
                return old.get_model("axon", model_name).objects.create(**data)

            org = create("Organization", slug="legacy", name="Synthetic")
            actor = create("Membership", tenant=org, user=user, role="admin")
            profile = create("Profile", tenant=org, code="hotel")
            version = create("ProfileVersion", tenant=org, profile=profile, published_by=actor,
                             number=1, config=template("hotel", "hotel"), digest="fixture")
            customer = create("Customer", tenant=org, name="Гость")
            for adults in (2, 3):
                chat = create("Conversation", tenant=org, customer=customer, version=version)
                case = create("Case", tenant=org, conversation=chat, fields={"adults": adults}, revision=1)
                create("CaseEvent", tenant=org, case=case, seq=1, event_id="same/fields",
                       kind="fields", payload=case.fields, recorded_at=NOW)
                create("Message", tenant=org, conversation=chat, seq=1, event_id="same/client",
                       author="client", body=f"Взрослых {adults}")
                create("Message", tenant=org, conversation=chat, seq=2, event_id="same/assistant",
                       author="assistant", body="Когда планируете заезд?")
            snapshot = {model: list(old.get_model("axon", model.__name__).objects.order_by("pk").values())
                        for model in (Case, Message, CaseEvent)}
        finally:
            # Refresh the applied migration list even if building the fixture failed.
            MigrationExecutor(connection).migrate(latest)

        for model, rows in snapshot.items():
            self.assertEqual(list(model.objects.order_by("pk").values(*rows[0])), rows)
        self.assertFalse(Message.objects.exclude(case_number=1).exists())
        for case in Case.objects.all():
            self.assertEqual(case.number, 1)
            self.assertEqual(values(load(case.conversation, case)), case.fields)
        sibling = Case.objects.create(tenant_id=org.pk, conversation_id=chat.pk, number=2)
        try:
            with self.assertRaisesMessage(DatabaseError, "Cannot downgrade"):
                MigrationExecutor(connection).migrate(self.previous)
        finally:
            MigrationExecutor(connection).migrate(latest)
        self.assertEqual(Case.objects.get(pk=sibling.pk).number, 2)
