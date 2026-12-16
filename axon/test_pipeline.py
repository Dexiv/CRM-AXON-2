"""3.1.3–3.1.5. Publishing rules for the independent staff pipeline."""
from copy import deepcopy

from django.test import SimpleTestCase, TestCase, override_settings

from . import studio
from .core.common import digest
from .core.pipeline import validate
from .models import Conversation, Profile
from .test_api import BASE, HOTEL, Lab, post


def edge(start, end, **changes):
    return {"from": start, "to": end, "fields": [], "roles": ["employee", "admin"],
            "evidence": "none", "reason_required": False, **changes}


def example():
    return {
        "initial": "lead",
        "stages": [
            {"id": "lead", "title": "Новое обращение", "kind": "open"},
            {"id": "done", "title": "Обработано", "kind": "completed"},
            {"id": "lost", "title": "Отказ", "kind": "lost"},
        ],
        "transitions": [
            edge("lead", "done", evidence="submitted"),
            edge("lead", "lost", reason_required=True),
            edge("lost", "lead", reason_required=True, roles=["admin"]),
        ],
    }


@override_settings(AXON_SIMULATOR=False)
class PipelineValidation(SimpleTestCase):
    def setUp(self):
        self.profile = studio.template("general", "general")["profile"]

    def test_templates_remain_opt_in_and_conditions_work_across_schemas(self):
        for code, key, value, field, private in (
                ("hotel", "category", "Twin", "rooms", "contact"),
                ("sport", "kind", "membership", "participants", "contact"),
                ("general", "callback", False, "subject", "phone")):
            with self.subTest(code=code):
                config = studio.template(code, code)
                before = digest(config)
                studio.validate(code, config)
                self.assertNotIn("pipeline", config)
                self.assertEqual(digest(config), before)
                graph = config["pipeline"] = example()
                transition = graph["transitions"][0]
                transition.update(fields=[field], when={"field": key, "equals": value})
                expected = deepcopy(config)
                studio.validate(code, config)
                self.assertEqual(config, expected)
                for invalid in ([private], [field, field], ["missing"], [[field]]):
                    transition["fields"] = invalid
                    with self.assertRaisesRegex(ValueError, "pipeline"):
                        studio.validate(code, config)
                transition["fields"] = []
                transition["when"]["equals"] = 0 if value is False else "unknown"
                with self.assertRaisesRegex(ValueError, "pipeline"):
                    studio.validate(code, config)

    def test_malformed_objects_and_unknown_keys(self):
        for bad in (None, [], {}, dict(example(), script="code"), dict(example(), initial=[]),
                    dict(example(), initial="done"), dict(example(), stages=[{}]),
                    dict(example(), stages=example()["stages"] * 11),
                    dict(example(), transitions=[None]), dict(example(), transitions=[]),
                    dict(example(), transitions=example()["transitions"] * 43)):
            with self.subTest(bad=type(bad)), self.assertRaisesRegex(ValueError, "pipeline"):
                validate(self.profile, bad)

    def test_duplicate_names_and_invalid_outcomes(self):
        for patch in ({"title": "  НОВОЕ   ОБРАЩЕНИЕ "}, {"id": "lead"}, {"id": "A"},
                      {"kind": "reserved"}, {"title": " "}, {"tag": "extra"}):
            graph = example()
            graph["stages"][1].update(patch)
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, "pipeline"):
                validate(self.profile, graph)

    def test_edges_require_authority_and_evidence(self):
        for index, patch in (
                (0, {"from": []}), (0, {"to": "unknown"}), (0, {"to": "lead"}),
                (0, {"evidence": "none"}), (0, {"roles": []}), (0, {"roles": ["guest"]}),
                (0, {"roles": ["admin", "admin"]}), (0, {"reason_required": 0}),
                (0, {"handler": "code"}), (1, {"evidence": "reserved"}),
                (1, {"reason_required": False}), (2, {"roles": ["employee", "admin"]}),
                (2, {"reason_required": False}), (2, {"to": "done", "evidence": "submitted"})):
            graph = example()
            graph["transitions"][index].update(patch)
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, "pipeline"):
                validate(self.profile, graph)
        graph = example()
        graph["transitions"].append(edge("lead", "done", evidence="submitted", roles=["admin"]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate(self.profile, graph)

    def test_conditions_exclude_private_or_ill_typed_facts(self):
        self.profile["private"].append("callback")
        for when in (None, {}, {"field": [], "equals": True}, {"field": "callback", "equals": True},
                     {"field": "subject", "equals": "topic"}, {"field": "phone", "equals": "value"},
                     {"field": "subject", "equals": False, "operator": "eval"}):
            graph = example()
            graph["transitions"][0]["when"] = when
            with self.subTest(when=when), self.assertRaisesRegex(ValueError, "pipeline"):
                validate(self.profile, graph)

    def test_disconnected_or_trapped_component(self):
        graph = example()
        graph["stages"].extend([dict(id=k, title=k, kind="open") for k in ("left", "right")])
        graph["transitions"].extend([edge("left", "right"), edge("right", "left")])
        with self.assertRaisesRegex(ValueError, "unreachable"):
            validate(self.profile, graph)
        graph["transitions"].append(edge("lead", "left"))
        with self.assertRaisesRegex(ValueError, "no_outcome"):
            validate(self.profile, graph)
        graph["transitions"].append(edge("left", "done", evidence="submitted"))
        validate(self.profile, graph)


@override_settings(AXON_SIMULATOR=False, AXON_FIXTURES=True)
class PipelinePublication(Lab, TestCase):
    def test_rollback_pins_script_but_uses_current_terms(self):
        old = Conversation.objects.get().version
        config = self.admin.get(HOTEL).json()["config"]
        config["pipeline"] = example()
        config["catalog"]["ny-package"]["stock"] = 0
        self.configure(config)
        published = Profile.objects.get(code="hotel").active
        self.assertEqual(published.digest, digest(config))
        self.assertNotIn("pipeline", studio.live_config(old, published))
        self.open()
        self.assertEqual(Conversation.objects.get(version=published).version.config["pipeline"], example())
        rolled = post(self.admin, HOTEL, {"action": "rollback", "number": 1, "revision": 4}).json()
        self.assertEqual(rolled["active"], 3)
        self.assertNotIn("pipeline", rolled["config"])
        self.assertEqual(rolled["config"]["catalog"]["ny-package"]["stock"], 0)
        active = Profile.objects.get(code="hotel").active
        self.assertEqual(studio.live_config(published, active)["pipeline"], example())
        restored = post(self.admin, HOTEL, {"action": "rollback", "number": 2, "revision": 5}).json()
        self.assertEqual(restored["config"]["pipeline"], example())
        self.assertEqual(restored["active"], 4)

    def test_invalid_draft_and_hidden_publication_do_not_change_live_version(self):
        first = self.admin.get(HOTEL).json()
        config = dict(first["config"], pipeline=example())
        config["pipeline"]["transitions"][0]["fields"] = ["unknown"]
        body = {"action": "save", "config": config, "revision": first["revision"]}
        self.assertEqual(post(self.admin, HOTEL, body).status_code, 400)
        self.assertEqual(self.admin.get(HOTEL).json(), first)
        config["pipeline"]["transitions"][0]["fields"] = ["rooms"]
        saved = post(self.admin, HOTEL, body).json()
        for path in ("/builder/hotel", "/editor/hotel"):
            url = BASE + path
            self.assertFalse(self.admin.get(url).json()["publishable"])
            result = post(self.admin, url, {"action": "publish", "revision": saved["revision"]})
            self.assertEqual(result.status_code, 400)
        self.assertEqual(self.admin.get(HOTEL).json(), saved)

    def test_general_profile_cannot_delete_a_referenced_field(self):
        url = BASE + "/profiles/general"
        created = post(self.admin, url, {"action": "create", "template": "general", "revision": 0}).json()
        config = created["config"]
        config["pipeline"] = example()
        config["pipeline"]["transitions"][0]["fields"] = ["subject"]
        body = {"action": "save", "config": config, "revision": created["revision"]}
        saved = post(self.admin, url, body).json()
        published = post(self.admin, url, {"action": "publish", "revision": saved["revision"]}).json()
        self.assertEqual(published["active"], 1)
        config["profile"]["fields"].pop(0)
        config["profile"]["steps"][0]["fields"].remove("subject")
        result = post(self.admin, url, dict(body, revision=published["revision"]))
        self.assertEqual(result.status_code, 400)
        self.assertIn("pipeline", result.json()["detail"])
        self.assertEqual(self.admin.get(url).json(), published)
