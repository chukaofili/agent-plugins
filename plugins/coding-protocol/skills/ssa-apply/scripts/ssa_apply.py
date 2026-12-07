#!/usr/bin/env python3
"""The mechanical steps of the ssa-apply skill: the ask list and the label.

Needs Python 3 (standard library only); `audit` needs `git`, `label` needs
the `gh` CLI. Every command prints JSON. A step the skill forbids is
refused: exit 1 with {"refused": "..."}. A git or GitHub error exits 2.

  audit [--base BASE] [--label LABEL --body-file FILE]
        before the PR opens: changed files on the ask list (which force
        ssa-ask) and, given a label and the draft body, whether the body
        carries that label's section
  label REPO PR LABEL [--reason TEXT]
        set exactly one ssa-* label on an open PR; a relabel needs a reason,
        which is posted as a comment

Which of Ship, Show or Ask a change needs, past the ask list, is your call;
the script only enforces what isn't a judgement.
"""

import argparse
import base64
import fnmatch
import json
import subprocess
import sys

LABELS = ("ssa-ship", "ssa-show", "ssa-ask")
ALWAYS_ASK = [".github/**"]  # as the merge gate: a change to the gate or CI is an Ask
CONFIG = ".github/coding-protocol.json"


class Refused(Exception):
    pass


class GhError(Exception):
    pass


class GitError(Exception):
    pass


def run_gh(args, payload=None):
    proc = subprocess.run(["gh", "api", *args], capture_output=True, text=True,
                          input=None if payload is None else json.dumps(payload))
    if proc.returncode != 0:
        raise GhError(proc.stderr.strip() or proc.stdout.strip())
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def run_git(args):
    proc = subprocess.run(["git", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise GitError(proc.stderr.strip())
    return proc.stdout


gh, git = run_gh, run_git  # the tests swap in fakes


def rest(method, path, body=None):
    return gh(["-X", method, path] + (["--input", "-"] if body is not None else []), body)


def _segment(name, pattern):
    # Like Node's path.matchesGlob, which the merge gate uses: a wildcard
    # never matches a name that starts with a dot.
    if name.startswith(".") and not pattern.startswith("."):
        return False
    return fnmatch.fnmatchcase(name, pattern)


def _match(parts, globs):
    if not globs:
        return not parts
    if globs == ["**"]:  # a trailing ** needs at least one more level, as in Node
        return bool(parts) and not any(p.startswith(".") for p in parts)
    if globs[0] == "**":
        return _match(parts, globs[1:]) or (
            bool(parts) and not parts[0].startswith(".") and _match(parts[1:], globs))
    return bool(parts) and _segment(parts[0], globs[0]) and _match(parts[1:], globs[1:])


def matches(path, glob):
    return _match(path.split("/"), glob.split("/"))


def ask_paths(config_text):
    try:
        listed = json.loads(config_text).get("ask_paths") or [] if config_text else []
    except ValueError:
        listed = []
    return ALWAYS_ASK + [g for g in listed if isinstance(g, str)]


def on_ask_list(files, config_text):
    globs = ask_paths(config_text)
    return [f for f in files if any(matches(f, g) for g in globs)]


def body_problems(label, body):
    headings = {line.rstrip() for line in body.splitlines()}
    wanted = {"ssa-show": "## Show", "ssa-ask": "## Ask"}.get(label)
    found = []
    if wanted and wanted not in headings:
        found.append(f"{label} needs a '{wanted}' section, with that exact heading")
    for other in ({"## Show", "## Ask"} - {wanted}) & headings:
        found.append(f"{label} carries no '{other}' section")
    return found


def audit(base="main", label=None, body_file=None):
    files = [f for f in git(["diff", "--name-only", f"{base}...HEAD"]).splitlines() if f]
    try:
        config_text = git(["show", f"{base}:{CONFIG}"])
    except GitError:
        config_text = None
    matched = on_ask_list(files, config_text)
    out = {"changed_files": len(files), "ask_paths_matched": matched,
           "forced_label": "ssa-ask" if matched else None}
    if label:
        with open(body_file, encoding="utf-8") as f:
            out["body_problems"] = body_problems(label, f.read())
    return out


def pr_files(repo, pr):
    files, page = [], 1
    while True:
        batch = rest("GET", f"/repos/{repo}/pulls/{pr}/files?per_page=100&page={page}")
        files += [f["filename"] for f in batch]
        if len(batch) < 100:
            return files
        page += 1


def label(repo, pr, wanted, reason=None):
    if wanted not in LABELS:
        raise Refused(f"{wanted} isn't one of {', '.join(LABELS)}")
    p = rest("GET", f"/repos/{repo}/pulls/{pr}")
    current = [l["name"] for l in p.get("labels", []) if l["name"] in LABELS]
    try:
        found = rest("GET", f"/repos/{repo}/contents/{CONFIG}?ref={p['base']['ref']}")
        config_text = base64.b64decode(found["content"]).decode()
    except (GhError, KeyError, ValueError):
        config_text = None
    matched = on_ask_list(pr_files(repo, pr), config_text)
    problems = []
    if matched and wanted != "ssa-ask":
        problems.append(f"the PR touches the ask list ({', '.join(matched[:5])}), so it's ssa-ask")
    problems += body_problems(wanted, p.get("body") or "")
    relabel = [c for c in current if c != wanted]
    if relabel and not reason:
        problems.append(f"relabelling from {relabel[0]} needs --reason, for the comment reviewers read")
    if problems:
        raise Refused("; ".join(problems))
    for old in relabel:
        rest("DELETE", f"/repos/{repo}/issues/{pr}/labels/{old}")
    if wanted not in current:
        rest("POST", f"/repos/{repo}/issues/{pr}/labels", {"labels": [wanted]})
    if relabel:
        rest("POST", f"/repos/{repo}/issues/{pr}/comments",
             {"body": f"Relabelled `{relabel[0]}` → `{wanted}`: {reason}"})
    return {"label": wanted, "was": current, "ask_paths_matched": matched}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("audit")
    p.add_argument("--base", default="main")
    p.add_argument("--label", choices=LABELS)
    p.add_argument("--body-file")
    p = sub.add_parser("label")
    p.add_argument("repo")
    p.add_argument("pr", type=int)
    p.add_argument("label")
    p.add_argument("--reason")
    a = parser.parse_args(argv)
    if a.command == "audit" and bool(a.label) != bool(a.body_file):
        parser.error("--label and --body-file go together")
    try:
        out = audit(a.base, a.label, a.body_file) if a.command == "audit" else label(a.repo, a.pr, a.label, a.reason)
    except Refused as e:
        print(json.dumps({"refused": str(e)}))
        return 1
    except (GhError, GitError) as e:
        print(json.dumps({"error": str(e)}))
        return 2
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
