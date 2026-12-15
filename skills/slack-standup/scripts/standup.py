#!/usr/bin/env python3
"""Local helper for the slack-standup skill.

It keeps the status home (default ~/.slack-standup), finds the profile (the user's own instructions),
works out the reporting window, holds notes for the next status, checks a draft, and files a posted status.
It never reads a remote system and never posts anything. Python 3.10+, standard library only.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sys

ASSETS = Path(__file__).resolve().parents[1] / "assets"
DEFAULTS = {
    "sections": ["Shipped", "WIP'd", "Blocked", "Heads Up"],
    "extra_sections": [],
    "profile": "",
    "heading_style": "bold-mrkdwn",
    "link_style": "markdown",
    "max_bullets": 12,
    "max_line_length": 300,
    "stale_after_workdays": 2,
    "workdays": [1, 2, 3, 4, 5],
    "banned_phrases": [],
    "ticket_pattern": "[A-Z][A-Z0-9]+-[0-9]+",
}
HEADING_STYLES = {"plain": "{}", "bold-markdown": "**{}**", "bold-mrkdwn": "*{}*"}
LINK_STYLES = ("markdown", "mrkdwn")
CLIPBOARD_TOOLS = ("pbcopy", "wl-copy", "xclip -selection clipboard", "clip.exe", "clipcopy")
GENERIC_LINK_TEXT = {
    "here", "link", "this", "click here", "pr", "this pr", "pull request", "mr", "ticket", "issue",
    "doc", "docs", "page", "this page", "url", "see here", "more",
}
URL_BODY = r"https?://[^\s()<>|]*(?:\([^\s()<>|]*\)[^\s()<>|]*)*"
MARKDOWN_LINK = re.compile(r"\[([^\]\n]*)\]\((" + URL_BODY + r")\)")
MRKDWN_LINK = re.compile(r"<(" + URL_BODY + r")\|([^>\n]*)>")
BARE_URL = re.compile(r"https?://")
PULL = re.compile(r"/([^/]+)/pulls?/(\d+)(?:[/?#]|$)")
MERGE_REQUEST = re.compile(r"/([^/]+)/-/merge_requests/(\d+)(?:[/?#]|$)")
PULL_REQUESTS = re.compile(r"/repos/([^/]+)/pull-requests/(\d+)(?:[/?#]|$)")
ISSUE = re.compile(r"/([^/]+)/(?:-/)?issues/(\d+)(?:[/?#]|$)")
BROWSE = re.compile(r"/browse/([A-Za-z][A-Za-z0-9]*-\d+)(?:[/?#]|$)")
NUMBERED = re.compile(r"[\w.-]+[#!]\d+")
DATE_FILE = re.compile(r"(\d{4}-\d{2}-\d{2})\.md")


class Problem(Exception):
    """A user-facing failure: printed without a traceback, exit status 2."""


def home_dir(args: argparse.Namespace) -> Path:
    raw = args.home or os.environ.get("SLACK_STANDUP_HOME") or "~/.slack-standup"
    return Path(raw).expanduser()


def load_config(home: Path) -> dict:
    config = dict(DEFAULTS)
    path = home / "config.json"
    if not path.exists():
        return config
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise Problem(f"{path} is not valid JSON: {error}") from error
    if not isinstance(loaded, dict):
        raise Problem(f"{path} must hold one JSON object")
    for key, value in loaded.items():
        if key.startswith("_"):          # room for a comment
            continue
        if key not in DEFAULTS:
            raise Problem(f"{path}: unknown setting '{key}' (known: {', '.join(sorted(DEFAULTS))})")
        config[key] = value
    return validate_config(config, path)


def validate_config(config: dict, path: Path) -> dict:
    def strings(key: str, allow_empty: bool) -> None:
        value = config[key]
        if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
            raise Problem(f"{path}: '{key}' must be a list of non-empty strings")
        if not allow_empty and not value:
            raise Problem(f"{path}: '{key}' must not be empty")
        if len(set(value)) != len(value):
            raise Problem(f"{path}: '{key}' repeats a value")

    strings("sections", False)
    strings("extra_sections", True)
    strings("banned_phrases", True)
    if set(config["sections"]) & set(config["extra_sections"]):
        raise Problem(f"{path}: a label is in both 'sections' and 'extra_sections'")
    if not isinstance(config["profile"], str):
        raise Problem(f"{path}: 'profile' must be a path, or \"\" for profile.md in the status home")
    if config["heading_style"] not in HEADING_STYLES:
        raise Problem(f"{path}: 'heading_style' must be one of {', '.join(HEADING_STYLES)}")
    if config["link_style"] not in LINK_STYLES:
        raise Problem(f"{path}: 'link_style' must be one of {', '.join(LINK_STYLES)}")
    for key in ("max_bullets", "max_line_length", "stale_after_workdays"):
        if not isinstance(config[key], int) or isinstance(config[key], bool) or config[key] < 1:
            raise Problem(f"{path}: '{key}' must be a whole number of 1 or more")
    days = config["workdays"]
    if (not isinstance(days, list) or not days
            or not all(isinstance(day, int) and not isinstance(day, bool) and 1 <= day <= 7 for day in days)):
        raise Problem(f"{path}: 'workdays' must list ISO weekday numbers, 1 (Monday) to 7 (Sunday)")
    try:
        re.compile(config["ticket_pattern"])
    except (re.error, TypeError) as error:
        raise Problem(f"{path}: 'ticket_pattern' is not a valid pattern: {error}") from error
    return config


def private_dir(path: Path) -> None:
    """Create a folder only its owner can open. A folder that is already there is left as its owner set it."""
    if path.is_dir():
        return
    try:
        path.mkdir(parents=True, exist_ok=True)
        path.chmod(0o700)
    except OSError as error:
        raise Problem(f"cannot create {path}: {error.strerror}") from error


def private_write(path: Path, text: str, append: bool = False) -> None:
    """Write a file only its owner can read. Notes and statuses are the user's own business."""
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if append else os.O_TRUNC)
    with os.fdopen(os.open(path, flags, 0o600), "a" if append else "w", encoding="utf-8") as handle:
        handle.write(text)


def profile_path(home: Path, config: dict) -> Path:
    """Where the user's own instructions live: anywhere they chose, else profile.md in the status home."""
    return Path(config["profile"]).expanduser() if config["profile"].strip() else home / "profile.md"


# ---------------------------------------------------------------- draft check

def visible(text: str, style: str) -> str:
    """The line as a reader sees it: each link replaced by its text."""
    if style == "markdown":
        return MARKDOWN_LINK.sub(lambda match: match.group(1), text)
    return MRKDWN_LINK.sub(lambda match: match.group(2), text)


def links_in(text: str, style: str) -> tuple[list[tuple[str, str]], str]:
    """(link text, URL) pairs, and the line with those links cut out."""
    if style == "markdown":
        found = [(match.group(1), match.group(2)) for match in MARKDOWN_LINK.finditer(text)]
        return found, MARKDOWN_LINK.sub(" ", text)
    found = [(match.group(2), match.group(1)) for match in MRKDWN_LINK.finditer(text)]
    return found, MRKDWN_LINK.sub(" ", text)


def expected_text(url: str) -> str | None:
    """The link text a pull request, issue or ticket URL must carry; None for any other URL."""
    for pattern, mark in ((MERGE_REQUEST, "!"), (PULL_REQUESTS, "#"), (PULL, "#"), (ISSUE, "#")):
        match = pattern.search(url)
        if match:
            return f"{match.group(1)}{mark}{match.group(2)}"
    match = BROWSE.search(url)
    return match.group(1) if match else None


def check_link(text: str, url: str, ticket: re.Pattern[str]) -> str | None:
    shown = text.strip()
    if not shown:
        return f"link to {url} has no text"
    if "://" in shown or shown.lower().startswith("www."):
        return f"link text is a URL ({shown}); name the thing instead"
    if shown.lower() in GENERIC_LINK_TEXT:
        return f"link text '{shown}' says nothing; name the thing it opens"
    wanted = expected_text(url)
    if wanted is not None and shown != wanted:
        return f"link text '{shown}' should be '{wanted}' for {url}"
    if wanted is None and NUMBERED.fullmatch(shown):
        return f"link text '{shown}' looks like a pull request or issue, but {url} is not one"
    if wanted is None and ticket.fullmatch(shown) and shown not in url:
        return f"link text '{shown}' looks like a ticket, but {url} does not open it"
    if len(shown) > 80:
        return f"link text is {len(shown)} characters; shorten it to a name"
    return None


def heading_label(line: str, config: dict) -> tuple[str | None, str | None]:
    """(label, complaint). A main heading is the styled label alone; an extra one may add ': text'."""
    template = HEADING_STYLES[config["heading_style"]]
    for label in config["sections"]:
        if line == template.format(label):
            return label, None
    for label in config["extra_sections"]:
        styled = template.format(label)
        if line == styled or line.startswith(styled + ":"):
            return label, None
    bare = line.strip("*").strip()
    for label in config["sections"] + config["extra_sections"]:
        if bare == label or bare.startswith(label + ":"):
            return None, f"heading must be written as {template.format(label)}"
    return None, "not a known section heading and not a bullet (bullets start with '- ')"


def lint(text: str, config: dict) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    errors: list[tuple[int, str]] = []
    warnings: list[tuple[int, str]] = []
    style = config["link_style"]
    ticket = re.compile(config["ticket_pattern"])
    order = {label: index for index, label in enumerate(config["sections"])}
    seen: list[str] = []
    counts: dict[str, int] = {}
    where: dict[str, int] = {}
    current: str | None = None
    parent_open = False
    top_level = 0
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        if not line.strip():
            continue
        if "\t" in line:
            errors.append((number, "tab character; indent a nested bullet with four spaces"))
            continue
        body = line.lstrip(" ")
        indent = len(line) - len(body)
        if body.startswith("- ") or body == "-":
            content = body[1:].strip()
            if indent not in (0, 4):
                errors.append((number, "a bullet starts at the margin, or four spaces in for a nested one"))
            elif current is None:
                errors.append((number, "bullet before the first section heading"))
            elif indent == 4 and not parent_open:
                errors.append((number, "nested bullet with no bullet above it"))
            if not content:
                errors.append((number, "empty bullet"))
            if current is not None:
                counts[current] += 1
                if indent == 0:
                    parent_open = True
                    if current in order:
                        top_level += 1
        elif indent:
            errors.append((number, "indented text that is not a bullet; keep each item on one line"))
            continue
        else:
            label, complaint = heading_label(line, config)
            parent_open = False
            if label is None:
                errors.append((number, complaint or "unknown line"))
                continue
            if label in seen:
                errors.append((number, f"section '{label}' appears twice"))
            elif label in order:
                later = [name for name in seen if name not in order or order[name] > order[label]]
                if later:
                    errors.append((number, f"section '{label}' must come before '{later[0]}'"))
            seen.append(label)
            counts.setdefault(label, 0)
            where.setdefault(label, number)
            current = label
            content = line
        found, rest = links_in(content, style)
        if BARE_URL.search(rest):
            form = "[text](url)" if style == "markdown" else "<url|text>"
            errors.append((number, f"bare URL; write every link as {form}"))
        for shown, url in found:
            complaint = check_link(shown, url, ticket)
            if complaint:
                errors.append((number, complaint))
        reader_sees = visible(content, style)
        for phrase in config["banned_phrases"]:
            if phrase.lower() in reader_sees.lower():
                errors.append((number, f"banned phrase '{phrase}'"))
        if len(reader_sees) > config["max_line_length"]:
            warnings.append((number, f"line reads as {len(reader_sees)} characters (limit {config['max_line_length']}); split or trim it"))
    if not any(label in order for label in seen):
        errors.append((0, "no section found; expected at least one of: " + ", ".join(config["sections"])))
    for label in seen:
        if label in order and counts.get(label, 0) == 0:
            errors.append((where[label], f"section '{label}' is empty; leave an empty section out"))
    if top_level > config["max_bullets"]:
        warnings.append((0, f"{top_level} items (limit {config['max_bullets']}); roll small ones into one line"))
    return errors, warnings


def report(path: Path, errors: list, warnings: list) -> None:
    for kind, items in (("error", errors), ("warning", warnings)):
        for number, message in sorted(items):
            spot = f"{path}:{number}" if number else str(path)
            print(f"{spot}: {kind}: {message}")


def read_draft(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        raise Problem(f"cannot read {path}: {error.strerror}") from error
    except UnicodeDecodeError as error:
        raise Problem(f"{path} is not UTF-8 text") from error


# ---------------------------------------------------------------- history and window

def now_utc(args: argparse.Namespace) -> datetime:
    raw = getattr(args, "now", None)
    if not raw:
        return datetime.now(timezone.utc).replace(microsecond=0)
    try:
        moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise Problem("--now must look like 2026-01-05T15:00:00Z") from error
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).replace(microsecond=0)


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def read_log(home: Path) -> list[dict]:
    path = home / "history" / "log.json"
    if not path.exists():
        return []
    try:
        log = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise Problem(f"{path} is not valid JSON: {error}") from error
    if not isinstance(log, list) or not all(isinstance(entry, dict) and "date" in entry and "saved_at" in entry for entry in log):
        raise Problem(f"{path} must be a list of entries with 'date' and 'saved_at'")
    return sorted(log, key=lambda entry: entry["saved_at"])


def last_status(home: Path, before: datetime | None = None) -> dict | None:
    for entry in reversed(read_log(home)):
        if before is None or entry["saved_at"] < stamp(before):
            return entry
    return None


def previous_workday(today: date, workdays: list[int]) -> date:
    day = today - timedelta(days=1)
    while day.isoweekday() not in workdays:
        day -= timedelta(days=1)
    return day


def workdays_between(start: date, end: date, workdays: list[int]) -> int:
    """Working days after start, up to and including end."""
    count, day = 0, start
    while day < end:
        day += timedelta(days=1)
        if day.isoweekday() in workdays:
            count += 1
    return count


def command_window(args: argparse.Namespace, home: Path, config: dict) -> int:
    now = now_utc(args)
    entry = last_status(home, now)
    if entry:
        since = entry["saved_at"]
        basis = "last-status"
        last = str(home / "history" / f"{entry['date']}.md")
        since_day = date.fromisoformat(since[:10])
    else:
        since_day = previous_workday(now.date(), config["workdays"])
        since = f"{since_day.isoformat()}T00:00:00Z"
        basis = "previous-workday"
        last = ""
    print(f"since={since}")
    print(f"until={stamp(now)}")
    print(f"basis={basis}")
    print(f"workdays_covered={workdays_between(since_day, now.date(), config['workdays'])}")
    print(f"last={last}")
    print(f"stale_after_workdays={config['stale_after_workdays']}")
    return 0


def command_last(args: argparse.Namespace, home: Path, config: dict) -> int:
    entry = last_status(home)
    if not entry:
        print("no saved status yet", file=sys.stderr)
        return 1
    path = home / "history" / f"{entry['date']}.md"
    sys.stdout.write(read_draft(path))
    return 0


def command_note(args: argparse.Namespace, home: Path, config: dict) -> int:
    text = " ".join(" ".join(args.text).split())
    if not text:
        raise Problem("a note needs some text")
    private_dir(home)
    private_write(home / "inbox.md", f"- {now_utc(args).date().isoformat()} {text}\n", append=True)
    print(f"noted for the next status ({len(waiting_notes(home))} waiting)")
    return 0


def waiting_notes(home: Path) -> list[tuple[str, str]]:
    """(id, line) for each note in the inbox. The id comes from the note's own text, so it holds as other notes come and go."""
    path = home / "inbox.md"
    if not path.exists():
        return []
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [(hashlib.sha256(line.encode("utf-8")).hexdigest()[:6], line) for line in lines]


def notes_used(notes: list[tuple[str, str]], choice: str | None) -> set[str]:
    """The ids of the notes a status used. Nothing is guessed: with notes waiting, the caller has to say."""
    known = [note_id for note_id, _ in notes]
    if choice is None:
        if not notes:
            return set()
        raise Problem(f"{len(notes)} note(s) are waiting. Say which ones this status used: --notes all, --notes none, "
                      f"or the ids the inbox command prints, for example --notes {known[0]}")
    if choice == "all":
        return set(known)
    if choice == "none":
        return set()
    asked = [item.strip() for item in choice.split(",") if item.strip()]
    unknown = [item for item in asked if item not in known]
    if unknown or not asked:
        raise Problem(f"no waiting note with id {', '.join(unknown) or '(none given)'}; waiting: {', '.join(known) or 'none'}")
    return set(asked)


def command_inbox(args: argparse.Namespace, home: Path, config: dict) -> int:
    for note_id, line in waiting_notes(home):
        print(f"{note_id}\t{line}")
    return 0


def command_lint(args: argparse.Namespace, home: Path, config: dict) -> int:
    path = Path(args.file)
    errors, warnings = lint(read_draft(path), config)
    report(path, errors, warnings)
    failed = bool(errors) or (args.strict and bool(warnings))
    print(f"{len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if failed else 0


def command_save(args: argparse.Namespace, home: Path, config: dict) -> int:
    path = Path(args.file)
    text = read_draft(path)
    errors, warnings = lint(text, config)
    report(path, errors, warnings)
    if errors:
        print("not saved: fix the errors first")
        return 1
    now = now_utc(args)
    day = args.date or now.date().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError as error:
        raise Problem("--date must look like 2026-01-05") from error
    history = home / "history"
    target = history / f"{day}.md"
    if target.exists() and not args.replace:
        raise Problem(f"{target} already exists; pass --replace to overwrite that day's status")
    notes = waiting_notes(home)
    used = notes_used(notes, args.notes)
    private_dir(home)
    private_dir(history)
    private_write(target, text if text.endswith("\n") else text + "\n")
    log = [entry for entry in read_log(home) if entry["date"] != day]
    log.append({"date": day, "saved_at": stamp(now)})
    private_write(history / "log.json", json.dumps(sorted(log, key=lambda entry: entry["saved_at"]), indent=2) + "\n")
    if used:
        private_write(history / f"{day}.inbox.md", "".join(f"{line}\n" for note_id, line in notes if note_id in used), append=True)
        private_write(home / "inbox.md", "".join(f"{line}\n" for note_id, line in notes if note_id not in used))
    print(f"saved {target}")
    if notes:
        print(f"notes={len([1 for note_id, _ in notes if note_id in used])} used, {len([1 for note_id, _ in notes if note_id not in used])} still waiting")
    return 0


def command_init(args: argparse.Namespace, home: Path, config: dict) -> int:
    private_dir(home)
    try:
        home.chmod(0o700)             # init is the one command that tightens a home that already exists
    except OSError:
        pass
    private_dir(home / "history")
    for source, target in (("config.example.json", home / "config.json"),
                           ("profile.example.md", profile_path(home, config))):
        if target.exists():
            print(f"kept    {target}")
        elif not target.parent.is_dir():
            raise Problem(f"cannot create {target}: its folder does not exist")
        else:
            private_write(target, (ASSETS / source).read_text(encoding="utf-8"))     # 600 wherever it lives: a profile can sit in a notes folder
            print(f"created {target} (an example: replace its contents with your own)")
    return 0


def command_copy(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Print the command that would copy the draft. It is for the user to run; this never runs it."""
    path = Path(args.file).expanduser().resolve()
    if not path.is_file():
        raise Problem(f"{path} is not a file")
    for tool in CLIPBOARD_TOOLS:
        if shutil.which(tool.split()[0]):
            print(f"cat {shlex.quote(str(path))} | {tool}")
            return 0
    print(f"no clipboard tool found; the draft is at {path}", file=sys.stderr)
    return 1


def command_profile(args: argparse.Namespace, home: Path, config: dict) -> int:
    path = profile_path(home, config)
    print(f"profile={path}")
    print(f"exists={'yes' if path.is_file() else 'no'}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--home", help="status home (default: $SLACK_STANDUP_HOME, else ~/.slack-standup)")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, function, text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        sub.set_defaults(function=function)
        return sub

    add("init", command_init, "Create the status home with example files. Existing files are kept.")
    add("profile", command_profile, "Print where the profile (the user's own instructions) is and whether it exists.")
    window = add("window", command_window, "Print the reporting window as key=value lines (times in UTC).")
    window.add_argument("--now", help="pretend it is this UTC time, for example 2026-01-05T15:00:00Z")
    note = add("note", command_note, "Keep one note for the Heads Up section of the next status.")
    note.add_argument("text", nargs="+")
    note.add_argument("--now", help=argparse.SUPPRESS)
    add("inbox", command_inbox, "Print the notes waiting for the next status, each with its id.")
    add("last", command_last, "Print the most recently saved status.")
    check = add("lint", command_lint, "Check a draft: sections, bullets, link form and link text.")
    check.add_argument("file")
    check.add_argument("--strict", action="store_true", help="treat warnings as errors")
    copy = add("copy-command", command_copy, "Print the command that copies a draft to the clipboard. It does not run it.")
    copy.add_argument("file")
    save = add("save", command_save, "File a posted status in the history and clear the used notes.")
    save.add_argument("file")
    save.add_argument("--date", help="the day this status belongs to (default: today, UTC)")
    save.add_argument("--replace", action="store_true", help="overwrite a status already saved for that day")
    save.add_argument("--notes", metavar="IDS", help="the waiting notes this status used: all, none, or ids from the inbox command, comma-separated")
    save.add_argument("--now", help=argparse.SUPPRESS)

    args = parser.parse_args()
    try:
        home = home_dir(args)
        return args.function(args, home, load_config(home))
    except Problem as problem:
        print(f"standup: {problem}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
