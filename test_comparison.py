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


if __name__=='__main__':
    unittest.main()
