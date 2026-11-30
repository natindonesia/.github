# qa-agent

Ask an agent to verify a pull request by examining a product that is already
running, and by starting from what the pipeline already captured.

It is not the upstream `qa-changes` plugin, and the difference is deliberate. That
plugin's prompt tells the agent to set the environment up itself and to post its
findings as a pull request review. Here:

- the product is started before the agent runs, from images the repository
  published, so the agent cannot spend its budget rebuilding the environment and
  a broken build cannot arrive as a verdict about the change;
- `qa-harness preflight` has already photographed each revision's sign-in screen,
  signed in through it, and photographed the first screen after, with the
  accessibility text of both;
- the report is a file, so `publish-evidence` can publish it and `qa-verdict` can
  score it;
- the agent works in a scratch directory, never in the change, so project skills
  discovered from the working directory are never the change's own.

Two rules are Common's, not the agent's:

1. **Never build.** No `docker build`, no installs, no restarts. A product that is
   not up is caught before the agent is called.
2. **Observation is not judgement.** Observations are reproducible and carry an
   evidence link; judgements name the observations they rest on; anything not
   exercised is listed as unverified.

The rest -- what else to capture, how to compare the two revisions, what a
difference means, and the shape of the report -- is the agent's call.

## Why it does not drive the browser

A Flutter web app paints into a canvas: no DOM text, no HTML form, nothing a
browser automation session can read until the accessibility tree is switched on.
A measured run spent roughly a hundred of its 120 steps discovering that,
re-writing a driver for it, and re-extracting session cookies; it reached the
screen under test ninety seconds before the ceiling and published the empty
template it had been told to create first. The prompt therefore says what the
pipeline captured, where it is, and that a browser script is not the way in.
"Not reached" is an acceptable observation; a plausible guess is not.

## Steps are sliced

The agent cannot see its own spend: one run wrote "step budget (120 total, ~15
used?)" with 95 gone. The conversation is therefore run in slices, and between
them the agent is told how many steps are left. The last few are held back for
the report, because a run that reaches the ceiling publishes whatever it had --
which, twice, was the template.

## One agreed path

The agent is handed [`report.template.md`](report.template.md) and told to write
`qa-report.md` in the evidence directory. It also owns the directory: anything
the report references has to be there, with a relative name, because that is what
gets uploaded. Common reads that one file and no other, and does not search the
filesystem for what the agent forgot to move.

The template's prose is not enforced. What is enforced is that the file is a
report and not a template:

- its first line is exactly one verdict heading -- `## QA Report: PASS`,
  `## QA Report: PASS WITH ISSUES`, `## QA Report: FAIL` or
  `## QA Report: PARTIAL` -- because that line is what the check run reads;
- the template's `<!-- qa-stub -->` marker is gone;
- at least one file it cites exists.

`publish-evidence` refuses anything else, and the check run reports `no-report`
rather than a score.

## Runtime pins

`litellm`, `openhands-sdk` and `openhands-tools` are pinned in `action.yml`. A
model whose tool layer changed under it is a different judge, so the pins move
with a release, not with a merge.
