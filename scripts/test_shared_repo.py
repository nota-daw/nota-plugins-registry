import unittest
from unittest.mock import patch

import add
import registry as reg


class SharedRepoTests(unittest.TestCase):
    def setUp(self):
        self.group = []
        self.release = {"assets": []}
        for name in ("one", "two"):
            filename = f"linux-{name}.zip"
            self.release["assets"].append({"name": filename})
            self.group.append({
                "id": name, "repo": "https://github.com/org/plugins",
                "assetPattern": f"*-{name}.zip",
                "versions": [{"assets": {"linux-x64": {"url": f"https://example.org/{filename}"}}}],
            })

    def select(self, pid):
        with patch.object(reg, "load_manifests", return_value=list(enumerate(self.group))):
            return add.release_assets(self.release, {"org/plugins"}, pid)

    def test_updates_only_requested_plugin(self):
        self.assertEqual(reg.shared_repo_errors("org/plugins", self.group), [])
        self.assertEqual(self.select("two"), [{"name": "linux-two.zip"}])
        for pid in (None, "other"):
            with self.assertRaises(add.Skip):
                self.select(pid)

    def test_ambiguous_patterns_block_validation_and_updates(self):
        self.group[0]["assetPattern"] = "*.zip"
        self.assertTrue(reg.shared_repo_errors("org/plugins", self.group))
        with self.assertRaises(add.Skip):
            self.select("one")

    def test_shared_repos_require_explicit_patterns(self):
        del self.group[0]["assetPattern"]
        self.assertTrue(reg.shared_repo_errors("org/plugins", self.group))
        self.group.pop()
        self.assertEqual(self.select(None), self.release["assets"])
