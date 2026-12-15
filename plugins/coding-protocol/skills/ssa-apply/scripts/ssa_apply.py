#!/usr/bin/env python3
"""The mechanical steps of the ssa-apply skill: the ask list and the label.

Needs Python 3 (standard library only); `audit` needs `git`, `label` needs
the `gh` CLI. With `node` 22.5 or later installed, the ask list is matched
by the merge gate's own matcher (path.matchesGlob); without it, by a Python
copy that refuses the patterns it can't match the same way. Every command
prints JSON, and says which matcher answered. A step the skill forbids is
refused: exit 1 with {"refused": "..."}. A git or GitHub error exits 2.

  audit [--base BASE] [--label LABEL --body-file FILE]
        before the PR opens: changed files on the ask list (which force
        ssa-ask) and, given a label and the draft body, whether the body
        carries that label's section
  label REPO PR LABEL [--reason TEXT]
        set exactly one ssa-* label on an open PR; a relabel needs a reason,
        which is posted as a comment

Which of Ship, Show, Ask or Review a change needs, past the ask list, is your call;
the script only enforces what isn't a judgement.
"""

import argparse
import base64
import fnmatch
import json
import re
import shutil
import subprocess
import sys

LABELS = ("ssa-ship", "ssa-show", "ssa-ask", "ssa-review")
ALWAYS_ASK = [".github/**"]  # as the merge gate: a change to the gate or CI is an Ask
CONFIG = ".github/coding-protocol.json"
MAX_FILES = 3000  # GitHub stops listing a PR's files here; the gate then treats the PR as an Ask
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
SECTION_END = re.compile(r" {0,3}#{1,2}(?:[ \t]|$)")  # a # or ## heading ends a ## section, as GitHub renders it


class Refused(Exception):
    pass


class GhError(Exception):
    pass


class GitError(Exception):
    pass


class ConfigError(Exception):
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
    # Node negates a class with [^...] as well as [!...]; fnmatch knows only [!...].
    return fnmatch.fnmatchcase(name, re.sub(r"\[\^", "[!", pattern))


def _match(parts, globs):
    if not globs:
        return not parts
    if globs == ["**"]:  # a trailing ** needs at least one more level, as in Node
        return bool(parts) and not any(p.startswith(".") for p in parts)
    if globs[0] == "**":
        return _match(parts, globs[1:]) or (
            bool(parts) and not parts[0].startswith(".") and _match(parts[1:], globs))
    return bool(parts) and _segment(parts[0], globs[0]) and _match(parts[1:], globs[1:])


def expand(glob):
    """Brace alternatives, as Node expands them: db/{a,b}/** is db/a/** and db/b/**."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}", glob)
    if not m:
        return [glob]
    return [g for option in m.group(1).split(",") for g in expand(glob[:m.start()] + option + glob[m.end():])]


def matches(path, glob):
    """The Python copy of the gate's matcher, for when node can't answer."""
    # Syntax the gate's matcher reads one way and fnmatch another: extglobs,
    # brace ranges, POSIX classes such as [[:alpha:]], backslash escapes and
    # .. segments, which Node resolves.
    if re.search(r"[+@!?*]\(|\{[^{}]*\.\.[^{}]*\}|\[:|\\|(^|/)\.\.(/|$)", glob):
        raise Refused(f"ask_paths has {glob!r}, which this script can't match the way the gate does; "
                      "check the ask list by hand")
    path, glob = utf16(path), utf16(glob)
    return any(_match(path.split("/"), segments(g)) for g in expand(glob))


def utf16(text):
    """Characters past U+FFFF as their two UTF-16 halves. The gate's matcher
    runs on JavaScript strings, where ? and [...] match one half, so src/??.ts
    matches src/😀.ts there; matching on halves here gives the same answers."""
    return "".join(c if ord(c) < 0x10000 else
                   chr(0xD800 + ((ord(c) - 0x10000) >> 10)) + chr(0xDC00 + ((ord(c) - 0x10000) & 0x3FF))
                   for c in text)


def segments(glob):
    """Split on /, dropping empty and . segments between the first and last,
    as Node does (src//auth and src/./auth are src/auth). A leading ./ or /
    and a trailing / stay, and match nothing, as in Node."""
    parts = glob.split("/")
    if len(parts) < 3:
        return parts
    return [parts[0]] + [p for p in parts[1:-1] if p not in ("", ".")] + [parts[-1]]


def ask_paths(config_text):
    """The gate's list. No config file (None) means the built-in list only; a
    config that won't parse is an error, as it is for the gate."""
    if config_text is None:
        return list(ALWAYS_ASK)
    try:
        listed = json.loads(config_text).get("ask_paths", [])
    except (ValueError, AttributeError) as e:
        raise ConfigError(f"{CONFIG} won't parse: {e}")
    if not isinstance(listed, list) or not all(isinstance(g, str) for g in listed):
        raise ConfigError(f'{CONFIG}: "ask_paths" must be a list of strings')
    return ALWAYS_ASK + listed


# Reads [[path, glob], ...] on stdin, prints whether each matches, with the
# function the merge gate uses.
NODE_MATCH = ("const {matchesGlob} = require('node:path');"
              "const pairs = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));"
              "process.stdout.write(JSON.stringify(pairs.map(([p, g]) => matchesGlob(p, g))));")


def find_node():
    return shutil.which("node")  # the tests swap this out


def node_matches(pairs):
    """The gate's own answers, or None when node is missing or can't give
    them (older than 22.5, which has no path.matchesGlob)."""
    node = find_node()
    if not node:
        return None
    try:
        proc = subprocess.run([node, "-e", NODE_MATCH], input=json.dumps(pairs),
                              capture_output=True, text=True, timeout=60)
        answers = json.loads(proc.stdout) if proc.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    ok = isinstance(answers, list) and len(answers) == len(pairs) and all(isinstance(a, bool) for a in answers)
    return answers if ok else None


def on_ask_list(files, config_text):
    """The files on the ask list, and which matcher said so: "node" (the
    gate's own), "python" (the copy, when node can't answer), or None when
    no files changed."""
    globs = ask_paths(config_text)
    pairs = [[f, g] for f in files for g in globs]
    if not pairs:
        return [], None  # nothing changed, nothing to match
    answers = node_matches(pairs)
    if answers is not None:
        hit = {f for (f, _), yes in zip(pairs, answers) if yes}
        return [f for f in files if f in hit], "node"
    return [f for f in files if any(matches(f, g) for g in globs)], "python"


def visible_lines(body):
    """Each line as GitHub shows it, as (text, in_code). One scan tracks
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
            yield line, True
            continue
        text = line
        if in_comment:
            end = text.find("-->")
            if end < 0:
                continue
            text, in_comment = text[end + 3:], False
        text = re.sub(r"<!--.*?-->", "", text)
        opened = text.find("<!--")
        if opened >= 0:
            text, in_comment = text[:opened], True
        fenced = FENCE.match(text)
        if fenced:
            fence = fenced.group(1)
        yield text, False


def section_text(heading, body):
    """The text under an exact ## heading as GitHub shows it: template
    placeholders (HTML comments outside code fences) removed."""
    lines = None
    for text, code in visible_lines(body):
        if lines is None:
            if not code and text.rstrip() == heading:
                lines = []
        elif not code and SECTION_END.match(text):
            break
        else:
            lines.append(text)
    return "\n".join(lines or []).strip()


def body_problems(label, body):
    headings = {text.rstrip() for text, code in visible_lines(body) if not code}
    # ssa-show needs its note; an ssa-ask question is optional; ssa-ship and ssa-review carry neither.
    wanted = {"ssa-show": "## Show", "ssa-ask": "## Ask"}.get(label)
    found = []
    if label == "ssa-show" and not section_text(wanted, body):
        found.append(f"{label} needs a '{wanted}' section with a note under it, with that exact heading")
    for other in ({"## Show", "## Ask"} - {wanted}) & headings:
        found.append(f"{label} carries no '{other}' section")
    return found


def local_policy():
    """The config on the default branch, as the gate reads it; --base only bounds the diff."""
    try:
        default = git(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"]).strip()
    except GitError:
        raise ConfigError("can't tell the default branch; run `git remote set-head origin --auto`")
    try:
        git(["rev-parse", "--verify", "--quiet", f"{default}^{{commit}}"])
    except GitError:
        raise ConfigError(f"the default branch {default} isn't here; run `git fetch origin`")
    try:
        git(["cat-file", "-e", f"{default}:{CONFIG}"])
    except GitError:
        return None
    return git(["show", f"{default}:{CONFIG}"])


def audit(base="main", label=None, body_file=None):
    # -z: paths as they are, not quoted; --no-renames: a move lists the old
    # path too, as the gate checks both ends of a rename.
    files = [f for f in git(["diff", "--name-only", "--no-renames", "-z", f"{base}...HEAD"]).split("\0") if f]
    config_text = local_policy()
    matched, matcher = on_ask_list(files, config_text)
    out = {"changed_files": len(files), "ask_paths_matched": matched,
           "forced_label": "ssa-ask" if matched else None, "matcher": matcher}
    if label:
        with open(body_file, encoding="utf-8") as f:
            out["body_problems"] = body_problems(label, f.read())
    return out


def pr_files(repo, pr):
    """Every path the PR touches, both ends of a rename, as the gate reads
    them. None when GitHub cut the list short."""
    found, page = [], 1
    while True:
        batch = rest("GET", f"/repos/{repo}/pulls/{pr}/files?per_page=100&page={page}")
        found += batch
        if len(batch) < 100:
            break
        page += 1
    if len(found) >= MAX_FILES:
        return None
    return [p for f in found for p in (f["filename"], f.get("previous_filename")) if p]


def label(repo, pr, wanted, reason=None):
    if wanted not in LABELS:
        raise Refused(f"{wanted} isn't one of {', '.join(LABELS)}")
    p = rest("GET", f"/repos/{repo}/pulls/{pr}")
    current = [l["name"] for l in p.get("labels", []) if l["name"] in LABELS]
    default = rest("GET", f"/repos/{repo}")["default_branch"]
    try:
        found = rest("GET", f"/repos/{repo}/contents/{CONFIG}?ref={default}")
    except GhError as e:
        if "404" not in str(e):
            raise  # a failed read isn't "no config"
        found = None
    config_text = base64.b64decode(found["content"]).decode() if found else None
    files = pr_files(repo, pr)
    matched, matcher = on_ask_list(files or [], config_text)
    problems = []
    if files is None and wanted != "ssa-ask":
        problems.append(f"GitHub lists only the first {MAX_FILES} files, so the gate needs ssa-ask")
    elif matched and wanted != "ssa-ask":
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
    return {"label": wanted, "was": current, "ask_paths_matched": matched, "matcher": matcher}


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
    except (GhError, GitError, ConfigError) as e:
        print(json.dumps({"error": str(e)}))
        return 2
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
