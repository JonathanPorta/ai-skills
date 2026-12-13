# {{ID}} — {{TITLE}}

Read the project README, workflow ledger, tracker, and the linked current evidence.
Status and execution history live in `workflow.json`, not in this instruction body.

## Objective

TODO: Describe the bounded result this assignment must deliver.

## Inputs and constraints

- TODO: Link the exact sources and relevant source revisions.
- TODO: Identify prerequisites and independent work that can continue if blocked.
- TODO: State allowed edits, execution limits, and publication authority.

## Deliverables

- TODO: Name the actual output paths, preserving established project structure.

## Acceptance criteria

- AC-1: TODO: State an observable result and how to verify it.

## Execution and handoff

Use existing checks and independent review within the authorized scope. Pause
affected work for a policy or scope change, a new or expanded exception, an
expiry extension or an override. State the decision needed and continue
independent work.

Record the prompt's source commit and SHA-256 before execution. Keep this body
unchanged once execution starts. Write the attempt packet beneath the configured
runs directory; record artifacts, each criterion as met/unmet/untested, actual
validation commands and evidence, and every gap with an owner and destination.
Update `workflow.json` to `needs_review` when the packet is ready, or `blocked`
when required work cannot continue. Update the project checkpoint and tracker
only from supported evidence. Run the local reconciliation check. Do not mark
this assignment completed or imply that its parent project is delivered.
