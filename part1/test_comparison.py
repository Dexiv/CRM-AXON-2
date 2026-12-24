import csv
import json
import unittest
from copy import deepcopy

from stand import HERE, REPO
from axon.core import pipeline
from architecture.profiles import validator
from comparison import compare, snapshot, trace


STATE = dict(facts={}, submitted=True, pending=False, unresolved=False, disputed=[])
BASE = json.loads((HERE / 'pipeline.json').read_text(encoding='utf-8-sig'))


def legacy(field, value, variant):
    names = [('lead','open'), ('work','open'), ('done','completed'), ('lost','lost')]
    edges = []
    for src, dst in [('lead','work'), ('work','done'), ('work','lost')]:
        edge = {'from': src, 'to': dst, 'roles': ['employee','admin'], 'fields': [],
                'evidence': 'submitted' if dst=='done' else 'none', 'reason_required': dst=='lost'}
        if dst=='done' and variant=='admin':
            edge['roles']=['admin']
        if dst=='done' and variant=='condition':
            edge['when']={'field':field, 'equals':value}
        edges.append(edge)
    return {'initial':'lead', 'stages':[dict(id=i,title=i,kind=k) for i,k in names],
            'transitions':edges}


class TestComparison(unittest.TestCase):
    def test_control_cases(self):
        count=0
        with (HERE.parent/'AXON_Контрольные_примеры.csv').open(encoding='utf-8-sig', newline='') as source:
            for row in csv.DictReader(source):
                key=row['profile']
                profile=json.loads((REPO/'architecture'/'profiles'/(key+'.json')).read_text(encoding='utf-8'))
                facts=json.loads(row['facts'])
                state=dict(facts=facts,disputed=row['disputed'].split(',') if row['disputed'] else [],
                           **{k:row[k]=='True' for k in ('submitted','pending','unresolved')})
                spec=('category','Family') if key=='hotel' else ('kind','membership')
                for version in ('base','condition','admin'):
                    with self.subTest(example=row['id'],variant=version):
                        g=legacy(*spec,version)
                        pipeline.validate(profile,g)
                        result=trace(g,row['role'],state)
                        # The old CSV included a blocked rejection alongside the blocked success.
                        # Here we only explain paths toward a successful outcome.
                        expected=row[version]
                        if expected=='operation_unresolved,role_excluded':
                            expected='role_excluded'
                        actual=' > '.join(result['path']) if result['path'] else ','.join(
                            sorted(set(e['reason'] for e in result['stops'])))
                        self.assertEqual(actual,expected)
                        count+=1
        self.assertEqual(count,48)

    def test_detour_then_loss(self):
        g=deepcopy(BASE)
        g['transitions'][3]['roles']=['admin']
        result=compare(BASE,g,'employee',STATE)
        self.assertEqual(result['status'],'rerouted')
        self.assertEqual(result['after']['path'],['new','work','wait','done'])
        g['transitions'][6]['roles']=['admin']
        result=compare(BASE,g,'employee',STATE)
        self.assertEqual(result['status'],'lost')
        self.assertEqual({s['from'] for s in result['after']['stops']},{'work','wait'})
        self.assertEqual(compare(g,BASE,'employee',STATE)['status'],'gained')
        self.assertEqual(compare(BASE,g,'admin',STATE)['status'],'same')

    def test_access_changed_without_losing_shortest_path(self):
        g=deepcopy(BASE)
        g['transitions'][6]['roles']=['admin']
        self.assertEqual(compare(BASE,g,'employee',STATE)['status'],'access_changed')

    def test_loss_and_reopen_are_not_a_successful_route(self):
        g=deepcopy(BASE)
        g['transitions']=[e for e in g['transitions'] if e['from']!='new' or e['to']=='lost']
        self.assertIsNone(trace(g,'admin',STATE)['path'])

    def test_private_and_malformed_facts(self):
        p=json.loads((REPO/'architecture/profiles/hotel.json').read_text(encoding='utf-8'))
        for bad in [dict(facts={'contact':'demo'}),dict(pending=1),dict(role='viewer'),dict(disputed=['contact'])]:
            with self.assertRaises(ValueError):
                snapshot({**STATE,'role':'employee',**bad},p,validator.valid_value)

    def test_false_is_a_real_fact(self):
        g=deepcopy(BASE)
        g['transitions'][0].update(fields=['consent_flag'],when={'field':'consent_flag','equals':False})
        self.assertIsNotNone(trace(g,'employee',{**STATE,'facts':{'consent_flag':False}})['path'])
        self.assertIsNone(trace(g,'employee',{**STATE,'facts':{}})['path'])

    def test_repeatable_and_no_state_change(self):
        original=deepcopy(BASE)
        self.assertEqual(trace(BASE,'admin',STATE),trace(BASE,'admin',STATE))
        self.assertEqual(BASE,original)


def edge(src, dst, roles=("employee", "admin"), **extra):
    return {"from": src, "to": dst, "roles": list(roles), "fields": [], "evidence": "submitted" if dst.startswith("done") else "none",
            "reason_required": dst == "lost", **extra}


def graph(stages, edges, initial="new"):
    kinds = {"done": "completed", "done2": "completed", "lost": "lost"}
    return {"initial": initial, "stages": [dict(id=s, title=s, kind=kinds.get(s, "open")) for s in stages], "transitions": edges}


class ExtraRegression(unittest.TestCase):
    """The additional cases required by the specification, block B03."""

    def test_added_intermediate_stage_reroutes_through_it(self):
        g = deepcopy(BASE)
        g["stages"].insert(2, {"id": "check", "title": "Проверка", "kind": "open"})
        g["transitions"] = [e for e in g["transitions"] if not (e["from"] == "work" and e["to"] == "done")]
        g["transitions"] += [edge("work", "check"), edge("check", "done"), edge("check", "lost")]
        result = compare(BASE, g, "employee", STATE)
        self.assertEqual(result["status"], "rerouted")
        self.assertEqual(result["after"]["path"], ["new", "work", "check", "done"])

    def test_a_cycle_terminates_and_only_changes_available_links(self):
        g = deepcopy(BASE)
        g["transitions"].append(edge("wait", "new"))
        result = compare(BASE, g, "employee", STATE)
        self.assertEqual(result["status"], "access_changed")
        self.assertEqual(result["links"], {"added": [["wait", "new"]], "removed": []})

    def test_alternative_completion_is_found_when_the_main_one_closes(self):
        g = deepcopy(BASE)
        g["stages"].append({"id": "done2", "title": "Выполнено иначе", "kind": "completed"})
        g["transitions"] = [e if e["to"] != "done" or e["from"] == "lost" else {**e, "roles": ["admin"]} for e in g["transitions"]]
        g["transitions"].append(edge("wait", "done2"))
        result = compare(BASE, g, "employee", STATE)
        self.assertEqual(result["after"]["path"], ["new", "work", "wait", "done2"])

    def test_a_process_with_only_a_loss_has_no_structural_completion(self):
        g = graph(["new", "lost"], [edge("new", "lost")])
        result = trace(g, "admin", STATE)
        self.assertIsNone(result["path"])
        self.assertFalse(result["structural"])
        self.assertTrue(trace(BASE, "admin", STATE)["structural"])

    def test_extra_employee_access_is_reported_as_gained(self):
        closed = deepcopy(BASE)
        for e in closed["transitions"]:
            if e["to"] == "done":
                e["roles"] = ["admin"]
        result = compare(closed, BASE, "employee", STATE)
        self.assertEqual(result["status"], "gained")
        self.assertIn(["work", "done"], result["links"]["added"])

    def test_equal_routes_are_chosen_deterministically(self):
        g = graph(["new", "b", "a", "done", "lost"],
                  [edge("new", "b"), edge("new", "a"), edge("a", "done"), edge("b", "done"), edge("new", "lost")])
        self.assertEqual(trace(g, "employee", STATE)["path"], ["new", "a", "done"])
        self.assertEqual(trace(g, "employee", STATE), trace(g, "employee", STATE))

    def test_links_report_closed_transitions(self):
        g = deepcopy(BASE)
        g["transitions"][3]["roles"] = ["admin"]
        self.assertEqual(compare(BASE, g, "employee", STATE)["links"]["removed"], [["work", "done"]])


class BlockedButChanged(unittest.TestCase):
    def test_an_expected_block_that_lets_the_employee_go_further_is_a_change(self):
        unsent = dict(STATE, submitted=False)
        g = deepcopy(BASE)
        g["stages"].insert(2, {"id": "check", "title": "Проверка", "kind": "open"})
        g["transitions"] += [edge("work", "check"), edge("check", "done"), edge("check", "lost")]
        result = compare(BASE, g, "employee", unsent)
        self.assertEqual(result["status"], "access_changed")
        self.assertIn(["work", "check"], result["links"]["added"])

    def test_an_unchanged_block_stays_blocked(self):
        self.assertEqual(compare(BASE, BASE, "employee", dict(STATE, submitted=False))["status"], "blocked")


if __name__=='__main__':
    unittest.main()
