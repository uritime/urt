"""Bundled Integration Kit recipes. Reading one does not run it or register an operation."""
from hashlib import sha256
from importlib import resources
import re

from .demo import strict_load
from .qualification_readback import load_contract
from .replay import digest

DIRECTORY = ("tutorials", "integration-kit-v1")
STEP_FIELDS = {"id", "title", "actor", "kind", "description", "depends_on", "requires_grant", "probe"}


def _check(test, reason):
    if not test:
        raise ValueError(reason)


def _plan(text):
    blocks = re.findall(r"^```json\n(.*?)\n```$", text, re.S | re.M)
    _check(len(blocks) == 1, "recipe-plan")
    return strict_load(blocks[0])


def read_only_plan(raw, row):
    """Accept only local text probes of the one check record that the recipe names."""
    plan = _plan(raw.decode("utf-8"))
    _check(plan["schema"] == "cotutorial.tutorial/v1" and plan["id"] == row["id"], "recipe-identity")
    for step in plan["steps"]:
        _check(set(step) == STEP_FIELDS and step["kind"] == "read" and step["requires_grant"] is False
               and step["probe"]["type"] == "file_contains" and step["probe"]["path"] == row["check"],
               "recipe-not-read-only")
    _check(len(plan["steps"]) == 8, "recipe-steps")
    return plan


def load_recipes():
    """Return the original bytes by file name after checking them against both pins."""
    root = resources.files(__package__)
    for part in DIRECTORY:
        root = root / part
    lock = strict_load((root / "recipes.lock.json").read_text(encoding="utf-8"))
    contract = load_contract()
    _check(lock["source"]["version"] == contract["kit_version"]
           and lock["source"]["manifest_sha256"] == contract["manifest_sha256"], "recipe-source")
    found = {item.name for item in root.iterdir()} - {"recipes.lock.json"}
    _check(len(lock["recipes"]) == len(found) and {row["path"] for row in lock["recipes"]} == found,
           "recipe-file-set")
    recipes = {}
    for row in lock["recipes"]:
        raw = (root / row["path"]).read_bytes()
        _check(sha256(raw).hexdigest() == row["sha256"]
               == contract["harness_files"].get("tutorials/" + row["path"]), "recipe-changed")
        read_only_plan(raw, row)
        recipes[row["path"]] = raw
    return recipes


def check_native(raw, *, returncode, output):
    """Classify one completed ``cotutorial verify --json`` call. An exit code alone is not PASS."""
    if returncode is None:
        return dict(status="NOT_RUN", reason="native-cli-unavailable")
    if type(returncode) is not int or returncode != 0:
        return dict(status="FAIL", reason="native-exit")
    plan = _plan(raw.decode("utf-8"))
    try:
        report = strict_load(output)
        tutorial, run = report["tutorial"], report["run"]
        _check(tutorial["schema"] == plan["schema"] and tutorial["id"] == plan["id"]
               and run["tutorial_id"] == plan["id"] and tutorial["plan_hash"] == run["plan_hash"],
               "native-identity")
        found = [{key: step[key] for key in STEP_FIELDS} for step in tutorial["steps"]]
        _check(digest(found) == digest(plan["steps"])
               and not any(step[key] for step in tutorial["steps"]
                           for key in ("actions", "triggers", "bang_commands")), "native-plan")
        results = run["step_results"]
        _check(set(results) == {step["id"] for step in plan["steps"]}
               and run["overall_status"] == "completed", "native-incomplete")
        _check(all(results[step["id"]]["status"] == "passed"
                   and results[step["id"]]["probe"] == step["probe"]["type"]
                   and results[step["id"]]["path"] == step["probe"]["path"]
                   for step in plan["steps"]), "native-probe")
    except (KeyError, TypeError, AttributeError, RecursionError):
        return dict(status="FAIL", reason="native-output")
    except ValueError as error:
        reason = str(error)
        return dict(status="FAIL", reason=reason if reason.startswith("native-") else "native-output")
    return dict(status="PASS", reason="recorded-probes-read")
