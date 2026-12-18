# Configuration

Two local files shape a status. Neither belongs in a repository.

| File | Read by | Written as | Says |
|---|---|---|---|
| `config.json` | The helper script | JSON, every key optional | Headings, link form, limits, where the profile is |
| Profile | The agent | Prose, any Markdown | Who you are, where your work shows up, how you want it worded |

## Status home

The home is `--home DIR`, else `$SLACK_STANDUP_HOME`, else `~/.slack-standup`.
`standup.py init` creates it and copies in the two example files. Whichever
command creates the home (`init`, `note` or `save`) makes it mode 700, and the
files in it mode 600: notes and statuses are yours alone.
`init` never overwrites a file that is already there.

```
~/.slack-standup/
  config.json            settings (optional)
  profile.md             the profile, unless config.json points elsewhere
  inbox.md               notes waiting for the next status
  state.json             banked inspiration for the dice, a campaign in progress, an open poll
  history/               or wherever "history" in config.json points
    2026-01-05.md        each status as posted (the plain one, when it was themed)
    2026-01-05.themed.md the themed version, when there was one
    2026-01-05.inbox.md  the notes that status used
    log.json             per status: when it was saved, items per section, shipped and blocked, theme and roll
    achievements.json    achievements earned, each with its date
```

Commands that change the notes or `state.json` take turns: each holds the status
home while it reads and rewrites, so a note added during a save, or a poll
started beside a campaign, is not lost. A save also holds the history folder;
when that is the status home itself, even through a symlink, the home is held
once.

The reporting window starts from the latest entry in `log.json`. The item counts
are kept so that streaks and achievements are worked out without re-reading old
statuses.

## config.json

A key that is missing keeps its default. An unknown key is an error, so a typo
does not pass silently. A key that starts with `_` is ignored; use one for a comment.

| Key | Default | Meaning |
|---|---|---|
| `sections` | `["Shipped", "WIP'd", "Blocked", "Heads Up"]` | The headings, in the order they must appear. Rename them here. |
| `extra_sections` | `[]` | Headings allowed after the main ones, for example a recurring metric. An extra heading may carry text after a colon. |
| `profile` | `""` | Path to the profile. `~` expands. Empty means `profile.md` in the home. Point it into a notes folder to keep the profile with your notes. |
| `history` | `""` | Folder for posted statuses. `~` expands. Empty means `history/` in the home. Point it into a notes folder to keep your statuses with your notes. |
| `heading_style` | `"bold-mrkdwn"` | `bold-mrkdwn` writes `*Shipped*`, which Slack shows as bold. `bold-markdown` writes `**Shipped**`. `plain` writes `Shipped`. |
| `link_style` | `"markdown"` | `markdown` writes `[text](url)`. `mrkdwn` writes `<url|text>`, for text sent through an API instead of pasted. |
| `max_bullets` | `12` | More top-level items than this is a warning. |
| `max_line_length` | `300` | A line that reads longer than this (links counted by their text) is a warning. |
| `stale_after_workdays` | `2` | A review request older than this many working days is Blocked, not WIP'd. |
| `workdays` | `[1, 2, 3, 4, 5]` | ISO weekday numbers, Monday is 1. Used when there is no saved status yet and to count working days. |
| `banned_phrases` | `[]` | Phrases that fail the check, matched without regard to case. |
| `hints` | `true` | After each draft, list what you can say next ("give it a theme", "note for my status: ..."). Set `false` once you know them. |
| `ticket_pattern` | `"[A-Z][A-Z0-9]+-[0-9]+"` | What a ticket key looks like. Link text of this shape must open that ticket. |

| `times` | `{"show": "when-needed", "zone": "local"}` | Clock times in a status. `show`: `when-needed` (a clock time in a draft is a lint warning) or `always` (no warning). `zone`: `local` (this machine's zone), `UTC`, or an IANA name such as `America/Los_Angeles`; an unknown name is an error. |
| `emoji` | off | Emoji on headings: `mode`, `chance`, `position`, `pick`, `sections`, `pool`. See [emoji, themes and dice](themes.md). |
| `themes` | offered | Themes and the die: `offer`, `nudge_after`, `intensity`, `emoji`, `quiet_words`, `bonus_section`, `advantage_section`, `disabled`, `custom`. See [emoji, themes and dice](themes.md). |

| `occasions` | offered | Holidays, tournaments and countdowns: `apply`, `emoji`, `enabled`, `disabled`, `custom`. See [occasions](occasions.md). |
| `achievements` | on | Streak achievements: `enabled`, `announce`. See [campaigns, polls, streaks and achievements](games.md). |
| `setup_done` | `false` | Whether the [setup interview](setup-interview.md) has been run. Until it has, the hints offer it. |

`standup.py configure --merge FILE` lays a JSON fragment over `config.json`:
objects merge key by key, anything else replaces (a list in a fragment replaces the
stored list, so write the full list), `null` removes a key. The result
is checked first, and a fragment that would break the settings changes nothing.
`standup.py setup` prints a summary of what is set.

Pick `heading_style` and `link_style` by pasting one draft into your chat client
and looking at the result. Clients differ in which Markdown they convert on paste.

## Profile

Write it the way you would brief a new teammate who is going to write your status
for you. [assets/profile.example.md](../assets/profile.example.md) is a starting
point. Useful things to say:

- **Who you are:** your name and your login on each system.
- **Where your work shows up:** the Git host and organizations, the ticket system
  and project, the wiki and space, a notes folder or work log.
- **People:** how to write each teammate's name, and when a mention is welcome.
- **Wording:** phrases you want, phrases you never want, time zone, how terse.
- **Extra sections:** what goes in each one listed under `extra_sections`, and
  where its numbers come from.
- **Other agents:** where the other coding agents you run keep their session logs,
  so the status can pick up work done in sessions this one never saw.
- **Where the draft goes**, if not the ai-scratch directory, and whether you want
  the draft printed in the conversation or only the copy command.

The profile wins over the skill's defaults, except that a status is always built
from evidence, is never posted without your word, and the profile itself stays private.

## Reporting window

`standup.py window` prints `since` and `until` in UTC, because they are for
querying sources. It also prints `times_show`, `times_zone` and `now_local` (the
current time in the `times` zone, to the minute), so a time that must go in the
status can be converted:

- `basis=last-status`: `since` is when the latest status was saved.
- `basis=previous-workday`: nothing is saved yet, so `since` is the start of the
  previous working day.

A status covers what changed between `since` and `until`. After a weekend or time
off the window is simply longer; `workdays_covered` says by how many working days.
