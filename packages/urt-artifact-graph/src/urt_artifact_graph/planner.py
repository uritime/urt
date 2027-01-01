"""Pure functions. All time, history and decisions are explicit inputs."""
from .replay import digest


def record(name, value):
    urn = 'urn:demo:' + name
    sha = digest(value)
    return dict(logical=urn, state=urn + ':sha256:' + sha, sha256=sha,
                url='https://demo.invalid/' + name, value=value)


def closure(graph, root):
    seen, todo = {}, [root]
    while todo:
        node = todo.pop()
        if node not in seen:
            obj = record(node, graph[node])
            seen[node] = obj['state']
            todo.extend(graph[node]['deps'])
    return seen


def inputs(d, test):
    return dict(pr=d['versions'][d['target']], test=test, config=d['config'],
                policy=d['policy'], environment=record('env', d['env'])['state'],
                dependencies=closure(d['graph'], test))


def assess(d, test, key, env):
    history = [a for a in d['attempts'] if a['test'] == test]
    row = dict(test=test, key=key, attempts=history, status='UNKNOWN/HOLD',
               retry=False, path=d['graph'][test]['path'])

    def hold(reason):
        return dict(row, reason=reason)

    if any(a['effect'] != 'reported' for a in history):
        return hold('unknown-effect')
    refs = set(d['cache'].get(key, []))
    if len(refs) != 1:
        return hold('ambiguous' if refs else 'missing')
    ref, = refs
    evidence = d['evidence'].get(ref)
    if not evidence or record('proof', evidence)['state'] != ref:
        return hold('missing-or-corrupt')
    row['proof'] = ref
    if evidence['key'] != key or d['instances'].get(evidence['instance']) != env:
        return hold('foreign')
    attempt = evidence['attempt']
    if [a['key'] for a in history if a['id'] == attempt] != [key]:
        return hold('attempt-mismatch')
    events = {}
    for e in d['events']:
        if e['attempt'] != attempt:
            continue
        if not e['event'] <= e['observed'] <= d['asof']:
            return hold('invalid-time')
        payload = {k: v for k, v in e.items() if k != 'observed'}
        if events.setdefault(e['id'], payload) != payload:
            return hold('conflicting-event')
    ordered = sorted(events.values(), key=lambda e: e['seq'])
    if [(e['seq'], e['kind']) for e in ordered] != [(1,'start'), (2,'end')]:
        return hold('event-gap-or-ambiguity')
    start, end = ordered
    if start['event'] > end['event'] or end['proof'] != ref:
        return hold('inconsistent-log')
    ttl = d['graph'][test]['ttl']
    if ttl is not None and d['asof'] - end['event'] >= ttl:
        return hold('stale')
    if evidence['result'] != 'pass':
        return hold('no-pass')
    decisions = [x for x in d['reviews'] if x['proof'] == ref]
    expected = dict(proof=ref, key=key, by=d['policy']['reviewer'], accept=True)
    if decisions != [expected] or expected['by'] == evidence['producer']:
        return hold('independent-review-required')
    return dict(row, status='REUSE-CANDIDATE', reason='reviewed-exact-match')


def plan(d):
    rows = []
    for test in sorted(d['tests']):
        try:
            data = inputs(d, test)
            if set(d['changed']).intersection(data['dependencies']):
                rows.append(assess(d, test, digest(data), data['environment']))
        except (KeyError, TypeError, ValueError):
            rows.append(dict(test=test, status='UNKNOWN/HOLD', retry=False,
                             reason='incomplete-data', attempts=d.get('attempts', [])))
    return rows
