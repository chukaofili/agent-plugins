#!/usr/bin/env python3
"""The GitHub steps of the ssa-review skill, with its checks built in.

Needs Python 3 (standard library only) and the `gh` CLI, signed in as the
reviewer. Every command prints JSON. A step the skill forbids is refused:
exit 1 with {"refused": "..."}. A GitHub error exits 2 with {"error": "..."}.

  start  REPO PR               before reviewing: the label, the pinned head,
                               whether the Show/Ask section is there, review
                               rounds so far, and 👀 on the PR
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
LABELS = {"ssa-ship": "ship", "ssa-show": "show", "ssa-ask": "ask"}
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
SECTION_END = re.compile(r" {0,3}#{1,2}(?:[ \t]|$)")  # a # or ## heading ends a ## section, as GitHub renders it
EVENTS = {"ship": {"APPROVE", "COMMENT"}, "show": {"APPROVE", "COMMENT"},
          "ask": {"APPROVE", "COMMENT", "REQUEST_CHANGES"}}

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


def load_pr(repo, pr):
    owner, name = repo.split("/", 1)
    data = graphql(PR_QUERY, owner=owner, name=name, number=pr)
    p = data["repository"]["pullRequest"]
    labels = [LABELS[n["name"]] for n in p["labels"]["nodes"] if n["name"] in LABELS]
    if len(labels) != 1:
        raise Refused(f"the PR has {len(labels)} ssa-* labels; comment asking for exactly one, and stop")
    return {"me": data["viewer"]["login"], "label": labels[0], "head": p["headRefOid"],
            "default": data["repository"]["defaultBranchRef"]["name"], "body": p["body"] or "", "reviews": p["reviews"]["nodes"]}


def first_line(label, head):
    return f"**SSA: {label.capitalize()}** · reviewed `{head[:12]}`"


def section(label, body):
    """The text under the label's exact ## heading, with template placeholders
    (HTML comments outside code fences) removed. None for a Ship, a missing
    heading or no text."""
    if label == "ship":
        return None
    heading, lines, fence = f"## {label.capitalize()}", None, None
    for line in body.splitlines():
        # Inside a code fence a # line is code, not a heading, as GitHub renders it.
        opened = FENCE.match(line)
        if fence:
            if opened and opened.group(1)[0] == fence[0] and len(opened.group(1)) >= len(fence) \
                    and not line[opened.end():].strip():
                fence = None
            if lines is not None:
                lines.append((line, True))
            continue
        if opened:
            fence = opened.group(1)
        if lines is None:
            lines = [] if line.rstrip() == heading else None
        elif SECTION_END.match(line):
            break
        else:
            lines.append((line, False))
    # Strip placeholders run by run of prose: in a fence an HTML comment is code.
    parts, prose = [], []
    for line, code in lines or []:
        if code:
            parts.append(re.sub(r"<!--.*?-->", "", "\n".join(prose), flags=re.S))
            parts.append(line)
            prose = []
        else:
            prose.append(line)
    parts.append(re.sub(r"<!--.*?-->", "", "\n".join(prose), flags=re.S))
    text = "\n".join(parts).strip()
    return text or None


def fingerprint(label, body):
    """Ties a review to the note it answered: submit refuses if it changed."""
    text = section(label, body)
    return hashlib.sha256(text.encode()).hexdigest()[:16] if text else None


def section_present(label, body):
    return None if label == "ship" else section(label, body) is not None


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
    rounds = sum(1 for r in d["reviews"]
                 if ((r.get("author") or {}).get("login") or "").lower() == d["me"].lower()
                 and (r.get("body") or "").startswith("**SSA:"))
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
    if label != "ship" and review.get("section_fingerprint") != fingerprint(label, d["body"]):
        found.append(f"the ## {label.capitalize()} section changed since start, or review.json has no "
                     "section_fingerprint: re-read it and run start again")
    if section_present(label, d["body"]) is False and event == "APPROVE":
        found.append(f"the ## {label.capitalize()} section is missing or empty: comment instead of approving")
    blocking = [c for c in comments if (c.get("body") or "").startswith(BLOCKING)]
    for c in comments:
        text = c.get("body") or ""
        if len(text.split()) > COMMENT_WORDS:
            found.append(f"{c.get('path')}:{c.get('line')}: {len(text.split())} words; keep it to {COMMENT_WORDS}")
        if label == "show" and not text.startswith(("nit:", "suggestion:")):
            found.append(f"{c.get('path')}:{c.get('line')}: a Show comment starts with nit: or suggestion:")
    if blocking and label != "ask":
        found.append("only an Ask finding blocks")
    if label == "ask" and blocking and event != "REQUEST_CHANGES":
        found.append("a blocking finding means REQUEST_CHANGES")
    if label == "ask" and event == "REQUEST_CHANGES" and not blocking:
        found.append("request changes only with a **Blocking:** finding")
    return found


def submit(repo, pr, review_file):
    with open(review_file, encoding="utf-8") as f:
        review = json.load(f)
    d = load_pr(repo, pr)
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
        print(json.dumps({"refused": str(e)}))
        return 1
    except GhError as e:
        print(json.dumps({"error": str(e)}))
        return 2
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
