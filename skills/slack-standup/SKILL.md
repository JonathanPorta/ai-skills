---
name: slack-standup
description: "Draft a daily standup status for Slack from evidence, in four sections (Shipped, WIP'd, Blocked, Heads Up), with every pull request, ticket and wiki page written as a named Markdown link. Use whenever the user asks for their status in plain words, with no command needed: 'need my Slack status', 'what does my status look like', 'standup', 'daily status', 'handoff update', 'end-of-day summary'; also 'give it a theme' or 'roll for it' (a d20 picks a voice such as pirate or noir, facts untouched), to note something for the next status, or to check a draft's format. Safe to run several times a day as a preview. Reads pull requests, tickets such as Jira, pages such as Confluence, local notes, other agent sessions and the user's own profile of instructions; checks the draft with a bundled helper; hands back a file and a copy command; never posts."
---

# Slack standup

Write the status a person posts in their team's standup thread: what they finished,
what they are in the middle of, what they are stuck on, and what the team should
know. The reader skims it in a chat client between other messages, so each item is
one line they can understand without opening anything.

Three rules hold whatever the profile says:

- **Evidence only.** Every item traces to something you read in this run (a pull
  request, a ticket, a page, a note, a build) or to something the user told you.
  A source you could not reach is unknown: say so to the user; do not fill the gap.
- **Never post, never touch the clipboard.** The draft goes in a file and the user
  gets the command that copies it. They run it, and they paste. Post only when the
  user tells you to in this conversation and you have a tool that can.
- **The profile and the history are private.** Nothing from them goes into a
  repository, a ticket or a page. They shape the status and nothing else.

## Local files

Find this skill's installed path and call its helper `STANDUP`
(`scripts/standup.py`, Python 3.10+, standard library, no network).

| What | Where | Holds |
|---|---|---|
| Status home | `--home`, `$SLACK_STANDUP_HOME`, else `~/.slack-standup` | `config.json`, `inbox.md`, `state.json` |
| History | `history` in `config.json`, else `history/` in the home | Each posted status, `log.json` and `achievements.json` |
| Profile | `profile` in `config.json`, else `profile.md` in the home | The user's own instructions, in prose |
| Draft | The AI scratch directory, by way of the [oneoff](../oneoff/SKILL.md) skill | The status file you show the user |

The **profile** is the domain file: who the user is, where their work shows up,
how to write people's names, wording they want or ban, any extra section and how
to fill it. Read it first. Where it disagrees with this file, the profile wins,
apart from the three rules above. `python3 "$STANDUP" profile` prints its path
and whether it exists; see [configuration](references/configuration.md).

If there is no profile, do not guess at one. Run `python3 "$STANDUP" init` only
when the user wants the files created, then ask for the few facts you need: their
logins, the hosts and projects to read, and the thread the status is for.

## Sections

Four sections in this order, under these headings unless `config.json` renames them.
Leave out a section that has nothing in it.

| Section | What belongs there | Each line ends with |
|---|---|---|
| **Shipped** | Finished since the last status: merged, released, deployed, published, decided. Reviews the user gave. | That it landed, and where |
| **WIP'd** | Touched since the last status and not finished. | Its state now and what it needs next |
| **Blocked** | Cannot move without someone or something else. | Who or what it waits on, and since when |
| **Heads Up** | What the team should know that is not progress: time off, a side quest, a bug found, a ticket filed, a risk, and anything personal the user chose to share (cookies baked, lasagnas eaten, how the GTA 6 playthrough is going). | Nothing extra |

- **Waiting on a review** is WIP'd while the request is fresh. Once it has waited
  longer than `stale_after_workdays` working days, it is Blocked: name who it waits
  on and the date it started waiting.
- **Heads Up is the user's voice.** Personal and funny items come from the user or
  the inbox, in their words. Never invent one and never dress one up.
- **Extra sections** listed in `config.json` (a recurring metric, a migration
  count) go after the four, filled the way the profile describes.

## Procedure

1. **Read the profile and the settings.** `python3 "$STANDUP" profile`, then read
   that file. Settings you need are echoed by the commands below.
2. **Get the window.** `python3 "$STANDUP" window` prints `since` and `until` in
   UTC (for querying sources, not for the status), `times_show`, `times_zone`
   and `now_local` (to turn a time into the user's zone when one is needed), `basis` (`last-status`, or `previous-workday` when nothing is saved yet),
   and `last`, the previous status file. Read the previous status.
3. **Gather evidence for the window**, from the sources the profile names, with
   whatever tools this session has:
   - pull requests the user opened, merged, reviewed, or is asked to review;
   - tickets (Jira or similar) assigned to the user that changed, and tickets the user created;
   - pages (Confluence or similar) the user created or edited;
   - the user's notes or work log, when the profile points at one;
   - `python3 "$STANDUP" inbox`, the notes kept for this status, each with a
     short id. Remember which ones the draft uses;
   - what happened in this conversation;
   - **what other agent sessions did.** The user may run several agents and
     sessions, and this one has not seen their work. Where the profile lists
     their session logs or transcripts, read the ones that changed inside the
     window and look for what this session missed: a pull request opened, a
     ticket filed, a page written, an investigation. Treat each find as a lead
     and confirm it against the real thing before it becomes a line. Logs can
     hold secrets: take facts from them, never quote them.
   Record each item's link, its state now, and the time it changed.
4. **Account for the last status.** Every item that was under WIP'd or Blocked
   last time either moves to Shipped, or appears again with its state today.
   Drop one only when the work was abandoned, and say that once under Heads Up.
5. **Sort and write** the lines by the rules below. Take the heading lines from
   `python3 "$STANDUP" headings` and use them exactly: it applies the heading
   style and, when the user has emoji switched on, makes that draw.
6. **Check.** Write the draft to a file and run `python3 "$STANDUP" lint FILE`.
   Fix every error. A warning about length is a prompt to trim, not a failure.
7. **Hand it over.** The file is the deliverable. In the conversation give, in
   this order:
   - the draft as raw text in one fenced block, so the chat does not render it
     and the user sees exactly what will be pasted (leave this out only when the
     profile asks for the command alone);
   - the output of `python3 "$STANDUP" copy-command FILE` in its own block: one
     command the user runs to copy the draft. Do not run it;
   - a few short notes, outside the draft: anything you found that the user may
     not expect, what other agent sessions showed, how fresh each number is, what
     you could not read, and what is one step from Shipped (reviewed and clean,
     waiting only on the user), so they can act before posting. When `window`
     printed `nudge=yes`, add one line: no themed status in a while, say "roll
     for it";
   - the output of `python3 "$STANDUP" hints` (add `--theme ID` after a themed
     draft): a short list of what the user can say next, so they know what is
     possible without reading this file. It prints nothing when they have
     switched hints off.
8. **File it** only after the user says they posted it (or asks you to save):
   `python3 "$STANDUP" save FILE --notes IDS`, where `IDS` are the ids of the
   notes that status used (`all` and `none` also work). That stores it in
   the history folder and files those notes with it. A note the status did not use, or
   one added after the draft was written, stays waiting for the next status.
   With notes waiting and no `--notes`, nothing is saved. Use `--replace` to
   correct a status already saved that day.
   When it prints an `achievement=` line, pass that on in one line.

**Asking again the same day is normal.** People check how their status is shaping
up before they post it. Every run is a fresh preview: gather the evidence again,
do not reuse the earlier draft's facts, and write a new file. Nothing is filed
until the status is posted, so the window does not move and no note is used up.

To keep something for the next status at any time ("note for standup: ..."), run
`python3 "$STANDUP" note "text"`. It goes under Heads Up unless it is progress.

## Emoji and themes

Both are dressing on a status that is already correct, and neither is ever
applied unasked. Read [emoji, themes and dice](references/themes.md) before using
either. In short:

- **Emoji on headings** follow the user's settings: off, always, or some
  percentage of the time. The helper makes the draw (`headings`).
- **A theme** is asked for in plain words ("give it a theme", "roll for it"). Write
  and check the plain status first. `python3 "$STANDUP" roll PLAIN_FILE` rolls a
  twenty-sided die and names the theme; repeat its `say=` line to the user.
  `theme ID` prints the brief to write from. Check the result with
  `lint THEMED_FILE --theme ID --plain PLAIN_FILE`, then hand over both files,
  each with its copy command. When the roll printed a surge (`surge=` is not
  `none`), add `--surge SURGE` to `theme`, `lint` and `save`.
- **The facts do not move.** Links, ticket keys, numbers, dates, names and `code`
  are identical in both. A Blocked item still says who and since when in plain
  words. Teammates' names are never themed.
- **Not on a serious day.** `roll` declines when the status mentions an incident
  or an outage. Do not offer a theme then.

## Occasions

`python3 "$STANDUP" occasions` prints what is on today: a holiday, a tournament,
a countdown to a release. Read [occasions](references/occasions.md) before acting
on one. In short:

- **Offer, by default.** When something is on, the hints under the draft say so.
  Make the status festive only when the user asks ("make it festive"), unless
  their settings say `auto`.
- **Light.** Emoji on the headings from `headings --occasion ID`, one line with a
  nod to the occasion, and its countdown line under Heads Up, word for word as
  `occasions` printed it. Nothing else changes, and a Blocked item is never the joke.
- **Plain twin, again.** `lint FESTIVE_FILE --occasion ID --plain PLAIN_FILE`,
  both files handed over, `save PLAIN_FILE --themed FESTIVE_FILE --occasion ID`.
- **Dates are facts.** Add the user's own occasions only with dates they confirmed.

## Campaigns, polls and streaks

Read [campaigns, polls, streaks and achievements](references/games.md) before
using any of these. In short:

- **A campaign** is one theme for a run of working days ("pirate week").
  `campaign start THEME` begins one; while `window` prints a `campaign=` line,
  write the themed twin each day without being asked again, taking the theme
  from `roll PLAIN_FILE`. A serious day is still plain.
- **A poll** lets the team choose: `poll` prints one line to add under Heads Up,
  and when the user says which number won, `roll PLAIN_FILE --pick N` names the
  theme. A serious day still stays plain, and the poll waits.
- **Streaks and achievements** are worked out from the history, shown by
  `streaks` when the user asks. They never steer a status: nothing moves to
  Shipped, and no blocker is dropped, to keep one. Do not suggest posting to
  keep a streak alive.

## Setting someone up

When the user says "set me up", or asks to make the skill theirs, run the
[setup interview](references/setup-interview.md): a few questions about the
sports, games and holidays they and their team share and how silly a status
should get, written into their settings with
`python3 "$STANDUP" configure --merge FILE`. Never in the middle of a status
they are trying to post.

## Lines

One bullet per item, starting `- `. One level of nesting (four spaces) is allowed
for a group of three or more items of the same kind; otherwise keep it flat.

- **Say what it is in plain words**, as you would to a teammate across the table:
  what changed for whoever uses it, not the title of the commit.
- **Lead with the ticket** when there is one: the ticket link, its status in
  parentheses, a colon, then the sentence.
- **Put pull requests in parentheses** after the thing they change.
- **End with the state:** merged, checks passing or failing, reviewed or not,
  deployed where. Say "Merged." or "Merged, live in staging.", not when. Give
  counts as "3 of 21".
- **Leave clock times out** unless the reader needs the time itself: a deadline,
  a window, when something broke or will happen. Then write it as a person
  would ("after 4pm", "this morning", "around 2") in the `times` zone, never as
  a timestamp, never with seconds, and with no zone suffix when it is the
  team's own. Dates for how long something has waited stay ("since Tue").
- **Name who an item waits on**, the way the profile writes people. Mention
  someone with `@` only when the line asks them to do something.
- **No bare URLs, no "here".** Every link names the thing it opens (next section).
- **Leave out** adjectives, effort ("spent all day"), apologies and filler.

Size follows the day. Do not pad a quiet day and do not cram a full one:

- **Reviews given:** one review is its own item. Two or more are one line:
  "Reviewed A, B and C."
- **Work with nothing to link** (reading documentation, researching, debugging
  that led nowhere yet) is still work. On a day with few concrete items, give it
  one honest line under WIP'd saying what was read or investigated and for what.
  On a day already full of concrete items it can be left out.
- **Small items of one kind** (three dependency bumps, four typo fixes) are one line.
- Past `max_bullets` items, roll up before you cut. Never drop a Blocked item to
  save space.

## Links

Links are Markdown, `[text](url)`, which Slack turns into a link when the text is
pasted into the message box. Headings are `*bold*`, which Slack shows as bold. The text is the name of the thing, never the URL and
never a word like "here". The helper rejects a draft that breaks these.

| Thing | Link text | Example |
|---|---|---|
| Pull request | `repo#number`, repository name without its owner | `[billing-api#412](https://git.example.com/platform/billing-api/pull/412)` |
| GitLab merge request | `repo!number` | `[ledger!91](https://gitlab.example.com/platform/ledger/-/merge_requests/91)` |
| Issue on a Git host | `repo#number` | `[ledger#77](https://git.example.com/platform/ledger/issues/77)` |
| Ticket (Jira or similar) | The key | `[PAY-1203](https://jira.example.com/browse/PAY-1203)` |
| Page (Confluence or similar) | The page title, shortened to a few words if long | `[Refund runbook](https://wiki.example.com/display/PAY/Refund+runbook)` |
| Commit | `repo@` and the short hash | `[ledger@3f9c2ab](https://git.example.com/platform/ledger/commit/3f9c2ab)` |
| Build, dashboard, document | What a teammate would call it | `[nightly build 1842](https://ci.example.com/job/nightly/1842/)` |

Use the canonical URL: no tracking parameters, no anchor unless the anchor is the
point. Link each thing once per status; after that, write its name as plain text.

## Example

A complete status with fictional names is in
[assets/example-status.md](assets/example-status.md). Its first lines:

```
*Shipped*
- [PAY-1203](https://jira.example.com/browse/PAY-1203) (Done): refunds retry once on a gateway timeout ([billing-api#412](https://git.example.com/platform/billing-api/pull/412)). Merged, live in staging.
- Reviewed [billing-api#409](https://git.example.com/platform/billing-api/pull/409), [ledger#88](https://git.example.com/platform/ledger/pull/88) and [checkout-web#1310](https://git.example.com/payments/checkout-web/pull/1310).
*WIP'd*
- [PAY-1210](https://jira.example.com/browse/PAY-1210) (In Review): nightly reconciliation report ([ledger#91](https://git.example.com/platform/ledger/pull/91)). Checks pass, no review yet.
```

More before-and-after lines are in [writing lines](references/writing-lines.md).
Use [evaluation](references/evaluation.md) to judge the next five real statuses.

## Where the draft goes

Always into a file, and always in the same place, so the user never has to hunt
for it. The sibling [oneoff](../oneoff/SKILL.md) skill is the procedure for
anything the user pastes themselves, and a status is one of those:

- **With oneoff installed:** take the path from its helper,
  `oneoff.py path --slug standup --ext txt`, write the draft there, and hand it
  over the way step 7 says (a status is shown as well as saved, because the user
  reviews it before posting).
- **Without it:** write `standup-YYYY-MM-DD.md` in the
  [ai-scratch](../ai-scratch/SKILL.md) directory when that skill is installed,
  otherwise in a new folder under the system temporary directory, and use this
  skill's own `copy-command`.

Never write a draft into the current project, the home directory or a notes
folder, and never change the ai-scratch settings from here. The profile may name
a different place.

The draft is a working copy. The record is the history folder, written by `save`:
`history/` in the status home unless `history` in `config.json` points elsewhere,
such as a notes folder.
