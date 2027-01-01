"""Recipes come from the imported package, which can be a source tree or an installed wheel."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from urt_artifact_graph import recipes


class BundledRecipes(unittest.TestCase):
    ORIGINALS = {
        "01-inventory": "6f15d90d698fbc03549c5ee89c8c86ab198057b58bd6c9f16951d8ccb7017fe9",
        "02-identity": "b53c5f16af4ee034f1f48b45d3bb7c5c25eb051066d4d093ced1fcdcfc713df6",
        "03-dependencies": "bbb47db1e86d0d10c45185f3ac98378cda318c03aa7a061e3819e6227a2f252c",
        "04-environment": "7f19d07f491891641e9dc41cdd9a1283ba2d75843ccb2a32dc3464ce57b6b250",
        "05-cache": "7de72a97b8718671046646ccc76cb3acedc522ebb3e9e4d28b8e82cf77aa2866",
        "06-evidence": "dbd9b4ffcaff4e294581887d43997a8757f5ebd91a1344ac63845140534e3ad7",
        "07-replay": "cdf7b5882c7f559299af9fbc24c9b1dee25cdf2e8af966dc76093f6232fc117b",
        "08-qualification": "d8d96ef1611f8c46e76e38f3f44d1b2fb3c439ce364e6578c75816876876b5a6",
        "09-publication": "d3b40660c0c7dffcd1f90966f43c9a40aed02a5be9f99cb25b08ad0765e6da83",
        "10-temporal-loop": "6e5ab570ae8b24e92f483734c15f6cebcc23c996fc219ff83edf93181f5e1490",
    }

    def copied(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        target = Path(temporary.name).joinpath(*recipes.DIRECTORY)
        source = recipes.resources.files("urt_artifact_graph").joinpath(*recipes.DIRECTORY)
        shutil.copytree(source, target)
        patch = mock.patch.object(recipes.resources, "files", return_value=Path(temporary.name))
        patch.start()
        self.addCleanup(patch.stop)
        return target

    def test_bytes_match_the_original_kit(self):
        found = {name.removesuffix(".cotutorial.md"): sha256(raw).hexdigest()
                 for name, raw in recipes.load_recipes().items()}
        self.assertEqual(found, self.ORIGINALS)

    def test_changed_missing_and_extra_files_are_rejected(self):
        target = self.copied()
        path = target / "05-cache.cotutorial.md"
        raw = path.read_bytes()
        path.write_bytes(raw + b"\n")
        with self.assertRaisesRegex(ValueError, "recipe-changed"):
            recipes.load_recipes()
        path.unlink()
        with self.assertRaisesRegex(ValueError, "recipe-file-set"):
            recipes.load_recipes()
        path.write_bytes(raw)
        (target / "11-extra.cotutorial.md").write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "recipe-file-set"):
            recipes.load_recipes()

    def test_lock_cannot_replace_the_original_pin(self):
        target = self.copied()
        lock = json.loads((target / "recipes.lock.json").read_text())
        path = target / lock["recipes"][0]["path"]
        path.write_bytes(path.read_bytes() + b"\n")
        lock["recipes"][0]["sha256"] = sha256(path.read_bytes()).hexdigest()
        (target / "recipes.lock.json").write_text(json.dumps(lock))
        with self.assertRaisesRegex(ValueError, "recipe-changed"):
            recipes.load_recipes()

    def test_only_local_read_probes_are_accepted(self):
        raw = recipes.load_recipes()["01-inventory.cotutorial.md"].decode()
        row = dict(id="urt-integration-kit-01-inventory", check="checks/01-inventory.json")
        recipes.read_only_plan(raw.encode(), row)
        for before, after in (('"kind": "read"', '"kind": "run"'),
                              ('"requires_grant": false', '"requires_grant": true'),
                              ('"type": "file_contains"', '"type": "shell"'),
                              ('"path": "checks/01-inventory.json"', '"path": "../outside.json"'),
                              ('"depends_on": []', '"depends_on": [], "command": "true"')):
            with self.subTest(after=after), self.assertRaisesRegex(ValueError, "recipe-not-read-only"):
                self.assertIn(before, raw)
                recipes.read_only_plan(raw.replace(before, after, 1).encode(), row)


if __name__ == "__main__":
    unittest.main()
