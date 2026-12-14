# Occasions

An occasion is something happening that a lot of people know about, or that the
user cares about and wants the team to notice: a holiday, a tournament, a release
day. While one is on, a status can be a little festive. It is separate from
rolling for a theme, and lighter: emoji on the headings, at most one line with a
nod to the occasion, and a countdown under Heads Up when the occasion has one.

`standup.py occasions` prints what is on today. `occasions --all` lists every
known occasion and whether it is switched on.

## What "festive" changes

| Part | Change |
|---|---|
| Headings | One emoji each, from the occasion's list (`headings --occasion ID`) |
| One line | A single nod in the spirit of the occasion's `flavor`, on an item that can carry it. Never on a Blocked item. |
| Heads Up | The countdown line, exactly as `occasions` prints it (`countdown=`), when there is one |
| Everything else | Nothing. Same items, same links, same numbers |

A festive status has a plain twin, like a themed one. Check it with
`lint FESTIVE_FILE --occasion ID --plain PLAIN_FILE`, hand over both, and file it
with `save PLAIN_FILE --themed FESTIVE_FILE --occasion ID`. A theme and an
occasion can be combined: pass both `--theme` and `--occasion`.

## When to do it

`occasions.apply` in `config.json`:

| Value | Meaning |
|---|---|
| `offer` (default) | Say in the notes under the draft that the occasion is on. Make it festive only when the user asks ("make it festive"). |
| `auto` | Make the festive version without being asked, and still hand over the plain twin. |
| `off` | No occasions at all. |

An occasion can name a `theme`. Talk Like a Pirate Day names the pirate theme:
suggest that theme instead of a roll that day.

Not on a serious day. If the status mentions an incident or an outage (the same
`themes.quiet_words` that stop a roll), leave the occasion out.

## Built in

These are worked out by rule, so they never go stale.

| Occasion | When | On by default |
|---|---|---|
| New Year | January 1, from the day before to two days after | yes |
| Valentine's Day | February 14 | no |
| Pi Day | March 14 | yes |
| April Fools' Day | April 1 (the joke is a completely plain status) | yes |
| Star Wars Day | May 4 | yes |
| Talk Like a Pirate Day | September 19 | yes |
| Halloween | October 31, from a week before, with a countdown | yes |
| Thanksgiving (US) | Fourth Thursday of November, from three days before | no |
| Winter holidays | December 25, from a week before | no |
| Friday the 13th | Any Friday that is the 13th | yes |

National and religious holidays are opt-in, because a team rarely shares all of
them. Turn one on with `occasions.enabled`, turn any off with `occasions.disabled`:

```json
"occasions": { "enabled": ["winter-holidays"], "disabled": ["valentines-day", "pi-day"] }
```

## Your own

Anything with a date that moves belongs to you: a tournament, a release, a
festival on a lunar calendar, your team's own traditions. Add it under
`occasions.custom`:

```json
"occasions": {
  "custom": [
    {
      "id": "world-cup",
      "name": "World Cup",
      "when": {"from": "2027-06-24", "to": "2027-07-25"},
      "lead_days": 3,
      "countdown": true,
      "emoji": [":soccer:", ":trophy:"],
      "flavor": "One line may borrow from football: a late winner, extra time, back of the net."
    },
    {
      "id": "game-launch",
      "name": "Game launch",
      "when": {"date": "2027-03-02"},
      "lead_days": 14,
      "countdown": true
    }
  ]
}
```

`when` takes one of five forms:

| Form | Example | For |
|---|---|---|
| A day every year | `{"month": 10, "day": 31}` | Fixed dates |
| The nth weekday of a month | `{"nth_weekday": {"month": 11, "weekday": 4, "n": 4}}` | "Fourth Thursday". Weekdays are 1 (Monday) to 7; `n` of -1 is the last one |
| A weekday falling on a day | `{"weekday_day": {"weekday": 5, "day": 13}}` | Friday the 13th |
| One date | `{"date": "2027-03-02"}` | A release, a launch |
| A span | `{"from": "2027-06-24", "to": "2027-07-25"}` | A tournament, a season |

`lead_days` and `after_days` widen the window before and after. When two occurrences are both near (one just past, the next coming up), the one coming up is reported. `countdown`
prints "12 days to go" before the day, and "day 2 of 32" during a span.

Never guess a date. Look it up, show it to the user, and write it only when they
confirm. A wrong date makes the status wrong in front of their team.

## Kept kind

- One nod per status. A festive status is still a status.
- Nothing about what anyone believes, eats, drinks or votes for.
- Nothing that needs explaining to a reader who does not celebrate it.
- A teammate's name is never part of the joke.
