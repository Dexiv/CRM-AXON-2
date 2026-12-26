"""Customer history and staff visibility on synthetic hotel and sport cases."""
from uuid import uuid4

from django.test import TestCase

from .models import (Case, Channel, ChannelThread, Conversation, Customer, Membership,
                     Message, Organization, Profile)
from .test_api import BASE, NOW, Lab, command


class CustomerTests(Lab, TestCase):
    def setUp(self):
        super().setUp()
        self.first = Case.objects.get()
        self.chat = self.first.conversation
        self.customer = self.chat.customer
        self.url = f"{BASE}/customers/{self.customer.pk}"
        self.contact = {"contact": "guest@example.invalid"}
        self.customer.contacts = {**self.contact, "private": "hidden-note"}
        self.customer.entitlements = ["hidden-grant"]
        self.customer.save()
        self.staff, self.assignee = self.employee("staff")

    def other_chat(self, customer, assignee=None):
        version = Profile.objects.get(tenant=self.org, code="sport").active
        chat = Conversation.objects.create(tenant=self.org, customer=customer, version=version,
                                           mode="human" if assignee else "waiting", owner=assignee)
        return Case.objects.create(tenant=self.org, conversation=chat, assignee=assignee)

    def test_admin_history_uses_identity_and_separates_channel_closure_from_stage(self):
        sibling = Case.objects.create(tenant=self.org, conversation=self.chat, number=2,
                                      stage="requested", fields={"secret": "hidden-field"})
        Message.objects.create(tenant=self.org, conversation=self.chat, seq=1, author="client",
                               body="hidden-body", event_id="input")
        channel = Channel.objects.create(tenant=self.org, account="100", provider="telegram",
                                         profile=self.chat.version.profile)
        thread = ChannelThread.objects.create(tenant=self.org, conversation=self.chat, channel=channel,
                                              sender="hidden-sender")
        ChannelThread.objects.filter(pk=thread.pk).update(closed_at=NOW, closed_by=self.actor)
        returning = self.other_chat(self.customer, self.assignee)
        twin = Customer.objects.create(tenant=self.org, name=self.customer.name, contacts=self.customer.contacts)
        self.other_chat(twin)
        response = self.admin.get(self.url)
        self.assertNotContains(response, "hidden-")
        card = response.json()
        self.assertEqual(card["id"], str(self.customer.pk))
        self.assertEqual(card["name"], self.customer.name)
        self.assertEqual(card["contacts"], self.contact)
        self.assertEqual(len(card["chats"]), 2)
        chats = {row["profile"]: row for row in card["chats"]}
        self.assertTrue(chats["hotel"]["closed_at"])
        self.assertIsNone(chats["sport"]["closed_at"])
        self.assertEqual(chats["sport"]["owner"], str(self.assignee.pk))
        self.assertEqual(chats["sport"]["mode"], "human")
        self.assertCountEqual([row["case_id"] for row in card["cases"]],
                              [str(case.pk) for case in (self.first, sibling, returning)])
        for row in card["cases"]:
            self.assertEqual(row["chat_url"], f"{BASE}/chats/{row['chat_id']}?case_id={row['case_id']}")
            if row["case_number"] == 2:
                self.assertEqual(row["stage"], "requested")
                self.assertEqual(row["chat_id"], str(self.chat.pk))

    def test_customer_history_uses_each_pinned_profile_stage_title(self):
        from . import studio
        from .test_api import HOTEL
        from .test_deal_commands import pipeline
        config = self.admin.get(HOTEL).json()["config"]
        graph = pipeline()
        self.configure({**config, "pipeline": graph})
        old = Profile.objects.get(tenant=self.org, code="hotel").active
        old_chat = Conversation.objects.create(tenant=self.org, customer=self.customer, version=old)
        old_case = Case.objects.create(tenant=self.org, conversation=old_chat)
        graph["stages"][0]["title"] = "Новый заголовок"
        profile = Profile.objects.get(tenant=self.org, code="hotel")
        saved = studio.change(self.org, self.actor, "hotel",
                             {"action":"save", "config":{**config, "pipeline":graph}, "revision":profile.draft_revision})
        studio.change(self.org, self.actor, "hotel", {"action":"publish","revision":saved.draft_revision})
        current = Profile.objects.get(tenant=self.org, code="hotel").active
        new_chat = Conversation.objects.create(tenant=self.org, customer=self.customer, version=current)
        new_case = Case.objects.create(tenant=self.org, conversation=new_chat)
        sport_case = self.other_chat(self.customer)
        card = self.admin.get(self.url).json()
        rows = {row["case_id"]:row for row in card["cases"]}
        self.assertEqual(rows[str(old_case.pk)]["stage_title"], "Новая")
        self.assertEqual(rows[str(new_case.pk)]["stage_title"], "Новый заголовок")
        self.assertEqual(rows[str(sport_case.pk)]["profile"], "sport")
        self.assertEqual(rows[str(self.first.pk)]["profile"], "hotel")

    def test_links_reopen_the_right_case_in_the_same_web_chat(self):
        created = self.send(command("new_case"))
        rows = self.admin.get(self.url).json()["cases"]
        self.assertCountEqual([row["case_id"] for row in rows], [str(self.first.pk), created["case_id"]])
        for row in rows:
            opened = self.admin.get(row["chat_url"]).json()
            self.assertEqual(opened["case_id"], row["case_id"])
            self.assertEqual(opened["case_number"], row["case_number"])

    def test_guest_queue_disabled_member_and_other_tenant(self):
        self.assertEqual(self.guest.get(self.url).status_code, 403)
        self.assertEqual(self.admin.post(self.url).status_code, 405)
        self.send(command("handoff"))
        self.assertTrue(self.staff.get(BASE + "/cases").json()["cases"])
        hidden = self.staff.get(self.url)
        self.assertEqual(hidden.status_code, 404)
        self.assertEqual(hidden.json(), self.staff.get(f"{BASE}/customers/{uuid4()}").json())
        self.send(command("take"), client=self.staff)
        Membership.objects.filter(pk=self.assignee.pk).update(enabled=False)
        self.assertEqual(self.staff.get(self.url).status_code, 403)
        other = Organization.objects.create(slug="other", name="Other")
        path = self.url.replace("/lab/", "/other/")
        self.assertEqual(self.admin.get(path).status_code, 403)
        Membership.objects.create(tenant=other, role="admin", user=self.actor.user)
        self.assertEqual(self.admin.get(path).status_code, 404)

    def test_contact_visibility_is_shared_by_card_chat_and_search(self):
        self.send(command("handoff"))
        self.send(command("take"), client=self.staff)
        search = BASE + "/cases?q=example.invalid"
        self.assertEqual(self.staff.get(self.url).json()["contacts"], self.contact)
        self.assertEqual(self.staff.get(self.path).json()["contacts"], self.contact)
        self.assertEqual(len(self.staff.get(search).json()["cases"]), 1)
        unassigned = self.other_chat(self.customer)
        for assignee in (None, self.actor):
            Case.objects.filter(pk=unassigned.pk).update(assignee=assignee)
            card = self.staff.get(self.url, {"limit": 1}).json()
            self.assertEqual(card["contacts"], {})
            self.assertEqual(card["cases"][0]["case_id"], str(self.first.pk))
            self.assertEqual(card["cases"][0]["assignee"], str(self.assignee.pk))
            self.assertEqual(card["chats"][0]["chat_id"], str(self.chat.pk))
            self.assertIsNone(card["next_offset"])
            self.assertEqual(self.staff.get(self.path).json()["contacts"], {})
            self.assertEqual(self.staff.get(search).json()["cases"], [])
            self.assertEqual(len(self.admin.get(search).json()["cases"]), 2)

    def test_no_leak_from_sibling_in_same_chat(self):
        self.send(command("handoff"))
        self.send(command("take"), client=self.staff)
        sibling = Case.objects.create(tenant=self.org, conversation=self.chat, number=2,
                                      stage="hidden-stage", assignee=self.actor)
        response = self.staff.get(self.url)
        for value in (str(sibling.pk), "hidden-stage", str(self.actor.pk), "example.invalid"):
            self.assertNotContains(response, value)
        self.assertEqual(len(response.json()["cases"]), 1)
        Case.objects.filter(pk=self.first.pk).update(assignee=self.actor)
        self.assertEqual(self.staff.get(self.url).status_code, 404)

    def test_malformed_shared_contact_is_neither_returned_nor_searchable(self):
        self.customer.contacts = {"contact": {"private": "hidden-note"}}
        self.customer.save()
        self.assertEqual(self.admin.get(self.url).json()["contacts"], {})
        self.assertEqual(self.admin.get(BASE + "/cases?q=hidden-note").json()["cases"], [])

    def test_stable_page_boundaries_even_when_timestamps_match(self):
        # A large history spread across chats, below the per-chat case limit.
        chats = Conversation.objects.bulk_create([
            Conversation(tenant=self.org, customer=self.customer, version=self.chat.version)
            for _ in range(5)])
        Case.objects.bulk_create([Case(tenant=self.org, conversation=chat, number=number)
                                  for chat in chats for number in range(1, 21)])
        first = self.admin.get(self.url).json()
        self.assertEqual(len(first["cases"]), 100)
        self.assertEqual(first["next_offset"], 100)
        last = self.admin.get(self.url, {"offset": first["next_offset"]}).json()
        self.assertIsNone(last["next_offset"])
        self.assertEqual([row["case_id"] for row in first["cases"] + last["cases"]],
                         [str(pk) for pk in Case.objects.order_by("id").values_list("pk", flat=True)])
        for page in (first, last):
            self.assertCountEqual([row["chat_id"] for row in page["chats"]],
                                  {row["chat_id"] for row in page["cases"]})
        for query in ({"offset": -1}, {"offset": 10**7}, {"limit": 0}, {"limit": 101}, {"limit": "x"}):
            self.assertEqual(self.admin.get(self.url, query).status_code, 400)
