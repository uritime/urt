"""Bundled Integration Kit recipes. Reading one does not run it or register an operation."""
from hashlib import sha256
from importlib import resources
import re

from .demo import strict_load
from .qualification_readback import load_contract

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
