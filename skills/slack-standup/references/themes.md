# Emoji, themes and dice

A status can be dressed up without changing what it says. Three layers, and only
the last two ever move:

| Layer | What it is | Who changes it |
|---|---|---|
| Facts | Links, ticket keys, numbers, dates, names, `code`, who an item waits on | Nobody. Ever. |
| Voice | How the sentences sound | A theme |
| Dressing | Emoji on headings, renamed headings, one closing bullet | Emoji settings, or a theme |

Themes are offered, never applied unasked. Every themed status has a **plain
twin**: the plain one is written and checked first, the themed one is checked
against it, and both are handed over, each with its own copy command.

## Emoji on headings

Off by default. In `config.json`:

```json
"emoji": { "mode": "sometimes", "chance": 30 }
```

- `mode`: `off`, `always`, or `sometimes`. With `sometimes`, `chance` percent of
  statuses get emoji and the rest do not.
- Each heading gets one emoji from that section's list in `sections`, else from
  `pool`. Add your own to either. An entry is a `:shortcode:` or the emoji itself.
- `position` is `before` or `after` the heading. `pick` is `random` or `first`.

The helper makes the draw, so it is fair and repeatable:
`standup.py headings` prints the heading lines to use. The draw is the same all
day, so three previews of one status look alike; `--reroll` draws again. A status
carries emoji on every heading or on none, and only emoji from your lists.

## Rolling for a theme

When the user says "give it a theme" or "roll for it":

1. Write and check the plain status as usual.
2. `standup.py roll PLAIN_FILE` rolls a twenty-sided die and prints the roll, the
   theme and a sentence (`say=`) to repeat to the user. The helper rolls; never
   pick the number yourself.
3. `standup.py theme ID` prints the brief: the voice, how much of it to use, the
   exact heading lines, a closing bullet, and the rules. When the roll printed a
   surge (`surge=` is not `none`), pass it on from here to the end:
   `theme ID --surge SURGE`, and the same `--surge SURGE` on `lint` and `save`.
   The headings and the closing bullet the brief prints then already carry it.
4. Write the themed status to its own file. For a theme done by rule (Pig Latin),
   run `standup.py transform pig-latin PLAIN_FILE` instead of writing it by hand
   (with `--surge SURGE` when the roll printed one). For a custom theme that
   sets `"transform": "pig-latin"`, add `--theme ID` so its own headings and
   emoji are used.
   The transform leaves every capitalised word as written, the first word of a
   sentence included, so it can never rename a person.
5. `standup.py lint THEMED_FILE --theme ID --plain PLAIN_FILE` checks the headings
   and holds the themed status to its plain twin: every item under the same
   section, none missing, and no link, number or `code` lost or added. Heading
   names and emoji are dressing and may differ. An extra section stays exactly
   as the plain status has it. One line may be added, at the end of a section
   (the closing bullet); it may hold anything but a link, and it may open the
   last section when the plain status has nothing there.
6. Hand over both: the themed draft and its copy command, then the plain twin's
   copy command.
7. When it is posted: `standup.py save PLAIN_FILE --themed THEMED_FILE --theme ID --roll N`
   (and `--surge SURGE` when there was one).

### The die

`standup.py theme` lists the table. Built in:

| Roll | Theme |
|---|---|
| 1 | Critical fail: the bureaucrat. The driest status ever filed. |
| 2-3 | Pirate |
| 4-5 | Noir detective |
| 6-7 | Nature documentary |
| 8-9 | Patch notes |
| 10-11 | Captain's log |
| 12-13 | Sports commentator |
| 14-15 | Weather forecast |
| 16 | Telegram |
| 17 | Shakespeare |
| 18 | Pig Latin |
| 19 | Movie trailer |
| 20 | Natural 20: the Dungeon Master narrates |

- **Bonus:** +1 for each item in the first section (Shipped), up to +3.
- **Advantage:** with nothing in the third section (Blocked), roll twice and keep
  the higher.
- **Natural 1 and natural 20** are the number on the die. A bonus never reaches
  them: a modified roll tops out at 19.
- **Inspiration:** a natural 20 banks one. `roll --reroll` spends it.
- **Wild magic surge:** one roll in twenty also carries a small extra: every
  heading emoji is a duck, the status ends with a fortune, or the roll is
  announced in the closing bullet.

### How much

`themes.intensity`, or `theme ID --intensity`:

| Level | What changes |
|---|---|
| `pinch` (default) | Headings and one closing bullet. Every other line is the plain line. |
| `seasoned` | Also one short flourish per item, at the start or end of the line. |
| `full` | Every line in the voice. The facts are still all there and still literal. |

### Rules in every theme

- Every link, ticket key, number, date, time, name and `code` from the plain
  status appears unchanged, and link text is never altered.
- An item keeps its numbers in the order the plain item has them. The check
  holds each number to its place, so a reworded item may not swap two values.
- A Blocked item still says in plain words who or what it waits on and since when.
- People are not characters: a teammate's name is never changed or given a role.
- Extra sections stay plain.
- Same items in the same sections. The one addition allowed is a closing bullet.
- Kind, and readable by someone reading in their second language. When a theme is
  hard to read (Pig Latin, `full`), suggest posting the plain twin as a reply.

### Quiet days

`roll` refuses when the status mentions one of `themes.quiet_words` (incident,
outage, postmortem and the like) and says why. Do not offer a theme that day.
`--force` is for when the user insists.

### The nudge

`standup.py window` prints `statuses_since_theme` and `nudge`. When `nudge=yes`
(the last `themes.nudge_after` statuses were all plain), add one line to the notes
under the draft: no themed one in a while, say "roll for it". Never ask it as a
question that holds up the draft, and never when `themes.offer` is `never`.

### More than one day

A theme can run for a week as a campaign, and the team can choose one by poll.
Both are in [campaigns, polls, streaks and achievements](games.md).

## Your own themes

Add them under `themes.custom` in `config.json`:

```json
"themes": {
  "custom": [
    {
      "id": "space-opera",
      "name": "Space opera",
      "rolls": [4, 5],
      "voice": "Grand and operatic. Merged work is a victory for the fleet.",
      "headings": ["Victories", "Campaigns", "Sieges", "Dispatches"],
      "emoji": [":ringed_planet:", ":rocket:"],
      "closers": ["Onward."]
    }
  ],
  "disabled": ["pig-latin"]
}
```

- `rolls` claims faces of the die; the theme that had them loses them. Leave it
  out, or set it to `null`, for a theme that is only used by name.
- `headings` renames the four default sections, in order. It is ignored when you
  have a different number of sections.
- A disabled theme empties every face it claims, including faces it would have
  taken from another theme; a roll that lands there takes the next face up. A
  custom theme listed after it can claim those faces again.
- A custom theme with a built-in id replaces that theme.
