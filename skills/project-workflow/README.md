# Project workflow

<img src="assets/icon.svg" width="72" height="72" alt="Project workflow icon">

A portable project-notes workflow for numbered prompts, execution packets,
independent review and gap tracking. It works alongside the tracker skill and
keeps prompt completion separate from project delivery.

Read [SKILL.md](SKILL.md) for the agent procedure, [the record contract](references/contract.md)
for adoption, and [evaluation](references/evaluation.md) for the next-five-runs
scorecard. The Python helper requires only Python 3.10 or newer and never invokes
agents, touches remote systems or publishes changes.

From the repository root, use `make check` for skill and behavioral validation.
For a project, `workflow.py --help` lists local initialization, allocation,
reconciliation, index regeneration and health-report commands.

## Works with tracker

Use `tracker` to create or refresh a project's visual status from evidence. Use
`project-workflow` to prepare the next numbered assignment, record execution,
review results, and carry unresolved work forward. They share a project folder
but keep separate meanings: an assignment can finish while testing or delivery
of its workstream is still incomplete.

An agent can read either `SKILL.md` directly; no slash-command integration is
required. Keep notes paths and publication conventions in the consuming
repository's configuration and `AGENTS.md`. Start with
[the workflow guide](../project-workflow/SKILL.md) and
[tracker configuration](../tracker/SKILL.md).

Run local health checks at each handoff, and compare five actual runs before
claiming the workflow improved handoff time or reduced corrections. Structural
validity is only one measure.
