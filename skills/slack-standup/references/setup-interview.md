# Setup interview

A short conversation, once, so that a status can reflect the person who posts it.
`standup.py hints` offers it ("set me up") until it has been done. Run it when the
user asks, never in the middle of a status they are trying to post.

Start with `standup.py setup`: it prints what is already set, which occasions are
on and off, and where the profile and history live. Tell the user what you found
in two or three lines, then ask. One question at a time. Skip any they wave off.

## The questions

1. **Sports and teams.** "Do you or your team follow any sport or tournament?"
   Each answer can become an occasion with real dates (a tournament, a season, a
   final), and makes the sports commentator theme a better fit.
2. **Games, shows, releases.** "Is there a game, a show or a release you are
   counting down to, or playing right now?" A release becomes a countdown. Something
   they are playing can be a standing Heads Up item they update themselves.
3. **Holidays your team shares.** "Which holidays does your whole team mark, and
   are there any I should leave alone?" Offer the built-in opt-in ones by name, and
   ask about the ones that are not built in because their dates move. Teams spread
   across countries rarely share one calendar: ask, do not assume.
4. **How silly.** "On a scale of 1 to 5, how silly should a themed status get?"
   Map it to settings:

   | Answer | `themes.intensity` | `emoji` | `themes.nudge_after` |
   |---|---|---|---|
   | 1 | `pinch` | `off` | 10 |
   | 2 | `pinch` | `sometimes`, chance 20 | 7 |
   | 3 | `seasoned` | `sometimes`, chance 35 | 5 |
   | 4 | `seasoned` | `sometimes`, chance 60 | 3 |
   | 5 | `full` | `always` | 2 |

5. **Off limits.** "Anything I should never joke about, or a theme you would not
   want?" Add words to `themes.quiet_words` and theme ids to `themes.disabled`.
   Write the whole list, not only the new entries (see "Writing it down").
6. **Who reads it.** "Does anyone in the thread read English as a second language?"
   If yes, keep `intensity` at `seasoned` or below and note in the profile to
   suggest posting the plain twin as a reply for heavy themes.
7. **Where history lives.** "Keep your past statuses in the status home, or in a
   notes folder?" Set `history` only if they name a folder.

## Writing it down

- **Dates:** for every tournament, release or holiday, look the date up, show it,
  and write it only after the user confirms. Say where you found it.
- **Settings:** put what you learned in one JSON fragment and merge it with
  `standup.py configure --merge FILE`. It checks the result first and changes
  nothing if the fragment is wrong. Include `"setup_done": true`.
- **Lists are replaced, not extended.** A list in a fragment replaces the stored
  list. Read `config.json` in the status home first, and for every list you
  touch write the full list: the entries already there plus the new ones. Two
  cases matter. `occasions.enabled`, `occasions.disabled` and `occasions.custom`:
  copy the existing opt-ins (for example `thanksgiving-us`) and every custom
  occasion, then add yours. `themes.quiet_words`: if the file has no such key the
  defaults apply (`incident`, `outage`, `sev1`, `sev2`, `postmortem`,
  `rollback`), so write those as well as the new words. The same goes for
  `themes.disabled` and `themes.custom`. Objects do merge key by key, so leave
  out any key you are not changing.
- **Prose:** interests that are not dates (a team they support, a running joke)
  go in the profile under a heading such as "Interests", in the user's words, so
  a later status can make one honest reference. Ask before you write to the profile.
- **Read it back:** finish with `standup.py setup` and `standup.py occasions --all`,
  and tell the user in a few lines what is now on.

A fragment for someone who answered "football, a game launch in March, we all do
the winter holidays, about a 3":

```json
{
  "setup_done": true,
  "emoji": {"mode": "sometimes", "chance": 35},
  "themes": {"intensity": "seasoned", "nudge_after": 5},
  "occasions": {
    "enabled": ["winter-holidays"],
    "custom": [
      {"id": "game-launch", "name": "Game launch", "when": {"date": "2027-03-02"}, "lead_days": 14, "countdown": true}
    ]
  }
}
```

The interview can be run again at any time. A new answer replaces the old
setting and leaves other keys alone. The fragment above would replace an existing
`occasions.enabled` and `occasions.custom`, so on a repeat run include the
entries already stored along with the new ones.
