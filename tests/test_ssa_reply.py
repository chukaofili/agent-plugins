"""Tests for skills/ssa-reply/scripts/ssa_reply.py, against a fake `gh`."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "plugins/coding-protocol/skills/ssa-reply/scripts/ssa_reply.py"
spec = importlib.util.spec_from_file_location("ssa_reply", SCRIPT)
ssa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ssa)

ME, AUTHOR, MAINTAINER = "jarvis", "chuka", "maintainer"
HEAD = "abc123"


def comment(cid, who, body="", at="2026-12-01T10:00:00Z", bot=False, thumbs=()):
    return {"databaseId": cid, "body": body, "createdAt": at,
            "author": {"login": who, "__typename": "Bot" if bot else "User"},
            "reactionGroups": [{"content": "THUMBS_UP", "viewerHasReacted": ME in thumbs}] if thumbs else []}


def thread(tid, comments, resolved=False, resolved_by=None):
    return {"id": tid, "isResolved": resolved,
            "resolvedBy": {"login": resolved_by} if resolved_by else None,
            "comments": {"nodes": comments}}


class FakeGh:
    """Answers the calls ssa_reply makes, and records every write."""

    def __init__(self, threads=(), conversation=(), reviews=(), issue_comments=None, collaborators=None,
                 private=True):
        self.threads, self.conversation, self.reviews = list(threads), list(conversation), list(reviews)
        self.issue_comments = issue_comments or {}
        self.collaborators = collaborators or {}
        self.private = private
        self.writes = []
        self.fail_thumbs = False
        self.fail_resolve = False

    def __call__(self, args, payload=None):
        if args[0] == "graphql":
            query = payload["query"]
            if "unresolveReviewThread" in query:
                self.writes.append(("unresolve", payload["variables"]["id"]))
                return {"data": {}}
            if "resolveReviewThread" in query:
                if self.fail_resolve:
                    raise ssa.GhError("HTTP 502")
                self.writes.append(("resolve", payload["variables"]["id"]))
                for t in self.threads:
                    if t["id"] == payload["variables"]["id"]:
                        t["isResolved"], t["resolvedBy"] = True, {"login": ME}
                return {"data": {}}
            return {"data": {"viewer": {"login": ME}, "repository": {"isPrivate": self.private, "pullRequest": {
                "author": {"login": AUTHOR}, "headRefOid": HEAD,
                "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": self.threads},
                "comments": {"nodes": self.conversation},
                "reviews": {"nodes": self.reviews}}}}}
        method, path = args[1], args[2]
        if method == "GET":
            if "/collaborators/" in path and path.endswith("/permission"):
                user = path.split("/collaborators/")[1].split("/")[0]
                return {"permission": self.collaborators.get(user, "none"), "user": {"login": user}}
            return self.issue_comments[path]
        if self.fail_thumbs and path.endswith("/reactions") and payload == {"content": "+1"}:
            raise ssa.GhError("HTTP 403")
        self.writes.append((method, path, payload))
        if path.startswith("/repos/o/r/pulls/7/comments/") and path.endswith("/replies"):
            root = int(path.split("/")[-2])
            for t in self.threads:
                if t["comments"]["nodes"][0]["databaseId"] == root:
                    t["comments"]["nodes"].append(comment(999, ME, payload["body"]))
        if path.startswith("/repos/o/r/pulls/comments/") and payload == {"content": "+1"}:
            cid = int(path.split("/")[-2])
            for t in self.threads:
                for c in t["comments"]["nodes"]:
                    if c["databaseId"] == cid:
                        c["reactionGroups"] = [{"content": "THUMBS_UP", "viewerHasReacted": True}]
        return {"id": 999}


class Base(unittest.TestCase):
    def use(self, fake):
        self.gh = fake
        original = ssa.gh
        ssa.gh = fake
        self.addCleanup(setattr, ssa, "gh", original)
        return fake


class Pending(Base):
    def test_lists_new_replies_in_my_threads_including_resolved_ones(self):
        self.use(FakeGh(threads=[
            thread("T1", [comment(1, ME, "nit: x"), comment(2, AUTHOR, "fixed")], True, AUTHOR),
            thread("T2", [comment(3, ME, "nit: y"), comment(4, AUTHOR, "done"), comment(5, ME, "thanks")]),
            thread("T3", [comment(6, AUTHOR, "a note"), comment(7, MAINTAINER, "agreed")]),
            thread("T4", [comment(8, ME, "nit: z"), comment(9, "ci", "deployed", bot=True)]),
        ]))
        out = ssa.pending("o/r", 7)
        self.assertEqual([t["thread_id"] for t in out["threads"]], ["T1", "T4"])
        t1 = out["threads"][0]
        self.assertEqual((t1["resolved"], t1["resolved_by"], t1["root_id"]), (True, AUTHOR, 1))
        self.assertEqual([r["id"] for r in t1["replies"]], [2])
        self.assertEqual((out["pr_author"], out["head"]), (AUTHOR, "abc123"))

    def test_bot_replies_are_flagged_for_the_caller_not_dropped(self):
        # A reviewer bot's finding gets an answer; only the caller can tell it from a CI notice.
        self.use(FakeGh(threads=[thread("T4", [comment(8, ME, "nit: z"), comment(9, "ci", "deployed", bot=True)])],
                        conversation=[comment(20, "helper[bot]", "@jarvis see finding", "2026-12-01T12:00:00Z")]))
        out = ssa.pending("o/r", 7)
        self.assertEqual(out["threads"][0]["replies"], [{"id": 9, "author": "ci", "body": "deployed", "bot": True}])
        self.assertEqual([(c["id"], c["bot"]) for c in out["conversation"]], [(20, True)])

    def test_a_reply_i_gave_a_thumbs_up_is_answered(self):
        # pending -> confirm -> pending: the confirmed reply drops off. The control
        # is a thread the author resolved that I never acknowledged: it stays.
        self.use(FakeGh(threads=[
            thread("T1", [comment(1, ME, "nit: x"), comment(2, AUTHOR, "fixed")]),
            thread("T2", [comment(3, ME, "nit: y"), comment(4, AUTHOR, "done")], True, AUTHOR),
        ]))
        self.assertEqual([t["thread_id"] for t in ssa.pending("o/r", 7)["threads"]], ["T1", "T2"])
        ssa.confirm("o/r", 7, 2, HEAD)
        self.assertEqual([t["thread_id"] for t in ssa.pending("o/r", 7)["threads"]], ["T2"])

    def test_a_thumbs_up_whose_resolve_failed_stays_listed(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, ME, "nit: x"), comment(2, AUTHOR, "fixed")])]))
        fake.fail_resolve = True
        with self.assertRaises(ssa.GhError):
            ssa.confirm("o/r", 7, 2, HEAD)
        [t1] = ssa.pending("o/r", 7)["threads"]
        self.assertEqual((t1["thread_id"], t1["needs_resolve"], t1["acknowledged_id"]), ("T1", True, 2))
        fake.fail_resolve = False
        ssa.confirm("o/r", 7, 2, HEAD)  # the retry
        self.assertEqual(ssa.pending("o/r", 7)["threads"], [])

    def test_a_thanks_whose_resolve_failed_stays_listed_for_the_reply_it_checked(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, ME, "nit: x"), comment(2, AUTHOR, "fixed")])]))
        fake.fail_thumbs = fake.fail_resolve = True
        with self.assertRaises(ssa.GhError):
            ssa.confirm("o/r", 7, 2, HEAD)
        [t1] = ssa.pending("o/r", 7)["threads"]
        self.assertEqual((t1["needs_resolve"], t1["acknowledged_id"], t1["replies"]), (True, 2, []))

    def test_a_newer_reply_before_the_thanks_stays_unchecked(self):
        # The thanks names reply 2; reply 3 arrived first and nobody checked it.
        self.use(FakeGh(threads=[thread("T1", [comment(1, ME, "nit: x"), comment(2, AUTHOR, "fixed"),
                                               comment(3, AUTHOR, "also changed the retry"),
                                               comment(4, ME, ssa.thanks_for(2))])]))
        [t1] = ssa.pending("o/r", 7)["threads"]
        self.assertEqual(([r["id"] for r in t1["replies"]], t1["needs_resolve"], t1["acknowledged_id"]),
                         ([3], False, None))

    def test_a_thanks_whose_reply_was_deleted_answers_nothing(self):
        # Reply 2 was checked and thanked, then deleted; reply 3 was never checked.
        self.use(FakeGh(threads=[thread("T1", [comment(1, ME, "nit: x"), comment(3, AUTHOR, "also changed the retry"),
                                               comment(4, ME, ssa.thanks_for(2))])]))
        [t1] = ssa.pending("o/r", 7)["threads"]
        self.assertEqual(([r["id"] for r in t1["replies"]], t1["needs_resolve"]), ([3], False))

    def test_a_thanks_that_names_no_reply_answers_nothing(self):
        # Which reply it checked can't be recovered, so the caller chooses.
        self.use(FakeGh(threads=[thread("T1", [comment(1, ME, "nit: x"), comment(2, AUTHOR, "fixed"),
                                               comment(3, AUTHOR, "and this"), comment(4, ME, ssa.THANKS)])]))
        [t1] = ssa.pending("o/r", 7)["threads"]
        self.assertEqual(([r["id"] for r in t1["replies"]], t1["needs_resolve"]), ([2, 3], False))

    def test_a_reply_after_my_thumbs_up_is_new(self):
        self.use(FakeGh(threads=[thread("T1", [comment(1, ME), comment(2, AUTHOR, thumbs=[ME]),
                                               comment(3, AUTHOR, "one more thing")])]))
        self.assertEqual([r["id"] for r in ssa.pending("o/r", 7)["threads"][0]["replies"]], [3])

    def test_someone_elses_thumbs_up_is_not_my_answer(self):
        self.use(FakeGh(threads=[thread("T1", [comment(1, ME), comment(2, AUTHOR, thumbs=[MAINTAINER])])]))
        self.assertEqual([r["id"] for r in ssa.pending("o/r", 7)["threads"][0]["replies"]], [2])

    def test_lists_mentions_since_my_last_comment_or_review(self):
        self.use(FakeGh(
            conversation=[comment(10, AUTHOR, "@jarvis early?", "2026-12-01T09:00:00Z"),
                          comment(11, AUTHOR, "@jarvis why?", "2026-12-01T12:00:00Z"),
                          comment(12, AUTHOR, "> @jarvis said\nok", "2026-12-01T12:30:00Z"),
                          comment(13, AUTHOR, "@jarvisbot hi", "2026-12-01T12:40:00Z")],
            reviews=[{"submittedAt": "2026-12-01T11:00:00Z", "author": {"login": ME}}]))
        conv = ssa.pending("o/r", 7)["conversation"]
        self.assertEqual([c["id"] for c in conv], [11])
        self.assertFalse(conv[0]["review_request"])

    def test_review_request_marked_true_for_a_person(self):
        self.use(FakeGh(conversation=[comment(20, AUTHOR, "@jarvis please review", "2026-12-01T12:00:00Z")]))
        conv = ssa.pending("o/r", 7)["conversation"]
        self.assertEqual(len(conv), 1)
        self.assertTrue(conv[0]["review_request"])

    def test_on_a_private_repo_anyone_who_can_comment_can_ask(self):
        # An app such as cursor[bot] reads as permission "none". On a private
        # repo everyone who can comment was invited or installed.
        self.use(FakeGh(conversation=[
            comment(21, "cursor[bot]", "@jarvis review\n\nThe `ssa-ask` label is now on this PR.",
                    "2026-12-01T12:00:00Z", bot=True),
            comment(22, "reader", "@jarvis please review", "2026-12-01T12:05:00Z")],
            collaborators={"reader": "read"}))
        conv = ssa.pending("o/r", 7)["conversation"]
        self.assertEqual([(c["id"], c["bot"], c["review_request"]) for c in conv],
                         [(21, True, True), (22, False, True)])

    def test_on_a_public_repo_only_a_writer_can_ask(self):
        self.use(FakeGh(conversation=[
            comment(23, AUTHOR, "@jarvis please review", "2026-12-01T12:00:00Z"),
            comment(24, "outsider", "@jarvis please review", "2026-12-01T12:05:00Z"),
            comment(25, "cursor[bot]", "@jarvis review", "2026-12-01T12:10:00Z", bot=True)],
            collaborators={AUTHOR: "write", "outsider": "read"}, private=False))
        conv = ssa.pending("o/r", 7)["conversation"]
        self.assertEqual([(c["id"], c["review_request"]) for c in conv],
                         [(23, True), (24, False), (25, False)])

    def test_a_repo_that_doesnt_say_it_is_private_is_treated_as_public(self):
        self.use(FakeGh(conversation=[comment(26, "outsider", "@jarvis review", "2026-12-01T12:00:00Z")],
                        private=None))
        self.assertFalse(ssa.pending("o/r", 7)["conversation"][0]["review_request"])

    def test_is_review_request_phrasings(self):
        positive = [
            "@jarvis re-review",
            "@jarvis rereview",
            "@jarvis review",
            "@jarvis please review",
            "@jarvis pls review",
            "@jarvis can you review?",
            "@jarvis could you review?",
            "@jarvis would you review?",
            "@jarvis can you re-review?",
            "@jarvis review again",
            "@jarvis review this",
            "@jarvis review it",
            "@jarvis review the latest changes",
            "@jarvis review please",
            "@jarvis PTAL",
            "@jarvis take another look",
            "@jarvis look again",
            "@jarvis: please re-review!",
            "@jarvis, PTAL.",
            "Hey @jarvis, can you re-review?",
        ]
        negative = [
            "> @jarvis re-review\nNot asking yet",
            "@jarvis why did your review block this?",
            "@jarvis please approve this",
            "@jarvis I fixed the issue",
            "Hello @jarvis",
        ]
        for p in positive:
            self.assertTrue(ssa.is_review_request(p, "jarvis"), f"Expected True for: {p}")
        for n in negative:
            self.assertFalse(ssa.is_review_request(n, "jarvis"), f"Expected False for: {n}")


class Look(Base):
    def test_reacts_eyes_on_a_thread_reply(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, ME), comment(2, AUTHOR)])]))
        ssa.look("o/r", 7, 2, "review")
        self.assertEqual(fake.writes, [("POST", "/repos/o/r/pulls/comments/2/reactions", {"content": "eyes"})])

    def test_reacts_eyes_on_a_conversation_comment_on_this_pr(self):
        fake = self.use(FakeGh(issue_comments={
            "/repos/o/r/issues/comments/5": {"issue_url": "https://api.github.com/repos/o/r/issues/7"}}))
        ssa.look("o/r", 7, 5, "conversation")
        self.assertEqual(fake.writes, [("POST", "/repos/o/r/issues/comments/5/reactions", {"content": "eyes"})])

    def test_refuses_a_comment_on_another_pr(self):
        fake = self.use(FakeGh(issue_comments={
            "/repos/o/r/issues/comments/5": {"issue_url": "https://api.github.com/repos/o/r/issues/8"}}))
        with self.assertRaises(ssa.Refused):
            ssa.look("o/r", 7, 5, "conversation")
        self.assertEqual(fake.writes, [])


class Confirm(Base):
    def test_thumbs_up_then_resolves_an_open_thread(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, ME), comment(2, AUTHOR)])]))
        self.assertEqual(ssa.confirm("o/r", 7, 2, HEAD), {"sealed": "+1", "resolved": "now"})
        self.assertEqual(fake.writes, [("POST", "/repos/o/r/pulls/comments/2/reactions", {"content": "+1"}),
                                       ("resolve", "T1")])

    def test_leaves_an_already_resolved_thread_alone(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, ME), comment(2, AUTHOR)], True, MAINTAINER)]))
        self.assertEqual(ssa.confirm("o/r", 7, 2, HEAD)["resolved"], "already")
        self.assertNotIn(("resolve", "T1"), fake.writes)

    def test_says_thanks_when_the_reaction_fails(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, ME), comment(2, AUTHOR)])]))
        fake.fail_thumbs = True
        self.assertEqual(ssa.confirm("o/r", 7, 2, HEAD)["sealed"], "thanks")
        self.assertIn(("POST", "/repos/o/r/pulls/7/comments/1/replies", {"body": ssa.thanks_for(2)}), fake.writes)

    def test_refuses_my_own_follow_up_instead_of_their_reply(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, ME), comment(2, AUTHOR), comment(3, ME, "also")])]))
        with self.assertRaises(ssa.Refused):
            ssa.confirm("o/r", 7, 3, HEAD)
        self.assertEqual(fake.writes, [])

    def test_refuses_a_thread_someone_else_started(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, MAINTAINER), comment(2, AUTHOR)])]))
        with self.assertRaises(ssa.Refused):
            ssa.confirm("o/r", 7, 2, HEAD)
        self.assertEqual(fake.writes, [])

    def test_refuses_when_the_head_moved_since_the_check(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, ME), comment(2, AUTHOR)])]))
        for rereview in (False, True):
            with self.assertRaises(ssa.Refused):
                ssa.confirm("o/r", 7, 2, "old456", rereview=rereview)
        self.assertEqual(fake.writes, [])

    def test_a_blocking_thread_needs_a_rereview(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, ME, "**Blocking:** race"), comment(2, AUTHOR)])]))
        with self.assertRaises(ssa.Refused):
            ssa.confirm("o/r", 7, 2, HEAD)
        self.assertEqual(fake.writes, [])
        self.assertEqual(ssa.confirm("o/r", 7, 2, HEAD, rereview=True)["resolved"], "now")


class Reopen(Base):
    def test_reopens_a_thread_the_pr_author_resolved(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, ME), comment(2, AUTHOR)], True, AUTHOR)]))
        ssa.reopen("o/r", 7, "T1")
        self.assertEqual(fake.writes, [("unresolve", "T1")])

    def test_refuses_when_someone_else_resolved_it_or_it_is_open_or_not_mine(self):
        for t in (thread("T1", [comment(1, ME)], True, MAINTAINER),
                  thread("T1", [comment(1, ME)], True, None),
                  thread("T1", [comment(1, ME)]),
                  thread("T1", [comment(1, MAINTAINER)], True, AUTHOR)):
            fake = self.use(FakeGh(threads=[t]))
            with self.assertRaises(ssa.Refused):
                ssa.reopen("o/r", 7, "T1")
            self.assertEqual(fake.writes, [])


class Reply(Base):
    def write(self, body):
        f = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False)
        f.write(body)
        f.close()
        self.addCleanup(Path(f.name).unlink)
        return f.name

    GOOD = "Still standing: two retries can both charge.\n\n<details><summary>For Agents:</summary>\n\n`a.ts:4`\n\n</details>\n"

    def test_posts_to_the_thread_root_when_answering_a_reply(self):
        fake = self.use(FakeGh(threads=[thread("T1", [comment(1, ME), comment(2, AUTHOR)])]))
        ssa.reply("o/r", 7, self.write(self.GOOD), in_reply_to=2)
        self.assertEqual(fake.writes, [("POST", "/repos/o/r/pulls/7/comments/1/replies", {"body": self.GOOD})])

    def test_posts_in_the_conversation_without_a_thread(self):
        fake = self.use(FakeGh())
        ssa.reply("o/r", 7, self.write("Thanks, that fixes it."))
        self.assertEqual(fake.writes, [("POST", "/repos/o/r/issues/7/comments", {"body": "Thanks, that fixes it."})])

    def test_refuses_a_long_note_or_a_fold_that_will_not_render(self):
        fake = self.use(FakeGh())
        for body in (" ".join(["word"] * 81),
                     "Fixed.\n\n<details><summary>For Agents:</summary>\n`a.ts:4`\n</details>",
                     "<details><summary>For Agents:</summary>\n\nonly a fold\n\n</details>",
                     "Fixed.\n\n<details>"):
            with self.assertRaises(ssa.Refused):
                ssa.reply("o/r", 7, self.write(body))
        self.assertEqual(fake.writes, [])


if __name__ == "__main__":
    unittest.main()
