#!/usr/bin/env python3
"""The GitHub steps of the ssa-review skill, with its checks built in.

Needs Python 3 (standard library only) and the `gh` CLI, signed in as the
reviewer. Every command prints JSON. A step the skill forbids is refused:
exit 1 with {"refused": "..."}. A GitHub error exits 2 with {"error": "..."}.

  start  REPO PR               before reviewing: the label, the pinned head,
                               whether the Show/Ask section is there, review
                               rounds so far, and 👀 on the PR. Without
                               exactly one ssa-* label it reviews nothing:
                               it comments asking for one (not again if its
                               ask is already there) and refuses, with
                               "needs_label": true in the refusal
  submit REPO PR REVIEW_JSON   post one review, after checking it fits the
                               label and the PR hasn't moved

REVIEW_JSON is a file:
  {"head": "<sha from start>", "event": "APPROVE" | "COMMENT" | "REQUEST_CHANGES",
   "body": "<the review body>", "comments": [{"path": "...", "line": 12, "body": "..."}]}
"""

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys

BLOCKING = "**Blocking:**"
COMMENT_WORDS = 80
LABELS = {"ssa-ship": "ship", "ssa-show": "show", "ssa-ask": "ask", "ssa-review": "review"}
NO_SECTION = {"ship"}  # a Ship's body carries no section the review answers
HEADING = {"show": "## Show", "ask": "## Ask", "review": "## Ask"}  # a Review needs no question, but may carry one
REQUIRED_SECTION = {"show"}  # an Ask's question is optional: an Ask without one still gets a full review
BLOCKS = {"ask", "review"}  # labels reviewed at Ask depth, where a finding can block
NEEDS_LABEL = "<!-- ssa-review:needs-label -->"
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
SECTION_END = re.compile(r" {0,3}#{1,2}(?:[ \t]|$)")  # a # or ## heading ends a ## section, as GitHub renders it
EVENTS = {"ship": {"APPROVE", "COMMENT"}, "show": {"APPROVE", "COMMENT"},
          "ask": {"APPROVE", "COMMENT", "REQUEST_CHANGES"},
          "review": {"APPROVE", "COMMENT", "REQUEST_CHANGES"}}

PR_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  viewer { login }
  repository(owner: $owner, name: $name) { defaultBranchRef { name } pullRequest(number: $number) {
    headRefOid baseRefName body author { login }
    labels(first: 50) { nodes { name } }
    reviews(first: 100) { nodes { body author { login } } }
  } }
}"""


class Refused(Exception):
    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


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


def load_pr(repo, pr):
    owner, name = repo.split("/", 1)
    data = graphql(PR_QUERY, owner=owner, name=name, number=pr)
    p = data["repository"]["pullRequest"]
    labels = [n["name"] for n in p["labels"]["nodes"] if n["name"] in LABELS]
    return {"me": data["viewer"]["login"], "labels": labels,
            "label": LABELS[labels[0]] if len(labels) == 1 else None, "head": p["headRefOid"],
            "default": data["repository"]["defaultBranchRef"]["name"], "body": p["body"] or "",
            "reviews": p["reviews"]["nodes"]}


def is_mine(node, me):
    return ((node.get("author") or {}).get("login") or "").lower() == me.lower()


def label_request(labels):
    """The comment on a PR the reviewer won't review yet, in plain words."""
    if labels:
        named = " and ".join(f"`{n}`" for n in labels)
        why = f"this PR has more than one SSA label ({named}). Keep the one that says"
    else:
        why = "this PR has no SSA label. Add one of `ssa-ship`, `ssa-show`, `ssa-ask` or `ssa-review` to say"
    return (f"Not reviewing yet: {why} how closely it needs reviewing. The `ssa-apply` skill says which one fits. "
            "Then comment here mentioning me with `review` to ask for it; no re-request is needed.\n\n" + NEEDS_LABEL)


def asked_before(repo, pr, me):
    """Whether my label ask is anywhere on the PR. Reads every page, oldest
    first, stopping at the ask: on a busy PR it can be hundreds back."""
    page = 1
    while True:
        batch = rest("GET", f"/repos/{repo}/issues/{pr}/comments?per_page=100&page={page}")
        if any(NEEDS_LABEL in (c.get("body") or "") and
               ((c.get("user") or {}).get("login") or "").lower() == me.lower() for c in batch):
            return True
        if len(batch) < 100:
            return False
        page += 1


def ask_for_label(repo, pr, d):
    """Comment asking for exactly one label, unless my ask is already on the
    PR. That stops a repeat when start runs again later; two starts running
    at the same moment can both miss each other and post twice."""
    if asked_before(repo, pr, d["me"]):
        posted = "already posted"
    else:
        rest("POST", f"/repos/{repo}/issues/{pr}/comments", {"body": label_request(d["labels"])})
        posted = "posted"
    raise Refused(f"the PR has {len(d['labels'])} ssa-* labels; asked for exactly one ({posted}), so stop",
                  needs_label=True, labels=d["labels"], comment=posted)


def first_line(label, head):
    return f"**SSA: {label.capitalize()}** · reviewed `{head[:12]}`"


def visible_lines(body):
    """Each line, raw and as GitHub shows it, as (raw, text, in_code); text
    is None for a line hidden whole. One scan tracks
    both HTML comments and code fences: a comment outside a fence is hidden
    whole, fences and headings inside it included; inside a fence a comment
    or a # line is code."""
    in_comment, fence = False, None
    for line in body.splitlines():
        if fence:
            closed = FENCE.match(line)
            if closed and closed.group(1)[0] == fence[0] and len(closed.group(1)) >= len(fence) \
                    and not line[closed.end():].strip():
                fence = None
            yield line, line, True
            continue
        text = line
        if in_comment:
            end = text.find("-->")
            if end < 0:
                yield line, None, False
                continue
            text, in_comment = text[end + 3:], False
        text = re.sub(r"<!--.*?-->", "", text)
        opened = text.find("<!--")
        if opened >= 0:
            text, in_comment = text[:opened], True
        fenced = FENCE.match(text)
        if fenced:
            fence = fenced.group(1)
        yield line, text, False


def section_lines(label, body):
    """The lines under the label's exact ## heading, as (raw, shown) pairs,
    up to the next # or ## heading GitHub shows. None for a Ship or a
    missing heading."""
    if label in NO_SECTION:
        return None
    heading, lines = HEADING[label], None
    for raw, text, code in visible_lines(body):
        if lines is None:
            if text is not None and not code and text.rstrip() == heading:
                lines = []
        elif text is not None and not code and SECTION_END.match(text):
            break
        else:
            lines.append((raw, text))
    return lines


def section(label, body):
    """The note as GitHub shows it, template placeholders (HTML comments
    outside code fences) removed. None for a Ship, a missing heading or no
    text: this decides whether there's a note at all."""
    lines = section_lines(label, body)
    text = "\n".join(t for _, t in lines or [] if t is not None).strip()
    return text or None


def fingerprint(label, body):
    """Ties a review to the note it answered: submit refuses if it changed.
    It hashes the raw text, so any edit counts, hidden or shown."""
    lines = section_lines(label, body)
    if lines is None:
        return None
    return hashlib.sha256("\n".join(r for r, _ in lines).strip().encode()).hexdigest()[:16]


def section_present(label, body):
    return None if label in NO_SECTION else section(label, body) is not None


def max_rounds(repo, branch):
    """From the default branch's gate config, as the merge gate reads it: a PR,
    or a lower stage of its stack, can't change its own limit."""
    try:
        found = rest("GET", f"/repos/{repo}/contents/.github/coding-protocol.json?ref={branch}")
        return json.loads(base64.b64decode(found["content"])).get("max_review_rounds")
    except (GhError, KeyError, ValueError):
        return None


def start(repo, pr):
    d = load_pr(repo, pr)
    if d["label"] is None:
        ask_for_label(repo, pr, d)
    rounds = sum(1 for r in d["reviews"] if is_mine(r, d["me"]) and (r.get("body") or "").startswith("**SSA:"))
    limit = max_rounds(repo, d["default"])
    try:
        rest("POST", f"/repos/{repo}/issues/{pr}/reactions", {"content": "eyes"})
    except GhError:
        pass  # 👀 says the review started; it never stops one
    return {"label": d["label"], "head": d["head"], "first_line": first_line(d["label"], d["head"]),
            "section_present": section_present(d["label"], d["body"]),
            "section_fingerprint": fingerprint(d["label"], d["body"]), "rounds_so_far": rounds,
            "max_review_rounds": limit, "past_round_limit": limit is not None and rounds >= limit}


def problems(d, review):
    label, event, body = d["label"], review.get("event"), (review.get("body") or "").strip()
    comments = review.get("comments") or []
    found = []
    if review.get("head") != d["head"]:
        found.append(f"the PR moved from {review.get('head')} to {d['head']}; review the new head")
    if event not in EVENTS[label]:
        found.append(f"{event} isn't a verdict for ssa-{label}" +
                     ("; a Show or Ship never requests changes" if event == "REQUEST_CHANGES" else ""))
    expected = first_line(label, d["head"])
    if body.split("\n", 1)[0] != expected:
        found.append(f"the body must start with: {expected}")
    if label == "ship" and body != expected:
        found.append("a Ship review's body is the first line alone; findings go in inline comments")
    if label not in NO_SECTION and review.get("section_fingerprint") != fingerprint(label, d["body"]):
        found.append(f"the {HEADING[label]} section changed since start, or review.json has no "
                     "section_fingerprint: re-read it and run start again")
    if label in REQUIRED_SECTION and section_present(label, d["body"]) is False and event == "APPROVE":
        found.append(f"the {HEADING[label]} section is missing or empty: comment instead of approving")
    blocking = [c for c in comments if (c.get("body") or "").startswith(BLOCKING)]
    for c in comments:
        text = c.get("body") or ""
        if len(text.split()) > COMMENT_WORDS:
            found.append(f"{c.get('path')}:{c.get('line')}: {len(text.split())} words; keep it to {COMMENT_WORDS}")
        if label == "show" and not text.startswith(("nit:", "suggestion:")):
            found.append(f"{c.get('path')}:{c.get('line')}: a Show comment starts with nit: or suggestion:")
    if blocking and label not in BLOCKS:
        found.append("only an Ask or Review finding blocks")
    if label in BLOCKS and blocking and event != "REQUEST_CHANGES":
        found.append("a blocking finding means REQUEST_CHANGES")
    if label in BLOCKS and event == "REQUEST_CHANGES" and not blocking:
        found.append("request changes only with a **Blocking:** finding")
    return found


def submit(repo, pr, review_file):
    with open(review_file, encoding="utf-8") as f:
        review = json.load(f)
    d = load_pr(repo, pr)
    if d["label"] is None:
        raise Refused(f"the PR has {len(d['labels'])} ssa-* labels; run start, which asks for exactly one")
    found = problems(d, review)
    if found:
        raise Refused("; ".join(found))
    payload = {"commit_id": d["head"], "event": review["event"], "body": review["body"],
               "comments": [{"path": c["path"], "line": c["line"], "side": "RIGHT", "body": c["body"]}
                            for c in review.get("comments") or []]}
    result = rest("POST", f"/repos/{repo}/pulls/{pr}/reviews", payload)
    return {"review_id": result.get("id"), "event": review["event"], "head": d["head"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "submit"):
        p = sub.add_parser(name)
        p.add_argument("repo")
        p.add_argument("pr", type=int)
    sub.choices["submit"].add_argument("review_file")
    a = parser.parse_args(argv)
    try:
        out = start(a.repo, a.pr) if a.command == "start" else submit(a.repo, a.pr, a.review_file)
    except Refused as e:
        print(json.dumps({"refused": str(e), **e.details}))
        return 1
    except GhError as e:
        print(json.dumps({"error": str(e)}))
        return 2
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
