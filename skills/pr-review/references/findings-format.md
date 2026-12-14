# Findings format

One JSON file per review. The helper reads it, checks it and turns it into the
review.

```json
{
  "summary": "Clean role, and it follows the existing service roles. Two things before this merges.",
  "findings": [
    {
      "path": "roles/indexer/tasks/main.yml",
      "line": 102,
      "comment": "This enables the unit whatever the service state is, so a reboot starts it on every host. `enabled` should follow the state."
    },
    {
      "path": "playbooks/oneshot/deploy_indexer/playbook.yml",
      "line": 2,
      "severity": "question",
      "comment": "Do we want deploys in a oneshot? Every other service deploys through its service playbook."
    }
  ],
  "notes": ["Did not run the playbook."]
}
```

## Keys

| Key | In | Meaning |
|---|---|---|
| `summary` | document | The review's body: what you think of the change, in a few sentences. |
| `findings` | document | The comments, in the order you want them read. |
| `notes` | document | What you did not check. Gate mode prints them under "Not checked"; in colleague mode tell the user in the conversation. |
| `path` | finding | The file, as the diff names it. |
| `line` | finding | The line the comment sits on. With `side` `RIGHT` (the default) it is a line of the new file; with `LEFT`, of the old one, for a comment on a removed line. |
| `start_line` | finding | The first line of a range that ends at `line`. |
| `comment` | finding | The text. Markdown. Required. |
| `severity` | finding | `blocking`, `important` (default), `question` or `nit`. Shown in gate mode. In colleague mode it only helps you order the comments. |
| `id`, `title` | finding | Gate mode: the finding's name (`F1` and so on when left out) and a short title. |
| `evidence`, `required`, `proof` | finding | Gate mode: what you saw, the outcome that closes the finding, and how it will be shown closed. |

An unknown key is an error, so a typo does not pass silently.

## Where a finding lands

`review.py check FINDINGS --diff DIFF_FILE` prints one line per finding:

```
F1	inline	roles/indexer/tasks/main.yml:102
F2	summary	roles/indexer/defaults/main.yml is not in the diff
```

A finding lands in the summary when it has no line, when its file is not in the
diff, or when its line is outside the diff's hunks. The helper moves it there
with the file and line written out, so the review is never rejected for it.
`review.py lines DIFF_FILE [--path FILE]` prints the lines that can carry a
comment. `check --strict` exits 1 unless everything is inline.
