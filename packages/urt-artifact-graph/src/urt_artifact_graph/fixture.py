from .planner import digest, record, inputs, plan
import json


def version(number, revision, branch, base):
    head = digest([number, revision, branch])
    return dict(repo='demo', number=number, revision=revision, branch=branch,
                base=base, head=head, merge=digest([base, head]))


def sample():
    first = version(7, 1, 'fees', digest('main'))
    versions = [first, version(8, 1, 'cart', first['merge']),
                version(8, 2, 'cart', first['merge'])]
    graph = {'rate': dict(content='5%', deps=[]),
             'cart': dict(content='total-v1', deps=['rate']),
             'T1': dict(path='tests/cart.py', content='sum-v1', deps=['cart'], ttl=None),
             'T2': dict(path='tests/time.py', content='cutoff-v2', deps=['cart'], ttl=60),
             'T3': dict(path='tests/ui.py', content='ui-v1', deps=[], ttl=None)}
    env = dict(OS='linux', PYTHON='3.12', IMAGE_SHA=digest('image'))
    d = dict(versions=versions, target=2, graph=graph, changed=['rate'],
             tests=['T1','T2','T3'], env=env, config=dict(currency='PLN'),
             instances={'run17':record('env', env)['state']},
             policy=dict(version=1, reviewer='audit'), asof=1700000100,
             cache={}, evidence={}, attempts=[], events=[], reviews=[])
    for t in ['T1','T2']:
        key = digest(inputs(d, t))
        a = 'attempt-' + t
        proof = dict(key=key, attempt=a, instance='run17', producer='lab', result='pass')
        ref = record('proof', proof)['state']
        d['cache'][key] = [ref]
        d['evidence'][ref] = proof
        d['attempts'].append(dict(test=t, key=key, id=a, effect='reported'))
        d['events'].extend([
            dict(id=a+'s', attempt=a, seq=1, kind='start', event=1700000010, observed=1700000098),
            dict(id=a+'e', attempt=a, seq=2, kind='end', event=1700000020, observed=1700000090, proof=ref)])
        d['reviews'].append(dict(proof=ref, key=key, by='audit', accept=True))
    return d


if __name__ == '__main__':
    d = sample()
    catalog = [record(k, v) for k, v in d['graph'].items()]
    catalog.append(record('env', d['env']))
    catalog.extend(record('proof', v) for v in d['evidence'].values())
    catalog.extend(record('pr'+str(v['number']), v) for v in d['versions'])
    print(json.dumps(dict(plan=plan(d), registry=d, catalog=catalog), indent=2))
