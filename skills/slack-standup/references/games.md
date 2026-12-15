# Campaigns, polls, streaks and achievements

Four small games on top of [themes](themes.md). All of them are optional, and the
rule under every one is the same: the plain status is written and checked first,
and its facts never change.

| Game | The user says | Helper |
|---|---|---|
| Campaign | "start a pirate campaign", "noir all week", "end the campaign" | `campaign` |
| Team poll | "let the team pick", then later "the team picked 2" | `poll`, `roll --pick N` |
| Streaks | "streaks", "how is my streak" | `streaks` |
| Achievements | Nothing: they are worked out when a status is filed | `save`, `streaks` |

## Campaign

One theme for a run of working days, so the status tells a small story across a
week instead of a new voice every day.

- **Start:** `standup.py campaign start THEME [--days N]`. It starts today and
  lasts `N` working days (2 to 20, 5 unless told otherwise). Started on a day
  off, it waits: the command prints `campaign=none` and `starts=` with the next
  working day, which is day 1. A status written before then is not part of it.
- **While it is on,** `window` prints `campaign=day 2 of 5 (pirate)`. Starting
  the campaign was the user asking ahead: write the themed twin each day without
  being asked again. Still run `standup.py roll PLAIN_FILE` first; it answers
  with the campaign's theme instead of rolling, and its `say=` line reads
  "Campaign week, day 2 of 5: Pirate."
- **Carry the story.** Read yesterday's themed status in the history folder
  (`YYYY-MM-DD.themed.md`) and let the closing bullet follow on from it. The
  items themselves still come from today's evidence only.
- **A quiet day wins.** `roll` still declines when the status mentions an
  incident or an outage. Hand over the plain status alone that day; the
  campaign carries on the next day.
- **Rolling anyway:** `roll --ignore-campaign` rolls the die for one day.
  Spending inspiration (`--reroll`) does too.
- **End:** `standup.py campaign end`, or let it run out. A day with no status
  still counts as a day of the campaign.

`standup.py campaign` on its own prints where things stand, or `campaign=none`.

## Team poll

The team chooses the next theme with a reaction.

1. "Let the team pick": `standup.py poll [--options N]` picks `N` themes (2 to 5,
   3 unless told otherwise) from the ones on the die and prints:

   ```
   options=nature,pirate,captains-log
   line=Pick the theme of my next status with a reaction: :one: Nature documentary  :two: Pirate  :three: Captain's log
   ```

   Add the `line=` text as the last bullet under Heads Up in today's status. The
   user asked for it, so it is theirs.
2. Next time, the user says which number won ("the team picked 2"). Write and
   check the plain status first, then `standup.py roll PLAIN_FILE --pick 2` names
   that theme and closes the poll. From there it is an ordinary themed status
   with its plain twin. The draft is required: on a status that mentions an
   incident or an outage the command answers `quiet=yes`, picks nothing and
   leaves the poll open for the next status.

A poll stays open until one option is picked or a new poll replaces it. Count the
reactions yourself only when this session has a tool that reads the thread and
the user asked you to; otherwise the user tells you. A pick is refused, and
changes nothing, if the poll it read was replaced or picked in the meantime,
even when the new poll has the same options. Each poll gets its own id in
`state.json`.

## Streaks

`standup.py streaks` prints, from the history log:

| Line | Counts |
|---|---|
| `statuses` | Statuses filed |
| `posting_streak`, `posting_best` | Working days in a row with a status. Days off do not break it. It is alive while the latest status is from today or the working day before. |
| `shipping_streak`, `shipping_best` | Statuses in a row with at least one item in the first section |
| `unblocked_streak`, `unblocked_best` | Statuses in a row with nothing in the third section |
| `themed`, `festive` | Statuses filed with a theme, and with an occasion |

The sections counted follow `themes.bonus_section` and `themes.advantage_section`
when those are set, the same as the die. Each status records what it shipped and
what blocked it when it is saved, so renaming a heading later does not change a
streak already counted.

Streaks are for fun and they never steer the status:

- An item is not moved to Shipped, and a blocker is not left out or reworded, to
  keep a streak. The status is written before anyone looks at a streak.
- Do not suggest posting a status to keep a streak alive, and do not warn that
  one is about to end.
- Show streaks when the user asks. They go into the status itself only when the
  user says so, as a Heads Up line in their words.

## Achievements

When a status is filed, `save` works out what the history now adds up to and
prints one line for each achievement earned for the first time:

```
achievement=Full week: A status on five working days in a row.
```

Pass it on to the user in one line after filing. Each is recorded with its date
in `achievements.json` in the history folder and is never taken away, even when
the streak that earned it ends.

| Achievement | Earned by |
|---|---|
| First of many, Regular, Fixture, Institution | 1, 10, 50 and 100 statuses filed |
| Full week, Full month | A status on 5 and on 20 working days in a row |
| On a roll, Unstoppable | 5 and 10 statuses in a row with something shipped |
| Clear road | 5 statuses in a row with nothing blocked |
| Big day | 5 or more things shipped in one status |
| Natural 20 | A filed status whose theme came from a natural 20 |
| Survivor | A filed status whose theme came from a natural 1 |
| In character | 5 themed statuses |
| Collector | A filed status in every built-in theme |
| Life of the party | 3 festive statuses |

The two dice achievements need the roll on record: pass `--roll N`, the die's
natural number, when saving a themed status.

`standup.py streaks` lists what is earned, with the date, and how far along the
rest are.

### Settings

```json
"achievements": {
  "enabled": true,
  "announce": "heads-up"
}
```

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` | `false` stops achievements being worked out or shown. Streaks still print. |
| `announce` | `"notes"` | `notes`: `save` prints the line and you tell the user. `heads-up`: the line is also kept as a note for the next status, where the user can keep or drop it. `off`: recorded without a word; `streaks` still lists them. |
