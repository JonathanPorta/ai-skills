# <img src="assets/icon.svg" width="40" height="40" align="absmiddle" alt=""> Oneoff

Draft something you will paste yourself (a Slack message, an email, a pull request
description, a ticket body), have it written to a file in one known place, and get
back a single command that copies it:

```bash
cat /home/ada/ai-scratch/oneoff-slack-deploy-window-1767625200.txt | pbcopy
```

The agent never sends, posts or files the content, and never puts anything on
your clipboard. You run the command, you paste, you send.

Read [SKILL.md](SKILL.md) for the procedure and the format conventions for Slack,
email, pull requests, tickets and wiki pages.

## Where drafts go

The AI scratch directory. The sibling [ai-scratch](../ai-scratch/) skill is what
decides and records where agent work lives on a machine; this skill reads that
setting and writes there:

1. `--root DIR` for one draft,
2. the `AI_SCRATCH_ROOT` environment variable,
3. `AI_SCRATCH_ROOT` in `~/.ai-scratch/config`,
4. `/tmp/ai-scratch`, the built-in default both skills share.

Drafts are named `oneoff-<slug>-<epoch>.<ext>`, so they sort by time, say what
they are, and are easy to sweep.

## Components

- `scripts/oneoff.py`: local helper, Python 3.10 or newer, standard library only.
  - `root` prints the scratch directory and where that choice came from.
  - `path --slug NAME --ext EXT` prints a new draft path, creating the directory if needed. The name is
    reserved as it is printed (a marker in `.oneoff-claims/` inside the scratch directory), so two sessions
    never get the same one.
  - `copy-command FILE` prints the command that copies a draft. It never runs it.
- `assets/icon.svg`: the skill's icon.

## Validation

Run `make check` from the repository root. The tests cover the order in which the
scratch directory is chosen, reading the ai-scratch settings file, refusal of
directories that are too broad, file naming, name collisions and names reserved before they are written, slug and
extension checks, the copy command on a path with spaces, and that the clipboard
tool is printed but never run.
