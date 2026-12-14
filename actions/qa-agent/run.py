#!/usr/bin/env python3
"""Run the QA agent against a product that is already running.

The report is not a file the agent writes: it is a tool call. `plugin/index.ts`
registers `submit_report`, which refuses an observation that cites nothing and a
citation that names a file nobody captured, and renders `qa-report.md` itself.
That makes the two things this organisation cares about -- observation kept
apart from judgement, and every claim attached to a file -- structure rather
than prose an agent has to remember.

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
MAX_DIFF_BYTES = 100_000


def env(name: str, default: str = "") -> str:
    return os.getenv(name, default) or default


def accounts_block(accounts: list[dict]) -> str:
    if not accounts:
        return "No accounts were declared. Everything reachable anonymously is fair game."
    lines = [
        "The pipeline signed in with these roles. The passwords are in the "
        "environment, for HTTP calls you make yourself; they never go in the report:",
        "",
    ]
    for account in accounts:
        role = account.get("role", "user")
        identifier = account.get("email") or account.get("username") or ""
        if account.get("password"):
            lines.append(f"- `{role}`: {identifier} — password in `QA_PASSWORD_{role.upper()}`")
        else:
            lines.append(
                f"- `{role}`: {identifier} — no password: the pipeline could not sign in "
                "with it, so the signed-in screens are unverified"
            )
    return "\n".join(lines)


def environment_block(mode: str, urls: dict, app_path: str) -> str:
    if mode == "compare":
        block = (
            "Two revisions of the same product are running side by side, sharing one "
            "database and one tenant.\n\n"
            f"- **before** — the revision this change is based on: {urls.get('before', '—')}\n"
            f"- **after** — this change: {urls.get('after', '—')}\n\n"
            "A difference between them is this change and nothing else."
        )
    else:
        block = (
            "One revision is running: this change. No baseline was available for this "
            "run, so there is nothing to compare against — say what you saw, and say "
            "what you could not check.\n\n"
            f"- **after** — this change: {urls.get('after', '—')}"
        )
    if app_path:
        block += (
            f"\n\nThe app itself is served at `{app_path}`, so the full address is the "
            "URL above followed by that path."
        )
    return block


def write_runtime(runtime: Path, evidence: Path, plugin: dict) -> None:
    """The project OpenCode loads: config, plugin, and nothing inherited."""
    shutil.rmtree(runtime, ignore_errors=True)
    (runtime / "plugin" / "qa").mkdir(parents=True)
    shutil.copyfile(HERE / "plugin" / "index.ts", runtime / "plugin" / "qa" / "index.ts")

    config = {
        "$schema": "https://opencode.ai/config.json",
        "plugins": [
            {
                "package": "./plugin/qa",
                "options": {
                    "evidenceDir": str(evidence),
                    "maxCost": plugin["max_cost"],
                    "maxSteps": plugin["max_steps"],
                },
            }
        ],
        "permissions": [
            # Writes are limited to the evidence directory: the report's captures
            # are the agent's to make, the product's checkout is not its to edit.
            {"action": "edit", "resource": "*", "effect": "deny"},
            {"action": "edit", "resource": f"{evidence}/*", "effect": "allow"},
        ],
    }
    (runtime / "opencode.jsonc").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def build_prompt(runtime: Path, evidence: Path) -> str:
    accounts = json.loads(env("QA_ACCOUNTS_JSON", "[]"))
    focus = env("QA_FOCUS")
    pr = "\n".join(
        [
            f"- Repository: {env('REPO_NAME', 'N/A')}",
            f"- Number: #{env('PR_NUMBER', 'N/A')}",
            f"- Title: {env('PR_TITLE', 'N/A')}",
            f"- Base → head: `{env('PR_BASE_BRANCH', '?')}` → `{env('PR_HEAD_BRANCH', '?')}`",
            f"- Commit under test: `{env('QA_HEAD_SHA', 'N/A')}`",
        ]
    )
    values = {
        "environment": environment_block(env("QA_MODE", "single"), json.loads(env("QA_URLS", "{}")), env("QA_APP_PATH")),
        "accounts": accounts_block(accounts),
        "evidence": str(evidence),
        "diff": str(runtime / "input" / "diff.patch"),
        "focus": f"What this product is, in the authors' words: {focus}" if focus else "",
        "pr": pr,
    }
    text = (HERE / "prompt.template.md").read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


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


def run_agent(runtime: Path, model: str, prompt: str, max_cost: float, max_steps: int) -> int:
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
                if (max_cost and cost > max_cost) or (max_steps and steps >= max_steps):
                    stopped = True
                    print(
                        f"::warning title=Budget::stopping the agent at ${cost:.2f} / "
                        f"{steps} steps of {max_cost:.2f} / {max_steps}",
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

    max_cost = float(env("MAX_BUDGET", "0.95"))
    max_steps = int(env("MAX_ITERATIONS", "120"))
    model = env("LLM_MODEL", "openrouter/deepseek/deepseek-v4.1-flash-1017")

    write_runtime(runtime, evidence, {"max_cost": max_cost, "max_steps": max_steps})
    fetch_diff(runtime)
    prompt = build_prompt(runtime, evidence)

    # A rerun reuses the workspace, so a report from the previous attempt is
    # still there. Publishing it would report that attempt under this run.
    stale = evidence / REPORT
    if stale.exists():
        stale.unlink()
        print("::notice title=Report::removed the report left by an earlier attempt")

    print(f"model={model} budget=${max_cost:.2f} steps={max_steps}")
    status = run_agent(runtime, model, prompt, max_cost, max_steps)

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
