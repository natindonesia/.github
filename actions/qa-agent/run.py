#!/usr/bin/env python3
"""Run the QA agent against a product that is already running.

The report is not a file the agent writes: it is a tool call. `plugin/index.ts`
registers `submit_report`, which refuses an issue that cites nothing and a
citation that names a file nobody captured, and renders `qa-report.md` itself.
That makes the two things this organisation cares about -- expected kept apart
from actual, and every issue attached to a file -- structure rather than prose
an agent has to remember.

This script therefore does four things: lay out the runtime the agent runs in,
build the one prompt, run OpenCode once, and stop it if it spends more than the
contract allows. There is no loop: the agent's own turn loop ends when it calls
the tool, and a run that never calls it produces no report and fails closed.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPORT = "qa-report.md"
PLAYWRIGHT_MCP_VERSION = "0.0.87"
MAX_DIFF_BYTES = 100_000


def env(name: str, default: str = "") -> str:
    return os.getenv(name, default) or default


def browser_executable() -> str:
    """The Chromium qa-setup already downloaded, so the MCP does not fetch another.

    Two Playwright versions on one runner means two browsers, two downloads, and
    a capture that was not taken by the same engine the preflight used.
    """
    cache = Path.home() / ".cache" / "ms-playwright"
    for pattern in ("chromium-*/chrome-linux64/chrome", "chromium-*/chrome-linux/chrome"):
        found = sorted(cache.glob(pattern))
        if found:
            return str(found[-1])
    return ""


def write_runtime(runtime: Path, evidence: Path, plugin: dict) -> None:
    """The project OpenCode loads: config, plugin, and nothing inherited."""
    shutil.rmtree(runtime, ignore_errors=True)
    (runtime / "plugin" / "qa").mkdir(parents=True)
    shutil.copyfile(HERE / "plugin" / "index.ts", runtime / "plugin" / "qa" / "index.ts")

    browser = browser_executable()
    mcp = {
        "servers": {
            "browser": {
                "type": "local",
                "command": [
                    "npx", "-y", f"@playwright/mcp@{PLAYWRIGHT_MCP_VERSION}",
                    "--headless",
                    # No saved profile: every run starts where a new visitor does,
                    # and two runs cannot fight over one profile directory.
                    "--isolated",
                    # The runner is the container; Chromium's own sandbox needs
                    # user namespaces it does not have, and without this the MCP
                    # launches and never serves a page.
                    "--no-sandbox",
                    # Auto-named captures land where the report can cite them.
                    "--output-dir", str(evidence),
                ]
                + (["--executable-path", browser] if browser else []),
                # Native tools, not Code Mode: the report cites these by name.
                "codemode": False,
            }
        }
    }
    config = {
        "$schema": "https://opencode.ai/config.json",
        "mcp": mcp,
        # `buffer` is the room kept free, so 70% free starts compaction when the
        # conversation reaches 30% of the window (~314k tokens on the 1M model).
        "compaction": {"buffer": "70%"},
        "plugins": [
            {
                "package": "./plugin/qa",
                "options": {
                    "evidenceDir": str(evidence),
                    "maxCost": plugin["max_cost"],
                    "requireVisual": plugin["require_visual"],
                },
            }
        ],
        "permissions": [
            # Writes are limited to the evidence directory: the report's captures
            # are the agent's to make, the product's checkout is not its to edit.
            {"action": "edit", "resource": "*", "effect": "deny"},
            {"action": "edit", "resource": f"{evidence}/*", "effect": "allow"},
            # `browser_run_code_unsafe` executes arbitrary code in the Playwright
            # server process -- RCE-equivalent, and a licence to write exactly the
            # browser driver this pipeline spent a hundred steps learning not to
            # need. The snapshot, screenshot and video tools are the way in.
            {"action": "browser_browser_run_code_unsafe", "resource": "*", "effect": "deny"},
        ],
    }
    (runtime / "opencode.jsonc").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def build_prompt(evidence: Path, runtime: Path) -> str:
    """One sentence to start, and nothing else.

    The contract is the tool: `submit_report`'s schema is the template, and the
    environment note the harness wrote says how this product is read. A prompt
    that repeats either is a second copy of the rules, and the copies drift.
    """
    task = env("QA_TASK")
    if task:
        return (
            f"{task}\n\nRead {evidence}/input/environment.md first. "
            f"Write evidence files inside {evidence}. "
            f"Finish by calling submit_report."
        )
    urls = json.loads(env("QA_URLS", "{}"))
    mode = env("QA_MODE", "single")
    if mode == "compare":
        where = f"{urls.get('after', '—')} (this change) and {urls.get('before', '—')} (the revision it is based on)"
    else:
        where = f"{urls.get('after', '—')}"
    return (
        f"Verify this change by examining the product already running at {where}. "
        f"Do not build, install or start anything. Read {evidence}/input/environment.md "
        f"first; the diff is at {runtime}/input/diff.patch. "
        f"Finish by calling submit_report."
    )


def fetch_diff(runtime: Path) -> None:
    """The diff, so the agent knows what changed without being able to run git."""
    out = runtime / "input" / "diff.patch"
    out.parent.mkdir(parents=True, exist_ok=True)
    repository, number = env("REPO_NAME"), env("PR_NUMBER")
    if not repository or not number:
        out.write_text("", encoding="utf-8")
        return
    result = subprocess.run(
        ["gh", "api", f"repos/{repository}/pulls/{number}", "-H", "Accept: application/vnd.github.v3.diff"],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        print(f"::warning title=Diff::could not read the diff: {result.stderr.strip()[:300]}")
        out.write_text("", encoding="utf-8")
        return
    text = result.stdout
    if len(text) > MAX_DIFF_BYTES:
        text = text[:MAX_DIFF_BYTES] + "\n... [diff truncated]\n"
    out.write_text(text, encoding="utf-8")


def run_agent(runtime: Path, model: str, prompt: str, max_cost: float) -> int:
    """One run. Its stdout is the log, and also where the spend is read from."""
    command = [
        "opencode", "run",
        "--standalone",   # a private server: this project's config, not the host's
        "--auto",         # nothing to approve: the config above is the policy
        "--format", "json",
        "--model", model,
        prompt,
    ]
    process = subprocess.Popen(
        command,
        cwd=runtime,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )

    log = (runtime / "agent.jsonl").open("w", encoding="utf-8")
    cost, steps, stopped = 0.0, 0, False
    try:
        for line in process.stdout or []:
            log.write(line)
            try:
                event = json.loads(line)
            except ValueError:
                print(line, end="")
                continue

            kind = event.get("type")
            part = event.get("part") or {}
            if kind == "text" and part.get("text"):
                print(part["text"], flush=True)
            elif kind == "tool_use":
                print(f"  → {part.get('tool')}", flush=True)
            elif kind == "step_finish":
                steps += 1
                cost += float(part.get("cost") or 0)
                print(f"  step {steps}: ${cost:.4f} total", flush=True)
                if max_cost and cost > max_cost:
                    stopped = True
                    print(
                        f"::warning title=Budget::stopping the agent at ${cost:.2f} of "
                        f"${max_cost:.2f}",
                        flush=True,
                    )
                    os.killpg(process.pid, signal.SIGTERM)
                    break
    finally:
        log.close()

    process.wait()
    print(f"\n=== QA agent: {steps} steps, ${cost:.4f} of ${max_cost:.2f} ===")
    if stopped:
        return 3
    return process.returncode or 0


def main() -> int:
    api_key = env("LLM_API_KEY")
    if not api_key:
        print("::notice title=No agent::LLM_API_KEY is not set")
        return 0

    evidence = Path(env("QA_OUT")).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    runtime = Path(env("QA_RUNTIME", "/tmp/qa-agent")).resolve()

    # Accounts reach the agent through the environment only: the evidence
    # directory is published to a public bucket, and a password that lands in a
    # screenshot is a leak either way.
    for account in json.loads(env("QA_ACCOUNTS_JSON", "[]")):
        password = account.get("password")
        if password:
            os.environ[f"QA_PASSWORD_{account.get('role', 'user').upper()}"] = password

    # OpenCode resolves a provider's key from its own environment variable, and
    # a runner has no saved login. Map the one secret we are given onto it.
    provider = env("LLM_MODEL", "openrouter/x").split("/", 1)[0]
    os.environ.setdefault(f"{provider.upper()}_API_KEY", api_key)

    # One ceiling, and it is money. A step count is a guess about how much work
    # a change needs, and the agent is the one who can tell; a budget is what the
    # run actually costs, and the agent cannot see it at all.
    max_cost = float(env("MAX_BUDGET", "0.95"))
    model = env("LLM_MODEL", "openrouter/~deepseek/deepseek-flash-latest#high")

    require_visual = env("QA_REQUIRE_VISUAL", "true").strip().lower() not in ("false", "0", "no")
    write_runtime(runtime, evidence, {"max_cost": max_cost, "require_visual": require_visual})
    fetch_diff(runtime)
    prompt = build_prompt(evidence, runtime)

    # A rerun reuses the workspace, so a report from the previous attempt is
    # still there. Publishing it would report that attempt under this run.
    stale = evidence / REPORT
    if stale.exists():
        stale.unlink()
        print("::notice title=Report::removed the report left by an earlier attempt")

    print(f"model={model} budget=${max_cost:.2f}")
    status = run_agent(runtime, model, prompt, max_cost)

    if not stale.exists():
        print(
            "::error title=No report::the agent finished without calling submit_report, "
            "so this run verified nothing.",
            file=sys.stderr,
        )
        return 3
    print(f"report: {stale}")
    return status


if __name__ == "__main__":
    sys.exit(main())
