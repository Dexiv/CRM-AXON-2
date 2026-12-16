"""3.1.1, 3.2.3, 3.3.2. Administrator opt-in and revocation of guest choices."""
from unittest.mock import patch

from django.test import TestCase, override_settings

from .channels import http
from .models import Audit, Channel, Membership, Organization
from .test_api import Lab, post
from .test_channels import API, SECRET


@override_settings(LOCAL=True, AXON_FIXTURES=True)
class GuestChoiceSettings(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.setting = self.enterContext(patch.object(http, "setting", return_value=SECRET))
        self.created = self.create("hotel", "100")
        self.channel = Channel.objects.get(pk=self.created["id"])
        self.url = API + "/" + self.created["id"]

    def create(self, profile, account):
        result = post(self.admin, API, dict(provider="telegram", account=account, profile=profile))
        self.assertEqual(result.status_code, 200, result.content)
        return result.json()

    def toggle(self, enabled, **options):
        result = post(self.admin, self.url, dict(enabled=enabled, **options))
        self.assertEqual(result.status_code, 200, result.content)
        self.channel.refresh_from_db()
        return result.json()

    def test_disabled_by_default_and_scoped_to_one_account(self):
        self.assertIs(self.created["guest_choices"], False)
        self.assertEqual(self.channel.choice_epoch, 0)
        audit = Audit.objects.get(topic="channel.created", actor=self.actor)
        self.assertIs(audit.payload["guest_choices"], False)
        sport = self.create("sport", "200")
        self.assertIs(self.toggle(True, guest_choices=True)["guest_choices"], True)
        channels = self.admin.get(API).json()["channels"]
        self.assertEqual({c["id"]: c["guest_choices"] for c in channels},
                         {self.created["id"]: True, sport["id"]: False})
        audit = Audit.objects.get(topic="channel.enabled", tenant=self.org, actor=self.actor)
        self.assertEqual(audit.payload, dict(id=self.created["id"], enabled=True,
                                            review_topics=False, guest_choices=True, choice_epoch=1, collect_seconds=0))

    def test_only_admin_in_own_organization(self):
        employee, _ = self.employee("operator")
        body = dict(enabled=True, guest_choices=True)
        for client in (employee, self.guest):
            self.assertEqual(client.get(API).status_code, 403)
            self.assertEqual(post(client, self.url, body).status_code, 403)
        other = Organization.objects.create(name="Other", slug="other")
        Membership.objects.create(tenant=other, user=self.actor.user, role="admin")
        self.assertEqual(post(self.admin, f"/api/other/channels/{self.channel.pk}", body).status_code, 404)
        self.assertFalse(Audit.objects.filter(topic="channel.enabled").exists())
        self.channel.refresh_from_db()
        self.assertFalse(self.channel.guest_choices)

    def test_boolean_only_and_no_client_control_of_epoch(self):
        invalid = [dict(enabled=True, guest_choices=v) for v in (0, 1, "true", "false", None, [], {})]
        invalid.extend([dict(guest_choices=True), dict(enabled=True, choice_epoch=True)])
        for body in invalid:
            with self.subTest(body=body):
                self.assertEqual(post(self.admin, self.url, body).status_code, 400)
        self.channel.refresh_from_db()
        self.assertEqual(self.channel.choice_epoch, 0)
        self.assertFalse(Audit.objects.filter(topic="channel.enabled").exists())

    def test_only_actual_changes_revoke_outstanding_choices(self):
        self.assertFalse(self.toggle(True)["guest_choices"])
        self.assertEqual(self.channel.choice_epoch, 0)
        self.toggle(True, guest_choices=True)
        self.toggle(True, guest_choices=True, review_topics=True)
        legacy = self.toggle(True)
        self.assertTrue(legacy["review_topics"])
        self.assertTrue(legacy["guest_choices"])
        self.assertEqual(self.channel.choice_epoch, 1)
        self.toggle(False)
        self.toggle(False)
        self.assertTrue(self.toggle(True)["guest_choices"])
        self.assertEqual(self.channel.choice_epoch, 2)
        self.assertFalse(self.toggle(True, guest_choices=False)["guest_choices"])
        self.assertEqual(self.channel.choice_epoch, 3)
        self.toggle(True, guest_choices=True)
        self.assertEqual(self.channel.choice_epoch, 4)
        self.toggle(False, guest_choices=False)
        self.assertEqual(self.channel.choice_epoch, 5)
        self.assertTrue(self.channel.review_topics)

    def test_failed_credentials_and_audit_leave_configuration_unchanged(self):
        body = dict(enabled=True, guest_choices=True)
        self.setting.return_value = ""
        self.assertEqual(post(self.admin, self.url, body).status_code, 400)
        self.setting.return_value = SECRET
        with patch.object(Audit.objects, "create", side_effect=ValueError("synthetic failure")) as audit:
            self.assertEqual(post(self.admin, self.url, body).status_code, 400)
            audit.assert_called_once()
        self.channel.refresh_from_db()
        self.assertFalse(self.channel.enabled)
        self.assertFalse(self.channel.guest_choices)
        self.assertEqual(self.channel.choice_epoch, 0)
        self.assertFalse(Audit.objects.filter(topic="channel.enabled").exists())
