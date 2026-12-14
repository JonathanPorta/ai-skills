#!/usr/bin/env python3
"""Local helper for the oneoff skill.

It picks where a one-off draft is written (the AI scratch directory, read from the
ai-scratch skill's settings when they exist) and prints the command that copies a
draft to the clipboard. It never runs that command, never sends anything and never
contacts a remote system. Python 3.10+, standard library only.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shlex
import shutil
import sys
import time

DEFAULT_ROOT = "/tmp/ai-scratch"          # the same built-in default the ai-scratch skill uses
CLAIMS = ".oneoff-claims"                 # names handed out and not yet written, inside the scratch directory
CLAIM_SECONDS = 24 * 60 * 60
CLIPBOARD_TOOLS = ("pbcopy", "wl-copy", "xclip -selection clipboard", "clip.exe", "clipcopy")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
EXTENSION = re.compile(r"[a-z0-9]{1,8}")
CONFIG_LINE = re.compile(r"^\s*AI_SCRATCH_ROOT\s*=\s*(.*?)\s*$")


class Problem(Exception):
    """A user-facing failure: printed without a traceback, exit status 2."""


def config_file() -> Path:
    return Path(os.environ.get("AI_SCRATCH_CONFIG_DIR") or Path.home() / ".ai-scratch") / "config"


def configured_root() -> str:
    """AI_SCRATCH_ROOT from the ai-scratch settings file; the last assignment wins, as it does there."""
    path = config_file()
    if not path.is_file():
        return ""
    value = ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = CONFIG_LINE.match(line)
        if match:
            value = match.group(1)
    return value


def resolve_root(explicit: str | None) -> tuple[Path, str]:
    """(directory, where the choice came from). Same order as the ai-scratch skill."""
    for raw, source in ((explicit, "--root"), (os.environ.get("AI_SCRATCH_ROOT"), "environment"), (configured_root(), "ai-scratch config")):
        if raw and raw.strip():
            return check_root(Path(raw.strip()).expanduser(), source), source
    return Path(DEFAULT_ROOT), "built-in default"


def check_root(root: Path, source: str) -> Path:
    if not root.is_absolute():
        raise Problem(f"scratch directory from {source} must be an absolute path: {root}")
    resolved = root.resolve()
    broad = {Path("/").resolve(), Path.home().resolve(), Path("/tmp").resolve(), Path("/var/tmp").resolve()}
    if resolved in broad:
        raise Problem(f"scratch directory from {source} is {root}: too broad to drop drafts into; name a folder of its own")
    if root.exists() and not root.is_dir():
        raise Problem(f"scratch directory from {source} is not a directory: {root}")
    return root


def command_root(args: argparse.Namespace) -> int:
    root, source = resolve_root(args.root)
    print(f"root={root}")
    print(f"source={source}")
    print(f"exists={'yes' if root.is_dir() else 'no'}")
    return 0


def command_path(args: argparse.Namespace) -> int:
    if not SLUG.fullmatch(args.slug) or len(args.slug) > 60:
        raise Problem("--slug must be short kebab-case, for example slack-deploy-window")
    if not EXTENSION.fullmatch(args.ext):
        raise Problem("--ext must be a plain extension such as txt, md or html")
    root, _ = resolve_root(args.root)
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise Problem(f"cannot create {root}: {error.strerror}") from error
    stamp = args.epoch if args.epoch is not None else int(time.time())
    try:
        forget_old_claims(root)
        target = root / f"oneoff-{args.slug}-{stamp}.{args.ext}"
        count = 1
        while target.exists() or not claim(root, target.name):
            count += 1
            target = root / f"oneoff-{args.slug}-{stamp}-{count}.{args.ext}"
    except OSError as error:
        raise Problem(f"cannot reserve a draft name in {root}: {error.strerror}") from error
    print(target)
    return 0


def claim(root: Path, name: str) -> bool:
    """Reserve a draft name for this caller. Exclusive creation makes it atomic: of two callers, one wins."""
    claims = root / CLAIMS
    claims.mkdir(exist_ok=True)
    try:
        os.close(os.open(claims / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        return False
    return True


def forget_old_claims(root: Path) -> None:
    """Drop claims that no longer do anything: the draft exists (the file guards its own name) or it never came."""
    claims = root / CLAIMS
    if not claims.is_dir():
        return
    cutoff = time.time() - CLAIM_SECONDS
    for marker in claims.iterdir():
        try:
            if (root / marker.name).exists() or marker.stat().st_mtime < cutoff:
                marker.unlink()
        except OSError:
            continue                  # another session got there first


def command_copy(args: argparse.Namespace) -> int:
    path = Path(args.file).expanduser().resolve()
    if not path.is_file():
        raise Problem(f"{path} is not a file")
    for tool in CLIPBOARD_TOOLS:
        if shutil.which(tool.split()[0]):
            print(f"cat {shlex.quote(str(path))} | {tool}")
            return 0
    print(f"no clipboard tool found; the draft is at {path}", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    root = commands.add_parser("root", help="Print the scratch directory and where that choice came from. Creates nothing.")
    root.add_argument("--root", help="use this directory instead of the configured one")
    root.set_defaults(function=command_root)
    path = commands.add_parser("path", help="Print a new file path for a draft, creating the scratch directory if needed.")
    path.add_argument("--slug", required=True, help="short kebab-case topic, for example slack-deploy-window")
    path.add_argument("--ext", default="txt", help="file extension without the dot (default: txt)")
    path.add_argument("--root", help="use this directory instead of the configured one")
    path.add_argument("--epoch", type=int, help=argparse.SUPPRESS)
    path.set_defaults(function=command_path)
    copy = commands.add_parser("copy-command", help="Print the command that copies a draft to the clipboard. It does not run it.")
    copy.add_argument("file")
    copy.set_defaults(function=command_copy)
    args = parser.parse_args()
    try:
        return args.function(args)
    except Problem as problem:
        print(f"oneoff: {problem}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
