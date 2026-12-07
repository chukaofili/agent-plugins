"""Tests for skills/ssa-apply/scripts/ssa_apply.py, against a fake `git` and `gh`."""

import base64
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "plugins/coding-protocol/skills/ssa-apply/scripts/ssa_apply.py"
spec = importlib.util.spec_from_file_location("ssa_apply", SCRIPT)
ssa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ssa)

CONFIG = {"ask_paths": ["**/migrations/**", "src/auth/*.ts"]}


class FakeGit:
    def __init__(self, files, config=CONFIG):
        self.files, self.config = files, config

    def __call__(self, args):
        if args[0] == "show":
            if self.config is None:
                raise ssa.GitError("does not exist")
            return json.dumps(self.config)
        assert args[:2] == ["diff", "--name-only"]
        return "\n".join(self.files)


class FakeGh:
    def __init__(self, files, labels=(), body="## Show\nLook here.", config=CONFIG):
        self.files, self.labels, self.body, self.config = files, list(labels), body, config
        self.writes = []

    def __call__(self, args, payload=None):
        method, path = args[1], args[2]
        if method == "GET" and path == "/repos/o/r/pulls/7":
            return {"body": self.body, "base": {"ref": "main"},
                    "labels": [{"name": n} for n in self.labels + ["bug"]]}
        if method == "GET" and path.startswith("/repos/o/r/pulls/7/files"):
            return [{"filename": f} for f in self.files]
        if method == "GET":
            assert path == "/repos/o/r/contents/.github/coding-protocol.json?ref=main"
            if self.config is None:
                raise ssa.GhError("HTTP 404")
            return {"content": base64.b64encode(json.dumps(self.config).encode()).decode()}
        self.writes.append((method, path, payload))
        return {}


class Base(unittest.TestCase):
    def use(self, git=None, gh=None):
        for name, fake in (("git", git), ("gh", gh)):
            if fake is not None:
                original = getattr(ssa, name)
                setattr(ssa, name, fake)
                self.addCleanup(setattr, ssa, name, original)
        return gh

    def body_file(self, text):
        f = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False)
        f.write(text)
        f.close()
        self.addCleanup(Path(f.name).unlink)
        return f.name


class Audit(Base):
    def test_files_on_the_ask_list_force_an_ask(self):
        self.use(git=FakeGit(["db/migrations/0042.sql", "src/auth/login.ts", "src/auth/deep/x.ts", "README.md"]))
        out = ssa.audit("main")
        self.assertEqual(out["ask_paths_matched"], ["db/migrations/0042.sql", "src/auth/login.ts"])
        self.assertEqual((out["forced_label"], out["changed_files"]), ("ssa-ask", 4))

    def test_nothing_forced_without_a_match_or_a_config(self):
        self.use(git=FakeGit(["README.md"]))
        self.assertIsNone(ssa.audit("main")["forced_label"])
        self.use(git=FakeGit(["db/migrations/1.sql"], config=None))
        self.assertIsNone(ssa.audit("main")["forced_label"])

    def test_the_github_folder_is_always_an_ask_like_the_gate(self):
        self.use(git=FakeGit([".github/workflows/ci.yml"], config=None))
        self.assertEqual(ssa.audit("main")["forced_label"], "ssa-ask")

    def test_globs_match_like_the_gates_node_matcher(self):
        cases = [("db/migrations/0042.sql", "**/migrations/**", True), ("migrations/1.sql", "**/migrations/**", True),
                 ("src/auth/login.ts", "src/auth/*.ts", True), ("src/auth/deep/x.ts", "src/auth/*.ts", False),
                 (".github/x", "**/*", False), ("a/.hidden/b", "**/b", False), (".github/a/b.yml", ".github/**", True),
                 (".env", "*", False), ("a/.env", "**/.env", True), ("c.sql", "**/*.sql", True),
                 ("docs", "docs/**", False), ("x/migrations", "**/migrations/**", False), ("a.ts", "a.[tj]s", True)]
        for path, glob, expected in cases:
            self.assertEqual(ssa.matches(path, glob), expected, (path, glob))

    def test_checks_the_body_carries_the_labels_section(self):
        self.use(git=FakeGit(["README.md"]))
        self.assertEqual(ssa.audit("main", "ssa-show", self.body_file("## Show\nnote"))["body_problems"], [])
        self.assertTrue(ssa.audit("main", "ssa-show", self.body_file("### Show\nnote"))["body_problems"])
        self.assertTrue(ssa.audit("main", "ssa-ship", self.body_file("## Ask\nq?"))["body_problems"])


class Label(Base):
    def test_sets_one_label_and_removes_the_other(self):
        gh = self.use(gh=FakeGh(["src/x.ts"], labels=["ssa-ship"]))
        ssa.label("o/r", 7, "ssa-show", reason="it adds a new pattern")
        self.assertEqual(gh.writes, [
            ("DELETE", "/repos/o/r/issues/7/labels/ssa-ship", None),
            ("POST", "/repos/o/r/issues/7/labels", {"labels": ["ssa-show"]}),
            ("POST", "/repos/o/r/issues/7/comments",
             {"body": "Relabelled `ssa-ship` → `ssa-show`: it adds a new pattern"})])

    def test_first_label_needs_no_reason_and_posts_no_comment(self):
        gh = self.use(gh=FakeGh(["src/x.ts"]))
        ssa.label("o/r", 7, "ssa-show")
        self.assertEqual(gh.writes, [("POST", "/repos/o/r/issues/7/labels", {"labels": ["ssa-show"]})])

    def test_refusals(self):
        cases = [
            (FakeGh(["db/migrations/1.sql"]), "ssa-show", None),       # ask list
            (FakeGh(["src/x.ts"], body="no section"), "ssa-show", None),  # missing section
            (FakeGh(["src/x.ts"], labels=["ssa-ship"]), "ssa-show", None),  # relabel without a reason
            (FakeGh(["src/x.ts"]), "ssa-maybe", None),                  # not a label
        ]
        for gh, wanted, reason in cases:
            self.use(gh=gh)
            with self.assertRaises(ssa.Refused):
                ssa.label("o/r", 7, wanted, reason=reason)
            self.assertEqual(gh.writes, [])

    def test_an_ask_is_always_allowed_by_the_ask_list(self):
        gh = self.use(gh=FakeGh(["db/migrations/1.sql"], body="## Ask\nSafe under load?"))
        ssa.label("o/r", 7, "ssa-ask")
        self.assertEqual(gh.writes, [("POST", "/repos/o/r/issues/7/labels", {"labels": ["ssa-ask"]})])


if __name__ == "__main__":
    unittest.main()
