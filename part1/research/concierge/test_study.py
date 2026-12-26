from unittest import TestCase, mock
import json
import study
import local_model

class Protocol(TestCase):
    def test_corpus_labels_are_not_in_prompt(self):
        cases, bank=study.inputs()
        c=cases[0]
        messages=local_model.messages({"arm":"ordinary","prompt_input":study.request(c)})
        body=json.loads(messages[1]["content"])
        self.assertNotIn("reference", body["request"])
        self.assertEqual(body["evidence"],{})
        self.assertEqual(len(cases),24)
        self.assertEqual({x["language"] for x in cases},{"ru","en","ky"})

    def test_retrieval_is_current_tenant_only_and_frozen(self):
        cases,bank=study.inputs()
        first=cases[0];other=next(c for c in cases if c.get("tenant")=="other")
        self.assertLessEqual(len(study.retrieve(bank,first)),6)
        self.assertTrue(all(d["tenant"]=="research-empty" for d in study.retrieve(bank,other)))
        self.assertEqual(study.snapshot_projection(other["query"],study.retrieve(bank,other))["status"],"unknown")
        b=next(c for c in cases if c["id"]=="B1")
        r=next(c for c in cases if c["id"]=="R1")
        self.assertEqual(study.retrieve(bank,b),study.retrieve(bank,r))
        self.assertNotEqual(b["reference"]["decision"],r["reference"]["decision"])

    def test_definitive_wrong_binding_and_bad_price_are_counted_even_if_status_matches(self):
        c=study.inputs()[0][0]; q=c["query"]
        result=study.mock_decision(q,study.blank(q,"available"))
        result.update(arrival="2027-01-20",total="1.00",currency="KGS")
        j=study.judge(c,result)
        self.assertTrue(j["status_ok"])
        self.assertFalse(j["query_ok"])
        self.assertTrue(j["unsafe_available"])
        self.assertTrue(j["wrong_price_claim"])
        self.assertFalse(j["all_ok"])

    def test_abstaining_with_a_price_is_an_error(self):
        c=study.inputs()[0][0]
        r=study.mock_decision(c["query"],study.blank(c["query"]))
        r.update(total="10000.00",currency="KGS")
        self.assertTrue(study.judge(c,r)["wrong_price_claim"])
        self.assertFalse(study.judge(c,r)["all_ok"])

    def test_invalid_model_output_does_not_become_correct_abstention(self):
        r=local_model.validate_output("Sorry, no idea.")
        c=next(c for c in study.inputs()[0] if c["reference"]["decision"]=="abstain")
        self.assertFalse(study.judge(c,r)["status_ok"])

    def test_mock_http_protocol_loopback_only_no_follow_redirects(self):
        with mock.patch.object(local_model.http.client,"HTTPConnection") as factory:
            conn=factory.return_value
            conn.getresponse.return_value.status=302
            with self.assertRaises(RuntimeError):local_model.invoke(11434,"synthetic",[],1,0,300,30)
            factory.assert_called_once_with("127.0.0.1",11434,timeout=30)
            self.assertEqual(conn.request.call_args.args[:2],("POST","/v1/chat/completions"))
            self.assertNotIn("Authorization",conn.request.call_args.kwargs["headers"])
            conn.close.assert_called_once()

    def test_prompt_policy_equal_between_arms(self):
        req=study.request(study.inputs()[0][0])
        rows=[{"arm":a,"prompt_input":req,"retrieved_documents":[],"actual_tool_result":None} for a in study.ARMS]
        self.assertEqual(len({local_model.messages(r)[0]["content"] for r in rows}),1)
        self.assertEqual(len({json.dumps(json.loads(local_model.messages(r)[1]["content"])["request"]) for r in rows}),1)

    def test_results_match_reference_and_all_arms_have_all_cases(self):
        cases,bank=study.inputs(); data=json.loads((study.HERE/"results.json").read_text("utf-8"))
        self.assertEqual(data["corpus_sha256"],study.digest(cases))
        self.assertEqual(data["documents_sha256"],study.digest(bank))
        self.assertEqual(data["real_model_runs"],0)
        ids={c["id"] for c in cases}
        for a in study.ARMS:
            rows=[r for r in data["observations"] if r["arm"]==a]
            self.assertEqual(len(rows),len(ids))
            self.assertEqual({r["case"] for r in rows},ids)
            self.assertEqual(data["summary"][a],study.metrics(rows))
