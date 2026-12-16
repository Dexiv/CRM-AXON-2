"""Provider identities, tenant isolation and routing integrity in PostgreSQL."""
from django.contrib.auth import get_user_model
from django.db import DataError, IntegrityError
from django.test import TransactionTestCase

from .models import (Case, Channel, ChannelDelivery, ChannelInput, ChannelSource, ChannelThread,
                     Conversation, Customer, Membership, Message, Organization, Profile, ProfileVersion)


class ChannelStorageTests(TransactionTestCase):
    def setUp(self):
        self.org = Organization.objects.create(slug="a", name="A")
        self.other = Organization.objects.create(slug="b", name="B")
        user = get_user_model().objects.create_user("channel-admin")
        self.admin = Membership.objects.create(tenant=self.org, user=user, role="admin")
        self.foreign = Membership.objects.create(tenant=self.other, user=user, role="admin")
        self.profile = Profile.objects.create(tenant=self.org, code="service")
        self.alternate = Profile.objects.create(tenant=self.org, code="support")
        self.foreign_profile = Profile.objects.create(tenant=self.other, code="service")
        self.a = self.channel("a")
        self.b = self.channel("b")

    def channel(self, account, **changes):
        defaults = dict(tenant=self.org, profile=self.profile, provider="telegram", account=account)
        return Channel.objects.create(**(defaults | changes))

    def chat(self, profile=None):
        version, _ = ProfileVersion.objects.get_or_create(
            tenant=self.org, profile=profile or self.profile, number=1,
            defaults=dict(config={}, digest="fixture", published_by=self.admin)
        )
        customer = Customer.objects.create(tenant=self.org, name="Guest")
        return Conversation.objects.create(tenant=self.org, version=version, customer=customer)

    def thread(self, channel, sender="peer", chat=None):
        return ChannelThread.objects.create(tenant=self.org, channel=channel, sender=sender,
                                            conversation=chat or self.chat())

    def receive(self, channel, **changes):
        data = dict(tenant=self.org, channel=channel, external_id="event-1",
                    sender="peer", body="Hello", kind="text")
        return ChannelInput.objects.create(**(data | changes))

    def test_account_identity_and_company(self):
        with self.assertRaises(IntegrityError):
            self.channel("a", tenant=self.other, profile=self.foreign_profile)
        self.channel("a", provider="instagram")
        with self.assertRaises(IntegrityError):
            self.channel("c", profile=self.foreign_profile)
        with self.assertRaises(IntegrityError):
            self.channel("c", provider="unknown")
        with self.assertRaises(IntegrityError):
            Channel.objects.filter(pk=self.a.pk).update(account="other")

    def test_thread_uniqueness_and_profile_binding(self):
        thread = self.thread(self.a)
        with self.assertRaises(IntegrityError):
            self.thread(self.a)
        with self.assertRaises(IntegrityError):
            self.thread(self.b, chat=thread.conversation)
        with self.assertRaises(IntegrityError):
            self.thread(self.b, chat=self.chat(self.alternate))
        with self.assertRaises(IntegrityError):
            ChannelThread.objects.filter(pk=thread.pk).update(sender="changed")
        self.thread(self.b)

    def test_replayed_event_and_routing_guards(self):
        first = self.thread(self.a)
        other_account = self.thread(self.b)
        other_person = self.thread(self.a, sender="other")
        event = self.receive(self.a)
        self.receive(self.b, thread=other_account)
        with self.assertRaises(IntegrityError):
            self.receive(self.a, sender="another")
        row = ChannelInput.objects.filter(pk=event.pk)
        for wrong in [other_account, other_person]:
            with self.assertRaises(IntegrityError):
                row.update(thread=wrong)
        row.update(thread=first, state="processing")
        with self.assertRaises(IntegrityError):
            row.update(thread=None)
        with self.assertRaises(IntegrityError):
            row.update(body="altered")
        with self.assertRaises(IntegrityError):
            row.update(state="sent")
        row.update(state="done")

    def test_inbox_shape_and_tenant_without_thread(self):
        with self.assertRaises(IntegrityError):
            self.receive(self.a, tenant=self.other)
        with self.assertRaises(IntegrityError):
            self.receive(self.a, refs={"wrong": "shape"})
        with self.assertRaises(DataError):
            self.receive(self.a, body="я" * 8001)
        self.receive(self.a, body="я" * 8000)
        self.receive(self.b, kind="image", body="", refs=[{"id": "fixture"}])

    def test_approved_source_belongs_to_account(self):
        args = dict(tenant=self.org, channel=self.a, approved_by=self.admin, kind="post",
                    key="post-1", summary="Synthetic sample")
        ChannelSource.objects.create(**args)
        with self.assertRaises(IntegrityError):
            ChannelSource.objects.create(**args)
        with self.assertRaises(IntegrityError):
            ChannelSource.objects.create(**(args | dict(channel=self.b, approved_by=self.foreign)))
        with self.assertRaises(IntegrityError):
            ChannelSource.objects.create(**(args | dict(tenant=self.other, approved_by=self.foreign)))
        ChannelSource.objects.create(**(args | dict(channel=self.b)))

    def test_delivery_cannot_route_to_another_chat(self):
        first, other = self.thread(self.a), self.thread(self.b)
        Case.objects.create(tenant=self.org, conversation=first.conversation)
        msg = Message.objects.create(tenant=self.org, conversation=first.conversation, seq=1,
                                     event_id="answer", author="assistant", body="Hello")
        args = dict(tenant=self.org, thread=first, conversation=first.conversation, message=msg)
        for changes in [dict(thread=other), dict(thread=other, conversation=other.conversation),
                        dict(tenant=self.other), dict(state="done")]:
            with self.assertRaises(IntegrityError):
                ChannelDelivery.objects.create(**(args | changes))
        job = ChannelDelivery.objects.create(**args)
        with self.assertRaises(IntegrityError):
            ChannelDelivery.objects.create(**args)
        row = ChannelDelivery.objects.filter(pk=job.pk)
        row.update(state="sending")
        row.update(state="sent", external_id="receipt")
        with self.assertRaises(IntegrityError):
            row.update(thread=other, conversation=other.conversation)

