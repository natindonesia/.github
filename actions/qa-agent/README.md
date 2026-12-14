# qa-agent

Ask an agent to verify a pull request by examining a product that is already
running, and to answer through a tool rather than a file.

Two things are not the agent's call:

1. **Never build.** The product is started before this action runs, from images
   the repository published. An agent that builds its own environment can spend
   the whole budget on `docker build`, and a build failure inside the gate reads
   as a verdict about the change.
2. **Observation is not judgement.** An observation says what was done and what
   happened and carries a file; a judgement names the observations it rests on;
   anything not exercised is listed as unverified.

## The report is a tool call

`plugin/index.ts` registers `submit_report(verdict, intent, observations[],
judgement, rests_on[], not_verified[], first_look, appendix_md)`. It refuses:

- a cited path that does not exist inside the evidence directory;
- an observation that cites nothing;
- a `rests_on` index that is not an observation;
- a verdict outside `PASS`, `PASS WITH ISSUES`, `FAIL`, `PARTIAL`.

A refusal is a tool error, so the agent sees it and corrects it itself. On
accept it renders `qa-report.md` in the evidence directory -- the one file
`publish-evidence` reads -- and the run is over.

There is no template to fill, no stub marker, and nothing to remember about a
heading: the verdict line is written by the renderer from the enum.

## One run, no loop

`run.py` lays out a runtime outside the checkout, builds one prompt, and runs
`opencode run --standalone` once. The agent's own turn loop ends when it calls
the tool. A run that never calls it produces no report and fails closed, which
`publish-evidence` reports as `no-report` and `qa-verdict` scores as nothing.

Compaction is OpenCode's own; there is no condenser to configure and no step
slicing to nudge. What the client still owns is the money: `run.py` reads the
cost of each step off the JSON stream and stops the process group at the
contract's ceiling, because a running agent will not stop for a budget it
cannot see.

## The runtime is outside the checkout

OpenCode loads configuration, instructions and skills from the directory it runs
in and its parents. `QA_RUNTIME` is `${runner.temp}/qa-agent`, so the change
under test cannot configure the thing judging it. Writes are limited by the
config to the evidence directory.

## Pins

`opencode-version` in `action.yml` is a release, not a range: a model whose tool
layer changed under it is a different judge.
