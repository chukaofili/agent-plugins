#!/usr/bin/env python3
"""The GitHub steps of the ssa-reply skill, with its guards built in.

Needs Python 3 (standard library only) and the `gh` CLI, signed in as the
reviewer. Every command prints JSON. A step the skill forbids is refused:
exit 1 with {"refused": "..."}. A GitHub error exits 2 with {"error": "..."}.

  pending REPO PR                 what needs an answer: new replies in your
                                  threads (resolved ones too) and mentions
  look    REPO PR COMMENT [--conversation]
                                  👀 on a comment, as soon as you start checking
  confirm REPO PR COMMENT --head SHA [--rereview]
                                  the fix holds at SHA, the head you checked: 👍
                                  on the reply (a thanks reply if that fails),
                                  then resolve the thread if open
  reopen  REPO PR THREAD          unresolve your thread, only if the PR's author
                                  resolved it
  reply   REPO PR BODY_FILE [--in-reply-to COMMENT]
                                  post a reply after checking its shape
"""

import argparse
import json
import re
import subprocess
import sys

BLOCKING = "**Blocking:**"
THANKS = "Thanks, that fixes it."
CONFIRMED = re.compile(r"<!-- ssa-reply:confirmed:(\d+) -->")


def thanks_for(reply_id):
    """The fallback when 👍 fails, naming (invisibly) the reply that was checked."""
    return f"{THANKS}\n\n<!-- ssa-reply:confirmed:{reply_id} -->"
NOTE_WORDS = 80

PR_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  viewer { login }
  repository(owner: $owner, name: $name) { isPrivate pullRequest(number: $number) {
    author { login } headRefOid
    reviewThreads(first: 100) { pageInfo { hasNextPage } nodes {
      id isResolved resolvedBy { login }
      comments(first: 100) { nodes { databaseId body createdAt author { __typename login }
        reactionGroups { content viewerHasReacted } } } } }
    comments(last: 100) { nodes { databaseId body createdAt author { __typename login } } }
    reviews(last: 100) { nodes { submittedAt author { login } } }
  } }
}"""
RESOLVE = "mutation($id: ID!) { resolveReviewThread(input: {threadId: $id}) { thread { isResolved } } }"
UNRESOLVE = "mutation($id: ID!) { unresolveReviewThread(input: {threadId: $id}) { thread { isResolved } } }"


class Refused(Exception):
    pass


class GhError(Exception):
    pass


def run_gh(args, payload=None):
    proc = subprocess.run(["gh", "api", *args], capture_output=True, text=True,
                          input=None if payload is None else json.dumps(payload))
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or proc.stdout.strip())
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


gh = run_gh  # the tests swap in a fake


def rest(method, path, body=None):
    return gh(["-X", method, path] + (["--input", "-"] if body is not None else []), body)


def graphql(query, **variables):
    return gh(["graphql", "--input", "-"], {"query": query, "variables": variables}).get("data", {})


def login(node):
    return ((node or {}).get("author") or {}).get("login") or ""


def is_bot(node):
    author = (node or {}).get("author") or {}
    return author.get("__typename") == "Bot" or login(node).endswith("[bot]")


def i_thumbed(node):
    """Whether the viewer (the reviewer gh is signed in as) reacted 👍."""
    return any(g.get("content") == "THUMBS_UP" and g.get("viewerHasReacted")
               for g in (node or {}).get("reactionGroups") or [])


def load_pr(repo, pr):
    owner, name = repo.split("/", 1)
    data = graphql(PR_QUERY, owner=owner, name=name, number=pr)
    p = data["repository"]["pullRequest"]
    return {
        "me": data["viewer"]["login"],
        "private": data["repository"].get("isPrivate") is True,
        "author": login(p),
        "head": p["headRefOid"],
        "truncated": p["reviewThreads"]["pageInfo"]["hasNextPage"],
        "threads": [{"id": t["id"], "resolved": t["isResolved"],
                     "resolved_by": (t.get("resolvedBy") or {}).get("login"),
                     "comments": t["comments"]["nodes"]} for t in p["reviewThreads"]["nodes"]],
        "conversation": p["comments"]["nodes"],
        "reviews": p["reviews"]["nodes"],
    }


def find_thread(pr_data, comment_id):
    for t in pr_data["threads"]:
        if any(c["databaseId"] == comment_id for c in t["comments"]):
            return t
    raise Refused(f"comment {comment_id} is not in a review thread on this PR")


def mentions(body, who):
    unquoted = "\n".join(line for line in (body or "").splitlines() if not line.lstrip().startswith(">"))
    return re.search(rf"(?<![\w@-])@{re.escape(who)}(?![\w-])", unquoted, re.I) is not None


REVIEW_REQUEST_ACTION = re.compile(
    r'^\s*[,:]?\s*'
    r'(?:'
    r'(?:please\s+|pls\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+)?(?:re-?review|review\s+(?:again|this|it|the\s+latest\s+changes|please)|review)'
    r'|PTAL'
    r'|take\s+another\s+look'
    r'|look\s+again'
    r')'
    r'[\s.!?]*$',
    re.I
)


def is_review_request(body, who):
    if not body:
        return False
    mention_pattern = re.compile(rf'(?<![\w@-])@{re.escape(who)}(?![\w-])', re.I)
    for raw_line in (body or "").splitlines():
        line = raw_line.strip()
        if line.startswith('>'):
            continue
        m = mention_pattern.search(line)
        if not m:
            continue
        after = line[m.end():]
        if REVIEW_REQUEST_ACTION.match(after):
            return True
    return False


def can_write(repo, login_name, cache):
    if login_name not in cache:
        try:
            res = rest("GET", f"/repos/{repo}/collaborators/{login_name}/permission")
            cache[login_name] = isinstance(res, dict) and res.get("permission") in ("write", "maintain", "admin")
        except GhError:
            cache[login_name] = False
    return cache[login_name]


def answered_through(cs, me):
    """How far a thread is answered, and whether that point is an
    acknowledgement. My comment answers up to itself; my 👍 answers up to the
    reply it's on; a thanks fallback answers up to the reply it names, not
    past it, so a reply that arrived meanwhile stays unchecked. A thanks
    that names no reply, or one since deleted, answers nothing: the caller
    must choose. Resolving
    alone answers nothing either: the author may have resolved a reply I
    haven't checked."""
    answered, acked = 0, False
    position = {c["databaseId"]: i for i, c in enumerate(cs)}
    for i, c in enumerate(cs):
        if login(c).lower() == me:
            named = CONFIRMED.search(c["body"] or "")
            if named:
                # The reply it names may since have been deleted: then it
                # acknowledges nothing, and the replies around it stay open.
                j = position.get(int(named.group(1)))
                if j is not None and j >= answered:
                    answered, acked = j, True
            elif (c["body"] or "").strip() != THANKS and i >= answered:
                answered, acked = i, False
        elif i_thumbed(c) and i >= answered:
            answered, acked = i, True
    return answered, acked


def pending(repo, pr):
    d = load_pr(repo, pr)
    me = d["me"].lower()
    threads = []
    for t in d["threads"]:
        cs = t["comments"]
        if not cs or login(cs[0]).lower() != me:
            continue
        answered, acked = answered_through(cs, me)
        # Bots stay in, flagged: a reviewer bot's finding gets an answer, a CI
        # notice doesn't, and only the caller can tell them apart.
        replies = [c for c in cs[answered + 1:] if login(c).lower() != me]
        # An acknowledgement on a thread still open means confirm stopped
        # before resolving: list it so it gets retried.
        needs_resolve = not replies and acked and not t["resolved"]
        if replies or needs_resolve:
            threads.append({"thread_id": t["id"], "root_id": cs[0]["databaseId"], "resolved": t["resolved"],
                            "resolved_by": t["resolved_by"], "blocking": cs[0]["body"].startswith(BLOCKING),
                            "needs_resolve": needs_resolve,
                            "acknowledged_id": cs[answered]["databaseId"] if needs_resolve else None,
                            "replies": [{"id": c["databaseId"], "author": login(c), "body": c["body"],
                                         "bot": is_bot(c)} for c in replies]})
    mine = [c["createdAt"] for c in d["conversation"] if login(c).lower() == me]
    mine += [r["submittedAt"] for r in d["reviews"] if login(r).lower() == me and r.get("submittedAt")]
    since = max(mine, default="")
    conversation = []
    writers = {}
    for c in d["conversation"]:
        if c["createdAt"] > since and login(c).lower() != me and mentions(c["body"], d["me"]):
            # A request needs write access. On a private repo an app can ask
            # too: it reads as permission "none", but only an org admin can
            # install it there, and max_review_rounds stops two bots asking
            # each other forever. A read-only member still can't, or they could
            # use up the round a maintainer needs. On a public repo anyone can
            # install an app, so a bot needs write access like anyone else. A
            # repo that doesn't say it is private counts as public.
            asked = is_review_request(c["body"], d["me"])
            if asked and not (d["private"] and is_bot(c)):
                asked = can_write(repo, login(c), writers)
            conversation.append({
                "id": c["databaseId"],
                "author": login(c),
                "body": c["body"],
                "bot": is_bot(c),
                "review_request": asked,
            })
    return {"pr_author": d["author"], "head": d["head"], "threads_truncated": d["truncated"],
            "threads": threads, "conversation": conversation}


def look(repo, pr, comment_id, kind="review"):
    if kind == "review":
        find_thread(load_pr(repo, pr), comment_id)
        segment = "pulls"
    else:
        found = rest("GET", f"/repos/{repo}/issues/comments/{comment_id}")
        if not found.get("issue_url", "").endswith(f"/repos/{repo}/issues/{pr}"):
            raise Refused(f"comment {comment_id} is not on {repo}#{pr}")
        segment = "issues"
    rest("POST", f"/repos/{repo}/{segment}/comments/{comment_id}/reactions", {"content": "eyes"})
    return {"reacted": "eyes", "comment_id": comment_id}


def confirm(repo, pr, comment_id, head, rereview=False):
    d = load_pr(repo, pr)
    if head != d["head"]:
        raise Refused(f"the PR moved from {head} to {d['head']} since you checked; check the new head")
    t = find_thread(d, comment_id)
    root = t["comments"][0]
    if login(root).lower() != d["me"].lower():
        raise Refused("you didn't start this thread; never resolve someone else's")
    picked = next(c for c in t["comments"] if c["databaseId"] == comment_id)
    if login(picked).lower() == d["me"].lower():
        raise Refused("that comment is yours; confirm the reply that says it's fixed")
    if root["body"].startswith(BLOCKING) and not rereview:
        raise Refused("a Blocking thread is cleared only by a re-review (--rereview)")
    try:
        rest("POST", f"/repos/{repo}/pulls/comments/{comment_id}/reactions", {"content": "+1"})
        sealed = "+1"
    except GhError:
        rest("POST", f"/repos/{repo}/pulls/{pr}/comments/{root['databaseId']}/replies", {"body": thanks_for(comment_id)})
        sealed = "thanks"
    if t["resolved"]:
        return {"sealed": sealed, "resolved": "already"}
    graphql(RESOLVE, id=t["id"])
    return {"sealed": sealed, "resolved": "now"}


def reopen(repo, pr, thread_id):
    d = load_pr(repo, pr)
    t = next((t for t in d["threads"] if t["id"] == thread_id), None)
    if t is None:
        raise Refused(f"thread {thread_id} is not on {repo}#{pr}")
    if not t["comments"] or login(t["comments"][0]).lower() != d["me"].lower():
        raise Refused("you didn't start this thread")
    if not t["resolved"]:
        raise Refused("the thread is already open")
    if (t["resolved_by"] or "").lower() != d["author"].lower():
        raise Refused(f"resolved by {t['resolved_by'] or 'someone unknown'}, not the PR's author; leave it resolved")
    graphql(UNRESOLVE, id=thread_id)
    return {"reopened": thread_id}


def shape_problems(body):
    has_fold = "<details>" in body
    note, fold = (body.split("<details>", 1) + [""])[:2]
    problems = []
    if not note.strip():
        problems.append("the note for the person comes first; it's missing")
    if len(note.split()) > NOTE_WORDS:
        problems.append(f"the note is {len(note.split())} words; keep it to {NOTE_WORDS}")
    if has_fold:
        if "<summary>For Agents:</summary>\n\n" not in fold:
            problems.append("the fold needs '<summary>For Agents:</summary>' and a blank line after it")
        if "\n\n</details>" not in fold:
            problems.append("the fold needs a blank line before '</details>'")
    return problems


def reply(repo, pr, body_file, in_reply_to=None):
    with open(body_file, encoding="utf-8") as f:
        body = f.read()
    problems = shape_problems(body)
    if problems:
        raise Refused("; ".join(problems))
    if in_reply_to is None:
        result = rest("POST", f"/repos/{repo}/issues/{pr}/comments", {"body": body})
    else:
        root = find_thread(load_pr(repo, pr), in_reply_to)["comments"][0]["databaseId"]
        result = rest("POST", f"/repos/{repo}/pulls/{pr}/comments/{root}/replies", {"body": body})
    return {"replied": True, "comment_id": result.get("id")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("pending", "look", "confirm", "reopen", "reply"):
        p = sub.add_parser(name)
        p.add_argument("repo")
        p.add_argument("pr", type=int)
        if name in ("look", "confirm"):
            p.add_argument("comment", type=int)
    sub.choices["look"].add_argument("--conversation", action="store_true")
    sub.choices["confirm"].add_argument("--head", required=True, help="the head SHA you checked the fix at")
    sub.choices["confirm"].add_argument("--rereview", action="store_true")
    sub.choices["reopen"].add_argument("thread")
    sub.choices["reply"].add_argument("body_file")
    sub.choices["reply"].add_argument("--in-reply-to", type=int)
    a = parser.parse_args(argv)
    try:
        if a.command == "pending":
            out = pending(a.repo, a.pr)
        elif a.command == "look":
            out = look(a.repo, a.pr, a.comment, "conversation" if a.conversation else "review")
        elif a.command == "confirm":
            out = confirm(a.repo, a.pr, a.comment, a.head, a.rereview)
        elif a.command == "reopen":
            out = reopen(a.repo, a.pr, a.thread)
        else:
            out = reply(a.repo, a.pr, a.body_file, a.in_reply_to)
    except Refused as e:
        print(json.dumps({"refused": str(e)}))
        return 1
    except GhError as e:
        print(json.dumps({"error": str(e)}))
        return 2
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
