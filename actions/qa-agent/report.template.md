## QA Report: PASS | PASS WITH ISSUES | FAIL | PARTIAL

<!-- qa-stub -->

<!--
Replace the heading's alternatives with exactly one verdict. The check run reads
that line; nothing else in this file is parsed.

DELETE THE `qa-stub` COMMENT ABOVE with your first real observation. While it is
here the pipeline treats this file as an unfilled template and publishes nothing:
a report that exists before anything was observed is not a report.

Keep observations and judgement apart. An observation says what you did and what
happened, and links the evidence. A judgement says what it means, and names the
observations it rests on. If you did not see it, it belongs under "Not verified".

Embed what a reader can look at. A file name on its own is not evidence: an image
takes a markdown image (leading exclamation mark, alt text in words), a data file
or a document takes a plain link. A recording stays a plain link -- GitHub strips
an HTML `video` element out of a comment entirely, so an embedded one renders as
nothing and takes the evidence with it. Paths stay relative; the pipeline
repoints them at public URLs, and a path that names a file nobody captured fails
the run.

The sign-in row below cites files the pipeline captured before you were called.
Keep it if you used it, delete it if you did not, and add one row per observation
of your own.
-->

### What this change set out to do

One sentence, from the description and the discussion -- not from the diff.

### Observations

| # | what I did | what happened | evidence |
|---|---|---|---|
| 1 | Opened the app's own sign-in screen, signed out, then signed in through it |  | ![sign-in](./preflight/after-login.png) ![after signing in](./preflight/after-signed-in.png) |

### Judgement

What follows from the observations above: whether the goal was met, and whether
anything a user would notice got worse. Cite the numbered observations.

### Not verified

What you could not exercise, and why. "Nothing" is an acceptable answer; a guess
is not.
