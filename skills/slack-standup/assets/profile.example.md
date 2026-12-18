# Standup profile

This is an example. Replace everything below with your own facts and preferences.
The agent reads this file before it writes a status, and what you say here wins over
the skill's defaults.

## Who I am

- Name: Ada Example. Git host login `aexample`, tracker login `ada.example`.
- Team: Payments Platform. The status goes in the `#payments-standup` thread each weekday.

## Where my work shows up

- Git host: `https://git.example.com`, organizations `platform` and `payments`. Look at pull
  requests I opened, merged, reviewed, or am asked to review.
- Tickets: Jira at `https://jira.example.com`, project `PAY`. Look at tickets assigned to me
  that changed, and tickets I created.
- Wiki: Confluence at `https://wiki.example.com`, space `PAY`. Pages I created or edited count.
- Notes: `~/notes/work/`. The daily log there says what I spent time on when nothing was merged.

## Other agents

I also run other coding agents. Check what they did inside the window:

- `~/.example-agent/sessions/`, one file per session.
- `~/.other-agent/logs/`, one log per day.

## People

Write first names. Use `@name` only for someone I am asking to do something.

| Person | Write as | Login |
|---|---|---|
| Grace Example | Grace | `gexample` |
| Linus Example | Linus | `lexample` |

## Wording

- Short plain sentences. No "successfully", no "leveraged".
- No clock times unless the time itself matters; then plain words in my local time ("after 4pm").
- Never write that something is "ready to merge"; say what it is waiting for.

## Extra sections

None. To add one, list its heading in `extra_sections` in `config.json` and describe here
what goes in it and where the numbers come from.

## Where the draft goes

The oneoff skill's way: a file in the AI scratch directory. Show me the raw draft and the copy command. I run the command and post it myself.
