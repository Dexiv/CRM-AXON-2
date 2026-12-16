"""Storage guarantees shared by businesses that accept requests without a quote."""
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TransactionTestCase

from .models import (Case, Conversation, Customer, Membership, Organization, Profile,
                     ProfileVersion, Submission)


class SubmissionTests(TransactionTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("intake-admin")
        self.org = Organization.objects.create(slug="repair", name="Workshop")
        self.other = Organization.objects.create(slug="club", name="Volunteer club")
        self.case = self.new_case(self.org)

    def new_case(self, org):
        member, _ = Membership.objects.get_or_create(
            tenant=org, user=self.user, defaults={"role": "admin"}
        )
        profile, _ = Profile.objects.get_or_create(tenant=org, code="intake")
        version, _ = ProfileVersion.objects.get_or_create(
            tenant=org, profile=profile, number=1,
            defaults={"config": {}, "digest": "fixture", "published_by": member},
        )
        customer = Customer.objects.create(tenant=org, name="Test")
        chat = Conversation.objects.create(tenant=org, customer=customer, version=version)
        return Case.objects.create(tenant=org, conversation=chat, fields={"topic": "Оставить заявку"})

    def submit(self, case, key="confirm-1", tenant=None):
        return Submission.objects.create(
            tenant=tenant or case.tenant, case=case, action_key=key, snapshot=case.fields
        )

    def test_local_request_keeps_confirmed_fields_without_quote(self):
        submitted = self.submit(self.case)
        self.case.fields = {"topic": "Исправленный текст"}
        self.case.save()
        submitted.refresh_from_db()
        self.assertEqual(submitted.snapshot, {"topic": "Оставить заявку"})
        self.assertIsNotNone(submitted.created_at)
        record = Submission.objects.filter(pk=submitted.pk)
        with self.assertRaises(IntegrityError):
            record.update(snapshot=self.case.fields)
        with self.assertRaises(IntegrityError):
            record.delete()

    def test_case_and_key_are_independently_unique(self):
        self.submit(self.case)
        another = self.new_case(self.org)
        with self.assertRaises(IntegrityError):
            self.submit(self.case, "new-key")
        with self.assertRaises(IntegrityError):
            self.submit(another)
        with self.assertRaises(IntegrityError):
            self.submit(another, "  ")
        self.submit(another, "new-key")
        self.assertEqual(Submission.objects.filter(tenant=self.org).count(), 2)

    def test_tenant_boundary_with_same_action_key(self):
        with self.assertRaises(IntegrityError):
            self.submit(self.case, tenant=self.other)
        self.submit(self.case)
        self.submit(self.new_case(self.other))
        self.assertEqual(Submission.objects.filter(action_key="confirm-1").count(), 2)

