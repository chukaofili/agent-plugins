"""Tests for skills/ssa-apply/scripts/ssa_apply.py, against a fake `git` and `gh`."""

import base64
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "plugins/coding-protocol/skills/ssa-apply/scripts/ssa_apply.py"
spec = importlib.util.spec_from_file_location("ssa_apply", SCRIPT)
ssa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ssa)

CONFIG = {"ask_paths": ["**/migrations/**", "src/auth/*.ts"]}


def node_has_matches_glob():
    """Node 22.5 or later: path.matchesGlob, which the merge gate uses."""
    node = shutil.which("node")
    probe = "process.exit(typeof require('node:path').matchesGlob === 'function' ? 0 : 1)"
    return bool(node) and subprocess.run([node, "-e", probe], capture_output=True).returncode == 0


NEEDS_GATE_NODE = unittest.skipUnless(node_has_matches_glob(), "needs node 22.5+, as the merge gate does")


POLICY = "origin/main:.github/coding-protocol.json"  # the default branch, never the diff base


class FakeGit:
    """config: a dict, None for no config file, or "broken" for one that won't parse."""

    def __init__(self, files, config=CONFIG):
        self.files, self.config = files, config

    def __call__(self, args):
        if args[0] == "symbolic-ref":
            return "origin/main\n"
        if args[0] == "rev-parse":
            return "abc\n"
        if args[0] == "cat-file":
            assert args[2] == POLICY, args
            if self.config is None:
                raise ssa.GitError("does not exist")
            return ""
        if args[0] == "show":
            assert args[1] == POLICY, args
            return "{not json" if self.config == "broken" else json.dumps(self.config)
        assert args[0] == "diff" and "-z" in args, args
        return "".join(f + "\0" for f in self.files)


class FakeGh:
    """config: a dict, None (404), "broken" (won't parse) or "down" (a failed read)."""

    def __init__(self, files, labels=(), body="## Show\nLook here.", config=CONFIG):
        self.files, self.labels, self.body, self.config = files, list(labels), body, config
        self.writes = []

    def __call__(self, args, payload=None):
        method, path = args[1], args[2]
        if method == "GET" and path == "/repos/o/r":
            return {"default_branch": "main"}
        if method == "GET" and path == "/repos/o/r/pulls/7":
            # A stacked PR: its base is the stage below, not the default branch.
            return {"body": self.body, "base": {"ref": "feat/stage-1"},
                    "labels": [{"name": n} for n in self.labels + ["bug"]]}
        if method == "GET" and path.startswith("/repos/o/r/pulls/7/files"):
            page = int(path.rsplit("page=", 1)[1])
            return [{"filename": f[0], "previous_filename": f[1]} if isinstance(f, tuple) else {"filename": f}
                    for f in self.files[(page - 1) * 100:page * 100]]
        if method == "GET":
            assert path == "/repos/o/r/contents/.github/coding-protocol.json?ref=main"
            if self.config is None:
                raise ssa.GhError("gh: Not Found (HTTP 404)")
            if self.config == "down":
                raise ssa.GhError("gh: Server Error (HTTP 502)")
            text = "{not json" if self.config == "broken" else json.dumps(self.config)
            return {"content": base64.b64encode(text.encode()).decode()}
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
                 ("docs", "docs/**", False), ("x/migrations", "**/migrations/**", False), ("a.ts", "a.[tj]s", True),
                 ("db/migrations/0042.sql", "db/{migrations,seeds}/**", True),
                 ("db/docs/guide.md", "db/{migrations,seeds}/**", False), ("a/x.js", "{a,b}/*.{ts,js}", True)]
        for path, glob, expected in cases:
            self.assertEqual(ssa.matches(path, glob), expected, (path, glob))

    @NEEDS_GATE_NODE
    def test_agrees_with_the_gates_own_matcher(self):
        cases = [[p, g] for p in ("db/migrations/0042.sql", "db/docs/guide.md", "migrations/1.sql", ".github/a.yml",
                                  "src/auth/x.ts", "src/auth/a/b.ts", "a/.env", "docs", "docs/a.md", "x/billing",
                                  "docs/fileq.md", "docs/file5.md", "docs/].md", "docs/[a].md",
                                  "src/auth/login.ts", "src/docs/login.ts", "src/😀.ts", "src/ab.ts", "src/abc.ts")
                 for g in ("**/migrations/**", "db/{migrations,seeds}/**", ".github/**", "src/auth/*.ts",
                           "**/.env", "docs/**", "**/billing/**", "**/*.{sql,md}", "{src,db}/**",
                           "docs/file[^0-9].md", "docs/file[!0-9].md", "docs/[]a].md", "docs/[[]a].md",
                           "src//auth/*.ts", "src/./auth/*.ts", "src/auth//*.ts", "**//auth/*.ts", "src/**/./*.ts",
                           "./src/auth/*.ts", "/src/auth/*.ts", "src/auth/*.ts/",
                           "src/??.ts", "src/?.ts", "src/*.ts", "src/[😀].ts")]
        script = ("const {matchesGlob} = require('node:path');"
                  "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(([p, g]) => matchesGlob(p, g))))")
        node = json.loads(subprocess.run(["node", "-e", script, json.dumps(cases)],
                                         capture_output=True, text=True, check=True).stdout)
        self.assertEqual([ssa.matches(p, g) for p, g in cases], node)

    def test_refuses_a_pattern_it_cannot_match_like_the_gate(self):
        for glob in ("+(a|b).ts", "migrations/v{1..3}/**", "x/{a..c}/*", "docs/[[:alpha:]].md", "docs/\\*.md",
                     "src/x/../auth/*.ts"):
            with self.assertRaises(ssa.Refused, msg=glob):
                ssa.matches("migrations/v2/a.sql", glob)

    def test_policy_comes_from_the_default_branch_not_the_diff_base(self):
        self.use(git=FakeGit(["db/migrations/1.sql"]))  # the fake only serves the config from origin/main
        self.assertEqual(ssa.audit("feat/stage-1")["forced_label"], "ssa-ask")

    def test_a_config_that_will_not_parse_is_an_error_not_an_empty_list(self):
        self.use(git=FakeGit(["db/migrations/1.sql"], config="broken"))
        with self.assertRaises(ssa.ConfigError):
            ssa.audit("main")

    def test_a_heading_alone_or_a_placeholder_is_not_a_section(self):
        self.use(git=FakeGit(["README.md"]))
        for draft in ("## Show\n", "## Show\n\n<!-- What should the reviewer look at? -->\n\n## Testing\nran it",
                      "## Show\n# Testing\nran it"):
            self.assertTrue(ssa.audit("main", "ssa-show", self.body_file(draft))["body_problems"], draft)

    def test_a_hash_line_in_a_code_fence_is_part_of_the_note(self):
        self.use(git=FakeGit(["README.md"]))
        # A template example in a fence is code: its "## Ask" is not a second section.
        draft = "## Show\nThe template:\n\n~~~md\n## Ask\nIs this safe?\n~~~\n\n# Testing\nran it"
        self.assertEqual(ssa.audit("main", "ssa-show", self.body_file(draft))["body_problems"], [])
        self.assertTrue(ssa.audit("main", "ssa-show", self.body_file("## Show\n# Testing\n```sh\nx\n```"))["body_problems"])

    def test_a_hidden_placeholder_is_hidden_whole_fences_and_headings_too(self):
        self.use(git=FakeGit(["README.md"]))
        empty = "## Show\n<!--\nFor example:\n```\nsee retry.ts\n```\n-->\n\n# Testing\nran it"
        self.assertTrue(ssa.audit("main", "ssa-show", self.body_file(empty))["body_problems"])
        # A "## Ask" inside a hidden comment is not a second section.
        hidden = "## Show\nLook at the retry.\n<!--\n## Ask\n-->\n# Testing\nran it"
        self.assertEqual(ssa.audit("main", "ssa-show", self.body_file(hidden))["body_problems"], [])

    def test_checks_the_body_carries_the_labels_section(self):
        self.use(git=FakeGit(["README.md"]))
        self.assertEqual(ssa.audit("main", "ssa-show", self.body_file("## Show\nnote"))["body_problems"], [])
        self.assertTrue(ssa.audit("main", "ssa-show", self.body_file("### Show\nnote"))["body_problems"])
        self.assertTrue(ssa.audit("main", "ssa-ship", self.body_file("## Ask\nq?"))["body_problems"])

    def test_an_ask_question_is_optional(self):
        self.use(git=FakeGit(["README.md"]))
        self.assertEqual(ssa.audit("main", "ssa-ask", self.body_file("no section"))["body_problems"], [])
        self.assertEqual(ssa.audit("main", "ssa-ask", self.body_file("## Ask\nSafe?"))["body_problems"], [])
        self.assertTrue(ssa.audit("main", "ssa-ask", self.body_file("## Show\nnote"))["body_problems"])

    def test_a_review_carries_no_show_or_ask_section(self):
        self.use(git=FakeGit(["README.md"]))
        self.assertEqual(ssa.audit("main", "ssa-review", self.body_file("Adds retries."))["body_problems"], [])
        self.assertTrue(ssa.audit("main", "ssa-review", self.body_file("## Ask\nSafe?"))["body_problems"])
        self.assertTrue(ssa.audit("main", "ssa-review", self.body_file("## Show\nnote"))["body_problems"])


class Matcher(Base):
    """The gate's own matcher when node is there; the Python copy when not."""

    def config(self, *globs):
        return json.dumps({"ask_paths": list(globs)})

    def without_node(self, path=None):
        original = ssa.find_node
        ssa.find_node = lambda: path
        self.addCleanup(setattr, ssa, "find_node", original)

    @NEEDS_GATE_NODE
    def test_uses_the_gates_own_matcher_when_node_is_there(self):
        # An extglob the Python copy refuses: node matches it like the gate.
        self.assertEqual(ssa.on_ask_list(["a.ts", "c.ts"], self.config("+(a|b).ts")), (["a.ts"], "node"))
        self.assertEqual(ssa.on_ask_list(["src/😀.ts"], self.config("src/??.ts")), (["src/😀.ts"], "node"))

    def test_falls_back_to_the_python_copy_without_node(self):
        self.without_node()
        self.assertEqual(ssa.on_ask_list(["db/x.sql", "a.md"], self.config("**/*.sql")), (["db/x.sql"], "python"))
        with self.assertRaises(ssa.Refused):
            ssa.on_ask_list(["a.ts"], self.config("+(a|b).ts"))

    @unittest.skipUnless(shutil.which("false"), "needs a command that fails")
    def test_falls_back_when_node_cannot_match(self):
        # An old node without path.matchesGlob fails; the Python copy answers.
        self.without_node(shutil.which("false"))
        self.assertEqual(ssa.on_ask_list(["db/x.sql"], self.config("**/*.sql")), (["db/x.sql"], "python"))

    def test_audit_says_which_matcher_answered(self):
        self.without_node()
        self.use(git=FakeGit(["README.md"]))
        self.assertEqual(ssa.audit("main")["matcher"], "python")


class AuditWithRealGit(Base):
    """Against a real repository: what git prints, not what a fake assumes."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        cwd = os.getcwd()
        os.chdir(self.dir)
        self.addCleanup(os.chdir, cwd)
        def g(*args):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)
        self.g = g
        g("init", "-q", "-b", "main")
        Path(".github").mkdir()
        Path(".github/coding-protocol.json").write_text(json.dumps({"ask_paths": ["db/migrations/**"]}))
        Path("db/migrations").mkdir(parents=True)
        Path("db/migrations/001.sql").write_text("create table t (id int);\n")
        g("add", "-A")
        g("commit", "-q", "-m", "base")
        g("update-ref", "refs/remotes/origin/main", "main")
        g("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        g("checkout", "-q", "-b", "feat")

    def test_a_non_ascii_path_still_matches(self):
        Path(".github/café.yml").write_text("x: 1\n")
        self.g("add", "-A")
        self.g("commit", "-q", "-m", "c")
        self.assertEqual(ssa.audit("main")["ask_paths_matched"], [".github/café.yml"])

    def test_a_file_moved_off_the_ask_list_still_counts(self):
        Path("docs").mkdir()
        self.g("mv", "db/migrations/001.sql", "docs/001.sql")
        self.g("commit", "-q", "-m", "move")
        self.assertEqual(ssa.audit("main")["forced_label"], "ssa-ask")

    def test_a_missing_default_branch_is_an_error_not_no_config(self):
        self.g("update-ref", "-d", "refs/remotes/origin/main")
        with self.assertRaises(ssa.ConfigError):
            ssa.audit("main")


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
            (FakeGh(["db/migrations/1.sql"], body=""), "ssa-review", None),  # ask list: review never stands in
            (FakeGh(["src/x.ts"], body="no section"), "ssa-show", None),  # missing section
            (FakeGh(["src/x.ts"], labels=["ssa-ship"]), "ssa-show", None),  # relabel without a reason
            (FakeGh(["src/x.ts"]), "ssa-maybe", None),                  # not a label
            (FakeGh(["src/x.ts"], body="## Show\n"), "ssa-show", None),     # a heading with no note
        ]
        for gh, wanted, reason in cases:
            self.use(gh=gh)
            with self.assertRaises(ssa.Refused):
                ssa.label("o/r", 7, wanted, reason=reason)
            self.assertEqual(gh.writes, [])

    def test_a_file_moved_off_the_ask_list_still_counts(self):
        gh = self.use(gh=FakeGh([("docs/001.sql", "db/migrations/001.sql")]))
        with self.assertRaises(ssa.Refused):
            ssa.label("o/r", 7, "ssa-show")
        self.assertEqual(gh.writes, [])

    def test_a_file_list_github_cut_short_needs_an_ask(self):
        gh = self.use(gh=FakeGh([f"src/{i}.ts" for i in range(3000)]))
        with self.assertRaises(ssa.Refused):
            ssa.label("o/r", 7, "ssa-show")
        self.assertEqual(gh.writes, [])

    def test_no_config_means_only_the_built_in_list(self):
        gh = self.use(gh=FakeGh(["db/migrations/1.sql"], config=None))
        ssa.label("o/r", 7, "ssa-show")
        self.assertEqual(len(gh.writes), 1)

    def test_a_config_that_fails_to_read_or_parse_stops_the_label(self):
        for config, error in (("down", ssa.GhError), ("broken", ssa.ConfigError)):
            gh = self.use(gh=FakeGh(["src/x.ts"], config=config))
            with self.assertRaises(error):
                ssa.label("o/r", 7, "ssa-show")
            self.assertEqual(gh.writes, [])

    def test_an_ask_is_always_allowed_by_the_ask_list(self):
        gh = self.use(gh=FakeGh(["db/migrations/1.sql"], body="## Ask\nSafe under load?"))
        ssa.label("o/r", 7, "ssa-ask")
        self.assertEqual(gh.writes, [("POST", "/repos/o/r/issues/7/labels", {"labels": ["ssa-ask"]})])

    def test_an_ask_without_a_question_is_allowed(self):
        gh = self.use(gh=FakeGh(["db/migrations/1.sql"], body="Adds a column."))
        ssa.label("o/r", 7, "ssa-ask")
        self.assertEqual(gh.writes, [("POST", "/repos/o/r/issues/7/labels", {"labels": ["ssa-ask"]})])

    def test_sets_ssa_review_off_the_ask_list(self):
        gh = self.use(gh=FakeGh(["src/x.ts"], labels=["ssa-ask"], body="Adds retries."))
        ssa.label("o/r", 7, "ssa-review", reason="no question, just a full review")
        self.assertEqual(gh.writes[:2], [
            ("DELETE", "/repos/o/r/issues/7/labels/ssa-ask", None),
            ("POST", "/repos/o/r/issues/7/labels", {"labels": ["ssa-review"]})])


if __name__ == "__main__":
    unittest.main()
