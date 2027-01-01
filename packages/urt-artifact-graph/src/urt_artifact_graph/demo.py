"""Read-only local entry point. The extracted demo itself is the trust boundary."""
import argparse
import json
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent


def fixed(path):
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError("fixed-file-required")
    return path.read_bytes()


def strict_load(raw):
    def pairs(xs):
        obj = dict(xs)
        if len(obj) != len(xs):
            raise ValueError("duplicate-json-key")
        return obj
    return json.loads(raw, object_pairs_hook=pairs)


def sources():
    return dict(python=sha256(fixed(HERE/"implementations"/"scenario.py")).hexdigest(),
                javascript=sha256(fixed(HERE/"implementations"/"summary.mjs")).hexdigest(),
                history=sha256(fixed(HERE/"replay.py")).hexdigest(),
                public=sha256(fixed(HERE/"public.json")).hexdigest(),
                contracts=sha256(fixed(HERE/"contracts.json")).hexdigest(),
                registry=sha256(fixed(HERE/"registry.json")).hexdigest())


PINS = {
    "python": "4e318e7b8833d6d39cc91a9e1a21a15a509fd07240ca60fd0ac5363ee99806f0",
    "javascript": "72515768ebdf2e422926ca4a74d3c74d851a6a6e775f076c1268820b6380d8ab",
    "history": "e0fbc6200efaacedbad184065f8321f834e9d374279fa5d9a0e85308be80d9e6",
    "public": "b1219539c922f7b9814f996a9a8fe8167dade05b4105443ad9c7e5b4f8d3a32b",
    "contracts": "b216382e3695ed5371d41e053c1dad0c1012925bab0acdeb0b0947b2aea2310d",
    "registry": "3aaa5cfd62f5775edd9752782c9aa9f9c1f9b8f9ca58a610826f95944381516d"
}


def bundle():
    hashes = sources()
    if hashes != PINS:
        raise ValueError("snapshot-pin-mismatch")
    # Static imports only. No path, module or expression from a request is loaded.
    from . import replay
    registry = strict_load(fixed(HERE/"registry.json"))
    rows = strict_load(fixed(HERE/"scenarios.json"))
    log = replay.history(strict_load(fixed(HERE/"public.json")))
    return registry, rows, log, hashes


def request(uri, state, cutoff):
    return dict(uri=uri, input=dict(scenario_urn=state, urt=dict(as_of=cutoff)))


def play(data, req):
    from .implementations.scenario import evaluate
    registry, rows, log, hashes = data
    return evaluate(registry, rows, req, log, hashes)


def matrix(data):
    from .implementations.scenario import OP
    cutoff = "2027-01-02T00:00:01Z"
    result = []
    for row in data[1]:
        selection = play(data, request(OP+"urt", row["id"], cutoff))
        if selection["status"] != "KNOWN":
            raise ValueError("unresolved-scenario")
        q = request(OP+"run", selection["state_urn"], cutoff)
        result.append(dict(request=q, response=play(data,q)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choices = parser.add_mutually_exclusive_group()
    choices.add_argument("--json", action="store_true")
    choices.add_argument("--examples", action="store_true")
    args = parser.parse_args()
    try:
        data = bundle()
        if args.examples:
            inputs = strict_load(fixed(HERE/"requests.json"))
            rows = [dict(request=q, response=play(data,q)) for q in inputs]
        else:
            rows = matrix(data)
    except (ValueError, KeyError, TypeError, OSError):
        print('{"status":"UNKNOWN","production_gate":"HOLD","dispatched":false}')
        return 2
    if args.json or args.examples:
        print(json.dumps(rows, indent=2))
    else:
        for entry in rows:
            reply = entry["response"]
            result = reply.get("result", {})
            print(reply.get("scenario_urn","?"), result.get("metadata","UNKNOWN"),
                  result.get("reported_checks","-"), reply["production_gate"])
        print("Metadata only. No execution, dispatch or acceptance.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
