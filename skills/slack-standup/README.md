# <img src="assets/icon.svg" width="40" height="40" align="absmiddle" alt=""> Slack standup

Draft the daily standup status a person posts in their team's chat thread, from
evidence: what shipped, what is in progress, what is blocked, and what the team
should know. Every pull request, ticket and wiki page is a named Markdown link.

```
*Shipped*
- [PAY-1203](https://jira.example.com/browse/PAY-1203) (Done): refunds retry once on a gateway timeout ([billing-api#412](https://git.example.com/platform/billing-api/pull/412)). Merged 14:20 UTC, live in staging.
*WIP'd*
- [PAY-1210](https://jira.example.com/browse/PAY-1210) (In Review): nightly reconciliation report ([ledger#91](https://git.example.com/platform/ledger/pull/91)). Checks pass, no review yet.
*Blocked*
- [PAY-1188](https://jira.example.com/browse/PAY-1188) (In Progress): sandbox credentials for the new gateway. Waiting on the vendor since Tue 01-06, 3 working days.
*Heads Up*
- Out Friday 01-09.
- Lasagna count this week: 2.
- GTA 6 playthrough: 12%. No spoilers.
```

No command is needed: ask in plain words ("need my Slack status") as often as you
like. Each run is a preview from fresh evidence, and nothing is filed until you
say it is posted.

Say "give it a theme" and a twenty-sided die picks a voice (pirate, noir, patch
notes, a Dungeon Master on a natural 20) for the same status, with every link and
number untouched and the plain version handed over beside it. Emoji on headings
can be off, on, or on some percentage of the time. See
[emoji, themes and dice](references/themes.md).

While a holiday, a tournament or a release countdown is on, a status can be a
little festive: emoji on the headings, one nod, a countdown line. A handful of
occasions are built in and you add your own. "Set me up" starts a short interview
about what you and your team follow, and writes your settings from the answers.
See [occasions](references/occasions.md) and the
[setup interview](references/setup-interview.md).

A theme can run all week as a campaign, or the team can pick it with a reaction.
Each filed status also counts toward streaks (days in a row, statuses in a row
with something shipped) and a few achievements, worked out from your history and
shown when you ask. See
[campaigns, polls, streaks and achievements](references/games.md).

Read [SKILL.md](SKILL.md) for the agent procedure, [configuration](references/configuration.md)
for the local files, [writing lines](references/writing-lines.md) for examples, and
[evaluation](references/evaluation.md) for judging real statuses.

## What is yours and what is shared

The skill is generic. Everything about you stays on your machine:

- **Profile:** a prose file of your own instructions: your logins, the hosts and
  projects to read, how to write teammates' names, wording you want or ban, any
  extra section. It lives in `~/.slack-standup/profile.md`, or anywhere
  `config.json` points, such as your notes folder.
- **Settings:** `~/.slack-standup/config.json` renames the headings, picks the
  heading and link form, and sets limits.
- **History and notes:** each posted status and the notes waiting for the next one.
  History lives in `~/.slack-standup/history/`, or in any folder `config.json` names.

The profile can also list where your other coding agents keep their session logs,
so a status picks up work done in sessions the current one never saw.

## Components

- `scripts/standup.py`: local helper, Python 3.10 or newer, standard library only.
  It never contacts a remote system and never posts.
  - `init` creates the status home from the examples, keeping existing files.
  - `profile` prints where the profile is.
  - `window` prints the reporting window since the last saved status.
  - `note` and `inbox` keep and list notes for the next status.
  - `headings` prints the heading lines for a status, with emoji when the settings and the draw say so.
  - `roll`, `theme` and `transform` roll for a theme, print its brief, and apply a theme done by rule.
  - `campaign` holds one theme for a run of working days; `poll` and `roll --pick` let the team choose one.
  - `streaks` prints streaks and achievements, worked out from the history.
  - `hints` prints what you can say next, so the features are discoverable.
  - `occasions` prints what is on today; `setup` and `configure --merge` support the setup interview.
  - `lint` checks a draft: section order, bullets, link form and link text; with `--theme` and `--plain`,
    that a themed draft kept every fact of its plain twin.
  - `copy-command` prints the one command that copies a draft to the clipboard. It never runs it.
  - `save` files a posted status together with the notes it used (`--notes`), and leaves the other notes
    waiting. `last` prints the latest.
- `assets/`: icon, example settings, example profile, a complete example status, and the built-in theme, occasion and achievement packs.
- `references/`: configuration, line-writing examples, emoji and themes, occasions, campaigns and streaks, the setup interview, and the evaluation checklist.

A draft always goes to a file. With the sibling [oneoff](../oneoff/) skill
installed it is written and handed over that skill's way, in the AI scratch
directory that [ai-scratch](../ai-scratch/) records; without it, in that directory
or a new temporary folder. The agent hands back the copy command and never touches
the clipboard or posts.

## Validation

Run `make check` from the repository root. The tests cover the reporting window
across weekends and time off, notes, history, refusal to overwrite, every lint
rule (headings, order, empty sections, bullets, bare URLs, link text for pull
requests, merge requests, issues and tickets, banned phrases, limits), renamed and
extra sections, both link forms, emoji settings and their draw, the die (bonus,
advantage, the two special faces, inspiration, surges, quiet days), every built-in
theme, the plain-twin check in both directions, the Pig Latin transform and the
names it must not touch, a save that fails part-way leaving the earlier record intact, a history folder elsewhere,
occasion windows (fixed dates, nth weekdays, spans, countdowns, overlapping occurrences, days that never happen), festive headings,
the settings merge (a bad fragment changes nothing),
campaigns across a weekend and from a day off, the team poll on a serious day,
streaks that survive a renamed section, notes and state written at the same moment, achievements earned once and announced as configured,
and that the shipped examples pass their own check.
They verify form. Whether a status is true is judged against its sources.
