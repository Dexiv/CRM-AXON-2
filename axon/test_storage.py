"""Exercise PostgreSQL guarantees through Django, never against an operational DB."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import DataError, IntegrityError, connection, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from .models import (Audit, Case, CaseEvent, Conversation, Customer, Membership, Message,
                     Offer, Operation, Organization, Outbox, Profile, ProfileVersion)


class StorageTests(TransactionTestCase):
    def setUp(self):
        self.org = Organization.objects.create(slug="test-a", name="Test A")
        self.other = Organization.objects.create(slug="test-b", name="Test B")
        self.actor = Membership.objects.create(
            tenant=self.org, role="admin", user=get_user_model().objects.create_user("admin-a")
        )
        self.profile = Profile.objects.create(tenant=self.org, code="hotel")
        self.version = ProfileVersion.objects.create(
            tenant=self.org, profile=self.profile, number=1, config={}, digest="a", published_by=self.actor
        )
        self.customer = Customer.objects.create(tenant=self.org, name="Test")
        self.chat = self.new_chat()
        self.case = Case.objects.create(tenant=self.org, conversation=self.chat)

    def new_chat(self):
        return Conversation.objects.create(tenant=self.org, customer=self.customer, version=self.version)

    def offer(self, **changes):
        fields = dict(tenant=self.org, case=self.case, evidence={"source": "fixture"},
                      currency="KGS", total="8500.00", expires_at=timezone.now()+timedelta(minutes=5))
        return Offer.objects.create(**(fields | changes))

    def action(self, offer, key, **changes):
        fields = dict(tenant=self.org, case=self.case, offer=offer, kind="request", action_key=key)
        return Operation.objects.create(**(fields | changes))

    def test_pending_input_requires_timestamp_and_automatic_mode(self):
        chat = Conversation.objects.filter(pk=self.chat.pk)
        event, started = uuid4(), timezone.now()
        with self.assertRaises(IntegrityError):
            chat.update(pending_input=event)
        with self.assertRaises(IntegrityError):
            chat.update(pending_since=started)
        self.assertEqual(chat.update(pending_input=event, pending_since=started), 1)
        with self.assertRaises(IntegrityError):
            chat.update(mode="waiting")
        with self.assertRaises(IntegrityError):
            chat.update(mode="human", owner=self.actor)
        self.assertEqual(chat.update(mode="waiting", pending_input=None, pending_since=None), 1)

    def test_tenant_links_and_pinned_config(self):
        outside = Customer.objects.create(tenant=self.other, name="Other")
        with self.assertRaises(IntegrityError):
            Conversation.objects.create(tenant=self.org, customer=outside, version=self.version)
        another = Profile.objects.create(tenant=self.org, code="sport")
        with self.assertRaises(IntegrityError):
            Profile.objects.filter(pk=another.pk).update(active=self.version)
        fresh = ProfileVersion.objects.create(
            tenant=self.org, profile=self.profile, number=2, config={}, digest="b", published_by=self.actor
        )
        Profile.objects.filter(pk=self.profile.pk).update(active=fresh)
        with self.assertRaises(IntegrityError):
            Conversation.objects.filter(pk=self.chat.pk).update(version=fresh)
        with self.assertRaises(IntegrityError):
            ProfileVersion.objects.filter(pk=self.version.pk).update(config={"changed": True})
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.version_id, self.version.id)

    def test_employee_must_belong_to_tenant(self):
        foreign = Membership.objects.create(tenant=self.other, user=self.actor.user, role="employee")
        with self.assertRaises(IntegrityError):
            Case.objects.filter(pk=self.case.id).update(assignee=foreign)
        with self.assertRaises(IntegrityError):
            Conversation.objects.filter(pk=self.chat.id).update(mode="human", owner=foreign)
        with self.assertRaises(IntegrityError):
            Conversation.objects.filter(pk=self.chat.id).update(mode="human")
        fields = dict(tenant=self.org, conversation=self.chat, seq=1,
                      author="employee", event_id="answer", body="ok")
        with self.assertRaises(IntegrityError):
            Message.objects.create(**fields)
        with self.assertRaises(IntegrityError):
            Message.objects.create(**fields, employee=foreign)
        with self.assertRaises(IntegrityError):
            Message.objects.create(**(fields | dict(author="client")), employee=self.actor)
        Message.objects.create(**fields, employee=self.actor)

    def test_message_boundary_replay_and_event_history(self):
        msg = dict(tenant=self.org, conversation=self.chat, seq=1, event_id="first",
                   author="client", body="я"*8000)
        Message.objects.create(**msg)
        with self.assertRaises(DataError):
            Message.objects.create(**(msg | dict(seq=2, event_id="long", body="я"*8001)))
        with self.assertRaises(IntegrityError):
            Message.objects.create(**(msg | dict(seq=2)))
        with self.assertRaises(IntegrityError):
            Message.objects.create(**(msg | dict(event_id="second")))
        event = dict(tenant=self.org, case=self.case, seq=1, event_id="fields-1", kind="fields",
                     payload={"adults": 2}, recorded_at=timezone.now())
        CaseEvent.objects.create(**event)
        with self.assertRaises(IntegrityError):
            CaseEvent.objects.create(**(event | dict(seq=2)))
        with self.assertRaises(IntegrityError):
            CaseEvent.objects.filter(case=self.case).update(payload={})
        Audit.objects.create(tenant=self.org, actor=self.actor, topic="accepted")
        with self.assertRaises(IntegrityError):
            Audit.objects.filter(tenant=self.org).delete()

    def test_invalid_offer_and_cross_case_action(self):
        for change in [dict(currency="kgs"), dict(total="-0.01"), dict(expires_at=timezone.now())]:
            with self.subTest(change=change), self.assertRaises(IntegrityError):
                self.offer(**change)
        offer = self.offer()
        with self.assertRaises(IntegrityError):
            Offer.objects.filter(pk=offer.pk).update(total=10)
        another = Case.objects.create(tenant=self.org, conversation=self.new_chat())
        with self.assertRaises(IntegrityError):
            self.action(offer, "first", case=another)

    def test_receipts_unknown_order_and_duplicate_confirmation(self):
        quote = self.offer()
        with self.assertRaises(IntegrityError):
            self.action(quote, "no-receipt", state="succeeded", receipt="   ")
        action = self.action(quote, "book", kind="reserve")
        op = Operation.objects.filter(pk=action.id)
        op.update(state="unknown")
        with self.assertRaises(IntegrityError):
            self.action(quote, "manual", kind="manual_confirm", state="succeeded", receipt="R-1")
        op.update(state="succeeded", receipt="provider-R-1")
        with self.assertRaises(IntegrityError):
            op.update(state="failed")

    def test_outbox_event_is_unique(self):
        args = dict(tenant=self.org, conversation=self.chat, topic="message", event_key="message-1")
        Outbox.objects.create(**args)
        with self.assertRaises(IntegrityError):
            Outbox.objects.create(**args)
        with self.assertRaises(IntegrityError):
            Outbox.objects.filter(tenant=self.org).update(payload={"replaced": True})
        for state in ("sent", "cancelled"):
            job = Outbox.objects.create(**(args | dict(event_key=state)))
            row = Outbox.objects.filter(pk=job.pk)
            self.assertEqual(row.update(state=state), 1)
            with self.assertRaises(IntegrityError):
                row.update(state="queued")

    def test_two_competing_submissions(self):
        # Different offer IDs and keys must still yield one submitted request.
        quotes = [self.offer(), self.offer()]
        barrier = Barrier(2)

        def submit(quote):
            try:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL statement_timeout = '10s'")
                        cursor.execute("SELECT set_config('axon.tenant_id', %s, true)", [str(self.org.pk)])
                    barrier.wait(timeout=6)
                    self.action(quote, str(quote.id), state="succeeded", receipt="ticket")
                return "saved"
            except IntegrityError as exc:
                return exc.__cause__.diag.constraint_name
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(submit, quotes))
        self.assertCountEqual(results, ["saved", "axon_case_submission"])
        self.assertEqual(Operation.objects.filter(case=self.case).count(), 1)

    def test_storage_scope_is_enabled_for_every_business_table(self):
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                       count(*) FILTER (WHERE p.polname='tenant_scope')
                FROM pg_class c
                LEFT JOIN pg_policy p ON p.polrelid=c.oid
                WHERE c.relkind='r' AND left(c.relname, 5)='axon_'
                  AND c.relnamespace='public'::regnamespace
                GROUP BY c.oid
            """)
            records = {name: (active, forced, policies) for name, active, forced, policies in cursor.fetchall()}
        for model in (Organization, Membership):
            self.assertEqual(records.pop(model._meta.db_table), (False, False, 0))
        self.assertGreaterEqual(len(records), 11)
        for name, policy in records.items():
            self.assertEqual(policy, (True, False, 1), name)

