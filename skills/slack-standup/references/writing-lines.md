# Writing lines

Each pair shows a line as it often comes out, and the line to post instead.
All names are fictional.

## Say what changed, then its state

| Instead of | Write |
|---|---|
| `Worked on the refund retry PR https://git.example.com/platform/billing-api/pull/412` | `[PAY-1203](https://jira.example.com/browse/PAY-1203) (In Review): refunds retry once on a gateway timeout ([billing-api#412](https://git.example.com/platform/billing-api/pull/412)). Checks pass, no review yet.` |
| `Successfully merged the reconciliation changes!` | `Nightly reconciliation report ([ledger#91](https://git.example.com/platform/ledger/pull/91)). Merged 14:20 UTC.` |
| `feat(ledger): add ReconcileJob w/ cron (#91)` | `The ledger now reconciles against the gateway every night ([ledger#91](https://git.example.com/platform/ledger/pull/91)). Merged 14:20 UTC.` |
| `PR is approved and ready to merge` | `Reviewed by Grace, merging after the 16:00 UTC freeze lifts.` |

## Blocked names who and since when

| Instead of | Write |
|---|---|
| `Still waiting on credentials` | `[PAY-1188](https://jira.example.com/browse/PAY-1188) (In Progress): sandbox credentials for the new gateway. Waiting on the vendor since Tue 01-06, 3 working days.` |
| `Need review on my PR, see [here](https://git.example.com/platform/ledger/pull/88)` | `Ledger export fix ([ledger#88](https://git.example.com/platform/ledger/pull/88)). No review since Mon 01-05, 4 working days. Waiting on Linus.` |

## Reviews

One review is its own item:

```
- Reviewed Grace's change to the refund webhook ([billing-api#409](https://git.example.com/platform/billing-api/pull/409)). Asked for a test on the duplicate-event case.
```

Several are one line:

```
- Reviewed [billing-api#409](https://git.example.com/platform/billing-api/pull/409), [ledger#88](https://git.example.com/platform/ledger/pull/88) and [checkout-web#1310](https://git.example.com/payments/checkout-web/pull/1310).
```

## A day with nothing to link

Reading and research count. On a quiet day, give them one plain line:

```
*WIP'd*
- Read the gateway's idempotency documentation and our retry code for [PAY-1215](https://jira.example.com/browse/PAY-1215). No change yet; next is a short write-up of the two options.
```

Do not stretch that into three bullets, and do not write "no updates". On a day
that already has six concrete items, the same reading can go unmentioned.

## Heads Up

Keep the user's own words for the personal ones:

```
*Heads Up*
- Out Friday 01-09.
- Found a bug on the way: refund emails go out twice when a retry succeeds. Filed [PAY-1219](https://jira.example.com/browse/PAY-1219).
- Lasagna count this week: 2.
- GTA 6 playthrough: 12%. No spoilers.
```

Do not add a joke the user did not make, and do not explain one they did.

## Grouping

Nest only when three or more items share a parent:

```
- Dependency updates, all merged:
    - [billing-api#414](https://git.example.com/platform/billing-api/pull/414)
    - [ledger#93](https://git.example.com/platform/ledger/pull/93)
    - [checkout-web#1315](https://git.example.com/payments/checkout-web/pull/1315)
```

Two items stay on one line: "Dependency updates merged in A and B."
