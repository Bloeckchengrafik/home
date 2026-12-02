import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import cli
import native
from deployment import State, UserDeployment
from model import Error, File, claims, parse_module, qualify
from planning import extension_offers, make_plan
from sources import Sources


def module(key, manifest="", **entries):
    return parse_module(key, manifest.encode(), entries)


class ModelTests(unittest.TestCase):
    def test_actions_require_a_regular_executable_script(self):
        manifest = '[actions]\nsetup="Set up tool"'
        command = b"#!/bin/sh\nexit 0\n"
        for entries in ({}, {"actions/setup": File(0o644, command)},
                        {"actions/setup": File(0o777, target="../other")},
                        {"actions/setup": File(0o755, b"missing shebang")}):
            with self.subTest(entries=entries), self.assertRaisesRegex(Error, "executable script"):
                module("public:test", manifest, **entries)
        parsed = module("public:test", manifest, **{"actions/setup": File(0o755, command)})
        self.assertEqual(parsed.actions["setup"], ("Set up tool", command))

    def test_graph_cross_source_and_extension(self):
        graph = {
            "public:core": module("public:core", '[depends.packages]\ncommon=["jq"]'),
            "public:ssh": module("public:ssh", '[depends]\nmodules=["core"]'),
            "private:ssh-extra": module("private:ssh-extra", '[extends]\nmodules=["public:ssh"]'),
        }
        empty = {"records": {}}
        plan, order, _ = make_plan("system", empty, ["private:ssh-extra"], graph,
                                   lambda _: True, set(), "debian")
        self.assertEqual(order, ["public:core", "public:ssh", "private:ssh-extra"])
        self.assertEqual(plan["private:ssh-extra"]["package_dependencies"], ["personal-home-public.core"])
        self.assertEqual(extension_offers(graph, order[:2]), {"private:ssh-extra": ["public:ssh"]})
        graph["public:core"].dependencies = ("public:ssh",)
        with self.assertRaisesRegex(Error, "cycle"):
            make_plan("user", empty, ["public:ssh"], graph, lambda _: True, set(), None)
        with self.assertRaisesRegex(Error, "ambiguous"):
            qualify("ssh", ["public:ssh", "private:ssh"])
        graph["public:core"].dependencies = ("missing",)
        with self.assertRaisesRegex(Error, "missing"):
            make_plan("user", empty, ["public:ssh"], graph, lambda _: True, set(), None)

    def test_paths_and_metadata(self):
        for entries in (
            {"rootfs/../escape": File(0o644)},
            {"rootfs/etc/file": File(0o4755)},
            {"homefs/link": File(0o777, target="../escape")},
            {"homefs/link": File(0o777, target="/etc/passwd")},
        ):
            with self.subTest(entries=entries), self.assertRaises(Error):
                module("public:test", **entries)
        with self.assertRaises(Error):
            module("public:test", '[files]\nconfig=["etc/absent"]')
        with self.assertRaises(Error):
            module("public:test", '[depends.packages]\ncommon=["--force"]')
        with self.assertRaisesRegex(Error, "File/directory"):
            claims({"one": ["a"], "two": ["a/b"]})
        with self.assertRaisesRegex(Error, "Destination conflict"):
            claims({"one": ["a"], "two": ["a"]})

    def test_fingerprints_and_nfpm(self):
        conf = '[files]\nconfig=["etc/test"]'
        files = {"rootfs/etc/test": File(0o640, b"one"), "rootfs/etc/link": File(0o777, target="test")}
        first = module("public:test", conf, **files)
        for replacement in (File(0o644, b"one"), File(0o640, b"two")):
            other = module("public:test", conf, **(files | {"rootfs/etc/test": replacement}))
            self.assertNotEqual(first.fingerprint("system"), other.fingerprint("system"))
            self.assertEqual(first.fingerprint("user"), other.fingerprint("user"))
        self.assertEqual(first.fingerprint("system"), module("public:test", conf, **dict(reversed(list(files.items())))).fingerprint("system"))
        with tempfile.TemporaryDirectory() as tmp:
            for family, expected in (("arch", "config"), ("fedora", "config|noreplace"), ("debian", "config")):
                spec = native.config(first, family, "1.0.10", ["jq"], Path(tmp))
                self.assertEqual(spec["depends"], ["jq"])
                self.assertEqual(spec["contents"][0], {"src": "test", "dst": "/etc/link", "type": "symlink"})
                self.assertEqual(spec["contents"][1]["type"], expected)
                self.assertEqual(spec["contents"][1]["file_info"]["mode"], 0o640)

    def test_distro_and_versions(self):
        for release, family in [('ID=cachyos', 'arch'), ('ID=arch', 'arch'), ('ID=fedora', 'fedora'),
                                ('ID=ubuntu', 'debian'), ('ID=other\nID_LIKE="x debian"', 'debian')]:
            self.assertEqual(native.distro(release), family)
        self.assertEqual(native.version(15, "1.0.20-1", now=10), (21, "1.0.21"))
        self.assertEqual(native.version(21, now=10), (22, "1.0.22"))


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.repo = self.base / "repo"
        self.repo.mkdir()
        (self.repo / "sources.toml").write_text('[sources.public]\npath="."\n')
        self.state = State(self.base / "state")
        self.user = UserDeployment(self.home, self.state, self.base / "data")
        self.cache = self.base / "cache"

    def git(self, *args):
        return subprocess.run(["git", "-c", "commit.gpgsign=false", "-C", str(self.repo), *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def operate(self, *args):
        with self.state.locked():
            cli.operate(cli.parser().parse_args(args), self.state, Sources(self.repo, self.cache),
                        self.user, self.cache)

    def test_user_snapshots_adoption_update_and_remove(self):
        folder = self.repo / "modules/test/homefs/.config/test"
        folder.mkdir(parents=True)
        (folder.parent.parent.parent / "module.toml").write_text("")
        (folder / "main").write_text("one")
        parent = self.home / ".config/test"
        parent.mkdir(parents=True)
        dest = parent / "main"
        dest.write_text("original")
        (parent / "unrelated").write_text("keep")
        with self.assertRaisesRegex(Error, "Unmanaged"):
            self.operate("install", "test", "--user-only", "-y")
        self.operate("install", "test", "--user-only", "--adopt", "-y")
        self.assertEqual(dest.read_text(), "one")
        self.assertEqual(next(parent.glob(".main.home-backup-*")).read_text(), "original")
        original = dest.readlink()
        (folder / "main").write_text("two")
        self.assertEqual(dest.read_text(), "one")
        self.git("init")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-m", "candidate")
        (folder / "main").write_text("dirty checkout")
        before = self.state.file.read_bytes()
        with patch("native.query", side_effect=AssertionError), patch("native.build", side_effect=AssertionError):
            self.operate("check", "--user-only")
        self.assertEqual(self.state.file.read_bytes(), before)
        self.assertEqual(dest.readlink(), original)
        self.operate("update", "--user-only", "-y")
        self.assertEqual(dest.read_text(), "two")
        self.assertEqual((folder / "main").read_text(), "dirty checkout")
        dest.unlink()
        dest.write_text("replacement")
        self.operate("remove", "test", "--user-only", "-y")
        self.assertEqual(dest.read_text(), "replacement")
        self.assertEqual((parent / "unrelated").read_text(), "keep")

    def test_optional_sources_and_explicit_fetch(self):
        self.git("init")
        folder = self.repo / "modules/test"
        folder.mkdir(parents=True)
        (folder / "module.toml").write_text("")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-m", "source")
        config = self.repo / "sources.local.toml"
        config.write_text('[sources.private]\nurl="./missing"\noptional=true\n')
        sources = Sources(self.repo, self.cache)
        modules, unavailable = sources.load(candidates=True, fetch=True)
        self.assertEqual(set(modules), {"public:test"})
        self.assertEqual(unavailable, {"private"})
        config.write_text('[sources.private]\nurl="."\noptional=true\n')
        sources = Sources(self.repo, self.cache)
        self.assertIsNotNone(sources.revision("private", True))
        modules, unavailable = sources.load()
        self.assertIn("private:test", modules)
        record = {"deps": [], "paths": ["private"], "fingerprint": "prior"}
        desired, _, _ = make_plan("user", {"records": {"private:old": record}}, [],
                                  modules, lambda _: True, {"private"}, None)
        self.assertEqual(desired, {"private:old": record})

    def test_sha256_source_replaces_empty_sha1_cache(self):
        upstream = self.base / "sha256-source"
        upstream.mkdir()
        (upstream / "modules/test").mkdir(parents=True)
        (upstream / "modules/test/module.toml").write_text("")
        subprocess.run(["git", "init", "-q", "--object-format=sha256", str(upstream)], check=True)
        subprocess.run(["git", "-C", str(upstream), "add", "."], check=True)
        subprocess.run(["git", "-C", str(upstream), "-c", "commit.gpgsign=false",
                        "-c", "user.name=Test", "-c", "user.email=test@example.test",
                        "commit", "-qm", "source"], check=True)
        (self.repo / "sources.local.toml").write_text('[sources.private]\nurl="../sha256-source"\n')
        sources = Sources(self.repo, self.cache)
        cached = sources.location("private")
        cached.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "--bare", "--object-format=sha1", str(cached)], check=True)
        self.assertEqual(len(sources.revision("private", True)), 64)
        self.assertIn("private:test", sources.load()[0])

    def test_upstream_fetch_preserves_dirty_tree_and_extension_needs_approval(self):
        module_dir = self.repo / "modules/test"
        module_dir.mkdir(parents=True)
        manifest = module_dir / "module.toml"
        manifest.write_text('[module]\ndescription="initial"\n')
        self.git("init", "-b", "main")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.test", "commit", "-m", "initial")

        upstream = self.base / "upstream"
        subprocess.run(["git", "clone", "-q", str(self.repo), str(upstream)], check=True)
        self.git("remote", "add", "origin", str(upstream))
        self.git("fetch", "origin")
        self.git("branch", "--set-upstream-to=origin/main")
        self.operate("install", "test", "--user-only", "-y")
        old_head = self.git("rev-parse", "HEAD")
        manifest.write_text('[module]\ndescription="uncommitted local edit"\n')

        extension = upstream / "modules/addon"
        extension.mkdir()
        (extension / "module.toml").write_text('[extends]\nmodules=["public:test"]\n')
        (upstream / "modules/test/module.toml").write_text('[module]\ndescription="upstream"\n')
        subprocess.run(["git", "-C", str(upstream), "add", "."], check=True)
        subprocess.run(["git", "-C", str(upstream), "-c", "commit.gpgsign=false",
                        "-c", "user.name=Test", "-c", "user.email=test@example.test",
                        "commit", "-qm", "new"], check=True)
        before = self.state.file.read_bytes()
        self.operate("check", "--user-only")
        self.assertEqual(self.state.file.read_bytes(), before)
        self.operate("update", "--user-only", "-y")
        self.assertNotIn("public:addon", self.state.read()["user"]["records"])
        self.operate("update", "--user-only", "--with-extension", "addon", "-y")
        self.assertIn("public:addon", self.state.read()["user"]["roots"])
        self.assertIn("uncommitted local edit", manifest.read_text())
        self.assertEqual(self.git("rev-parse", "HEAD"), old_head)

    def test_native_application_and_unchanged_plan(self):
        example = self.repo / "modules/test"
        example.mkdir(parents=True)
        (example / "module.toml").write_text('[depends.packages]\ncommon=["jq"]\n')
        database = {}

        def build(cache, module, family, release, deps):
            self.assertEqual(deps, ["jq"])
            return (module.id, release + "-1")

        def install(family, artifacts):
            database.update(artifacts)

        def remove(family, keys):
            for key in keys:
                del database[key]

        with (patch("native.distro", return_value="debian"),
              patch("native.query", side_effect=lambda family, key: database.get(key)),
              patch("native.build", side_effect=build) as builder,
              patch("native.install", side_effect=install) as installer,
              patch("native.remove", side_effect=remove)):
            self.operate("install", "test", "--system-only", "-y")
            first = database["public:test"]
            self.operate("install", "test", "--system-only", "-y")
            self.assertEqual(database["public:test"], first)
            builder.assert_called_once()
            installer.assert_called_once()
            self.operate("remove", "test", "--system-only", "-y")
            self.assertFalse(database)
            self.assertFalse(self.state.read()["system"]["records"])

    def test_git_action_defers_then_runs_on_an_unchanged_install(self):
        built_in = Path(__file__).resolve().parents[1] / "modules/git"
        shutil.copytree(built_in, self.repo / "modules/git")
        config = self.home / ".gitconfig"
        config.write_text("[user]\n\tname = Local Name\n")

        args = ("install", "git", "--user-only", "-y")
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input") as prompt:
            self.operate(*args, "--dry-run")
            prompt.assert_not_called()
            prompt.return_value = "~"
            self.operate(*args)
            prompt.assert_called_once()
            self.assertNotIn("actions", self.state.read())
            self.assertNotIn("include", config.read_text())
            prompt.reset_mock()

            prompt.return_value = "y"
            self.operate(*args)
            prompt.assert_called_once()
            self.assertEqual(self.state.read()["actions"], {"public:git/add-include": "completed"})
            self.assertIn("name = Local Name", config.read_text())
            self.assertEqual(config.read_text().count("personal-home.gitconfig"), 1)
            prompt.reset_mock()

            self.operate(*args)
            prompt.assert_not_called()

        # The script itself is also safe to retry after an interrupted state write.
        subprocess.run([built_in / "actions/add-include"], env=dict(os.environ, HOME=str(self.home)), check=True)
        self.assertEqual(config.read_text().count("personal-home.gitconfig"), 1)

    def test_never_and_noninteractive_action_choices(self):
        built_in = Path(__file__).resolve().parents[1] / "modules/git"
        shutil.copytree(built_in, self.repo / "modules/git")
        args = ("install", "git", "--user-only", "-y")
        with patch("sys.stdin.isatty", return_value=False), patch("builtins.input") as prompt:
            self.operate(*args)
            prompt.assert_not_called()
        self.assertNotIn("actions", self.state.read())
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="n") as prompt:
            self.operate(*args)
            self.operate("remove", "git", "--user-only", "-y")
            self.operate(*args)
            prompt.assert_called_once()
        self.assertEqual(self.state.read()["actions"], {"public:git/add-include": "never"})
        self.assertFalse((self.home / ".gitconfig").exists())

    def test_link_journal_recovers_after_interruption(self):
        after = {"target": str(self.base / "snapshot"), "module": "public:test"}
        with self.state.locked() as data:
            data["link_pending"] = {"path": "nested/file", "before": None, "after": after}
            self.state.save()
        with self.state.locked() as data:
            self.user.recover()
            self.assertEqual(data["links"], {"nested/file": after})
            self.assertNotIn("link_pending", data)
            self.assertEqual(os.readlink(self.home / "nested/file"), after["target"])

    def test_native_transaction_records_only_installed_or_partial(self):
        record = {"version": "1.0.9-1", "package": True}
        entries = {f"public:{key}": {"version": record["version"], "record": record}
                   for key in ("first", "partial", "missing")}
        with self.state.locked() as data:
            data["native_pending"] = {"family": "debian", "entries": entries}
            self.state.save()
        with self.state.locked() as data, patch("native.query", side_effect=["1.0.9-1", None, "partial:1.0.9-1"]):
            cli.reconcile_native(self.state, "debian")
            self.assertEqual(set(data["system"]["records"]), {"public:first", "public:partial"})
            self.assertNotIn("native_pending", data)


if __name__ == "__main__":
    unittest.main()
