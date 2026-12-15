"""Tests for skills/ssa-review/scripts/ssa_review.py, against a fake `gh`."""

import base64
import contextlib
import io
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "plugins/coding-protocol/skills/ssa-review/scripts/ssa_review.py"
spec = importlib.util.spec_from_file_location("ssa_review", SCRIPT)
ssa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ssa)

ME, HEAD = "jarvis", "0123456789abcdef0123"
FIRST = {"ship": "**SSA: Ship** · reviewed `0123456789ab`",
         "show": "**SSA: Show** · reviewed `0123456789ab`",
         "ask": "**SSA: Ask** · reviewed `0123456789ab`",
         "review": "**SSA: Review** · reviewed `0123456789ab`"}


class FakeGh:
    def __init__(self, labels=("ssa-show",), body="## Show\nLook at the guard.", head=HEAD,
                 my_reviews=(), config=None, comments=()):
        self.labels, self.body, self.head = list(labels), body, head
        self.my_reviews, self.config, self.comments = list(my_reviews), config, list(comments)
        self.writes = []

    def __call__(self, args, payload=None):
        if args[0] == "graphql":
            # A stacked PR: its base is the stage below, not the default branch.
            return {"data": {"viewer": {"login": ME}, "repository": {"defaultBranchRef": {"name": "main"}, "pullRequest": {
                "headRefOid": self.head, "baseRefName": "feat/stage-1", "body": self.body, "author": {"login": "chuka"},
                "labels": {"nodes": [{"name": n} for n in self.labels + ["merge-auto"]]},
                "reviews": {"nodes": [{"author": {"login": ME}, "body": b} for b in self.my_reviews]
                            + [{"author": {"login": "other"}, "body": "**SSA: Show** · x"}]}}}}}
        method, path = args[1], args[2]
        if method == "GET" and "/issues/7/comments" in path:
            page = int(path.rsplit("page=", 1)[1])
            self.pages_read = getattr(self, "pages_read", 0) + 1
            return [{"user": {"login": a}, "body": b} for a, b in self.comments[(page - 1) * 100:page * 100]]
        if method == "GET":
            if self.config is None:
                raise ssa.GhError("HTTP 404")
            assert path == "/repos/o/r/contents/.github/coding-protocol.json?ref=main"
            return {"content": base64.b64encode(json.dumps(self.config).encode()).decode()}
        self.writes.append((method, path, payload))
        return {"id": 42}


class Base(unittest.TestCase):
    def use(self, fake):
        self.fake = fake
        original = ssa.gh
        ssa.gh = fake
        self.addCleanup(setattr, ssa, "gh", original)
        return fake


class Start(Base):
    def test_pins_the_head_and_reports_label_section_and_rounds(self):
        fake = self.use(FakeGh(my_reviews=["**SSA: Show** · reviewed `a`", "a thread reply", ""],
                               config={"max_review_rounds": 1}))
        out = ssa.start("o/r", 7)
        self.assertEqual((out["label"], out["head"], out["section_present"]), ("show", HEAD, True))
        self.assertEqual((out["rounds_so_far"], out["max_review_rounds"], out["past_round_limit"]), (1, 1, True))
        self.assertEqual(out["first_line"], FIRST["show"])
        self.assertEqual(out["section_fingerprint"], ssa.fingerprint("show", fake.body))
        self.assertEqual(fake.writes, [("POST", "/repos/o/r/issues/7/reactions", {"content": "eyes"})])

    def test_works_without_a_gate_config(self):
        self.use(FakeGh(labels=("ssa-ship",), body=""))
        out = ssa.start("o/r", 7)
        self.assertEqual((out["max_review_rounds"], out["past_round_limit"], out["section_present"]),
                         (None, False, None))

    def test_the_round_limit_comes_from_the_default_branch_not_the_stack_base(self):
        # The fake serves the config only for ?ref=main; reading the base would fail.
        self.use(FakeGh(config={"max_review_rounds": 5}))
        self.assertEqual(ssa.start("o/r", 7)["max_review_rounds"], 5)

    def test_a_heading_with_only_a_placeholder_is_not_a_section(self):
        self.use(FakeGh(body="## Show\n\n<!-- What should the reviewer look at? -->\n\n## Testing\nran it"))
        self.assertFalse(ssa.start("o/r", 7)["section_present"])

    def test_the_section_ends_at_a_top_level_heading_too(self):
        # GitHub shows an empty Show section here; "# Testing" is the next section, not the note.
        for body in ("## Show\n# Testing\nran it", "## Show\n  # Testing\nran it", "## Show\n#\n"):
            self.use(FakeGh(body=body))
            self.assertFalse(ssa.start("o/r", 7)["section_present"], body)
        self.use(FakeGh(body="## Show\nLook at the retry.\n### Detail\nmore\n# Testing\nran it"))
        self.assertTrue(ssa.start("o/r", 7)["section_present"])

    def test_a_section_must_use_the_exact_heading(self):
        self.use(FakeGh(labels=("ssa-ask",), body="### Ask\nIs this safe?"))
        self.assertFalse(ssa.start("o/r", 7)["section_present"])

    def test_a_review_label_has_no_section(self):
        self.use(FakeGh(labels=("ssa-review",), body="Adds retries."))
        out = ssa.start("o/r", 7)
        self.assertEqual((out["label"], out["first_line"]), ("review", FIRST["review"]))
        self.assertEqual((out["section_present"], out["section_fingerprint"]), (False, None))  # no question, none needed

    def asked(self):
        """start on a PR without exactly one label: it refuses, after asking."""
        with self.assertRaises(ssa.Refused) as caught:
            ssa.start("o/r", 7)
        return caught.exception.details

    def test_without_a_label_it_comments_instead_of_reviewing(self):
        fake = self.use(FakeGh(labels=()))
        out = self.asked()
        self.assertEqual((out["needs_label"], out["comment"]), (True, "posted"))
        [(method, path, payload)] = fake.writes  # no 👀: the review never started
        self.assertEqual((method, path), ("POST", "/repos/o/r/issues/7/comments"))
        self.assertIn("Not reviewing yet", payload["body"])
        self.assertIn("`ssa-ship`, `ssa-show`, `ssa-ask` or `ssa-review`", payload["body"])
        # The author may be a bot that can't re-request review: a comment must be enough.
        self.assertIn("mentioning me with `review`", payload["body"])
        self.assertIn("no re-request is needed", payload["body"])
        self.assertIn(ssa.NEEDS_LABEL, payload["body"])

    def test_with_two_labels_the_comment_names_them(self):
        fake = self.use(FakeGh(labels=("ssa-show", "ssa-ask")))
        self.assertTrue(self.asked()["needs_label"])
        [(_, _, payload)] = fake.writes
        self.assertIn("`ssa-show` and `ssa-ask`", payload["body"])

    def test_asks_for_a_label_once(self):
        # A webhook can call start again before anyone adds the label.
        fake = self.use(FakeGh(labels=(), comments=[(ME, "Not reviewing yet ... " + ssa.NEEDS_LABEL)]))
        self.assertEqual(self.asked()["comment"], "already posted")
        self.assertEqual(fake.writes, [])
        # Someone else quoting the marker doesn't count as my ask.
        fake = self.use(FakeGh(labels=(), comments=[("chuka", "> " + ssa.NEEDS_LABEL)]))
        self.assertEqual(self.asked()["comment"], "posted")

    def test_finds_an_ask_that_newer_comments_pushed_out_of_view(self):
        # A busy PR: 150 comments since the ask, which sits on the first page.
        chatter = [("chuka", f"comment {i}") for i in range(150)]
        fake = self.use(FakeGh(labels=(), comments=[(ME, ssa.NEEDS_LABEL)] + chatter))
        self.assertEqual(self.asked()["comment"], "already posted")
        self.assertEqual(fake.writes, [])
        self.assertEqual(fake.pages_read, 1)  # stops at the page with the marker

    def test_reads_every_page_before_posting(self):
        fake = self.use(FakeGh(labels=(), comments=[("chuka", f"comment {i}") for i in range(250)]))
        self.assertEqual(self.asked()["comment"], "posted")
        self.assertEqual(fake.pages_read, 3)

    def test_main_still_refuses_with_exit_1_after_asking(self):
        # 3.1 callers stop on exit 1 and {"refused": ...}; asking for a label keeps that.
        self.use(FakeGh(labels=()))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ssa.main(["start", "o/r", "7"]), 1)
        printed = json.loads(out.getvalue())
        self.assertIsInstance(printed["refused"], str)  # 3.1 callers read it as the reason
        self.assertIn("so stop", printed["refused"])
        self.assertEqual((printed["needs_label"], printed["comment"], printed["labels"]), (True, "posted", []))
        self.assertNotIn("head", printed)  # nothing to review against


class Submit(Base):
    def review(self, event, body, comments=(), head=HEAD, section="from start"):
        if section == "from start":  # what start handed out for the fake's current body
            label = next(n for n in self.fake.labels)[4:] if self.fake.labels else None
            section = ssa.fingerprint(label, self.fake.body)
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump({"head": head, "event": event, "body": body, "comments": list(comments),
                   "section_fingerprint": section}, f)
        f.close()
        self.addCleanup(Path(f.name).unlink)
        return f.name

    def refused(self, fake, path):
        with self.assertRaises(ssa.Refused):
            ssa.submit("o/r", 7, path)
        self.assertEqual(fake.writes, [])

    def test_posts_the_review_pinned_to_the_head(self):
        fake = self.use(FakeGh())
        comments = [{"path": "a.ts", "line": 4, "body": "nit: plainer name"}]
        ssa.submit("o/r", 7, self.review("APPROVE", FIRST["show"] + "\n\nLooks right.", comments))
        self.assertEqual(fake.writes, [("POST", "/repos/o/r/pulls/7/reviews", {
            "commit_id": HEAD, "event": "APPROVE", "body": FIRST["show"] + "\n\nLooks right.",
            "comments": [{"path": "a.ts", "line": 4, "side": "RIGHT", "body": "nit: plainer name"}]})])

    def test_refuses_when_the_pr_moved(self):
        moved = "ffff" + HEAD[4:]
        fake = self.use(FakeGh(head=moved))
        # Everything else matches the new head, so only the stale "head" can refuse it.
        self.refused(fake, self.review("APPROVE", ssa.first_line("show", moved), head=HEAD))

    def test_refuses_a_first_line_that_does_not_match(self):
        fake = self.use(FakeGh())
        self.refused(fake, self.review("APPROVE", FIRST["ask"]))
        self.refused(fake, self.review("APPROVE", "Looks good"))

    def test_a_ship_body_is_the_first_line_alone(self):
        fake = self.use(FakeGh(labels=("ssa-ship",), body=""))
        self.refused(fake, self.review("APPROVE", FIRST["ship"] + "\n\nextra"))
        ssa.submit("o/r", 7, self.review("APPROVE", FIRST["ship"]))
        self.assertEqual(len(fake.writes), 1)

    def test_never_requests_changes_on_a_show_or_ship(self):
        self.refused(self.use(FakeGh()), self.review("REQUEST_CHANGES", FIRST["show"]))
        self.refused(self.use(FakeGh(labels=("ssa-ship",), body="")), self.review("REQUEST_CHANGES", FIRST["ship"]))

    def test_show_comments_start_nit_or_suggestion_and_stay_short(self):
        fake = self.use(FakeGh())
        self.refused(fake, self.review("COMMENT", FIRST["show"], [{"path": "a", "line": 1, "body": "rename this"}]))
        long = "nit: " + " ".join(["word"] * 80)
        self.refused(fake, self.review("COMMENT", FIRST["show"], [{"path": "a", "line": 1, "body": long}]))

    def test_blocking_findings_and_request_changes_go_together_on_an_ask(self):
        ask = dict(labels=("ssa-ask",), body="## Ask\nSafe?")
        blocking = [{"path": "a", "line": 1, "body": "**Blocking:** two retries both charge"}]
        self.refused(self.use(FakeGh(**ask)), self.review("APPROVE", FIRST["ask"], blocking))
        self.refused(self.use(FakeGh(**ask)), self.review("REQUEST_CHANGES", FIRST["ask"]))
        self.refused(self.use(FakeGh()), self.review("COMMENT", FIRST["show"], blocking))
        fake = self.use(FakeGh(**ask))
        ssa.submit("o/r", 7, self.review("REQUEST_CHANGES", FIRST["ask"], blocking))
        self.assertEqual(len(fake.writes), 1)

    def test_refuses_without_exactly_one_label(self):
        for labels in ((), ("ssa-show", "ssa-ask")):
            fake = self.use(FakeGh(labels=labels))
            self.refused(fake, self.review("APPROVE", FIRST["show"], section=None))

    def test_no_approval_when_the_section_is_only_a_heading(self):
        fake = self.use(FakeGh(body="## Show\n"))
        self.refused(fake, self.review("APPROVE", FIRST["show"]))

    def test_refuses_when_the_note_changed_after_start(self):
        fake = self.use(FakeGh(labels=("ssa-ask",), body="## Ask\nIs it safe under load?"))
        read = ssa.fingerprint("ask", "## Ask\nIs this the right seam?")  # the question the reviewer answered
        self.refused(fake, self.review("APPROVE", FIRST["ask"], section=read))
        self.refused(fake, self.review("APPROVE", FIRST["ask"], section=None))

    def test_a_hash_line_in_a_code_fence_is_part_of_the_note(self):
        note = "## Show\nThe retry:\n\n{fence}sh\n# Retry example\nrun --attempts {n}\n{fence}\n\n# Testing\nran it"
        for fence in ("```", "~~~"):
            fake = self.use(FakeGh(body=note.format(fence=fence, n=3)))
            read = ssa.fingerprint("show", note.format(fence=fence, n=1))  # the example the reviewer read
            self.refused(fake, self.review("APPROVE", FIRST["show"], section=read))

    def test_an_html_comment_in_a_code_fence_is_part_of_the_note(self):
        note = "## Show\nThe template:\n\n```html\n<!-- Retry attempts: {n} -->\n```\n<!-- placeholder -->"
        fake = self.use(FakeGh(body=note.format(n=3)))
        read = ssa.fingerprint("show", note.format(n=1))  # the example the reviewer read
        self.refused(fake, self.review("APPROVE", FIRST["show"], section=read))
        # A placeholder outside the fence is still not part of the note as shown.
        self.assertEqual(ssa.section("show", note.format(n=3)),
                         ssa.section("show", note.format(n=3).replace("<!-- placeholder -->", "")))

    def test_a_fence_inside_a_hidden_placeholder_is_not_a_note(self):
        # GitHub hides the whole comment, fence and all: the Show section is empty.
        body = "## Show\n<!--\nWhat should the reviewer look at? For example:\n```\nsee retry.ts\n```\n-->\n\n# Testing\nran it"
        fake = self.use(FakeGh(body=body))
        self.refused(fake, self.review("APPROVE", FIRST["show"]))

    def test_any_edit_to_the_note_counts_even_inside_a_code_span(self):
        note = "## Show\nReview `<!-- Retry attempts: {n} -->`.\n\n# Testing\nran it"
        fake = self.use(FakeGh(body=note.format(n=3)))
        read = ssa.fingerprint("show", note.format(n=1))  # the note the reviewer read
        self.refused(fake, self.review("APPROVE", FIRST["show"], section=read))

    def test_no_approval_when_the_show_section_is_missing(self):
        fake = self.use(FakeGh(body="no section"))
        self.refused(fake, self.review("APPROVE", FIRST["show"]))
        ssa.submit("o/r", 7, self.review("COMMENT", FIRST["show"]))
        self.assertEqual(len(fake.writes), 1)

    def test_an_ask_without_a_question_can_still_be_approved(self):
        fake = self.use(FakeGh(labels=("ssa-ask",), body="Adds a column."))
        ssa.submit("o/r", 7, self.review("APPROVE", FIRST["ask"] + "\n\nLooks right."))
        self.assertEqual(len(fake.writes), 1)

    def test_a_review_is_reviewed_at_ask_depth(self):
        review = dict(labels=("ssa-review",), body="Adds retries.")
        blocking = [{"path": "a", "line": 1, "body": "**Blocking:** two retries both charge"}]
        self.refused(self.use(FakeGh(**review)), self.review("APPROVE", FIRST["review"], blocking))
        self.refused(self.use(FakeGh(**review)), self.review("REQUEST_CHANGES", FIRST["review"]))
        self.refused(self.use(FakeGh(**review)), self.review("APPROVE", FIRST["ask"]))
        fake = self.use(FakeGh(**review))
        ssa.submit("o/r", 7, self.review("REQUEST_CHANGES", FIRST["review"], blocking))
        fake = self.use(FakeGh(**review))
        ssa.submit("o/r", 7, self.review("APPROVE", FIRST["review"] + "\n\nLooks right.",
                                         [{"path": "a", "line": 1, "body": "Rename this."}]))
        self.assertEqual(len(fake.writes), 1)

    def test_a_question_on_a_review_is_tied_to_the_answer_too(self):
        # No question is needed, but one the author added and then edited must not get a stale answer.
        fake = self.use(FakeGh(labels=("ssa-review",), body="## Ask\nIs it safe under load?"))
        read = ssa.fingerprint("review", "## Ask\nIs this the right seam?")  # the question the reviewer answered
        self.assertIsNotNone(read)
        self.refused(fake, self.review("APPROVE", FIRST["review"], section=read))
        self.refused(fake, self.review("APPROVE", FIRST["review"], section=None))
        ssa.submit("o/r", 7, self.review("APPROVE", FIRST["review"]))
        self.assertEqual(len(fake.writes), 1)


if __name__ == "__main__":
    unittest.main()
