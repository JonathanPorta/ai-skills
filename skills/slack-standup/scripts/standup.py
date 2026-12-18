#!/usr/bin/env python3
"""Local helper for the slack-standup skill.

It keeps the status home (default ~/.slack-standup), finds the profile (the user's own instructions),
works out the reporting window, holds notes for the next status, checks a draft, and files a posted status.
It never reads a remote system and never posts anything. Python 3.10+, standard library only.
"""

from __future__ import annotations

import argparse
import calendar
from collections import Counter
import contextlib
import copy
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import re
import secrets
import shlex
import shutil
import sys
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    import fcntl
except ImportError:                 # not a POSIX system
    fcntl = None

ASSETS = Path(__file__).resolve().parents[1] / "assets"
DEFAULTS = {
    "sections": ["Shipped", "WIP'd", "Blocked", "Heads Up"],
    "extra_sections": [],
    "profile": "",
    "history": "",
    "heading_style": "bold-mrkdwn",
    "link_style": "markdown",
    "max_bullets": 12,
    "max_line_length": 300,
    "stale_after_workdays": 2,
    "workdays": [1, 2, 3, 4, 5],
    "banned_phrases": [],
    "hints": True,
    "ticket_pattern": "[A-Z][A-Z0-9]+-[0-9]+",
    "emoji": {
        "mode": "off",
        "chance": 50,
        "position": "before",
        "pick": "random",
        "sections": {
            "Shipped": [":rocket:", ":ship:", ":white_check_mark:", ":tada:"],
            "WIP'd": [":construction:", ":hammer_and_wrench:", ":hourglass_flowing_sand:"],
            "Blocked": [":no_entry:", ":octagonal_sign:", ":brick:"],
            "Heads Up": [":eyes:", ":mega:", ":bulb:"],
        },
        "pool": [":sparkles:", ":pushpin:", ":memo:"],
    },
    "times": {
        "show": "when-needed",
        "zone": "local",
    },
    "themes": {
        "offer": "ask",
        "nudge_after": 5,
        "intensity": "pinch",
        "emoji": True,
        "quiet_words": ["incident", "outage", "sev1", "sev2", "postmortem", "rollback"],
        "bonus_section": "",
        "advantage_section": "",
        "disabled": [],
        "custom": [],
    },
    "occasions": {
        "apply": "offer",
        "emoji": True,
        "enabled": [],
        "disabled": [],
        "custom": [],
    },
    "achievements": {
        "enabled": True,
        "announce": "notes",
    },
    "setup_done": False,
}
NESTED = ("emoji", "times", "themes", "occasions", "achievements")
NUMBER_EMOJI = (":one:", ":two:", ":three:", ":four:", ":five:")
INTENSITIES = ("pinch", "seasoned", "full")
TRANSFORMS = ("pig-latin",)
SURGE_CHANCE = 0.05
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
EMOJI_MODES = ("off", "always", "sometimes")
TIMES_SHOW = ("when-needed", "always")
CLOCK_TIME = re.compile(
    r"(?<![\w:.-])(?:\d{4}-\d{2}-\d{2}[T ])?(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\.\d+)?"
    r"(?:\s?[APap]\.?[Mm]\.?)?(?![\w:])"
    r"|(?<![\w:.-])\d{4}-\d{2}-\d{2}T[0-2]\d(?![\w])"
)
CODE_SPAN = re.compile(r"`[^`\n]*`")
EMOJI_TOKEN = r"(?::[a-z0-9_+\-]+:|[^\x00-\x7F]+)"          # a :shortcode: or the emoji character itself
EMOJI = re.compile(EMOJI_TOKEN)
HEADING_BEFORE = re.compile(r"(?:(" + EMOJI_TOKEN + r") )?")
HEADING_AFTER = re.compile(r"(?: (" + EMOJI_TOKEN + r"))?(:.*)?")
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


def read_settings(path: Path) -> dict:
    """config.json as written, or {} when there is none."""
    if not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise Problem(f"{path} is not valid JSON: {error}") from error
    if not isinstance(loaded, dict):
        raise Problem(f"{path} must hold one JSON object")
    return loaded


def load_config(home: Path) -> dict:
    path = home / "config.json"
    return config_from(read_settings(path), path)


def config_from(loaded: dict, path: Path) -> dict:
    """The defaults with the user's settings laid over them, checked."""
    config = copy.deepcopy(DEFAULTS)
    for key, value in loaded.items():
        if key.startswith("_"):          # room for a comment
            continue
        if key not in DEFAULTS:
            raise Problem(f"{path}: unknown setting '{key}' (known: {', '.join(sorted(DEFAULTS))})")
        if key in NESTED:
            if not isinstance(value, dict):
                raise Problem(f"{path}: '{key}' must be an object")
            for name, setting in value.items():
                if name.startswith("_"):
                    continue
                if name not in DEFAULTS[key]:
                    raise Problem(f"{path}: unknown {key} setting '{name}' (known: {', '.join(sorted(DEFAULTS[key]))})")
                config[key][name] = setting
            continue
        config[key] = value
    given = isinstance(loaded.get("emoji"), dict) and "sections" in loaded["emoji"]
    return validate_config(config, path, emoji_sections_given=given)


def resolve_zone(name, path: Path | None = None):
    """The tzinfo for a 'zone' setting: 'local' is the machine's own zone, else UTC or an IANA name."""
    where = f"{path}: " if path else ""
    if not isinstance(name, str) or not name.strip():
        raise Problem(f"{where}times 'zone' must be local, UTC or an IANA zone name such as America/Los_Angeles")
    if name == "local":
        return None
    if name == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:
        raise Problem(f"{where}times 'zone' '{name}' is not a known zone; use local, UTC or an IANA name such as America/Los_Angeles") from error


def validate_times(config: dict, path: Path) -> None:
    if config["times"]["show"] not in TIMES_SHOW:
        raise Problem(f"{path}: times 'show' must be one of {', '.join(TIMES_SHOW)}")
    resolve_zone(config["times"]["zone"], path)


def validate_emoji(config: dict, path: Path, sections_given: bool) -> None:
    emoji = config["emoji"]

    def tokens(value, what: str, allow_empty: bool) -> None:
        if (not isinstance(value, list) or not all(isinstance(item, str) and EMOJI.fullmatch(item) for item in value)
                or (not value and not allow_empty)):
            raise Problem(f"{path}: {what} must be a list of emoji, each a :shortcode: or the emoji character itself")

    if emoji["mode"] not in EMOJI_MODES:
        raise Problem(f"{path}: emoji 'mode' must be one of {', '.join(EMOJI_MODES)}")
    if not isinstance(emoji["chance"], int) or isinstance(emoji["chance"], bool) or not 0 <= emoji["chance"] <= 100:
        raise Problem(f"{path}: emoji 'chance' must be a whole number from 0 to 100, the percentage of statuses that get emoji")
    if emoji["position"] not in ("before", "after"):
        raise Problem(f"{path}: emoji 'position' must be before or after")
    if emoji["pick"] not in ("random", "first"):
        raise Problem(f"{path}: emoji 'pick' must be random or first")
    if not isinstance(emoji["sections"], dict):
        raise Problem(f"{path}: emoji 'sections' must map a section heading to its list of emoji")
    known = config["sections"] + config["extra_sections"]
    for label in list(emoji["sections"]):
        if label not in known:
            if sections_given:
                raise Problem(f"{path}: emoji 'sections' names '{label}', which is not a section heading")
            del emoji["sections"][label]          # a built-in list for a heading the user renamed
            continue
        tokens(emoji["sections"][label], f"emoji 'sections' entry '{label}'", False)
    tokens(emoji["pool"], "emoji 'pool'", True)
    if emoji["mode"] != "off":
        for label in config["sections"]:
            if not emoji_choices(config, label):
                raise Problem(f"{path}: emoji are on but there is none to choose from for '{label}'; add it to emoji 'sections' or fill 'pool'")


def emoji_choices(config: dict, label: str) -> list[str]:
    """The emoji a heading may carry: its own list, else the shared pool. An extra section only ever uses its own."""
    own = config["emoji"]["sections"].get(label)
    if own:
        return own
    return config["emoji"]["pool"] if label in config["sections"] else []


def check_theme(theme, where: str) -> dict:
    """Validate one theme the user wrote. The built-in pack is checked by the test suite instead."""
    known = {"id", "name", "rolls", "voice", "headings", "emoji", "closers", "transform"}
    if not isinstance(theme, dict):
        raise Problem(f"{where} must be an object")
    for key in theme:
        if not key.startswith("_") and key not in known:
            raise Problem(f"{where}: unknown key '{key}' (known: {', '.join(sorted(known))})")
    if not isinstance(theme.get("id"), str) or not SLUG.fullmatch(theme["id"]):
        raise Problem(f"{where} needs an 'id' in kebab-case, for example space-opera")
    where = f"{where} '{theme['id']}'"
    for key in ("name", "voice"):
        if not isinstance(theme.get(key), str) or not theme[key].strip():
            raise Problem(f"{where} needs a non-empty '{key}'")
    rolls = theme.get("rolls")
    if rolls is not None and not (isinstance(rolls, list) and len(rolls) == 2
                                  and all(isinstance(n, int) and not isinstance(n, bool) for n in rolls)
                                  and 1 <= rolls[0] <= rolls[1] <= 20):
        raise Problem(f"{where}: 'rolls' must be [low, high] on a twenty-sided die, for example [12, 13]")
    for key in ("headings", "closers"):
        value = theme.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
            raise Problem(f"{where}: '{key}' must be a list of non-empty strings")
    if len(set(theme.get("headings", []))) != len(theme.get("headings", [])):
        raise Problem(f"{where}: 'headings' repeats a name")
    emoji = theme.get("emoji", [])
    if not isinstance(emoji, list) or not all(isinstance(item, str) and EMOJI.fullmatch(item) for item in emoji):
        raise Problem(f"{where}: 'emoji' must be a list of emoji, each a :shortcode: or the emoji character itself")
    if theme.get("transform") not in (None,) + TRANSFORMS:
        raise Problem(f"{where}: 'transform' can only be one of {', '.join(TRANSFORMS)}")
    return theme


def iso_day(value, where: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise Problem(f"{where} must be a date like 2027-06-24") from error


def check_when(when, where: str) -> None:
    """One of five ways to say when an occasion is."""
    whole = lambda value, low, high: isinstance(value, int) and not isinstance(value, bool) and low <= value <= high
    if not isinstance(when, dict) or not when:
        raise Problem(f"{where}: 'when' must say when it is; see references/occasions.md")
    keys = set(when)
    if keys == {"month", "day"} and whole(when["month"], 1, 12) and whole(when["day"], 1, 31):
        if when["day"] > calendar.monthrange(2024, when["month"])[1]:           # 2024 is a leap year: February 29 is a real day
            raise Problem(f"{where}: {calendar.month_name[when['month']]} has no day {when['day']}")
        return
    if keys == {"date"}:
        iso_day(when["date"], f"{where}: 'date'")
        return
    if keys == {"from", "to"}:
        if iso_day(when["from"], f"{where}: 'from'") > iso_day(when["to"], f"{where}: 'to'"):
            raise Problem(f"{where}: 'from' is after 'to'")
        return
    if keys == {"nth_weekday"} and isinstance(when["nth_weekday"], dict):
        rule = when["nth_weekday"]
        if set(rule) == {"month", "weekday", "n"} and whole(rule["month"], 1, 12) and whole(rule["weekday"], 1, 7) and (whole(rule["n"], 1, 5) or rule["n"] == -1):
            return
    if keys == {"weekday_day"} and isinstance(when["weekday_day"], dict):
        rule = when["weekday_day"]
        if set(rule) == {"weekday", "day"} and whole(rule["weekday"], 1, 7) and whole(rule["day"], 1, 31):
            return
    raise Problem(f"{where}: 'when' is not one of the five forms; see references/occasions.md")


def check_occasion(occasion, where: str, theme_ids: set[str]) -> dict:
    known = {"id", "name", "when", "lead_days", "after_days", "emoji", "flavor", "countdown", "theme", "default"}
    if not isinstance(occasion, dict):
        raise Problem(f"{where} must be an object")
    for key in occasion:
        if not key.startswith("_") and key not in known:
            raise Problem(f"{where}: unknown key '{key}' (known: {', '.join(sorted(known))})")
    if not isinstance(occasion.get("id"), str) or not SLUG.fullmatch(occasion["id"]):
        raise Problem(f"{where} needs an 'id' in kebab-case, for example world-cup")
    where = f"{where} '{occasion['id']}'"
    if not isinstance(occasion.get("name"), str) or not occasion["name"].strip():
        raise Problem(f"{where} needs a non-empty 'name'")
    check_when(occasion.get("when"), where)
    for key in ("lead_days", "after_days"):
        value = occasion.get(key, 0)
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 366:
            raise Problem(f"{where}: '{key}' must be a whole number of days")
    emoji = occasion.get("emoji", [])
    if not isinstance(emoji, list) or not all(isinstance(item, str) and EMOJI.fullmatch(item) for item in emoji):
        raise Problem(f"{where}: 'emoji' must be a list of emoji, each a :shortcode: or the emoji character itself")
    if not isinstance(occasion.get("flavor", ""), str):
        raise Problem(f"{where}: 'flavor' must be text")
    if not isinstance(occasion.get("countdown", False), bool):
        raise Problem(f"{where}: 'countdown' must be true or false")
    if occasion.get("theme") is not None and occasion["theme"] not in theme_ids:
        raise Problem(f"{where}: 'theme' names '{occasion['theme']}', which is not a theme")
    return occasion


def validate_occasions(config: dict, path: Path) -> None:
    occasions = config["occasions"]
    if occasions["apply"] not in ("offer", "auto", "off"):
        raise Problem(f"{path}: occasions 'apply' must be offer, auto or off")
    if not isinstance(occasions["emoji"], bool):
        raise Problem(f"{path}: occasions 'emoji' must be true or false")
    for key in ("enabled", "disabled"):
        if not isinstance(occasions[key], list) or not all(isinstance(item, str) and item.strip() for item in occasions[key]):
            raise Problem(f"{path}: occasions '{key}' must be a list of occasion ids")
    if not isinstance(occasions["custom"], list):
        raise Problem(f"{path}: occasions 'custom' must be a list of occasions")
    theme_ids = {theme["id"] for theme in load_pack()["themes"]} | {theme.get("id") for theme in config["themes"]["custom"] if isinstance(theme, dict)}
    for index, occasion in enumerate(occasions["custom"]):
        check_occasion(occasion, f"{path}: occasions 'custom' entry {index + 1}", theme_ids)
    known = {occasion["id"] for occasion in load_occasions()} | {occasion["id"] for occasion in occasions["custom"]}
    for key in ("enabled", "disabled"):
        for name in occasions[key]:
            if name not in known:
                raise Problem(f"{path}: occasions '{key}' names '{name}', which is not an occasion (known: {', '.join(sorted(known))})")


def validate_themes(config: dict, path: Path) -> None:
    themes = config["themes"]
    if themes["offer"] not in ("ask", "never"):
        raise Problem(f"{path}: themes 'offer' must be ask or never")
    if not isinstance(themes["nudge_after"], int) or isinstance(themes["nudge_after"], bool) or themes["nudge_after"] < 1:
        raise Problem(f"{path}: themes 'nudge_after' must be a whole number of 1 or more")
    if themes["intensity"] not in INTENSITIES:
        raise Problem(f"{path}: themes 'intensity' must be one of {', '.join(INTENSITIES)}")
    if not isinstance(themes["emoji"], bool):
        raise Problem(f"{path}: themes 'emoji' must be true or false")
    for key in ("quiet_words", "disabled"):
        if not isinstance(themes[key], list) or not all(isinstance(item, str) and item.strip() for item in themes[key]):
            raise Problem(f"{path}: themes '{key}' must be a list of non-empty strings")
    for key in ("bonus_section", "advantage_section"):
        if not isinstance(themes[key], str) or (themes[key] and themes[key] not in config["sections"]):
            raise Problem(f"{path}: themes '{key}' must be one of your section headings, or \"\" for the default")
    if not isinstance(themes["custom"], list):
        raise Problem(f"{path}: themes 'custom' must be a list of themes")
    for index, theme in enumerate(themes["custom"]):
        check_theme(theme, f"{path}: themes 'custom' entry {index + 1}")


def validate_config(config: dict, path: Path, emoji_sections_given: bool = False) -> dict:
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
    if not isinstance(config["history"], str):
        raise Problem(f"{path}: 'history' must be a folder path, or \"\" for history/ in the status home")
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
    if not isinstance(config["hints"], bool):
        raise Problem(f"{path}: 'hints' must be true or false")
    validate_emoji(config, path, emoji_sections_given)
    validate_times(config, path)
    validate_themes(config, path)
    validate_occasions(config, path)
    if not isinstance(config["achievements"]["enabled"], bool):
        raise Problem(f"{path}: achievements 'enabled' must be true or false")
    if config["achievements"]["announce"] not in ("notes", "heads-up", "off"):
        raise Problem(f"{path}: achievements 'announce' must be notes, heads-up or off")
    if not isinstance(config["setup_done"], bool):
        raise Problem(f"{path}: 'setup_done' must be true or false")
    return config


def history_dir(home: Path, config: dict) -> Path:
    """Where posted statuses are kept: a folder the user chose (a notes vault, say), else history/ in the status home."""
    return Path(config["history"]).expanduser() if config["history"].strip() else home / "history"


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


def scratch_beside(path: Path, text: str | None = None) -> Path:
    """A new file next to `path` that only this run knows about: random name, created exclusively, owner-only.

    Given text, it holds that text; given none, it holds a copy of `path` as it is now.
    """
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(handle, "wb") as scratch:
        scratch.write(text.encode("utf-8") if text is not None else path.read_bytes())
    return Path(name)


def write_together(writes: dict[Path, str | None]) -> None:
    """Write a set of files as one step: all of them, or none and the old ones exactly as they were. None removes a file.

    Every scratch file gets a random name of its own, so nothing already in the folder is touched, whatever it is called.
    """
    for path in writes:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise Problem(f"cannot save: {path} is in the way and is not a file")
    staged: dict[Path, Path] = {}
    kept: dict[Path, Path] = {}
    touched: list[Path] = []
    try:
        for path, text in writes.items():
            if text is not None:
                staged[path] = scratch_beside(path, text)
        for path in writes:
            if path.exists():
                kept[path] = scratch_beside(path)
        for path, text in writes.items():                     # nothing real has changed until here
            touched.append(path)
            if text is None:
                path.unlink(missing_ok=True)
            else:
                os.replace(staged[path], path)
                del staged[path]
    except OSError as error:
        for path in touched:                                  # put back what was there, remove what was not
            try:
                if path in kept:
                    os.replace(kept.pop(path), path)
                elif path.is_file():
                    path.unlink()
            except OSError:
                pass
        raise Problem(f"not saved, and nothing was changed: {error.strerror} ({error.filename})") from error
    finally:
        for leftover in (*staged.values(), *kept.values()):   # only the scratch files this run created
            try:
                leftover.unlink(missing_ok=True)
            except OSError:
                pass


HELD: set[tuple[int, int]] = set()                            # folders this process holds now, by (device, inode)


@contextlib.contextmanager
def holding(folder: Path):
    """Hold a folder while something in it is read and then rewritten, so two commands cannot each write from the
    same reading and lose the other's change. The history folder is held for a save; the status home is held for
    the notes and for state.json. Where both are needed the home is taken first. A folder this process already
    holds, by any path or symlink, is not taken twice: that would wait on itself."""
    if fcntl is None:                                         # no advisory locks on this platform
        yield
        return
    handle = os.open(folder, os.O_RDONLY)
    info = os.fstat(handle)
    key = (info.st_dev, info.st_ino)
    if key in HELD:                                           # nested: the outer hold stays and releases it
        os.close(handle)
        yield
        return
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        HELD.add(key)
        yield
    finally:
        HELD.discard(key)
        os.close(handle)                                      # closing releases the lock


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


def heading_split(line: str, styled: str) -> tuple[re.Match[str], re.Match[str]] | None:
    """(emoji before, emoji and ': text' after) at the first place the styled label stands as a whole heading.

    The label may also sit inside the emoji's own shortcode (':ship: ship'), so every place is tried.
    """
    index = line.find(styled)
    while index >= 0:
        before = HEADING_BEFORE.fullmatch(line[:index])
        after = HEADING_AFTER.fullmatch(line[index + len(styled):])
        if before and after:
            return before, after
        index = line.find(styled, index + 1)
    return None


def heading_label(line: str, config: dict) -> tuple[str | None, str | None, str | None, str | None]:
    """(label, emoji before, emoji after, complaint).

    A heading is the styled label, with at most one emoji before or after it.
    An extra section's heading may go on with ': text'.
    """
    template = HEADING_STYLES[config["heading_style"]]
    for label in config["sections"] + config["extra_sections"]:
        styled = template.format(label)
        split = heading_split(line, styled)
        if split is None:
            continue
        before, after = split
        if after.group(2) is not None and label in config["sections"]:
            continue
        return label, before.group(1), after.group(1), None
    bare = line.strip("*").strip()
    for label in config["sections"] + config["extra_sections"]:
        if bare == label or bare.startswith(label + ":"):
            return None, None, None, f"heading must be written as {template.format(label)}"
    return None, None, None, "not a known section heading and not a bullet (bullets start with '- ')"


def heading_emoji_problem(label: str, before: str | None, after: str | None, config: dict) -> str | None:
    emoji = config["emoji"]
    found = [token for token in (before, after) if token]
    if not found:
        if emoji["mode"] == "always" and label in config["sections"]:
            return f"emoji are set to always, but heading '{label}' has none; take the headings from the headings command"
        return None
    if emoji["mode"] == "off":
        return "emoji on a heading, but emoji are switched off in config.json"
    if len(found) > 1:
        return "one emoji per heading"
    if (before is not None) != (emoji["position"] == "before"):
        return f"the emoji goes {emoji['position']} the heading"
    if found[0] not in emoji_choices(config, label):
        return f"emoji {found[0]} is not in the list for '{label}'"
    return None


def draw_headings(config: dict, seed: str) -> tuple[bool, list[tuple[str, str]]]:
    """Decide once whether this status carries emoji, and write every heading line to match."""
    emoji = config["emoji"]
    dice = random.Random(seed)
    use = emoji["mode"] == "always" or (emoji["mode"] == "sometimes" and dice.random() * 100 < emoji["chance"])
    template = HEADING_STYLES[config["heading_style"]]
    lines = []
    for label in config["sections"] + config["extra_sections"]:
        styled = template.format(label)
        choices = emoji_choices(config, label)
        if use and choices:
            token = choices[0] if emoji["pick"] == "first" else dice.choice(choices)
            styled = f"{token} {styled}" if emoji["position"] == "before" else f"{styled} {token}"
        lines.append((label, styled))
    return use, lines


# ---------------------------------------------------------------- themes and dice

def load_pack() -> dict:
    return json.loads((ASSETS / "themes.json").read_text(encoding="utf-8"))


def all_themes(config: dict) -> list[dict]:
    """Built-in themes, then the user's. A custom theme with a built-in id replaces it, and so comes after the other built-ins."""
    themes = {theme["id"]: theme for theme in load_pack()["themes"]}
    for custom in config["themes"]["custom"]:
        themes.pop(custom["id"], None)
        themes[custom["id"]] = custom
    return list(themes.values())


def find_theme(config: dict, theme_id: str) -> dict:
    for theme in all_themes(config):
        if theme["id"] == theme_id:
            return theme
    raise Problem(f"no theme called '{theme_id}' (known: {', '.join(theme['id'] for theme in all_themes(config))})")


def roll_table(config: dict) -> dict[int, dict]:
    """Which theme each face of the die picks. Later themes take a face over; disabled ones leave it empty."""
    table: dict[int, dict] = {}
    disabled = set(config["themes"]["disabled"])
    for theme in all_themes(config):
        if not theme.get("rolls"):          # left out, or null: a theme used only by name
            continue
        for face in range(theme["rolls"][0], theme["rolls"][1] + 1):
            if theme["id"] in disabled:
                table.pop(face, None)       # whoever held the face: a disabled theme empties what it claims
            else:
                table[face] = theme
    return table


def theme_for(table: dict[int, dict], total: int) -> dict:
    """The theme on that face, else the next face up that has one; the two special faces last."""
    order = list(range(total, 20)) + list(range(2, total)) + [20, 1]
    for face in [total] + order:
        if face in table:
            return table[face]
    raise Problem("every theme is disabled; there is nothing to roll for")


def themed_config(config: dict, theme: dict | None = None, surge: str | None = None, occasion: dict | None = None) -> dict:
    """The settings a dressed-up draft is checked against: a theme's heading names, and the emoji of the theme and the occasion."""
    themed = copy.deepcopy(config)
    names = (theme or {}).get("headings") or []
    if names and len(names) == len(config["sections"]) and not set(names) & set(config["extra_sections"]):
        renamed = dict(zip(config["sections"], names))
        themed["sections"] = list(names)
        themed["emoji"]["sections"] = {renamed.get(label, label): choices
                                       for label, choices in config["emoji"]["sections"].items()}
    pool: list[str] = []
    if surge == "ducks":
        pool = [":duck:"] if config["themes"]["emoji"] else []       # ducks are emoji: the opt-out covers them too
    else:
        if theme and config["themes"]["emoji"]:
            pool += list(theme.get("emoji") or [])
        if occasion and config["occasions"]["emoji"]:
            pool += [token for token in occasion.get("emoji") or [] if token not in pool]
    if pool:
        own = {label: choices for label, choices in themed["emoji"]["sections"].items() if label in config["extra_sections"]}
        themed["emoji"].update({"mode": "always", "pick": "random", "sections": own, "pool": pool})
    return themed


def themed_headings(config: dict, theme: dict | None, surge: str | None, seed: str, occasion: dict | None = None) -> list[tuple[str, str]]:
    """(the user's own section label, the heading line to write) for a themed or festive status."""
    _, lines = draw_headings(themed_config(config, theme, surge, occasion), seed)
    return [(label, line) for label, (_, line) in zip(config["sections"] + config["extra_sections"], lines)]


# ---------------------------------------------------------------- occasions

def load_occasions() -> list[dict]:
    return json.loads((ASSETS / "occasions.json").read_text(encoding="utf-8"))["occasions"]


def all_occasions(config: dict) -> list[tuple[dict, bool]]:
    """(occasion, is it on) for the built-in ones and the user's. A custom one with a built-in id replaces it."""
    settings = config["occasions"]
    known = {occasion["id"]: (occasion, bool(occasion.get("default")) or occasion["id"] in settings["enabled"]) for occasion in load_occasions()}
    for custom in settings["custom"]:
        known[custom["id"]] = (custom, True)
    return [(occasion, on and occasion["id"] not in settings["disabled"]) for occasion, on in known.values()]


def find_occasion(config: dict, occasion_id: str) -> dict:
    for occasion, _ in all_occasions(config):
        if occasion["id"] == occasion_id:
            return occasion
    raise Problem(f"no occasion called '{occasion_id}' (known: {', '.join(occasion['id'] for occasion, _ in all_occasions(config))})")


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date | None:
    days = [date(year, month, day) for day in range(1, 32) if valid_day(year, month, day) and date(year, month, day).isoweekday() == weekday]
    try:
        return days[n - 1] if n > 0 else days[n]
    except IndexError:
        return None


def valid_day(year: int, month: int, day: int) -> bool:
    try:
        date(year, month, day)
        return True
    except ValueError:
        return False


def spans(when: dict, today: date) -> list[tuple[date, date]]:
    """The (first day, last day) candidates of an occasion around today."""
    years = (today.year - 1, today.year, today.year + 1)
    if "date" in when:
        day = date.fromisoformat(when["date"])
        return [(day, day)]
    if "from" in when:
        return [(date.fromisoformat(when["from"]), date.fromisoformat(when["to"]))]
    if "nth_weekday" in when:
        rule = when["nth_weekday"]
        found = [nth_weekday(year, rule["month"], rule["weekday"], rule["n"]) for year in years]
        return [(day, day) for day in found if day]
    if "weekday_day" in when:
        rule = when["weekday_day"]
        return [(date(year, month, rule["day"]), date(year, month, rule["day"])) for year in years for month in range(1, 13)
                if valid_day(year, month, rule["day"]) and date(year, month, rule["day"]).isoweekday() == rule["weekday"]]
    return [(date(year, when["month"], when["day"]), date(year, when["month"], when["day"])) for year in years
            if valid_day(year, when["month"], when["day"])]


def occasion_now(occasion: dict, today: date) -> dict | None:
    """How an occasion stands today, or None when it is not on."""
    lead, after = occasion.get("lead_days", 0), occasion.get("after_days", 0)
    near = sorted((first, last) for first, last in spans(occasion["when"], today)
                  if first - timedelta(days=lead) <= today <= last + timedelta(days=after))
    # Two occurrences can both be near: one just over, the next coming up. The one that is on today wins,
    # then the next to come (its countdown is what the reader wants), and only then the one that has passed.
    chosen = ([span for span in near if span[0] <= today <= span[1]][:1]
              or [span for span in near if span[0] > today][:1]
              or near[-1:])
    if not chosen:
        return None
    first, last = chosen[0]
    until = (first - today).days
    if until > 0:
        phrase = "tomorrow" if until == 1 else f"in {until} days"
    elif today > last:
        gone = (today - last).days
        phrase = "yesterday" if gone == 1 else f"{gone} days ago"
    elif last > first:
        phrase = f"day {(today - first).days + 1} of {(last - first).days + 1}"
    else:
        phrase = "today"
    countdown = ""
    if occasion.get("countdown") and until > 0:
        countdown = f"{occasion['name']}: {until} day{'s' if until != 1 else ''} to go"
    elif occasion.get("countdown") and first <= today <= last:
        countdown = f"{occasion['name']} is today" if last == first else f"{occasion['name']}: {phrase}"
    return {"first": first, "last": last, "until": max(until, 0), "phrase": phrase, "countdown": countdown}


def active_occasions(config: dict, today: date) -> list[tuple[dict, dict]]:
    if config["occasions"]["apply"] == "off":
        return []
    found = [(occasion, occasion_now(occasion, today)) for occasion, on in all_occasions(config) if on]
    return sorted([(occasion, state) for occasion, state in found if state], key=lambda pair: (pair[1]["until"], pair[0]["id"]))


def command_occasions(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Print the occasions that are on today, or every known one with --all."""
    today = now_utc(args).date()
    if args.all:
        for occasion, on in all_occasions(config):
            state = occasion_now(occasion, today)
            print(f"{occasion['id']}\t{'on' if on else 'off'}\t{occasion['name']}\t{state['phrase'] if state else ''}")
        return 0
    found = active_occasions(config, today)
    print(f"apply={config['occasions']['apply']}")
    print(f"active={len(found)}")
    for occasion, state in found:
        print("--")
        print(f"occasion={occasion['id']}")
        print(f"name={occasion['name']}")
        print(f"when={state['phrase']}")
        print(f"date={state['first'].isoformat()}" + (f" to {state['last'].isoformat()}" if state["last"] != state["first"] else ""))
        if state["countdown"]:
            print(f"countdown={state['countdown']}")
        if occasion.get("emoji") and config["occasions"]["emoji"]:
            print(f"emoji={' '.join(occasion['emoji'])}")
        if occasion.get("theme"):
            print(f"theme={occasion['theme']}")
        if occasion.get("flavor"):
            print(f"flavor={occasion['flavor']}")
    return 0


def merge_settings(base: dict, fragment: dict) -> dict:
    """Lay a fragment over settings: objects merge key by key, anything else replaces, null removes."""
    merged = dict(base)
    for key, value in fragment.items():
        if value is None:
            merged.pop(key, None)
        elif isinstance(value, dict):
            merged[key] = merge_settings(merged[key] if isinstance(merged.get(key), dict) else {}, value)
        else:
            merged[key] = value
    return merged


def command_configure(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Merge a JSON fragment into config.json. The result is checked first; a bad fragment changes nothing."""
    try:
        fragment = json.loads(read_draft(Path(args.merge)))
    except ValueError as error:
        raise Problem(f"{args.merge} is not valid JSON: {error}") from error
    if not isinstance(fragment, dict):
        raise Problem(f"{args.merge} must hold one JSON object")
    path = home / "config.json"
    before = read_settings(path)
    merged = merge_settings(before, fragment)
    config_from(merged, path)
    private_dir(home)
    private_write(path, json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
    changed = sorted(key for key in set(before) | set(merged) if before.get(key) != merged.get(key))
    print(f"updated {path}: {', '.join(changed) if changed else 'nothing changed'}")
    return 0


def command_setup(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Print where the user's setup stands, for the interview that fills it in."""
    today = now_utc(args).date()
    print(f"setup_done={'yes' if config['setup_done'] else 'no'}")
    print(f"profile={profile_path(home, config)}")
    print(f"profile_exists={'yes' if profile_path(home, config).is_file() else 'no'}")
    print(f"history={history_dir(home, config)}")
    print(f"emoji={config['emoji']['mode']}" + (f" ({config['emoji']['chance']}% of statuses)" if config["emoji"]["mode"] == "sometimes" else ""))
    print(f"themes={config['themes']['offer']}, {config['themes']['intensity']}, nudge after {config['themes']['nudge_after']}")
    print(f"occasions={config['occasions']['apply']}")
    print("occasions_on=" + ", ".join(occasion["id"] for occasion, on in all_occasions(config) if on))
    print("occasions_off=" + ", ".join(occasion["id"] for occasion, on in all_occasions(config) if not on))
    print("active_today=" + ", ".join(occasion["id"] for occasion, _ in active_occasions(config, today)))
    return 0


def section_counts(text: str, config: dict) -> dict[str, int]:
    """Top-level items under each heading of a plain status."""
    counts: dict[str, int] = {}
    current = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("- "):
            if current:
                counts[current] += 1
        elif line.strip() and not line.startswith(" "):
            current = heading_label(line, config)[0]
            if current:
                counts.setdefault(current, 0)
    return counts


# A number is one whole literal: digits joined by '.', ',', ':', '/' or '-' when a digit follows (1.25, 1,200, 14:20, v2.3.1,
# 01-09, 3-5), with a sign only when '-' or '+' touches the digits and no letter or digit comes before it (-3, +3, but not
# word-3). A closing '.' or ',' after a number is not part of it. Digits anywhere count, in code too, as a bare \d+ did.
NUMBER = re.compile(r"(?:(?<![A-Za-z0-9])[-+\u2212](?=\d))?\d+(?:[.,:/-]\d+)*")


def facts_of(text: str, style: str) -> tuple[Counter, Counter, Counter]:
    links: list[tuple[str, str]] = []
    seen: list[str] = []
    for line in text.splitlines():
        links += links_in(line, style)[0]
        seen.append(visible(line, style))
    shown = "\n".join(seen)
    return Counter(links), Counter(NUMBER.findall(shown)), Counter(re.findall(r"`[^`\n]+`", shown))


DRESSING = re.compile(r":(?=[a-z0-9_+\-]*[a-z])[a-z0-9_+\-]+:|[0-9#*]\ufe0f?\u20e3")   # emoji shortcodes and keycaps can hold a digit; a time such as 14:20:05 is not one


CODE_SPAN = re.compile(r"(`[^`\n]*`)")


def undressed(text: str) -> str:
    """Text without heading emoji. A code span is left exactly as it is, even when it looks like a shortcode."""
    return "".join(part if index % 2 else DRESSING.sub("", part) for index, part in enumerate(CODE_SPAN.split(text)))


def squeezed(line: str) -> str:
    """The line with runs of whitespace made one, except inside a code span, where every space counts."""
    return "".join(part if index % 2 else re.sub(r"\s+", " ", part) for index, part in enumerate(CODE_SPAN.split(line))).strip()


def fact_sections(text: str, config: dict) -> list[tuple[int | None, list[str]]]:
    """(which section, its lines) for each heading of a status, in order.

    "Which" is the heading's place among the configured sections, main ones first and then the extra ones. A theme
    renames headings without moving them, so a plain status and its themed twin agree on it. The first line of each
    is what the heading itself says after its colon (an extra section's ': text'), or nothing. A heading's name and
    emoji are dressing and are left out.
    """
    labels = config["sections"] + config["extra_sections"]
    template = HEADING_STYLES[config["heading_style"]]
    sections: list[tuple[int | None, list[str]]] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.lstrip(" ").startswith("- ") or line.startswith(" "):
            if sections:
                sections[-1][1].append(line)
            continue
        label = heading_label(line, config)[0]
        said = ""
        if label is not None:
            styled = template.format(label)
            said = heading_split(line, styled)[1].group(2) or ""
        sections.append((labels.index(label) if label is not None else None, [said]))
    return sections


def twin_problems(plain: str, themed: str, config: dict, themed_settings: dict | None = None, closing: int = 1) -> list[str]:
    """What a themed status lost, moved or invented compared with its plain twin.

    Every item stays in its own section, with its numbers and code, no fewer and no more. An extra section stays
    exactly as written. A theme may add `closing` lines, each at the end of a main section; they are dressing and
    may say anything but a link. The last main section may be opened just to hold one.
    """
    style = config["link_style"]
    before, after = facts_of(plain, style), facts_of(themed, style)
    lost, gained = before[0] - after[0], after[0] - before[0]
    problems = [f"the themed status lost the link {text} ({url})" for text, url in lost]
    problems += [f"the themed status has a link the plain one does not: {text} ({url})" for text, url in gained]
    labels = config["sections"] + config["extra_sections"]
    mains = len(config["sections"])
    plain_sections = fact_sections(plain, config)
    themed_sections = fact_sections(themed, themed_settings or config)
    if any(which is None for which, _ in plain_sections + themed_sections):
        return problems + ["a heading is not one of the sections, so the two statuses cannot be compared"]
    theirs = dict(themed_sections)
    ours = dict(plain_sections)
    if len(theirs) != len(themed_sections) or len(ours) != len(plain_sections):
        return problems + ["a status repeats a section, so the two cannot be compared"]
    # The order is the plain status's own: extra sections may come in any order, as the ordinary check allows.
    if [w for w, _ in themed_sections if w in ours] != [w for w, _ in plain_sections if w in theirs]:
        return problems + ["the themed status has its sections in a different order from the plain one"]
    added = 0
    for which, lines in themed_sections:
        if which not in dict(plain_sections):
            if which == mains - 1:
                added += len(lines) - 1                       # a section opened only for the closing line
            else:
                problems.append(f"the themed status has a section the plain one does not: {labels[which]}")
    for which, lines in plain_sections:
        name = labels[which]
        if which not in theirs:
            problems.append(f"the themed status is missing the section {name}, or its items were moved under another heading")
            continue
        kept, extra = theirs[which][:len(lines)], theirs[which][len(lines):]
        if len(kept) < len(lines):
            problems.append(f"the themed status has {len(lines) - len(kept)} fewer line(s) under {name} than the plain one")
        if which >= mains:
            if [squeezed(line) for line in theirs[which]] != [squeezed(line) for line in lines]:
                problems.append(f"{name} is an extra section and must stay exactly as the plain status has it")
            continue
        added += len(extra)
        for plain_line, themed_line in zip(lines, kept):     # line by line, in order: two items may not trade facts
            was, now = facts_of(undressed(plain_line), style), facts_of(undressed(themed_line), style)
            problems += [f"the themed status lost the link {text} ({url}) under {name}" for text, url in was[0] - now[0] - lost]   # moved, not gone
            problems += [f"the themed status has a link the plain one does not, under {name}: {text} ({url})" for text, url in now[0] - was[0] - gained]
            order = [NUMBER.findall(visible(undressed(one), style)) for one in (plain_line, themed_line)]
            if was[1] == now[1] and order[0] != order[1]:        # the same numbers, so any change is a swap of what they describe
                problems.append(f"the themed status changed the order of the numbers under {name}: {', '.join(order[0])} became {', '.join(order[1])}")
            problems += [f"the themed status lost the number {number} under {name}" for number in was[1] - now[1]]
            problems += [f"the themed status has a number the plain one does not, under {name}: {number}" for number in now[1] - was[1]]
            problems += [f"the themed status lost {code} under {name}" for code in was[2] - now[2]]
            problems += [f"the themed status has code the plain one does not, under {name}: {code}" for code in now[2] - was[2]]
    if added > closing:
        problems.append(f"the themed status has {added} more lines than the plain one; a theme may add {closing}, at the end of a section")
    return problems


PROTECTED = re.compile(r"\[[^\]\n]*\]\(" + URL_BODY + r"\)|<" + URL_BODY + r"\|[^>\n]*>|`[^`\n]*`|:[a-z0-9_+\-]+:|https?://\S+")
PIG_HEAD = re.compile(r"y?(?:qu|[^aeiouy])*")
CHUNK = re.compile(r"([^A-Za-z0-9@#]*)(.*?)([^A-Za-z0-9]*)")


def pig_chunk(chunk: str) -> str:
    """One whitespace-separated piece into Pig Latin, unless it could be a name, an acronym or an identifier.

    A capitalised word is left alone wherever it stands. At the start of a sentence nothing tells a teammate's
    name from an ordinary word, and a status must never rename a person, so the first word stays as written.
    """
    lead, core, trail = CHUNK.fullmatch(chunk).groups()
    if not re.fullmatch(r"[a-z]+", core):
        return chunk
    head = PIG_HEAD.match(core).group(0)
    if head == core:
        return chunk
    return lead + (core + "way" if not head else core[len(head):] + head + "ay") + trail


def pig_latin(text: str) -> str:
    """A bullet's text in Pig Latin. Links, code, emoji, numbers, identifiers, acronyms and names are left alone."""
    out: list[str] = []
    position = 0
    for match in list(PROTECTED.finditer(text)) + [None]:
        segment = text[position:match.start()] if match else text[position:]
        out += [piece if not piece or piece.isspace() else pig_chunk(piece) for piece in re.split(r"(\s+)", segment)]
        if match:
            out.append(match.group(0))
            position = match.end()
    return "".join(out)


def read_state(home: Path) -> dict:
    """What carries between statuses: banked inspiration, a campaign in progress, a poll the team is answering."""
    path = home / "state.json"
    state = {"inspiration": 0, "campaign": None, "poll": None}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise Problem(f"{path} is not valid JSON: {error}") from error
        if isinstance(loaded, dict):
            if isinstance(loaded.get("inspiration"), int) and loaded["inspiration"] >= 0:
                state["inspiration"] = loaded["inspiration"]
            campaign = loaded.get("campaign")
            if isinstance(campaign, dict) and isinstance(campaign.get("theme"), str) and isinstance(campaign.get("days"), int):
                try:
                    date.fromisoformat(campaign.get("start", ""))
                    state["campaign"] = {"theme": campaign["theme"], "start": campaign["start"], "days": campaign["days"]}
                except (TypeError, ValueError):
                    pass
            poll = loaded.get("poll")
            if isinstance(poll, dict) and isinstance(poll.get("options"), list) and all(isinstance(item, str) for item in poll["options"]):
                state["poll"] = {"date": str(poll.get("date", "")), "options": poll["options"]}
                if isinstance(poll.get("id"), str):                                 # polls opened before ids existed have none
                    state["poll"]["id"] = poll["id"]
    return state


def write_state(home: Path, state: dict) -> None:
    """Replace state.json in one step, so a reader sees the old file or the new one and never a half-written one."""
    private_dir(home)
    write_together({home / "state.json": json.dumps(state, indent=2) + "\n"})


def change_state(home: Path, change) -> dict:
    """Apply one change to state.json with the home held: read what is there now, change it, write it back."""
    private_dir(home)
    with holding(home):
        state = read_state(home)
        change(state)
        write_state(home, state)
    return state


def campaign_first_day(campaign: dict, config: dict) -> date:
    """Day 1 of a campaign: the day it was started, or the next working day when that was a day off."""
    start = date.fromisoformat(campaign["start"])
    while start.isoweekday() not in config["workdays"]:
        start += timedelta(days=1)
    return start


def campaign_now(state: dict, today: date, config: dict) -> dict | None:
    """The campaign's theme and which working day of it today is, or None when there is none or it has run out."""
    campaign = state.get("campaign")
    if not campaign:
        return None
    start = campaign_first_day(campaign, config)
    if today < start:
        return None
    day = 1 + workdays_between(start, today, config["workdays"])
    if day > campaign["days"]:
        return None
    return {"theme": campaign["theme"], "day": day, "days": campaign["days"]}


def command_campaign(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Start, end or show a campaign: one theme for a run of working days."""
    state = read_state(home)
    today = now_utc(args).date()
    if args.action == "start":
        if not args.theme:
            raise Problem("campaign start needs a theme id; see the theme command for the list")
        theme = find_theme(config, args.theme)
        if not 2 <= args.days <= 20:
            raise Problem("--days must be between 2 and 20 working days")
        state = change_state(home, lambda fresh: fresh.update(campaign={"theme": theme["id"], "start": today.isoformat(), "days": args.days}))
    elif args.action == "end":
        state = change_state(home, lambda fresh: fresh.update(campaign=None))
    current = campaign_now(state, today, config)
    if not current:
        print("campaign=none")
        if state["campaign"] and today < campaign_first_day(state["campaign"], config):
            print(f"starts={campaign_first_day(state['campaign'], config).isoformat()}")
            print(f"theme={state['campaign']['theme']}")
        return 0
    theme = find_theme(config, current["theme"])
    print(f"campaign=day {current['day']} of {current['days']}")
    print(f"theme={theme['id']}")
    print(f"name={theme['name']}")
    return 0


def command_poll(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Offer the team a choice of themes for the next status, as a line they answer with a reaction."""
    table = roll_table(config)
    enabled = sorted({theme["id"]: theme for theme in table.values()}.values(), key=lambda theme: theme["id"])
    if not 2 <= args.options <= len(NUMBER_EMOJI):
        raise Problem(f"--options must be between 2 and {len(NUMBER_EMOJI)}")
    if len(enabled) < args.options:
        raise Problem("not enough themes switched on to offer a choice")
    today = now_utc(args).date()
    picked = random.Random(args.seed or today.isoformat()).sample(enabled, args.options)
    change_state(home, lambda fresh: fresh.update(poll={"id": secrets.token_hex(8), "date": today.isoformat(), "options": [theme["id"] for theme in picked]}))
    choices = "  ".join(f"{NUMBER_EMOJI[index]} {theme['name']}" for index, theme in enumerate(picked))
    print(f"options={','.join(theme['id'] for theme in picked)}")
    print(f"line=Pick the theme of my next status with a reaction: {choices}")
    return 0


def command_roll(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Roll a twenty-sided die for a theme. The die is rolled here, so nobody gets to choose the number."""
    themes = config["themes"]
    text = read_draft(Path(args.file)) if args.file else ""
    hushed = [word for word in themes["quiet_words"] if word.lower() in text.lower()]
    if hushed and not args.force:
        print("quiet=yes")
        print(f"reason=the status mentions '{hushed[0]}'; no theme today unless the user insists (--force)")
        return 0
    if args.pick is not None and not args.file:
        raise Problem("--pick needs the plain draft as well, so a serious day stays plain: roll PLAIN_FILE --pick N")
    state = read_state(home)
    if args.pick is not None:
        poll = state.get("poll")
        if not poll:
            raise Problem("there is no poll to pick from; the poll command starts one")
        if not 1 <= args.pick <= len(poll["options"]):
            raise Problem(f"--pick must be between 1 and {len(poll['options'])}")
        theme = find_theme(config, poll["options"][args.pick - 1])
        def take(fresh: dict) -> None:                      # checked and cleared in the same hold that reads it
            # A poll has an id, so a replacement with the same date and options still differs. An old poll with no
            # id is compared whole (the best evidence there is); any poll opened since has one, so replacing it is seen.
            if fresh["poll"] != poll:
                raise Problem("that poll was replaced or already picked; nothing was picked, and the poll command starts a new one")
            fresh.update(poll=None)
        state = change_state(home, take)
        print("quiet=no")
        print(f"picked={args.pick}")
        print(f"theme={theme['id']}")
        print(f"name={theme['name']}")
        print(f"intensity={themes['intensity']}")
        print("surge=none")
        print(f"inspiration={state['inspiration']}")
        print(f"say=The team picked {args.pick}: {theme['name']}.")
        return 0
    campaign = campaign_now(state, now_utc(args).date(), config)
    if campaign and not (args.reroll or args.ignore_campaign):
        theme = find_theme(config, campaign["theme"])
        print("quiet=no")
        print(f"campaign=day {campaign['day']} of {campaign['days']}")
        print(f"theme={theme['id']}")
        print(f"name={theme['name']}")
        print(f"intensity={themes['intensity']}")
        print("surge=none")
        print(f"inspiration={state['inspiration']}")
        print(f"say=Campaign week, day {campaign['day']} of {campaign['days']}: {theme['name']}.")
        return 0
    table = roll_table(config)
    if not table:                                             # said before a reroll is spent on a die with no faces
        raise Problem("every theme is disabled; there is nothing to roll for")
    if args.reroll:
        def spend(fresh: dict) -> None:                     # checked and spent in the same hold that reads it
            if fresh["inspiration"] < 1:
                raise Problem("no inspiration banked; a natural 20 earns one")
            fresh["inspiration"] -= 1
        state = change_state(home, spend)
    seed = args.seed or secrets.token_hex(8)
    dice = random.Random(seed)
    counts = section_counts(text, config)
    bonus_label = themes["bonus_section"] or config["sections"][0]
    advantage_label = themes["advantage_section"] or (config["sections"][2] if len(config["sections"]) > 2 else "")
    modifier = min(3, counts.get(bonus_label, 0))
    advantage = bool(text) and bool(advantage_label) and counts.get(advantage_label, 0) == 0
    rolls = [dice.randint(1, 20) for _ in range(2 if advantage else 1)]
    natural = max(rolls)
    special = natural in (1, 20) and natural in table
    total = natural if special else max(2, min(19, natural + modifier))
    theme = theme_for(table, total)
    pack = load_pack()
    surge = dice.choice(pack["surges"]) if dice.random() < SURGE_CHANCE else None
    fortune = dice.choice(pack["fortunes"]) if surge and surge["id"] == "fortune" else ""
    if natural == 20:                                         # bank one, against what is on file now
        state = change_state(home, lambda fresh: fresh.update(inspiration=fresh["inspiration"] + 1))
    said = f"Rolled 1d20{' with advantage (nothing in ' + advantage_label + ')' if advantage else ''}: "
    said += " and ".join(str(roll) for roll in rolls) + (f", kept {natural}" if advantage else "")
    if special:
        said += ". A natural 20." if natural == 20 else ". A natural 1."
    elif modifier:
        said += f", +{modifier} for {counts.get(bonus_label, 0)} in {bonus_label} = {total}."
    else:
        said += "."
    said += f" {theme['name']}."
    if surge:
        said += f" Wild magic surge: {surge['name'].lower()}."
    print("quiet=no")
    print(f"seed={seed}")
    print(f"advantage={'yes' if advantage else 'no'}")
    print(f"rolls={','.join(str(roll) for roll in rolls)}")
    print(f"natural={natural}")
    print(f"modifier={modifier}")
    print(f"total={total}")
    print(f"theme={theme['id']}")
    print(f"name={theme['name']}")
    print(f"intensity={themes['intensity']}")
    print(f"surge={surge['id'] if surge else 'none'}")
    if fortune:
        print(f"fortune={fortune}")
    print(f"inspiration={state['inspiration']}")
    print(f"say={said}")
    return 0


def command_theme(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Print the brief for writing a status in one theme."""
    if args.id is None:
        table = roll_table(config)
        for theme in all_themes(config):
            faces = sorted(face for face, picked in table.items() if picked["id"] == theme["id"])
            where = f"{faces[0]}-{faces[-1]}" if len(faces) > 1 else (str(faces[0]) if faces else "off the die")
            print(f"{theme['id']}\t{where}\t{theme['name']}")
        return 0
    theme = find_theme(config, args.id)
    pack = load_pack()
    intensity = args.intensity or config["themes"]["intensity"]
    seed = args.seed or now_utc(args).date().isoformat()
    surge = next((item for item in pack["surges"] if item["id"] == args.surge), None)
    if args.surge and not surge:
        raise Problem(f"no surge called '{args.surge}' (known: {', '.join(item['id'] for item in pack['surges'])})")
    print(f"theme={theme['id']}")
    print(f"name={theme['name']}")
    print(f"intensity={intensity}")
    print(f"transform={theme.get('transform') or 'none'}")
    print("== voice")
    print(theme["voice"])
    print(f"== how much: {intensity}")
    print(pack["intensity"][intensity])
    print("== headings (write them exactly like this)")
    for label, line in themed_headings(config, theme, args.surge, seed):
        print(f"{label}\t{line}")
    closers = theme.get("closers") or []
    if closers:
        print("== closing bullet (optional, one, as the last bullet of the last main section)")
        print(f"- {random.Random(seed).choice(closers)}")
    if surge:
        print(f"== wild magic surge: {surge['name']}")
        print(surge["brief"])
    print("== rules that hold in every theme")
    for rule in pack["rules"]:
        print(f"- {rule}")
    return 0


def command_transform(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Rewrite a plain status mechanically. Headings become the theme's, bullets are transformed, facts are untouched."""
    if args.theme:
        theme = find_theme(config, args.theme)
        if theme.get("transform") != args.name:
            raise Problem(f"the theme '{args.theme}' does not use the transform '{args.name}'")
    else:
        theme = next((item for item in all_themes(config) if item.get("transform") == args.name), None)
        if theme is None:
            raise Problem(f"no theme uses the transform '{args.name}'")
    text = read_draft(Path(args.file))
    seed = args.seed or now_utc(args).date().isoformat()
    headings = dict(themed_headings(config, theme, args.surge, seed))
    template = HEADING_STYLES[config["heading_style"]]
    plain_section = False                                     # an extra section stays exactly as written
    for raw in text.splitlines():
        line = raw.rstrip()
        body = line.lstrip(" ")
        if body.startswith("- "):
            print(line if plain_section else line[:len(line) - len(body)] + "- " + pig_latin(body[2:]))
            continue
        label = heading_label(line, config)[0] if line.strip() and not line.startswith(" ") else None
        if label:
            plain_section = label in config["extra_sections"]
            styled = template.format(label)
            said = heading_split(line, styled)[1].group(2)     # an extra section's ': text'
            print(headings[label] + (said if said is not None else ""))
        else:
            print(line)
    return 0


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
    with_emoji: dict[str, bool] = {}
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
            label, emoji_before, emoji_after, complaint = heading_label(line, config)
            parent_open = False
            if label is None:
                errors.append((number, complaint or "unknown line"))
                continue
            complaint = heading_emoji_problem(label, emoji_before, emoji_after, config)
            if complaint:
                errors.append((number, complaint))
            if label in order:
                with_emoji[label] = bool(emoji_before or emoji_after)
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
        if config["times"]["show"] == "when-needed":
            clock = CLOCK_TIME.search(CODE_SPAN.sub(" ", reader_sees))
            if clock:
                warnings.append((number, f"clock time '{clock.group(0).strip()}' on line {number}; a time belongs in the status only when the reader needs it "
                                         f"(a deadline, a window, when something broke), written plainly in {zone_label(config)} such as 'after 4pm'"))
        if len(reader_sees) > config["max_line_length"]:
            warnings.append((number, f"line reads as {len(reader_sees)} characters (limit {config['max_line_length']}); split or trim it"))
    if not any(label in order for label in seen):
        errors.append((0, "no section found; expected at least one of: " + ", ".join(config["sections"])))
    for label in seen:
        if label in order and counts.get(label, 0) == 0:
            errors.append((where[label], f"section '{label}' is empty; leave an empty section out"))
    if len(set(with_emoji.values())) > 1:
        errors.append((0, "some headings carry an emoji and some do not; a status has them on every heading or on none"))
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

def zone_label(config: dict) -> str:
    zone = config["times"]["zone"]
    return "your local time" if zone == "local" else zone


def now_in_zone(now: datetime, config: dict) -> datetime:
    return now.astimezone(resolve_zone(config["times"]["zone"]))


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


def read_log(history: Path) -> list[dict]:
    path = history / "log.json"
    if not path.exists():
        return []
    try:
        log = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise Problem(f"{path} is not valid JSON: {error}") from error
    if not isinstance(log, list) or not all(isinstance(entry, dict) and "date" in entry and "saved_at" in entry for entry in log):
        raise Problem(f"{path} must be a list of entries with 'date' and 'saved_at'")
    return sorted(log, key=lambda entry: entry["saved_at"])


def last_status(history: Path, before: datetime | None = None) -> dict | None:
    for entry in reversed(read_log(history)):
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
    history = history_dir(home, config)
    entry = last_status(history, now)
    if entry:
        since = entry["saved_at"]
        basis = "last-status"
        last = str(history / f"{entry['date']}.md")
        since_day = date.fromisoformat(since[:10])
    else:
        since_day = previous_workday(now.date(), config["workdays"])
        since = f"{since_day.isoformat()}T00:00:00Z"
        basis = "previous-workday"
        last = ""
    print(f"since={since}")
    print(f"until={stamp(now)}")
    local = now_in_zone(now, config)
    zone = config["times"]["zone"]
    print(f"times_show={config['times']['show']}")
    print(f"times_zone={local.tzname() if zone == 'local' else zone}")
    print(f"now_local={local.strftime('%Y-%m-%dT%H:%M')}")
    print(f"basis={basis}")
    print(f"workdays_covered={workdays_between(since_day, now.date(), config['workdays'])}")
    print(f"last={last}")
    print(f"stale_after_workdays={config['stale_after_workdays']}")
    log = read_log(history)
    plain_run = 0
    for past in reversed(log):
        if past.get("theme") or past.get("occasion"):
            break
        plain_run += 1
    nudge = config["themes"]["offer"] == "ask" and plain_run >= config["themes"]["nudge_after"]
    campaign = campaign_now(read_state(home), now.date(), config)
    if campaign:
        print(f"campaign=day {campaign['day']} of {campaign['days']} ({campaign['theme']})")
    print(f"statuses_since_theme={plain_run}")
    print(f"nudge={'yes' if nudge else 'no'}")
    print(f"history={history}")
    return 0


def command_headings(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Print the heading lines for this status. The draw is the same all day unless a seed or --reroll says otherwise."""
    if args.reroll:
        seed = secrets.token_hex(4)
    else:
        seed = args.seed or now_utc(args).date().isoformat()
    if args.theme or args.occasion:
        theme = find_theme(config, args.theme) if args.theme else None
        occasion = find_occasion(config, args.occasion) if args.occasion else None
        if theme:
            print(f"theme={theme['id']}")
        if occasion:
            print(f"occasion={occasion['id']}")
        print(f"seed={seed}")
        for label, line in themed_headings(config, theme, args.surge, seed, occasion):
            print(f"{label}\t{line}")
        return 0
    use, lines = draw_headings(config, seed)
    print(f"emoji={'yes' if use else 'no'}")
    print(f"mode={config['emoji']['mode']}")
    print(f"seed={seed}")
    for label, line in lines:
        print(f"{label}\t{line}")
    return 0


def command_hints(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Print what the user can say next, so the features are discoverable. Nothing when hints are switched off."""
    if not config["hints"]:
        return 0
    themed = bool(args.theme)
    lines = []
    if config["themes"]["offer"] == "ask":
        if themed:
            lines.append('"roll again" or "give it a different theme" for another roll')
            lines.append('"pinch", "seasoned" or "full send" to change how strong the theme is')
            lines.append('"plain one" to drop the theme')
        else:
            lines.append('"give it a theme" or "roll for it": a twenty-sided die picks a voice; the facts stay as they are')
        state = read_state(home)
        if state["inspiration"]:
            lines.append(f'"spend my inspiration" to reroll ({state["inspiration"]} banked from a natural 20)')
        campaign = campaign_now(state, now_utc(args).date(), config)
        if campaign:
            lines.append(f'"end the campaign" to stop the {campaign["theme"]} campaign (day {campaign["day"]} of {campaign["days"]})')
        elif not themed:
            lines.append('"start a campaign" for one theme all week, or "let the team pick" to offer them a choice')
        if state["poll"]:
            lines.append(f'"the team picked 2" (or 1 to {len(state["poll"]["options"])}) to use their choice from the poll')
    if config["occasions"]["apply"] == "offer" and not themed:
        for occasion, state in active_occasions(config, now_utc(args).date()):
            lines.append(f'"make it festive" for {occasion["name"]} ({state["phrase"]})')
    lines.append('"note for my status: ..." to keep something for Heads Up')
    lines.append('"it is posted" to file this one in your history')
    if config["achievements"]["enabled"]:
        lines.append('"streaks" to see your streaks and achievements')
    if not config["setup_done"]:
        lines.append('"set me up" to tell me your interests (teams, games, holidays your team shares) so a status can be festive now and then')
    print("Things you can say:")
    for line in lines:
        print(f"- {line}")
    return 0


def command_last(args: argparse.Namespace, home: Path, config: dict) -> int:
    history = history_dir(home, config)
    entry = last_status(history)
    if not entry:
        print("no saved status yet", file=sys.stderr)
        return 1
    path = history / f"{entry['date']}.md"
    sys.stdout.write(read_draft(path))
    return 0


def command_note(args: argparse.Namespace, home: Path, config: dict) -> int:
    text = " ".join(" ".join(args.text).split())
    if not text:
        raise Problem("a note needs some text")
    private_dir(home)
    with holding(home):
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


def run_lengths(flags: list[bool]) -> tuple[int, int]:
    """(the run of True at the end, the longest run of True)."""
    best = current = 0
    for flag in flags:
        current = current + 1 if flag else 0
        best = max(best, current)
    return current, best


def role_labels(config: dict) -> tuple[str, str]:
    """The headings that count as shipped and as blocked: the ones the die uses."""
    return (config["themes"]["bonus_section"] or config["sections"][0],
            config["themes"]["advantage_section"] or (config["sections"][2] if len(config["sections"]) > 2 else ""))


def roles_of(entry: dict, config: dict) -> tuple[int, int | None] | None:
    """(shipped, blocked) for one saved status, or None when it cannot be known.

    A status records both when it is saved, under the headings in force that day, so renaming a heading later
    changes nothing. An older entry holds only counts by heading: those are read by today's headings when every
    heading in it is still one of today's, and otherwise left out, never read as zero.
    """
    if isinstance(entry.get("shipped"), int):
        return entry["shipped"], entry.get("blocked") if isinstance(entry.get("blocked"), int) else None
    sections = entry.get("sections")
    if not isinstance(sections, dict) or not set(sections) <= set(config["sections"] + config["extra_sections"]):
        return None
    shipped_label, blocked_label = role_labels(config)
    return sections.get(shipped_label, 0), sections.get(blocked_label, 0) if blocked_label else None


def measure(log: list[dict], config: dict, today: date) -> dict:
    """Everything the streaks and achievements are worked out from. A status whose counts cannot be known is left out of them."""
    entries = sorted(log, key=lambda entry: entry["date"])
    known = [roles for roles in (roles_of(entry, config) for entry in entries) if roles is not None]
    shipping = run_lengths([shipped >= 1 for shipped, _ in known])
    unblocked = run_lengths([blocked == 0 for _, blocked in known if blocked is not None])
    days = sorted({date.fromisoformat(entry["date"]) for entry in entries if date.fromisoformat(entry["date"]).isoweekday() in config["workdays"]})
    joined = [index > 0 and previous_workday(day, config["workdays"]) == days[index - 1] for index, day in enumerate(days)]
    posting_now = posting_best = run = 0
    for index, day in enumerate(days):
        run = run + 1 if joined[index] else 1
        posting_best = max(posting_best, run)
    alive = bool(days) and days[-1] >= previous_workday(today, config["workdays"])
    posting_now = run if alive else 0
    built_in = {theme["id"] for theme in load_pack()["themes"]}
    used = {entry.get("theme") for entry in entries if entry.get("theme")}
    return {
        "statuses": len(entries),
        "posting_streak": posting_now, "posting_best": posting_best,
        "shipping_streak": shipping[0], "shipping_best": shipping[1],
        "unblocked_streak": unblocked[0], "unblocked_best": unblocked[1],
        "shipped_in_one": max([shipped for shipped, _ in known] or [0]),
        "themed": sum(1 for entry in entries if entry.get("theme")),
        "festive": sum(1 for entry in entries if entry.get("occasion")),
        "rolls": sorted({entry["roll"] for entry in entries if isinstance(entry.get("roll"), int)}),
        "every_theme": 1 if built_in <= used else 0,
        "themes_used": len(used & built_in), "themes_total": len(built_in),
    }


def progress(rule: dict, measures: dict) -> tuple[int, int]:
    """(how far along, how far it has to go) for one achievement."""
    (key, target), = rule.items()
    if key == "rolled":
        return (1 if target in measures["rolls"] else 0), 1
    if key == "every_theme":
        return measures["themes_used"], measures["themes_total"]
    best = {"posting_streak": "posting_best", "shipping_streak": "shipping_best", "unblocked_streak": "unblocked_best"}.get(key, key)
    return min(measures[best], target), target


def load_achievements() -> list[dict]:
    return json.loads((ASSETS / "achievements.json").read_text(encoding="utf-8"))["achievements"]


def read_earned(history: Path) -> dict:
    path = history / "achievements.json"
    if not path.exists():
        return {}
    try:
        earned = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise Problem(f"{path} is not valid JSON: {error}") from error
    return earned if isinstance(earned, dict) else {}


def newly_earned(history: Path, measures: dict, day: str) -> tuple[dict, list[dict]]:
    """(every achievement earned so far with its date, the ones earned by this status). Nothing is written here:
    save records them in the same step as the status, so a failure leaves both as they were. Once earned, always earned."""
    earned = read_earned(history)
    fresh = []
    for achievement in load_achievements():
        done, target = progress(achievement["rule"], measures)
        if done >= target and achievement["id"] not in earned:
            earned[achievement["id"]] = day
            fresh.append(achievement)
    return earned, fresh


def command_streaks(args: argparse.Namespace, home: Path, config: dict) -> int:
    """Print streaks, totals and achievements, all worked out from the history log."""
    history = history_dir(home, config)
    measures = measure(read_log(history), config, now_utc(args).date())
    for key in ("statuses", "posting_streak", "posting_best", "shipping_streak", "shipping_best", "unblocked_streak", "unblocked_best", "themed", "festive"):
        print(f"{key}={measures[key]}")
    if not config["achievements"]["enabled"]:
        return 0
    earned = read_earned(history)
    known = load_achievements()
    print("-- earned")
    for achievement in known:
        if achievement["id"] in earned:
            print(f"{achievement['id']}\t{earned[achievement['id']]}\t{achievement['name']}\t{achievement['line']}")
    print("-- to come")
    for achievement in known:
        if achievement["id"] not in earned:
            done, target = progress(achievement["rule"], measures)
            print(f"{achievement['id']}\t{done} of {target}\t{achievement['name']}\t{achievement['line']}")
    return 0


def check_draft(text: str, config: dict, theme_id: str | None, surge: str | None, plain: str | None, occasion_id: str | None = None):
    """Lint a draft; a themed or festive one is held to its headings and, given its plain twin, to the same facts."""
    if not theme_id and not occasion_id:
        return lint(text, config)
    theme = find_theme(config, theme_id) if theme_id else None
    occasion = find_occasion(config, occasion_id) if occasion_id else None
    themed_settings = themed_config(config, theme, surge, occasion)
    errors, warnings = lint(text, themed_settings)
    if plain is not None:
        closing = (1 if theme else 0) + (1 if occasion else 0)             # a theme's closing line, an occasion's countdown
        errors += [(0, problem) for problem in twin_problems(plain, text, config, themed_settings, closing)]
    return errors, warnings


def command_lint(args: argparse.Namespace, home: Path, config: dict) -> int:
    path = Path(args.file)
    text = read_draft(path)
    errors, warnings = check_draft(text, config, args.theme, args.surge, read_draft(Path(args.plain)) if args.plain else None, args.occasion)
    report(path, errors, warnings)
    failed = bool(errors) or (args.strict and bool(warnings))
    print(f"{len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if failed else 0


def command_save(args: argparse.Namespace, home: Path, config: dict) -> int:
    path = Path(args.file)
    text = read_draft(path)
    errors, warnings = lint(text, config)
    report(path, errors, warnings)
    themed_text = None
    if args.themed or args.theme or args.occasion:
        if not (args.themed and (args.theme or args.occasion)):
            raise Problem("a themed or festive status needs --themed FILE with --theme ID or --occasion ID; the file given first is its plain twin")
        themed_path = Path(args.themed)
        themed_text = read_draft(themed_path)
        themed_errors, themed_warnings = check_draft(themed_text, config, args.theme, args.surge, text, args.occasion)
        report(themed_path, themed_errors, themed_warnings)
        errors = errors + themed_errors
    if errors:
        print("not saved: fix the errors first")
        return 1
    now = now_utc(args)
    day = args.date or now.date().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError as error:
        raise Problem("--date must look like 2026-01-05") from error
    private_dir(home)
    with holding(home):                                         # a note added from here on waits for the lock
        notes = waiting_notes(home)
        used = notes_used(notes, args.notes)                        # refused here, nothing has been created yet
        history = history_dir(home, config)
        private_dir(history)
        with holding(history):
            target = history / f"{day}.md"
            if target.exists() and not args.replace:
                raise Problem(f"{target} already exists; pass --replace to overwrite that day's status")
            themed_target = history / f"{day}.themed.md"
            counts = section_counts(text, config)
            shipped_label, blocked_label = role_labels(config)
            entry = {"date": day, "saved_at": stamp(now), "sections": counts,
                     "shipped": counts.get(shipped_label, 0), "blocked": counts.get(blocked_label, 0) if blocked_label else None,
                     "theme": args.theme or None, "roll": args.roll, "occasion": args.occasion or None}
            log = [past for past in read_log(history) if past["date"] != day] + [entry]
            ended = lambda body: body if body.endswith("\n") else body + "\n"
            writes: dict[Path, str | None] = {
                target: ended(text),
                themed_target: ended(themed_text) if themed_text is not None else None,     # None: a plain status replaces a themed one
                history / "log.json": json.dumps(sorted(log, key=lambda past: past["saved_at"]), indent=2) + "\n",
            }
            waiting = "".join(f"{line}\n" for note_id, line in notes if note_id not in used)
            if used:
                archive = history / f"{day}.inbox.md"
                earlier = archive.read_text(encoding="utf-8") if archive.is_file() else ""
                writes[archive] = earlier + "".join(f"{line}\n" for note_id, line in notes if note_id in used)
                writes[home / "inbox.md"] = waiting
            fresh: list[dict] = []
            announce = config["achievements"]["announce"]
            if config["achievements"]["enabled"]:
                earned, fresh = newly_earned(history, measure(log, config, now.date()), day)
                if fresh:
                    writes[history / "achievements.json"] = json.dumps(earned, indent=2) + "\n"
                    if announce == "heads-up":
                        writes[home / "inbox.md"] = waiting + "".join(
                            f"- {day} Achievement unlocked: {achievement['name']}. {achievement['line']}\n" for achievement in fresh)
            write_together(writes)
    print(f"saved {target}")
    if themed_text is not None:
        print(f"saved {themed_target}")
    if notes:
        print(f"notes={len([1 for note_id, _ in notes if note_id in used])} used, {len([1 for note_id, _ in notes if note_id not in used])} still waiting")
    if announce != "off":                                       # "off" still records them; the streaks command shows it
        for achievement in fresh:
            print(f"achievement={achievement['name']}: {achievement['line']}")
    return 0


def command_init(args: argparse.Namespace, home: Path, config: dict) -> int:
    private_dir(home)
    try:
        home.chmod(0o700)             # init is the one command that tightens a home that already exists
    except OSError:
        pass
    if not config["history"].strip():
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
    headings = add("headings", command_headings, "Print this status's heading lines, with emoji when the settings and the draw say so.")
    headings.add_argument("--seed", help="draw from this seed instead of today's date")
    headings.add_argument("--reroll", action="store_true", help="draw again with a new random seed")
    headings.add_argument("--theme", help="print the headings of this theme instead")
    headings.add_argument("--occasion", help="add this occasion's emoji to the headings")
    headings.add_argument("--surge", help="the surge the roll printed (surge=), when it was not none")
    headings.add_argument("--now", help=argparse.SUPPRESS)
    roll = add("roll", command_roll, "Roll a twenty-sided die for a theme. Give the plain draft so its contents can modify the roll.")
    roll.add_argument("file", nargs="?", help="the plain status draft")
    roll.add_argument("--reroll", action="store_true", help="spend one banked inspiration to roll again")
    roll.add_argument("--force", action="store_true", help="roll even though the status mentions a quiet word")
    roll.add_argument("--seed", help="roll from this seed, to reproduce a roll")
    roll.add_argument("--pick", type=int, metavar="N", help="use option N of the poll the team answered, instead of rolling")
    roll.add_argument("--ignore-campaign", action="store_true", help="roll the die even though a campaign is on")
    roll.add_argument("--now", help=argparse.SUPPRESS)
    campaign = add("campaign", command_campaign, "Show, start or end a campaign: one theme for a run of working days.")
    campaign.add_argument("action", nargs="?", choices=("start", "end"))
    campaign.add_argument("theme", nargs="?")
    campaign.add_argument("--days", type=int, default=5, help="working days the campaign lasts (default 5)")
    campaign.add_argument("--now", help=argparse.SUPPRESS)
    poll = add("poll", command_poll, "Offer the team a choice of themes for the next status, as a line they answer with a reaction.")
    poll.add_argument("--options", type=int, default=3, help="how many themes to offer (2 to 5, default 3)")
    poll.add_argument("--seed", help=argparse.SUPPRESS)
    poll.add_argument("--now", help=argparse.SUPPRESS)
    streaks = add("streaks", command_streaks, "Print streaks, totals and achievements, worked out from the history log.")
    streaks.add_argument("--now", help=argparse.SUPPRESS)
    theme = add("theme", command_theme, "Print the brief for one theme, or list the themes and their rolls.")
    theme.add_argument("id", nargs="?")
    theme.add_argument("--intensity", choices=INTENSITIES)
    theme.add_argument("--surge", help="the surge the roll printed (surge=), when it was not none")
    theme.add_argument("--seed", help=argparse.SUPPRESS)
    theme.add_argument("--now", help=argparse.SUPPRESS)
    transform = add("transform", command_transform, "Rewrite a plain status mechanically for a theme that is done by rule.")
    transform.add_argument("name", choices=TRANSFORMS)
    transform.add_argument("file")
    transform.add_argument("--theme", help="the theme whose headings and emoji to use, for a custom theme with this transform")
    transform.add_argument("--surge", help="the surge the roll printed (surge=), when it was not none")
    transform.add_argument("--seed", help=argparse.SUPPRESS)
    transform.add_argument("--now", help=argparse.SUPPRESS)
    note = add("note", command_note, "Keep one note for the Heads Up section of the next status.")
    note.add_argument("text", nargs="+")
    note.add_argument("--now", help=argparse.SUPPRESS)
    add("inbox", command_inbox, "Print the notes waiting for the next status, each with its id.")
    hints = add("hints", command_hints, "Print what the user can say next (themes, notes, filing), from their settings.")
    hints.add_argument("--theme", help="the theme of the draft just shown, if it has one")
    hints.add_argument("--now", help=argparse.SUPPRESS)
    occasions = add("occasions", command_occasions, "Print the occasions that are on today: a holiday, a season, a countdown.")
    occasions.add_argument("--all", action="store_true", help="list every known occasion and whether it is switched on")
    occasions.add_argument("--now", help=argparse.SUPPRESS)
    setup = add("setup", command_setup, "Print where the user's setup stands, for the setup interview.")
    setup.add_argument("--now", help=argparse.SUPPRESS)
    configure = add("configure", command_configure, "Merge a JSON fragment into config.json after checking the result.")
    configure.add_argument("--merge", required=True, metavar="FILE", help="a JSON object of settings; null removes a key")
    add("last", command_last, "Print the most recently saved status.")
    check = add("lint", command_lint, "Check a draft: sections, bullets, link form and link text.")
    check.add_argument("file")
    check.add_argument("--strict", action="store_true", help="treat warnings as errors")
    check.add_argument("--theme", help="check against this theme's headings and emoji")
    check.add_argument("--occasion", help="allow this occasion's emoji on the headings")
    check.add_argument("--surge", help="the surge the roll printed (surge=), when it was not none")
    check.add_argument("--plain", help="the plain twin of a themed draft; the themed one must carry the same links, numbers and code")
    clip = add("copy-command", command_copy, "Print the command that copies a draft to the clipboard. It does not run it.")
    clip.add_argument("file")
    save = add("save", command_save, "File a posted status in the history and clear the used notes.")
    save.add_argument("file")
    save.add_argument("--date", help="the day this status belongs to (default: today, UTC)")
    save.add_argument("--replace", action="store_true", help="overwrite a status already saved for that day")
    save.add_argument("--themed", help="the themed version that was posted; the first file is then its plain twin")
    save.add_argument("--theme", help="the theme of the themed version")
    save.add_argument("--occasion", help="the occasion of a festive version")
    save.add_argument("--surge", help="the surge the roll printed (surge=), when it was not none")
    save.add_argument("--roll", type=int, help="the number rolled, for the record")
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
