"""Check the opt-in vendor experiment at the transport boundary without sending requests."""
from decimal import Decimal
import json
from unittest import TestCase
from unittest.mock import patch

from axon.core import model_transport
from axon.test_model_transport import packet
from axon.test_other_models import claude
from axon.test_pilot import send
from tools import other_models, pilot_meter as meter


def instance(cap=1024,budget="0.1",name="anthropic"):
    return meter.Meter(name,"test-key",live=True,max_calls=3,budget=Decimal(budget),output_cap=cap)


class PilotCaps(TestCase):
    def test_paired_limits_are_explicit_and_restricted(self):
        opts = dict(live=False, max_calls=1, budget=Decimal("0.01"), paired_limits=True)
        for name in ("openai", "anthropic"):
            self.assertEqual(meter.Meter(name, "fake", output_cap=2048, **opts).output_cap, 2048)
        for name, cap in (("openai", 2049), ("openai", 1024), ("qwen", 2048)):
            with self.assertRaises(ValueError):
                meter.Meter(name, "fake", output_cap=cap, **opts)

    def test_cannot_raise_cap_for_other_adapters_or_through_the_prompt(self):
        for name,cap in (("openai",2048),("anthropic",1025),("anthropic",2048.0),("qwen",2048)):
            with self.assertRaises(ValueError):
                instance(cap,name=name)
        m = instance(2048)
        body = json.loads(model_transport._request(packet(),m.model)[0])
        body["max_output_tokens"] = 2048
        with patch.object(meter,"remote") as remote,self.assertRaises(ValueError):
            m.request(json.dumps(body).encode(),"fake")
        remote.assert_not_called()
        self.assertEqual(m.stop,"configuration_changed")

    @patch("tools.other_models.HTTPSConnection")
    def test_requested_limit_and_actual_usage_are_distinct(self, factory):
        client = factory.return_value
        response = client.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(claude()).encode()
        charges = []
        for cap in (1024,2048):
            m = instance(cap)
            send(m)
            raw = client.request.call_args.kwargs["body"]
            self.assertEqual(json.loads(raw)["max_tokens"],cap)
            self.assertEqual(m.calls[0]["wire_bytes"],len(raw))
            self.assertEqual(m.calls[0].get("output_cap",1024),cap)
            charges.append(m.spent)
        self.assertEqual(charges[0],charges[1])

    def test_higher_ceiling_is_reserved_before_sending(self):
        m = instance()
        body = model_transport._request(packet(),m.model)[0]
        size = max(len(body),len(other_models.wire_body(m.provider,m.model,json.loads(body))))+8192
        budget = meter.price(m.provider,dict(input_tokens=size,output_tokens=1024,
                             cache_read_tokens=0,cache_write_tokens=size))
        high = instance(2048,str(budget+Decimal("0.00001")))
        with patch.object(meter,"remote") as remote,self.assertRaises(ValueError):
            send(high)
        self.assertEqual(high.stop,"budget_reserve")
        self.assertEqual(high.calls,[])
        remote.assert_not_called()

    @patch("tools.other_models.HTTPSConnection")
    def test_truncation_still_stops_the_dialogue(self, factory):
        client = factory.return_value
        client.getresponse.return_value.status = 200
        client.getresponse.return_value.read.return_value = json.dumps(claude("max_tokens")).encode()
        m = instance(2048)
        for _ in range(2):
            with self.assertRaises(ValueError):
                send(m)
        self.assertEqual(client.request.call_count,1)
        self.assertEqual(m.calls[0]["status"],"output_limit")
