---
name: oneoff
description: "Draft one-off content the user will paste somewhere themselves (a Slack message, an email, a pull request description, a ticket body, a blurb, a snippet), write it to a file in the AI scratch directory, and hand back one clipboard-copy command. Use for 'draft a slack message', 'write me an email', 'give me text I can paste', 'compose a note about X', 'draft a PR description', 'oneoff this', 'one-off'. Never sends, posts, schedules or files anything, and never puts anything on the clipboard: the user reads, copies and pastes."
---

# Oneoff

The user often wants help writing something they will deliver themselves: into a
chat channel, an email thread, a ticket, a pull request, a calendar invite, a wiki
page. They keep control of where it goes and whether it is sent. This is the one
procedure for that, so a draft is never left in a random folder and nothing is
ever sent on their behalf:

1. Write the content.
2. Put it in a file in the AI scratch directory.
3. Hand back one command that copies the file to the clipboard.

## Rules

- **Never deliver.** Do not send, post, schedule, file or submit the content, and
  do not call any tool or API that would. The user is the sender.
- **Never touch the clipboard.** Print the copy command. The user runs it. What is
  on their clipboard is theirs.
- **Always a file, always the same place.** Not the current project, not the home
  directory, not a notes folder, not a temporary path of your own choosing. The
  helper below picks the place.
- **Only what was asked for.** A three-line blurb is three lines.
- **No secrets in a draft.** If the source material holds a token, a password or
  personal data, leave it out and tell the user in one line that you did.

## What to ask first

You need the **format** (Slack message, email, pull request description, plain
text) and the **topic**. If either is missing, ask one question and stop. Audience
and tone are optional: ask only when they would change the text; otherwise choose
sensibly and go on.

## Procedure

Find this skill's installed path and call its helper `ONEOFF`
(`scripts/oneoff.py`, Python 3.10+, standard library, no network).

1. **Write the content** in the conventions of where it is going (next section).
2. **Get the path.** `python3 "$ONEOFF" path --slug SLUG --ext EXT` prints a new
   file path and creates the directory if it is missing. The slug is a short
   kebab-case name for the topic (`slack-deploy-window`, `email-ops-handover`,
   `pr-desc-retry`). The extension is `txt` for chat, email and plain text, `md`
   for Markdown, `html` for markup. The file is named
   `oneoff-<slug>-<epoch>.<ext>`. The name is reserved for you the moment it is
   printed, so another session asking in the same second gets a different one.
   Write to exactly the path you were given.
3. **Write the file** at that path, with your file-writing tool.
4. **Print the copy command.** Run `python3 "$ONEOFF" copy-command FILE` and show
   its output in one fenced block, for example `cat /path/to/file | pbcopy`. It
   picks the clipboard tool for the platform (`pbcopy`, `wl-copy`, `xclip`,
   `clip.exe`, `clipcopy`). If it finds none, give the path and let the user copy
   by hand; do not suggest installing anything.
5. **Stop.** No summary of what you wrote, no "anything else?".

By default the conversation holds only the copy command: the file is the
deliverable, and repeating the content in the chat is noise. Show the content as
well, as raw text in a fenced block, when the user asks to see it or when the
procedure that called this one says to (a status the user reviews before posting,
for example).

## Where the file goes

The AI scratch directory, in this order:

1. `--root DIR`, when the user names a place for this draft;
2. the `AI_SCRATCH_ROOT` environment variable;
3. `AI_SCRATCH_ROOT` in `~/.ai-scratch/config`, the settings file of the sibling
   [ai-scratch](../ai-scratch/SKILL.md) skill;
4. `/tmp/ai-scratch`, the same built-in default ai-scratch uses.

`python3 "$ONEOFF" root` prints the directory and which of these chose it. The
ai-scratch skill decides and records where agent work lives; this skill only
reads that decision. Do not write or change its settings from here. A directory
as broad as `/`, the home directory or `/tmp` itself is refused.

Scratch is not an archive. A draft that must be kept belongs wherever the user
pastes it.

## Format conventions

| Going to | Write it as |
|---|---|
| Slack, pasted by the user | `*bold*` with single asterisks, `_italic_`, backticks for code, `- ` bullets, no `#` headings. Links are always `[label](URL)`: never a bare URL and never `<URL|label>`. |
| Slack, sent through an API by the user's own tooling | Slack mrkdwn in full, with `<URL|label>` links. Only when the user says the text is a payload. |
| Email | Plain text. A subject line first when it starts a thread, a greeting, a sign-off. |
| Pull request description, commit body | Markdown, with `[label](URL)` links. |
| Ticket body | Markdown unless the user names the tracker's own markup. |
| Wiki page | Markdown, or the wiki's storage markup when the user is pasting into its source editor. |
| Plain text | No markup at all. |

A link's label names the thing it opens: `[billing-api#412](https://git.example.com/platform/billing-api/pull/412)`,
`[PAY-1203](https://jira.example.com/browse/PAY-1203)`, `[Refund runbook](https://wiki.example.com/display/PAY/Refund+runbook)`.
Never "here".

## Example

Asked for "a Slack message telling the team the deploy window moved to Thursday":

```bash
python3 "$ONEOFF" path --slug slack-deploy-window --ext txt
# /home/ada/ai-scratch/oneoff-slack-deploy-window-1767625200.txt
```

Write the message to that file, then the whole reply to the user is:

```bash
cat /home/ada/ai-scratch/oneoff-slack-deploy-window-1767625200.txt | pbcopy
```
