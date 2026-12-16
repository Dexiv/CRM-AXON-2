"""Post-freeze checks of guide publication and delivery. Run via Django test."""
if __name__ == "__main__":
    import os
    import sys
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from tools.local import cluster, manage, WIN_BIN
    with cluster(WIN_BIN if os.name=="nt" and WIN_BIN.is_dir() else None) as owner:
        manage(owner,"test","tests.gates26","--noinput")
    sys.exit(0)

from django.test import TestCase, override_settings

from axon.channels.worker import deliver_one
from axon.models import ChannelDelivery, Message
from axon.test_api import HOTEL, Lab, post
from axon.test_channel_cases import ChannelCaseSetup
from axon.test_model_transport import answer


@override_settings(LOCAL=True, AXON_FIXTURES=True, AXON_SIMULATOR=False)
class Delivery26(ChannelCaseSetup, Lab, TestCase):
    def config(self, text, key="category"):
        profile = self.admin.get(HOTEL).json()["config"]
        profile["assistant"]["guides"] = {key: dict(scope="Сравнение", answers={"ru": text})}
        return profile

    def save(self, text, key="category"):
        data = dict(action="save",revision=self.admin.get(HOTEL).json()["revision"],
                    config=self.config(text,key))
        return post(self.admin,HOTEL,data)

    def prepare_reply(self):
        self.configure(self.config("Категории различаются планировкой."))
        self.receive("compare","Как сравнить варианты?", answer("consult",[],"category@ru"))
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(Message.objects.get(author="assistant").body,"Категории различаются планировкой.")

    def blocked(self):
        self.assertTrue(deliver_one(self.org.slug,self.channel.pk))
        self.assertEqual(ChannelDelivery.objects.get().state,"cancelled")
        self.sender.assert_not_called()

    def test_edited_message_is_not_sent(self):
        self.prepare_reply()
        from django.db import IntegrityError, transaction
        from axon.channels.worker import _can_send
        with self.assertRaises(IntegrityError), transaction.atomic():
            Message.objects.filter(author="assistant").update(body="Другой текст")
        self.channel.refresh_from_db()
        row = ChannelDelivery.objects.get()
        self.assertTrue(_can_send(row,self.channel,row.message.conversation))
        row.message.body = "Другой текст"
        self.assertFalse(_can_send(row,self.channel,row.message.conversation))

    def test_republished_answer_is_not_sent_in_older_version(self):
        self.prepare_reply()
        saved = self.save("Варианты различаются размером.")
        self.assertEqual(saved.status_code,200,saved.content)
        published = post(self.admin,HOTEL,dict(action="publish",revision=saved.json()["revision"]))
        self.assertEqual(published.status_code,200,published.content)
        self.blocked()

    def test_a_draft_does_not_replace_the_published_answer(self):
        self.prepare_reply()
        saved = self.save("Варианты различаются размером.")
        self.assertEqual(saved.status_code,200,saved.content)
        self.deliver("published")

    def test_non_public_field_is_rejected(self):
        self.assertEqual(self.save("Различия в планировке.","contact").status_code,400)

    def test_extra_question_is_rejected(self):
        self.assertEqual(self.save("Какой номер хотите?").status_code,400)

    def test_commercial_promise_is_rejected(self):
        self.assertEqual(self.save("Цена составляет 12000 сом.").status_code,400)

    def test_comparison_disables_automatic_selection_until_explicit_choice(self):
        from axon.test_api import command, STAY
        from axon.test_prompt_flow import proposal
        from axon.models import Offer
        self.configure(self.config("Категории различаются планировкой."))
        # The test client for callback traffic is distinct from the guest CRM session.
        from django.test import Client
        self.guest = Client()
        self.open()
        self.model.return_value = proposal(intent="consult",ask="category@ru")
        reply = self.send(command("message",text="Не Twin. Какие ещё варианты?"))
        self.assertEqual(reply["consultation"]["field"],"category")
        blocked = self.send(command("quote",fields=STAY))
        self.assertIn("category",blocked["missing"])
        self.assertFalse(Offer.objects.exists())
        self.assertEqual(blocked["mode"],"auto")
        # Synthetic supply has only Twin. Double cannot silently fall back.
        unavailable = self.send(command("quote",fields={**STAY,"category":"Double"}))
        self.assertEqual(unavailable["reason"],"no_match")
        self.assertFalse(Offer.objects.exists())
        resumed = self.send(command("quote",fields={**STAY,"category":"Twin"}))
        self.assertTrue(Offer.objects.exists())
        self.assertIn("offer",resumed)

    def test_consult_cannot_overwrite_existing_count(self):
        from axon.test_model_transport import change
        self.configure(self.config("Категории различаются планировкой."))
        self.receive("count","2 взрослых",answer(changes=[change("adults","2","2 взрослых")]))
        self.deliver("countQuestion")
        chat = self.receive("edit","3 взрослых. Сравните категории.",
                            answer("consult",[change("adults","3","3 взрослых")],"category"))
        self.assertEqual(chat.case.fields,{"adults":2})
        self.assertEqual(chat.mode,"waiting")

    def test_direct_human_assistance_overrules_guide_on_second_read(self):
        from axon.test_model_transport import response
        self.configure(self.config("Категории различаются планировкой."))
        self.model.side_effect = [response(answer("consult",[],"category")),response(answer("handoff",[],""))]
        chat = self.receive("compare","Сравните категории.\nСоедините с администратором.",
                            answer("consult",[],"category"))
        self.assertEqual(chat.mode,"waiting")
        self.assertEqual(chat.case.fields,{})
        self.assertEqual(self.model.call_count,2)
        self.assertFalse(Message.objects.filter(body="Категории различаются планировкой.").exists())
