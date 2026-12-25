"""3.1.2, 3.2.1–4, 3.3.2. A returning address is not an access grant."""
from datetime import timedelta
import os
from unittest.mock import patch

from django.test import TestCase, override_settings

from .core import openai_provider
from .extensions import sales
from .models import Conversation, Customer, Operation
from .test_api import Lab, command, NOW
from .test_changes34 import STAY
from .test_lifecycle import Sessions
from .test_model_transport import answer,response


@override_settings(AXON_FIXTURES=True,AXON_SIMULATOR=False)
class ChannelName(Sessions,TestCase):
    def test_greets_in_same_chat_after_a_year_without_sending_saved_name_to_model(self):
        with patch.dict(os.environ,AXON_MODEL_ORGS=str(self.org.pk),AXON_OPENAI_API_KEY="mock",
                        AXON_OPENAI_MODEL="test"),patch.object(openai_provider,"_post") as transport:
            transport.return_value=response(answer("name_ru",[],"word:3"))
            first=self.process(self.receive("intro","Меня зовут Даниил"))
            self.assertEqual(first.conversation.preferred_name,"Даниил")
            self.now.return_value=NOW+timedelta(days=365)
            transport.reset_mock()
            transport.return_value=response(answer("greet_ru",[]))
            new=self.process(self.receive("again","Добрый день"))
            self.assertEqual(new.pk,first.pk)
            from .models import Message
            reply=Message.objects.filter(conversation=new.conversation,author="assistant").order_by("-seq").first()
            self.assertIn("Здравствуйте, Даниил!",reply.body)
            for call in transport.call_args_list:
                self.assertNotIn("Даниил",call.args[0].decode())


@override_settings(AXON_FIXTURES=True,AXON_SIMULATOR=True)
class Returning(Sessions,TestCase):
    def test_service_card_without_reused_grant(self):
        original=self.process(self.receive("old","Тема: Озеро"))
        self.assertFalse(self.admin.get(self.path).json()["channel"]["returning_contact"])
        active=Conversation.objects.get(channel_thread__isnull=True).version
        key="retreat-2027"
        scope=sales.grant_scopes(active)[key]
        customer=original.conversation.customer
        customer.entitlements=[sales.grant_record(original.conversation,key,scope)]
        customer.save(update_fields=["entitlements"])
        self.assertEqual(sales.confirmed(active,customer,original.conversation),[key])
        self.send(command("close",expected_seq=self.last_seen()),client=self.admin)
        self.now.return_value=NOW+timedelta(days=365)
        fresh=self.process(self.receive("new","Добрый день"))
        self.admin.force_login(self.actor.user)
        self.assertTrue(self.admin.get(self.path).json()["channel"]["returning_contact"])
        self.assertEqual(fresh.conversation.customer_id,customer.pk)
        self.assertEqual(sales.confirmed(active,customer,fresh.conversation),[])
        customer.entitlements=[dict(key=key,scope=scope)]
        self.assertEqual(sales.confirmed(active,customer,fresh.conversation),[])
        customer.entitlements=[sales.grant_record(fresh.conversation,key,scope)]
        self.assertEqual(sales.confirmed(active,customer,fresh.conversation),[key])


@override_settings(AXON_FIXTURES=True,AXON_SIMULATOR=False)
class ContactScreen(Lab,TestCase):
    def test_pasted_phone_is_neither_a_search_nor_an_action(self):
        offer=self.issue(STAY)
        event=command("message",text="Я с другого номера, писал с +996 000 123 456. А что там с бронью?")
        with patch.dict(os.environ,AXON_MODEL_ORGS=str(self.org.pk),AXON_OPENAI_API_KEY="mock",
                        AXON_OPENAI_MODEL="test"),patch.object(openai_provider,"_post") as model:
            answer=self.send(event)
            self.assertEqual(answer["mode"],"auto")
            self.assertNotIn("123",answer["reply"])
            self.assertNotIn("KGS",answer["reply"])
            self.assertTrue(self.send(event)["duplicate"])
            model.assert_not_called()
        self.assertEqual(self.guest.get(self.path).json()["offer"]["id"],offer["id"])
        self.assertFalse(Operation.objects.exists())
        self.assertEqual(Customer.objects.count(),1)
