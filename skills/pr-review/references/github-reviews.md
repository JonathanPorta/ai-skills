# GitHub's review rules

What decides whether a review can be posted, and in what state.

## Pending and submitted

A review is created with `POST /repos/OWNER/NAME/pulls/N/reviews`. The body
carries `commit_id`, `body`, `comments` and, optionally, `event`.

| `event` | Result |
|---|---|
| left out | A **pending** review. Only its author can see it. They open the pull request, edit or delete comments, choose Comment, Approve or Request changes, and submit. |
| `COMMENT` | Submitted, with no verdict. |
| `APPROVE`, `REQUEST_CHANGES` | Submitted with that verdict. |

Colleague mode always leaves `event` out. The helper's `payload` command refuses
`--event` in that mode, and `post` refuses a payload with an event unless
`--submit` is given.

One user can hold one pending review per pull request. `post` looks for one
first and stops when it finds it. `--replace` deletes it and posts the new one;
ask the user before using it, because their own unsent comments go with it.

## Which lines can carry a comment

Only lines inside a hunk of the diff: an added or unchanged line on the `RIGHT`
side (the new file), a removed or unchanged line on the `LEFT` side (the old
file). One comment on any other line makes GitHub reject the whole review, with
an error that does not say which comment. `check` finds these before you post,
and `payload` moves them into the summary. Paths that Git quotes in a diff (a
name with an accent or other special character) are read as the real path.

A range uses `start_line` and `line`, both on the same side and inside one hunk.

## Authors and their own pull requests

GitHub refuses `APPROVE` and `REQUEST_CHANGES` from the author of the pull
request. A `COMMENT` review, and a pending one, are allowed. So when the
reviewing account is the author's own (a solo owner whose agents share their
login), submit `COMMENT` and state the verdict in the summary. A separate
reviewing account lifts the limit.

## A review is about one commit

A review carries the commit it was written against, and GitHub accepts a review
of a commit that is no longer the head. So `payload` records the pull request and
the full head commit, and `post` compares that with the live head before sending
anything. A mismatch stops it. A push that lands during the post is reported as
`stale=yes`.

## Hosts

For GitHub Enterprise, pass `--host HOST` to `diff` and `post`. It sets
`GH_HOST` for `gh`, which must already be signed in to that host. The helper
never reads or prints a token.

## What the helper does not do

It does not reply to or resolve existing review threads, and it does not add
comments to a pending review that already exists: the REST API cannot, so the
choice is to stop or to replace.
