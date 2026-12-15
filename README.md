# AI Skills

Skills I use every day with coding agents, packaged so you can use them too.

A skill is a folder of plain-language instructions, sometimes with a small
script beside it, that teaches an agent such as Claude Code or Codex to do one
job well. Each one here stands alone: take one, take all of them, or read one to
see how it is put together and write your own.

## The skills

| | Skill | What it does |
|:-:|---|---|
| <img src="skills/ai-scratch/assets/icon.svg" width="48" height="48" alt=""> | [**ai-scratch**](skills/ai-scratch/) | Gives agents one place for work that belongs to no project: review clones, generated files, and a Git worktree per task, managed by its `wt.sh` helper (`start`, `list`, `finish`, `check`). Cleans up only after you confirm. |
| <img src="skills/oneoff/assets/icon.svg" width="48" height="48" alt=""> | [**oneoff**](skills/oneoff/) | Drafts anything you will paste yourself (a chat message, an email, a pull request description) into a file in the scratch directory, and hands back one command that copies it. It never sends anything and never touches your clipboard. |
| <img src="skills/slack-standup/assets/icon.svg" width="48" height="48" alt=""> | [**slack-standup**](skills/slack-standup/) | Drafts your daily standup status from evidence (pull requests, tickets, pages, notes) in four sections: Shipped, WIP'd, Blocked and Heads Up, with every reference a named link. It never posts it. |
| <img src="skills/recon/assets/icon.svg" width="48" height="48" alt=""> | [**recon**](skills/recon/) | Captures a public website as a research pack, from a one-page summary to a snapshot you can replay in Docker. |
| <img src="skills/pr-review/assets/icon.svg" width="48" height="48" alt=""> | [**pr-review**](skills/pr-review/) | Reviews a pull request through GitHub's review tool, each comment on its line. Reviewing as you, it leaves the review pending for you to edit and submit. As an automated gate, it submits it. |
| <img src="skills/tracker/assets/icon.svg" width="48" height="48" alt=""> | [**tracker**](skills/tracker/) | Keeps a project's status as one offline HTML mind map, rebuilt from evidence and delivered as a pull request. |
| <img src="skills/project-workflow/assets/icon.svg" width="48" height="48" alt=""> | [**project-workflow**](skills/project-workflow/) | Runs a project as numbered assignments: what was asked, what was done, what an independent review found, and what carries forward. |
| <img src="skills/inspect-opendesign/assets/icon.svg" width="48" height="48" alt=""> | [**inspect-opendesign**](skills/inspect-opendesign/) | Lets an agent outside Open Design list its projects and runs and fetch existing handoff and checkpoint archives. |
| <img src="skills/package-design-checkpoint/assets/icon.svg" width="48" height="48" alt=""> | [**package-design-checkpoint**](skills/package-design-checkpoint/) | Freezes design work in progress as a versioned ZIP with an offline guide, for review or to pick up later. |
| <img src="skills/package-design-handoff/assets/icon.svg" width="48" height="48" alt=""> | [**package-design-handoff**](skills/package-design-handoff/) | Delivers accepted design work as a versioned ZIP with sources, a manifest, checksums and provenance. |

Each skill's own README has the details: what it needs, how to run it, and where
its limits are.

Three pairs are designed to work together:

- **ai-scratch** and **oneoff**: one decides where an agent's loose work lives,
  the other puts every draft there. **slack-standup** hands its draft over the
  same way.
- **tracker** and **project-workflow** share a project's notes folder: one shows
  where the project stands, the other manages the work that moves it.
- **package-design-checkpoint** and **package-design-handoff** split design
  delivery into "still in progress" and "accepted and final".

## Try one

Clone the repository, then link the skills you want into your agent's skills
folder. For Claude Code:

```bash
git clone https://github.com/JonathanPorta/ai-skills.git "$HOME/src/ai-skills"
mkdir -p "$HOME/.claude/skills"
ln -s "$HOME/src/ai-skills/skills/recon" "$HOME/.claude/skills/recon"
```

Then ask for what you want in plain words, for example "capture example.com as
a research pack". No slash command is needed: the agent picks the skill up from
its description.

To link every skill at once:

```bash
mkdir -p "$HOME/.claude/skills"
for skill in "$HOME/src/ai-skills"/skills/*/; do
  ln -s "${skill%/}" "$HOME/.claude/skills/"
done
```

For Codex the folder is `~/.agents/skills`, so the same two steps are:

```bash
mkdir -p "$HOME/.agents/skills"
for skill in "$HOME/src/ai-skills"/skills/*/; do
  ln -s "${skill%/}" "$HOME/.agents/skills/"
done
```

A link keeps your agent on the checkout you reviewed, and `git pull` updates
every linked skill. Other harnesses that read the Agent Skills layout use their
own skills folder.

### Open Design

Skills with an `open-design.json` also import as Open Design plugins. Open
**Plugins → Import plugin → From GitHub** and give the skill's folder, for
example:

```text
github:JonathanPorta/ai-skills@main/skills/package-design-checkpoint
github:JonathanPorta/ai-skills@main/skills/package-design-handoff
```

The import shows up under **Plugins**, and you apply it from the project's
**+ → Plugins** picker. Open Design copies the files at import time and does not
follow `main`, so import again to update. The
[handoff guide](skills/package-design-handoff/README.md#install-and-run-as-an-open-design-plugin)
covers applying, refreshing and pinning a plugin in full.

## Where each one has been tested

| Skill | Open Design | OpenAI ChatGPT / Codex | Other Agent Skills harnesses |
|---|---|---|---|
| `ai-scratch` | Format-compatible; not yet verified | Format-compatible; not yet verified | Verified with Claude Code |
| `oneoff` | Format-compatible; not yet verified | Format-compatible; local helper tests only | Format-compatible; not yet verified |
| `slack-standup` | Format-compatible; not yet verified | Format-compatible; local helper tests only | Format-compatible; not yet verified |
| `recon` | Format-compatible; not yet verified | Format-compatible; not yet verified | Verified with Claude Code (`gist` tier) |
| `pr-review` | Format-compatible; not yet verified | Format-compatible; local helper tests only | Colleague mode verified with Claude Code |
| `tracker` | Format-compatible; not yet verified | Format-compatible; not yet verified | Verified with Claude Code |
| `project-workflow` | Format-compatible; not yet verified | Format-compatible; local helper tests only | Format-compatible; not yet verified |
| `inspect-opendesign` | API 0.25.0 source-checked; local HTTP fixtures tested | Format-compatible; live desktop use not yet verified | Format-compatible; not yet verified |
| `package-design-checkpoint` | First-class GitHub plugin; 0.2.0 desktop update check pending | Format-compatible; helper tested, direct harness not yet verified | Format-compatible; not yet verified |
| `package-design-handoff` | First-class GitHub plugin; 0.2.0 desktop update check pending | Helper tested; 0.2.0 direct harness check pending | Format-compatible; not yet verified |

The labels are conservative:

- **Contract-tested:** the repository pins the harness at an exact revision and
  exercises its real discovery, loading and staging.
- **Verified:** the skill and its scripts have been tested with the named
  harness.
- **Format-compatible:** the folder follows the Agent Skills layout but has not
  been through an end-to-end test with that harness here.

## Before you install

A skill can tell an agent to run the code bundled with it. Read `SKILL.md`,
`open-design.json` and every script before you install a revision you have not
reviewed. The checks in this repository prove structure and tested behavior;
they do not replace reading the source.

## Contributing

### What is in a skill folder

Every folder under `skills/` can be installed on its own, and its name matches
the name in its `SKILL.md` and `open-design.json`.

| File | What it is for |
|---|---|
| `SKILL.md` | The instructions an agent reads, and the description it uses to decide when the skill applies. |
| `README.md` | The page for people: purpose, requirements, installation, use, limits. |
| `open-design.json` | Lets the folder import as an Open Design plugin. It points at the same `SKILL.md`. |
| `agents/openai.yaml` | Display name, prompt and icon for OpenAI harnesses. It does not change behavior. |
| `assets/icon.svg` | The skill's icon. |
| `scripts/`, `references/`, `assets/` | Helpers, longer documents and templates, only where the skill needs them. |

There is no manifest for the collection as a whole: each skill carries what its
consumers need, and Git records the history. The helpers use only Python's
standard library or bash with standard system tools. `recon` fetches pages with
its bundled `scripts/crawl.py` (standard library only) and also uses `curl`,
`dig` and `whois`.

### Add a skill

1. Create `skills/<skill-name>/` with a lowercase kebab-case name.
2. Write `SKILL.md` as short imperative instructions, with a matching `name` and
   a description that says exactly when to use it.
3. Write a README covering purpose, requirements, installation, use, updates and
   limits, with the icon at the top.
4. Add `open-design.json` with the same name, a SemVer version, and the
   plugin-local binding to `./SKILL.md`.
5. Add an icon, and only the `scripts/`, `references/`, `assets/` and `agents/`
   files the skill needs. A skill folder must work when copied on its own.
6. Add tests for anything executable, and add the skill to the two tables above.
7. Run `make check`.

### Validation

```bash
make help
make test
make check
```

`make test` runs the behavioral and security tests. `make check` also validates
the Agent Skills and OpenAI metadata, each Open Design sidecar's identity and
local paths, resource references, hidden Unicode, JSON, Python syntax, naming and
each skill's documentation. It needs GNU Make and Python 3.10 or newer, and no
third-party Python packages.

CI runs on `ubuntu-slim` only: Python 3.10 with a real Bash 3.2 interpreter, and
Python 3.14 with the system shell. The shell check builds a checksum-pinned GNU
Bash 3.2.57 from source, so it needs no macOS or Apple SDK. To reproduce it on
Linux (GCC, Make and Bison required):

```bash
make setup-bash32 BASH32_DIR="$HOME/.cache/ai-skills/bash32"
PATH="$HOME/.cache/ai-skills/bash32/bin:$PATH" make check
```

Feature branches are validated on `pull_request`; only `main` also runs on
`push`, so a pull request commit is not checked twice. Both jobs time out at 15
minutes, the slim runner's limit. Native platform coverage, if it is added, must
use ProofGlass, not a hosted native runner.

The Open Design plugin contract test is separate, because it checks out and
installs the exact pinned upstream runtime:

```bash
make integration-open-design OPEN_DESIGN_REPO=/path/to/pinned/open-design
```
