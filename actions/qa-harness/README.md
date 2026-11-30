# qa-harness

Read a repository's `qa.yml`, start the product it describes, capture what it
shows, and stop it again.

Five commands, because they run at five moments and only the first two may fail
the build:

| command | when | may fail the run |
|---|---|---|
| `resolve` | before the scope gate | yes -- a contract that does not parse is a repository bug |
| `up` | after the gate | yes -- a product that never answers is an environment failure |
| `preflight` | after `up` | yes, only if the change's own revision never renders |
| `environment` | after `preflight` | no |
| `down` | `always()` | no |

`resolve` also does the two checks that keep the gate honest:

- every image must come from `ghcr.io/natindonesia/<repo>`, so a pull request
  cannot point the gate at an image it did not build;
- the image built from the change may not resolve to the same image as its
  baseline, so a run cannot compare a change to itself.

When the baseline image is missing or will not start, `up` degrades to single
mode instead of failing: a missing baseline is a fact about the repository's
build history, not a verdict about the change. The degradation is recorded in the
step summary, in `environment.json`, and in the note the agent reads.

`up` then starts the product in the order the contract implies: the `seed`
service to completion if the compose file has one (it lives in the `seed`
profile, so `up` itself cannot start it), then `up --wait`, then the declared
URLs. Hostnames in `urls` are pointed at `127.0.0.1` on the runner, so a product
that resolves one site per hostname can be declared by that name. An answer of
`404` is not the product being up -- for those products it is the
site-does-not-exist page, and an agent handed it would blame the change.

## Preflight

`preflight` is the one command that needs a browser rather than docker, so it is
a separate file ([`preflight.py`](preflight.py)) and a separate step. For each
revision it opens `urls.<label> + path` in a fresh context -- no cookie, no
storage state, so the sign-in screen exists -- and writes into `preflight/`:

| file | what it is |
|---|---|
| `<label>-login.png` | the screen a signed-out visitor sees |
| `<label>-login.txt` | its accessibility text and roles |
| `<label>-signed-in.png` | the first screen after signing in |
| `<label>-signed-in.txt` | its accessibility text and roles |
| `<label>-url.txt` | where the browser landed |
| `<label>-console.log` | what the page logged while booting |
| `login.json` | whether the credentials were accepted, and why not |

Signing in is done through the app's own form. An API login would set a cookie
and skip the screen; the screen is part of what a change can break, and it is the
one screen every run has to reach. Fields are found by what they call themselves
(`password`, `email`, `domain`), so a canvas app's semantics tree and an ordinary
HTML form take the same path.

A refused sign-in is a result, not an error: `login.json` says so, the note the
agent reads repeats it, and the agent decides whether it is the change or the
contract's credentials. Only a revision that never renders exits non-zero.

## Inputs and outputs

`resolve` -> `product-paths`, `kind`, `viewport`, `path`, `after-image`,
`before-image`, `mode`, `urls`, `accounts`, `focus`, `max-budget`,
`max-iterations`, `agent-timeout`.

`up` -> `mode` (possibly degraded), `probes`, `notes`.

See the top-level README for the `qa.yml` and `compose.verify.yaml` contracts.
