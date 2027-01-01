import unittest
from copy import deepcopy
from urt_artifact_graph.fixture import sample, plan


class Demo(unittest.TestCase):
    def setUp(self):
        self.d = sample()

    def hold(self, reason):
        r = plan(self.d)[0]
        self.assertEqual((r['status'], r['reason'], r['retry']), ('UNKNOWN/HOLD',reason,False))

    def test_exact_and_impact(self):
        before = deepcopy(self.d)
        rows = plan(self.d)
        self.assertEqual(rows, plan(self.d))
        self.assertEqual(before, self.d)
        self.assertEqual([r['test'] for r in rows], ['T1','T2'])
        self.assertEqual(rows[0]['status'], 'REUSE-CANDIDATE')

    def test_inputs(self):
        for path in ['graph.rate.content','graph.T1.content','env.OS','config.currency',
                     'policy.version','versions.2.branch','versions.2.base',
                     'versions.2.head','versions.2.merge']:
            with self.subTest(path=path):
                obj = self.d = sample()
                *parts, k = path.split('.')
                for p in parts:
                    obj = obj[int(p) if p.isdigit() else p]
                obj[k] = 'different'
                self.hold('missing')

    def test_prior(self):
        for i in [0,1]:
            self.d['target'] = i
            self.hold('missing')

    def test_time(self):
        self.assertEqual(plan(self.d)[1]['reason'], 'stale')
        self.d['graph']['T2']['ttl'] = 999
        self.assertEqual(plan(self.d)[1]['reason'], 'missing')

    def test_ambiguity(self):
        next(iter(self.d['cache'].values())).append('other')
        self.hold('ambiguous')

    def test_foreign(self):
        self.d['instances']['run17'] = 'other'
        self.hold('foreign')

    def test_lost(self):
        self.d['events'].pop(1)
        self.hold('event-gap-or-ambiguity')

    def test_reorder_duplicate_conflict(self):
        events = self.d['events']
        before = plan(self.d)
        events.sort(key=lambda e:e['observed'])
        events.append(dict(events[0], observed=1700000099))
        self.assertEqual(before, plan(self.d))
        events[-1]['event'] += 1
        self.hold('conflicting-event')

    def test_unknown(self):
        self.d['attempts'][0]['effect'] = 'unknown'
        self.hold('unknown-effect')
        self.assertEqual(plan(self.d)[0]['attempts'], self.d['attempts'][:1])

    def test_review(self):
        self.d['reviews'].clear()
        self.hold('independent-review-required')

    def test_missing(self):
        self.d['evidence'].clear()
        self.hold('missing-or-corrupt')

    def test_corrupt(self):
        next(iter(self.d['evidence'].values()))['result'] = 'fail'
        self.hold('missing-or-corrupt')

    def test_graph_gap(self):
        del self.d['graph']['rate']
        self.hold('incomplete-data')
