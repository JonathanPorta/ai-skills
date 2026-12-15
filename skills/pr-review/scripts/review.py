#!/usr/bin/env python3
"""Local helper for the pr-review skill.

It turns a list of findings into a GitHub pull request review with each comment
on the line it is about. In colleague mode the review is left pending, for the
user to read, edit and submit. In gate mode it is submitted. It reads a diff to
know which lines can carry a comment, and it talks to GitHub only through the
`gh` command line tool, and only in the `diff` and `post` commands.
Python 3.10+, standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ASSETS = Path(__file__).resolve().parents[1] / "assets"
MODES = ("colleague", "gate")
SEVERITIES = ("blocking", "important", "question", "nit")
SIDES = ("RIGHT", "LEFT")
EVENTS = ("COMMENT", "APPROVE", "REQUEST_CHANGES")
FINDING_KEYS = {"id", "path", "line", "start_line", "side", "severity", "title", "comment", "evidence", "required", "proof"}
DOCUMENT_KEYS = {"summary", "findings", "notes"}
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class Problem(Exception):
    """A user-facing failure: printed without a traceback, exit status 2."""


# ------------------------------------------------------------------ the diff

def commentable_lines(diff: str) -> dict[str, dict[str, set[int]]]:
    """Which lines of each file a review comment can sit on: {path: {"RIGHT": {...}, "LEFT": {...}}}.

    GitHub accepts a comment only on a line inside a hunk of the diff: an added or unchanged line on the right
    side, a removed or unchanged line on the left. Anything else makes it refuse the whole review.
    """
    files: dict[str, dict[str, set[int]]] = {}
    current = None
    before = None                                             # the file's old name: a deleted file has no new one
    old = new = 0
    in_hunk = False
    def bare(name: str, prefix: str) -> str | None:
        name = unquote_path(name)
        if name == "/dev/null":
            return None
        return name[2:] if name.startswith(prefix) else name

    # Only a newline ends a record. str.splitlines() would also break at form feeds and Unicode line
    # separators, which Git treats as part of a line's content.
    records = diff.split("\n")
    if records and records[-1] == "":
        records.pop()                                         # the newline that ends the diff, not an empty line of it
    for line in records:
        line = line[:-1] if line.endswith("\r") and not line.startswith(("+", "-", " ")) else line
        if line.startswith("diff --git "):
            current, before, in_hunk = None, None, False
        elif not in_hunk and line.startswith("--- "):
            before = bare(line[4:], "a/")
        elif not in_hunk and line.startswith("+++ "):
            name = bare(line[4:], "b/") or before
            current = files.setdefault(name, {"RIGHT": set(), "LEFT": set()}) if name else None
        else:
            match = HUNK.match(line)
            if match:
                old, new, in_hunk = int(match.group(1)), int(match.group(3)), True
            elif in_hunk and current is not None:
                if line.startswith("+"):
                    current["RIGHT"].add(new)
                    new += 1
                elif line.startswith("-"):
                    current["LEFT"].add(old)
                    old += 1
                elif line.startswith(" ") or line == "":
                    current["RIGHT"].add(new)
                    current["LEFT"].add(old)
                    old, new = old + 1, new + 1
                elif not line.startswith("\\"):
                    in_hunk = False
    return files


GIT_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def unquote_path(name: str) -> str:
    """A path as Git prints it in a diff header. Git wraps a path in quotes and escapes it (octal bytes for
    anything outside ASCII) when it holds special characters; an ordinary path is returned unchanged."""
    name = name.rstrip("\r")
    if not name.startswith('"'):
        return name.split("\t")[0]                            # Git ends a name that has spaces with a tab; the spaces are the name's
    name = name[:name.rfind('"') + 1]
    if len(name) < 2:
        return name
    raw, body, index = bytearray(), name[1:-1], 0
    while index < len(body):
        char = body[index]
        if char != "\\" or index + 1 == len(body):
            raw += char.encode("utf-8")
            index += 1
        elif body[index + 1] in GIT_ESCAPES:
            raw.append(GIT_ESCAPES[body[index + 1]])
            index += 2
        elif body[index + 1:index + 4].isdigit() and len(body[index + 1:index + 4]) == 3:
            raw.append(int(body[index + 1:index + 4], 8) & 0xFF)
            index += 4
        else:
            raw += char.encode("utf-8")
            index += 1
    return raw.decode("utf-8", errors="replace")


def read_text(path: str, what: str) -> str:
    # Bytes, not read_text(): universal newlines would turn a carriage return inside a diff line into a record break.
    try:
        return Path(path).read_bytes().decode("utf-8")
    except OSError as error:
        raise Problem(f"cannot read {what} {path}: {error.strerror}") from error
    except UnicodeDecodeError as error:
        raise Problem(f"{what} {path} is not UTF-8 text") from error


# ------------------------------------------------------------------ findings

def load_findings(path: str) -> dict:
    try:
        document = json.loads(read_text(path, "findings file"))
    except ValueError as error:
        raise Problem(f"{path} is not valid JSON: {error}") from error
    if not isinstance(document, dict):
        raise Problem(f"{path} must hold one JSON object with 'summary' and 'findings'")
    unknown = set(document) - DOCUMENT_KEYS
    if unknown:
        raise Problem(f"{path}: unknown key {sorted(unknown)[0]!r} (known: {', '.join(sorted(DOCUMENT_KEYS))})")
    if not isinstance(document.get("summary", ""), str):
        raise Problem(f"{path}: 'summary' must be text")
    findings = document.get("findings", [])
    if not isinstance(findings, list):
        raise Problem(f"{path}: 'findings' must be a list")
    notes = document.get("notes", [])
    if not isinstance(notes, list) or not all(isinstance(note, str) and note.strip() for note in notes):
        raise Problem(f"{path}: 'notes' must be a list of non-empty strings")
    whole = lambda value: isinstance(value, int) and not isinstance(value, bool) and value >= 1
    for index, finding in enumerate(findings, 1):
        where = f"{path}: finding {index}"
        if not isinstance(finding, dict):
            raise Problem(f"{where} must be an object")
        unknown = set(finding) - FINDING_KEYS
        if unknown:
            raise Problem(f"{where}: unknown key {sorted(unknown)[0]!r} (known: {', '.join(sorted(FINDING_KEYS))})")
        if not isinstance(finding.get("comment"), str) or not finding["comment"].strip():
            raise Problem(f"{where} needs a non-empty 'comment'")
        if finding.get("severity", "important") not in SEVERITIES:
            raise Problem(f"{where}: 'severity' must be one of {', '.join(SEVERITIES)}")
        if finding.get("side", "RIGHT") not in SIDES:
            raise Problem(f"{where}: 'side' must be RIGHT (the new file) or LEFT (the old one)")
        if "path" in finding and (not isinstance(finding["path"], str) or not finding["path"].strip()):
            raise Problem(f"{where}: 'path' must be a file path")
        for key in ("line", "start_line"):
            if key in finding and not whole(finding[key]):
                raise Problem(f"{where}: '{key}' must be a line number, 1 or more")
        if "line" in finding and "path" not in finding:
            raise Problem(f"{where} has a line and no path")
        if "start_line" in finding and ("line" not in finding or finding["start_line"] > finding["line"]):
            raise Problem(f"{where}: 'start_line' needs a 'line' at or after it")
        for key in ("id", "title", "evidence", "required", "proof"):
            if key in finding and not isinstance(finding[key], str):
                raise Problem(f"{where}: '{key}' must be text")
    return {"summary": document.get("summary", "").strip(), "findings": findings, "notes": notes}


def placement(finding: dict, lines: dict[str, dict[str, set[int]]]) -> str | None:
    """None when the finding can sit on its line; otherwise why it cannot."""
    if "path" not in finding or "line" not in finding:
        return "no line given"
    if finding["path"] not in lines:
        return f"{finding['path']} is not in the diff"
    side = finding.get("side", "RIGHT")
    span = range(finding.get("start_line", finding["line"]), finding["line"] + 1)
    missing = [number for number in span if number not in lines[finding["path"]][side]]
    if missing:
        return f"{finding['path']}:{missing[0]} is outside the diff's hunks on the {side} side"
    return None


def finding_id(finding: dict, index: int) -> str:
    return finding.get("id") or f"F{index}"


def finding_body(finding: dict, index: int, mode: str) -> str:
    """The text of one comment. A colleague gets the comment as written; a gate gets the parts it acts on."""
    comment = finding["comment"].strip()
    if mode == "colleague":
        return comment
    head = f"**{finding_id(finding, index)} — {finding.get('severity', 'important').capitalize()}"
    head += f": {finding['title'].strip()}**" if finding.get("title", "").strip() else "**"
    parts = [head, comment]
    for key, label in (("evidence", "Evidence"), ("required", "Required outcome"), ("proof", "Proof")):
        if finding.get(key, "").strip():
            parts.append(f"- **{label}:** {finding[key].strip()}")
    return "\n\n".join(parts[:2]) + ("\n\n" + "\n".join(parts[2:]) if len(parts) > 2 else "")


def build_payload(document: dict, lines: dict, mode: str, head: str, event: str | None, footer: str) -> tuple[dict, list[str]]:
    """(the review to send, what was moved into the summary and why)."""
    comments, loose, moved = [], [], []
    for index, finding in enumerate(document["findings"], 1):
        reason = placement(finding, lines)
        body = finding_body(finding, index, mode)
        if reason:
            where = f"`{finding['path']}" + (f":{finding['line']}`" if "line" in finding else "`") if "path" in finding else ""
            loose.append(f"- {where + ': ' if where else ''}{body}" if mode == "colleague" else f"{body}\n\n_Where: {where or 'the change as a whole'}_")
            moved.append(f"{finding_id(finding, index)}: {reason}; it goes in the summary")
            continue
        comment = {"path": finding["path"], "line": finding["line"], "side": finding.get("side", "RIGHT"), "body": body}
        if finding.get("start_line", finding["line"]) != finding["line"]:
            comment.update({"start_line": finding["start_line"], "start_side": comment["side"]})
        comments.append(comment)
    sections = [document["summary"]] if document["summary"] else []
    if loose:
        sections.append(("Also:\n\n" if mode == "colleague" else "### Findings outside the diff\n\n") + ("\n" if mode == "colleague" else "\n\n").join(loose))
    if document["notes"] and mode == "gate":
        sections.append("### Not checked\n\n" + "\n".join(f"- {note}" for note in document["notes"]))
    if footer:
        sections.append(footer)
    payload: dict = {"commit_id": head, "body": "\n\n".join(sections), "comments": comments}
    if mode == "gate":
        payload["event"] = event or "COMMENT"
    return payload, moved


# ------------------------------------------------------------------ gh

def run_gh(arguments: list[str], host: str | None, stdin: str | None = None) -> str:
    if not shutil.which("gh"):
        raise Problem("the gh command line tool is not installed; this command needs it")
    environment = dict(os.environ)
    if host:
        environment["GH_HOST"] = host
    # gh is given our text or nothing at all: it must never wait on whatever this process has for standard input
    feed = {"input": stdin.encode("utf-8")} if stdin is not None else {"stdin": subprocess.DEVNULL}
    # Bytes in and out: text=True would translate newlines, and a carriage return inside a diff line is content.
    result = subprocess.run(["gh", *arguments], capture_output=True, env=environment, **feed)
    stdout, stderr = result.stdout.decode("utf-8", errors="replace"), result.stderr.decode("utf-8", errors="replace")
    if result.returncode != 0:
        message = (stderr or stdout).strip().splitlines()
        raise Problem(f"gh {' '.join(arguments[:3])} failed: {message[-1] if message else 'no output'}")
    return stdout


def json_pages(text: str) -> list:
    """Every item from gh's paginated output: one JSON array per page, printed one after another."""
    items, decoder, index = [], json.JSONDecoder(), 0
    while index < len(text):
        if text[index].isspace():
            index += 1
            continue
        try:
            value, index = decoder.raw_decode(text, index)
        except ValueError as error:
            raise Problem(f"gh returned something that is not JSON: {error}") from error
        items += value if isinstance(value, list) else [value]
    return items


def effective_host(named: str | None) -> str:
    """The host a command will really talk to: the one named, else gh's GH_HOST, else github.com. It is written into
    the payload, so posting from another shell cannot send a review to a different server."""
    return named or os.environ.get("GH_HOST") or "github.com"


def pull_head(repo: str, number: int, host: str | None) -> str:
    return run_gh(["api", f"repos/{repo}/pulls/{number}", "--jq", ".head.sha"], host).strip()


def check_target(repo: str, number: int) -> None:
    if not REPO.fullmatch(repo):
        raise Problem("--repo must look like owner/name")
    if number < 1:
        raise Problem("--pr must be a pull request number")


# ------------------------------------------------------------------ commands

def command_diff(args: argparse.Namespace) -> int:
    """Fetch a pull request's diff and its head commit, so the other commands need no network."""
    check_target(args.repo, args.pr)
    host = effective_host(args.host)
    before = pull_head(args.repo, args.pr, host)
    diff = run_gh(["api", f"repos/{args.repo}/pulls/{args.pr}", "-H", "Accept: application/vnd.github.v3.diff"], host)
    facts = json.loads(run_gh(["api", f"repos/{args.repo}/pulls/{args.pr}", "--jq", "{head: .head.sha, base: .base.sha, author: .user.login, state: .state, draft: .draft}"], host))
    if facts["head"] != before:
        raise Problem(f"{args.repo}#{args.pr} changed while it was being fetched ({before[:12]} became {facts['head'][:12]}). Run diff again")
    out = Path(args.out)
    with out.open("w", encoding="utf-8", newline="") as handle:      # newline="": write the diff exactly as gh sent it
        handle.write(diff)
    lines = commentable_lines(diff)
    print(f"diff={out}")
    for key in ("head", "base", "author", "state", "draft"):
        print(f"{key}={str(facts[key]).lower() if isinstance(facts[key], bool) else facts[key]}")
    print(f"files={len(lines)}")
    return 0


def command_lines(args: argparse.Namespace) -> int:
    """Print the lines of the diff a comment can sit on, as ranges per file."""
    lines = commentable_lines(read_text(args.diff, "diff"))
    for path in sorted(lines):
        if args.path and path != args.path:
            continue
        for side in SIDES:
            numbers = sorted(lines[path][side])
            ranges, start = [], None
            for position, number in enumerate(numbers):
                start = number if start is None else start
                if position + 1 == len(numbers) or numbers[position + 1] != number + 1:
                    ranges.append(str(start) if start == number else f"{start}-{number}")
                    start = None
            print(f"{path}\t{side}\t{','.join(ranges)}")
    return 0


def command_check(args: argparse.Namespace) -> int:
    """Say where each finding will land: on its line, or in the summary because the line is not in the diff."""
    document = load_findings(args.findings)
    lines = commentable_lines(read_text(args.diff, "diff"))
    inline = 0
    for index, finding in enumerate(document["findings"], 1):
        reason = placement(finding, lines)
        if reason:
            print(f"{finding_id(finding, index)}\tsummary\t{reason}")
        else:
            inline += 1
            print(f"{finding_id(finding, index)}\tinline\t{finding['path']}:{finding['line']}")
    print(f"{inline} inline, {len(document['findings']) - inline} in the summary")
    if args.strict and inline != len(document["findings"]):
        return 1
    return 0


def command_payload(args: argparse.Namespace) -> int:
    """Write the review as the JSON GitHub expects. Colleague mode never carries an event, so it stays pending."""
    if not re.fullmatch(r"[0-9a-f]{40}", args.head):
        raise Problem("--head must be the pull request's full head commit, as the diff command prints it")
    check_target(args.repo, args.pr)
    if args.mode == "colleague" and args.event:
        raise Problem("a colleague review is left pending for the user to submit; --event is for gate mode only")
    document = load_findings(args.findings)
    if not document["summary"] and not document["findings"]:
        raise Problem("nothing to say: the findings file has no summary and no findings")
    footer = read_text(args.footer_file, "footer file").strip() if args.footer_file else (args.footer or "").strip()
    payload, moved = build_payload(document, commentable_lines(read_text(args.diff, "diff")), args.mode, args.head, args.event, footer)
    wrapped = {"target": {"repo": args.repo, "pr": args.pr, "host": effective_host(args.host)}, "review": payload}
    Path(args.out).write_text(json.dumps(wrapped, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"payload={args.out}")
    print(f"for={args.repo}#{args.pr} at {args.head[:12]}")
    print(f"mode={args.mode}")
    print(f"state={'pending (the user submits it)' if 'event' not in payload else 'submitted as ' + payload['event']}")
    print(f"inline={len(payload['comments'])}")
    for line in moved:
        print(f"moved={line}")
    return 0


def command_post(args: argparse.Namespace) -> int:
    """Send a payload to the pull request it was built for. Without an event it becomes a pending review."""
    try:
        wrapped = json.loads(read_text(args.payload, "payload"))
    except ValueError as error:
        raise Problem(f"{args.payload} is not valid JSON: {error}") from error
    target = wrapped.get("target") if isinstance(wrapped, dict) else None
    payload = wrapped.get("review") if isinstance(wrapped, dict) else None
    if not isinstance(target, dict) or not isinstance(payload, dict) or "commit_id" not in payload:
        raise Problem(f"{args.payload} is not a review payload; make one with the payload command")
    repo, number, host = str(target.get("repo", "")), target.get("pr"), target.get("host") or "github.com"
    if not isinstance(number, int) or isinstance(number, bool):
        raise Problem(f"{args.payload} does not say which pull request it is for")
    check_target(repo, number)
    if (args.repo and args.repo != repo) or (args.pr is not None and args.pr != number) or (args.host and args.host != host):
        raise Problem(f"{args.payload} was built for {repo}#{number} on {host}, not for the pull request named here")
    event = payload.get("event")
    if event is not None and event not in EVENTS:
        raise Problem(f"{args.payload}: unknown event {event!r}")
    if event is not None and not args.submit:
        raise Problem(f"{args.payload} would be submitted as {event}. Pass --submit to send it, or build it in colleague mode to leave it pending")
    live = pull_head(repo, number, host)
    if live != payload["commit_id"]:
        raise Problem(f"{repo}#{number} has moved: the review is about {payload['commit_id'][:12]} and the head is now {live[:12]}. "
                      "Nothing was posted. Fetch the diff again and rebuild the review")
    me = run_gh(["api", "user", "--jq", ".login"], host).strip()
    reviews = json_pages(run_gh(["api", f"repos/{repo}/pulls/{number}/reviews", "--paginate", "--jq",
                                 "[.[] | select(.state == \"PENDING\") | {id: .id, user: .user.login}]"], host))
    mine = [review for review in reviews if isinstance(review, dict) and review.get("user") == me]
    if mine and not args.replace:
        raise Problem(f"{me} already has a pending review on this pull request (id {mine[0]['id']}). GitHub allows one. "
                      "Submit or discard it, or pass --replace to discard it and post this one")
    for review in mine:
        run_gh(["api", "-X", "DELETE", f"repos/{repo}/pulls/{number}/reviews/{review['id']}"], host)
    created = json.loads(run_gh(["api", "-X", "POST", f"repos/{repo}/pulls/{number}/reviews", "--input", "-"], host, stdin=json.dumps(payload)))
    after = pull_head(repo, number, host)
    print(f"review={created.get('id')}")
    print(f"state={created.get('state')}")
    print(f"url={created.get('html_url')}")
    print(f"inline={len(payload.get('comments', []))}")
    print(f"stale={'no' if after == payload['commit_id'] else 'yes: the head moved to ' + after[:12] + ' while this was being posted; the review is about ' + payload['commit_id'][:12]}")
    if created.get("state") == "PENDING":
        print("next=the user opens the pull request, reads and edits the comments, and submits the review")
    return 0 if after == payload["commit_id"] else 3


def command_profile(args: argparse.Namespace) -> int:
    home = Path(args.home or os.environ.get("PR_REVIEW_HOME") or Path.home() / ".pr-review").expanduser()
    path = home / "profile.md"
    if args.init:
        home.mkdir(parents=True, exist_ok=True)
        try:
            home.chmod(0o700)
        except OSError:
            pass
        if path.exists():
            print(f"kept    {path}")
        else:
            shutil.copyfile(ASSETS / "profile.example.md", path)
            print(f"created {path} (an example: replace its contents with your own)")
    print(f"profile={path}")
    print(f"exists={'yes' if path.is_file() else 'no'}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, function, text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        sub.set_defaults(function=function)
        return sub

    def target(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--repo", required=True, help="owner/name")
        sub.add_argument("--pr", required=True, type=int, help="pull request number")
        sub.add_argument("--host", help="GitHub host, for GitHub Enterprise (default: gh's own default)")

    profile = add("profile", command_profile, "Print where the user's review profile is and whether it exists.")
    profile.add_argument("--home", help="profile home (default: $PR_REVIEW_HOME, else ~/.pr-review)")
    profile.add_argument("--init", action="store_true", help="create the home and an example profile; an existing profile is kept")
    diff = add("diff", command_diff, "Fetch a pull request's diff and head commit with gh.")
    target(diff)
    diff.add_argument("--out", required=True, help="file to write the diff to")
    lines = add("lines", command_lines, "Print the lines of a diff that can carry a comment.")
    lines.add_argument("diff")
    lines.add_argument("--path", help="only this file")
    check = add("check", command_check, "Say where each finding will land: on its line or in the summary.")
    check.add_argument("findings")
    check.add_argument("--diff", required=True)
    check.add_argument("--strict", action="store_true", help="exit 1 unless every finding lands on a line")
    payload = add("payload", command_payload, "Write the review as JSON for GitHub.")
    payload.add_argument("findings")
    payload.add_argument("--diff", required=True)
    payload.add_argument("--mode", required=True, choices=MODES)
    target(payload)
    payload.add_argument("--head", required=True, help="the full head commit the review is about, as the diff command prints it")
    payload.add_argument("--event", choices=EVENTS, help="gate mode only (default COMMENT)")
    payload.add_argument("--footer", help="text to end the summary with, such as a marker your own tooling reads")
    payload.add_argument("--footer-file", help="the same, read from a file")
    payload.add_argument("--out", required=True)
    post = add("post", command_post, "Send a payload with gh. Without an event it becomes a pending review.")
    post.add_argument("payload")
    post.add_argument("--repo", help="only to double-check: the payload already names its pull request")
    post.add_argument("--pr", type=int, help="only to double-check")
    post.add_argument("--host", help="only to double-check")
    post.add_argument("--submit", action="store_true", help="allow a payload that carries an event to be submitted")
    post.add_argument("--replace", action="store_true", help="discard this user's existing pending review first")
    args = parser.parse_args()
    try:
        return args.function(args)
    except Problem as problem:
        print(f"pr-review: {problem}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
