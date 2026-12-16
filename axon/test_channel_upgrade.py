"""Migrate synthetic 0.13 channel history without assigning public or unsaved events."""
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings

from .models import Case, ChannelInput, Message
from .test_lifecycle import Sessions


@override_settings(AXON_FIXTURES=True, AXON_SIMULATOR=True)
class ChannelMigration(Sessions, TransactionTestCase):
    previous = [("axon", "0011_deal_transition")]

    def test_015_review_backfill_marks_only_the_correct_peer_and_blocks_lossy_downgrade(self):
        thread = self.process(self.receive("start"))
        old = [("axon", "0013_guest_choice")]
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        try:
            legacy = MigrationExecutor(connection).migrate(old).apps.get_model("axon", "ChannelInput")
            def create(key, sender="200", **extra):
                return legacy.objects.create(tenant_id=self.org.pk, channel_id=self.channel.pk,
                                             kind="message", sender=sender, external_id=key, body=key, **extra)
            create("held", state="review", thread_id=thread.pk)
            follow = create("correction")
            create("other", sender="201")
            create("control", state="control")
            create("public", state="done", public=True)
            MigrationExecutor(connection).migrate(latest)
            self.assertEqual(list(ChannelInput.objects.filter(review_followup=True)
                                  .values_list("pk", flat=True)), [follow.pk])
            self.assertFalse(ChannelInput.objects.filter(arrival__gt=0).exists())
            self.assertFalse(ChannelInput.objects.filter(plain_text=True).exists())
            with self.assertRaisesMessage(DatabaseError, "Cannot downgrade grouped channel history"):
                MigrationExecutor(connection).migrate(old)
        finally:
            MigrationExecutor(connection).migrate(latest)

    def test_backfill_uses_immutable_input_message_not_just_the_peer(self):
        saved = self.receive("saved", "Тема: Тур")
        thread = self.process(saved)
        unassigned = self.receive("pending")
        public = ChannelInput.objects.create(tenant=self.org, channel=self.channel, sender="200", public=True,
                                              kind="comment", external_id="comment:public", state="done")
        original = list(Message.objects.filter(conversation=thread.conversation).order_by("seq").values())
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        try:
            old = MigrationExecutor(connection).migrate(self.previous).apps
            legacy = old.get_model("axon", "ChannelInput")
            legacy.objects.filter(pk=unassigned.pk).update(thread_id=thread.pk)
            self.assertEqual(legacy.objects.count(), 3)
        finally:
            MigrationExecutor(connection).migrate(latest)
        self.assertEqual(ChannelInput.objects.get(pk=saved.pk).case_id, thread.conversation.case.pk)
        self.assertFalse(ChannelInput.objects.filter(pk__in=[unassigned.pk, public.pk], case__isnull=False).exists())
        self.assertEqual(list(Message.objects.filter(conversation=thread.conversation).order_by("seq").values()), original)

    def test_downgrade_cannot_silently_revert_channel_to_one_case(self):
        thread = self.process(self.receive("a"))
        sibling = Case.objects.create(tenant=self.org, conversation=thread.conversation, number=2)
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        try:
            with self.assertRaisesMessage(DatabaseError, "Cannot downgrade multi-case channel history"):
                MigrationExecutor(connection).migrate(self.previous)
        finally:
            MigrationExecutor(connection).migrate(latest)
        self.assertTrue(Case.objects.filter(pk=sibling.pk).exists())
        self.assertEqual(ChannelInput.objects.get().case.number, 1)

