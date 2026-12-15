# <img src="assets/icon.svg" width="40" height="40" align="absmiddle" alt=""> PR review

Review a pull request and deliver the review through GitHub's own review tool,
with each comment on the line it is about, instead of one long comment at the
bottom of the pull request.

It works in two modes, because a review written for a teammate and a review
written for an agent are different things:

| | Colleague mode | Gate mode |
|---|---|---|
| You ask | "Review this pull request" (someone else's) | "AI review of my pull request", or a review queue does |
| Written for | A person, in your voice | The agent that will fix the findings |
| Ends as | A **pending** review that only you can see | A submitted review |
| Who sends it | You: read it, edit it, pick Approve or Request changes, submit | The agent |

In colleague mode nothing is sent under your name until you send it. You open
the pull request and the comments are already sitting on their lines, waiting.

Read [SKILL.md](SKILL.md) for the agent procedure,
[reading a change](references/reading-a-change.md) for how a change is read,
[the findings format](references/findings-format.md) for what the agent writes,
and [GitHub's review rules](references/github-reviews.md) for what GitHub
allows.

## Requirements

- Python 3.10 or newer. The helper uses the standard library only.
- The [GitHub CLI](https://cli.github.com/) (`gh`), signed in to the host the
  pull request is on. The helper never reads or prints a token.

## What is yours

How you review stays on your machine, in `~/.pr-review/profile.md`: your voice,
what you care about most, the hosts you work on, and what to check with you
before it goes in a comment. `review.py profile --init` creates an example. The
skill itself is generic.

## Components

- `scripts/review.py`:
  - `profile` prints where your profile is; `--init` creates an example.
  - `diff` fetches a pull request's diff and head commit with `gh`.
  - `lines` prints which lines of a diff can carry a comment.
  - `check` says where each finding will land: on its line, or in the summary
    because its line is not in the diff.
  - `payload` writes the review as JSON. In colleague mode it never carries an
    event, so it stays pending.
  - `post` sends it with `gh`, to the pull request the payload was built for.
    It refuses to submit without `--submit`, stops when you already have a
    pending review there, and stops when the head commit has moved since the
    review was written.
- `assets/`: icon and an example profile.
- `references/`: reading a change, the findings format, and GitHub's rules.

## Limits

- GitHub accepts a comment only on a line inside the diff. A finding about any
  other line is moved into the review's summary, with the file and line
  written out.
- GitHub refuses Approve and Request changes from a pull request's own author.
  An agent that shares your login can still post a Comment review on your pull
  request; the verdict then goes in the summary.
- One pending review per person per pull request. The helper will not add to
  one that exists: it stops, or replaces it when told to.
- It does not reply to or resolve existing threads.

## Validation

Run `make check` from the repository root. The tests cover which lines of a
diff can carry a comment (added, removed and unchanged lines, several files and
hunks, new and deleted files), findings that land inline and in the summary,
ranges, both modes' comment text, that a colleague payload never carries an
event, every refusal (`--event` in colleague mode, submitting without
`--submit`, an existing pending review, a head that moved, another pull
request), `--replace`, reviews listed over several pages, paths Git quotes,
GitHub Enterprise hosts,
and the profile. `gh` is replaced by a recording stand-in, so the tests never
reach a network. They verify the mechanics. Whether a review is right is judged
by reading it.
