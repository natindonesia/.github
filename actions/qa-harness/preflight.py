#!/usr/bin/env python3
"""Capture what each revision shows, before the agent is called.

Why this exists. Every run began by rediscovering the same facts: that Chromium
works, that a Flutter web app paints into a canvas and exposes no DOM text until
its accessibility tree is switched on, how the sign-in screen is laid out, and
what the console says while it boots. A measured run against this organisation's
client spent roughly 100 of its 120 iterations rebuilding that ground truth by
hand and reached the screen under test about ninety seconds before the ceiling,
so the report it published was still the empty template.

The facts do not change between runs. This takes them once, per revision, and
puts them where the report can cite them:

    preflight/<label>-login.png       the screen a signed-out user sees
    preflight/<label>-login.txt       the text and roles of that screen
    preflight/<label>-signed-in.png   the first screen after signing in
    preflight/<label>-signed-in.txt   the text and roles of that screen
    preflight/<label>-url.txt         where the browser actually landed
    preflight/<label>-console.log     what it logged, when it logged anything
    preflight/login.json              whether the credentials were accepted,
                                      and why not when they were not

The sign-in is done through the app's own form, not through the backend API. An
API login would set a cookie and skip the screen -- and the screen is part of
what a change can break, which is exactly what this organisation asked for. So
each revision gets a fresh, cookie-less context, the form is typed into and
submitted, and both states are captured. A different shape of sign-in screen is
therefore a difference the report can see.

A sign-in that does not take is a finding, not a harness failure: the credentials
are contract values, and the baseline is captured the same way, so "before signs
in and after does not" is the regression a reviewer wants named. Only a revision
that never renders at all exits non-zero -- the agent must not be handed a
product that is not answering.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

# Flutter web mounts inside a shadow host; at least one of these exists once the
# engine boots.
RENDER_SELECTORS = ("flutter-view", "flt-glass-pane", "flt-scene-host")

# Until this placeholder is activated the accessibility tree is empty and every
# text or role selector finds nothing. It is what makes a canvas app legible.
SEMANTICS_PLACEHOLDER = "flt-semantics-placeholder"

# How a field names itself. Flutter carries the hint text onto the semantics
# input, so `Enter Your Password` and `*******` both classify as the password; a
# plain page puts it in `placeholder` or `aria-label`.
PASSWORD_HINT = re.compile(r"pass|sandi", re.I)
EMAIL_HINT = re.compile(r"e-?mail|@|user|pengguna", re.I)
DOMAIN_HINT = re.compile(r"domain|company|tenant|server|site|perusahaan|instansi", re.I)

# The button that submits a form. Flutter's semantics tree exposes it by role, so
# this is matched against the accessible name, not against the DOM.
SUBMIT_NAME = re.compile(r"^\s*(sign ?in|log ?in|login|masuk|continue|lanjut)\s*$", re.I)


def log(message: str) -> None:
    print(message, flush=True)


def summary(lines: list[str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def launch(playwright):
    """Launch Chromium, tolerating which build got installed.

    A headless launch prefers the `chromium_headless_shell` build; a machine
    whose browser cache came from `--no-shell` has only the full one, and then
    this raises "Executable doesn't exist". Falling back is cheaper than making
    the pipeline depend on which download a future Playwright defaults to.
    """
    try:
        return playwright.chromium.launch()
    except PlaywrightError:
        return playwright.chromium.launch(channel="chromium")


def wait_for_render(page, timeout_ms: int) -> str:
    """Wait for the Flutter engine to mount and say which selector hit."""
    for selector in RENDER_SELECTORS:
        try:
            page.wait_for_selector(selector, state="attached", timeout=timeout_ms)
            return selector
        except PlaywrightTimeout:
            continue
    raise PlaywrightTimeout(
        "the client never mounted " + "/".join(RENDER_SELECTORS) + ": the bundle did not boot"
    )


def enable_semantics(page) -> bool:
    """Activate Flutter's accessibility tree so the page has real text."""
    try:
        page.wait_for_selector(SEMANTICS_PLACEHOLDER, state="attached", timeout=5_000)
    except PlaywrightTimeout:
        # Already on, or the engine changed how it is switched on. Not fatal:
        # the tree may still be readable, and if it is not, the dump says so.
        return False
    page.evaluate(
        "sel => { const el = document.querySelector(sel); if (el) el.click(); }",
        SEMANTICS_PLACEHOLDER,
    )
    page.wait_for_timeout(1_500)
    return True


def semantics_text(page, flutter: bool) -> str:
    """Dump whatever text the app exposes, deduplicated.

    The tree repeats itself: `flt-semantics-host` and each nested
    `flt-semantics` report their subtree's text, so the same line arrives once
    per ancestor. A plain join is unreadable and inflates what the agent pays to
    read it.
    """
    if flutter:
        raw = page.evaluate(
            """() => {
                const lines = [];
                const nodes = document.querySelectorAll('flt-semantics-host, flt-semantics');
                for (const host of nodes) {
                    const text = (host.innerText || '').trim();
                    if (text) lines.push(text);
                    for (const el of host.querySelectorAll('[aria-label], [role]')) {
                        const label = el.getAttribute('aria-label');
                        const role = el.getAttribute('role');
                        if (label || role) lines.push([role, label].filter(Boolean).join(' '));
                    }
                }
                return lines;
            }"""
        )
    else:
        body = page.query_selector("body")
        raw = [body.inner_text()] if body else []
    seen: set[str] = set()
    unique: list[str] = []
    for line in raw:
        for piece in str(line).splitlines():
            piece = piece.strip()
            if piece and piece not in seen:
                seen.add(piece)
                unique.append(piece)
    return "\n".join(unique)


def input_selector(flutter: bool) -> str:
    # Flutter's semantics tree creates a real <input> per editable node once it
    # is switched on; on a plain page the form is the DOM.
    return "flt-semantics input, flt-semantics textarea" if flutter else "input, textarea"


def visible_fields(page, flutter: bool) -> list[dict]:
    """The fields a person could type into on this screen, in reading order."""
    selector = input_selector(flutter)
    found: list[dict] = []
    for index in range(page.locator(selector).count()):
        element = page.locator(selector).nth(index)
        try:
            if not element.is_visible():
                continue
            kind = (element.get_attribute("type") or "text").lower()
            if kind in ("hidden", "checkbox", "radio", "submit", "button", "file", "image"):
                continue
            label = " ".join(
                filter(
                    None,
                    [
                        element.get_attribute("aria-label"),
                        element.get_attribute("placeholder"),
                        element.get_attribute("name"),
                    ],
                )
            )
            found.append(
                {
                    "locator": element,
                    "type": kind,
                    "label": label,
                    "value": element.input_value(),
                }
            )
        except PlaywrightError:
            continue
    return found


def classify(fields: list[dict]) -> dict[str, dict | None]:
    """Which field is the password, the email and the domain.

    By hint first, then by type. A field that matches nothing is left alone: the
    domain of a same-origin deployment is usually pre-filled by the app itself,
    and overwriting it would point the client at a backend the run is not
    testing.
    """
    password = next(
        (f for f in fields if f["type"] == "password" or PASSWORD_HINT.search(f["label"])),
        None,
    )
    email = next(
        (
            f
            for f in fields
            if f is not password and (f["type"] == "email" or EMAIL_HINT.search(f["label"]))
        ),
        None,
    )
    domain = next(
        (
            f
            for f in fields
            if f is not password and f is not email and DOMAIN_HINT.search(f["label"])
        ),
        None,
    )
    if password is None and len(fields) >= 2:
        candidates = [f for f in fields if f["type"] == "password"]
        password = candidates[-1] if candidates else None
    return {"password": password, "email": email, "domain": domain}


def set_text(page, field: dict, value: str) -> None:
    """Put a value in a field the way a person would, and check it landed."""
    element = field["locator"]
    element.click()
    try:
        element.fill(value)
    except PlaywrightError:
        page.keyboard.press("ControlOrMeta+A")
        page.keyboard.type(value)
    if element.input_value() != value:
        element.click()
        page.keyboard.press("ControlOrMeta+A")
        page.keyboard.type(value)


def still_on_login(page, flutter: bool) -> bool:
    return any(f["type"] == "password" for f in visible_fields(page, flutter))


def wait_for_session(page, flutter: bool, seconds: int) -> bool:
    for _ in range(seconds * 2):
        if not still_on_login(page, flutter):
            return True
        page.wait_for_timeout(500)
    return not still_on_login(page, flutter)


def click_submit(page) -> bool:
    """Press the button, for the sign-in screens that do not submit on Enter."""
    try:
        button = page.get_by_role("button", name=SUBMIT_NAME).first
        if button.count() and button.is_visible():
            button.click()
            return True
    except PlaywrightError:
        pass
    return False


def sign_in(page, flutter: bool, account: dict) -> tuple[bool, str]:
    """Sign in through the app's own screen. Returns (accepted, why not)."""
    fields = visible_fields(page, flutter)
    if not fields:
        return False, "the sign-in screen exposes no field to type into"
    roles = classify(fields)
    if roles["email"] is None or roles["password"] is None:
        labels = "; ".join(f"{f['type']}:{f['label'] or '(unlabelled)'}" for f in fields)
        return False, f"could not tell the email from the password field ({labels})"

    domain = roles["domain"]
    if domain is not None and not domain["value"].strip():
        wanted = str(account.get("domain") or "").strip()
        if not wanted:
            return False, (
                "the sign-in screen asks for a company domain and the contract "
                "declares none for this account"
            )
        set_text(page, domain, wanted)

    set_text(page, roles["email"], str(account.get("email") or account.get("username") or ""))
    set_text(page, roles["password"], str(account.get("password") or ""))

    # One submission, not two. A wrong password submitted twice is two failed
    # sign-ins against a live backend, and this runs on every pull request.
    if not click_submit(page):
        page.keyboard.press("Enter")
    if wait_for_session(page, flutter, 20):
        return True, ""
    return False, "the app did not accept the credentials: the sign-in screen is still showing"


def capture(browser, label: str, url: str, out: Path, kind: str, viewport: dict,
            timeout_ms: int, account: dict | None) -> dict:
    """One revision, one empty context. The result says what it managed to do."""
    flutter = kind == "flutter-web"
    console: list[str] = []
    context = browser.new_context(viewport=viewport)
    page = context.new_page()
    page.on("console", lambda m: console.append(f"{m.type}: {m.text}"))
    page.on("pageerror", lambda e: console.append(f"PAGEERROR: {e}"))

    result: dict = {"label": label, "url": url, "rendered": False, "signed_in": False, "reason": ""}
    try:
        page.goto(url, wait_until="load", timeout=timeout_ms)
        if flutter:
            wait_for_render(page, timeout_ms)
            page.wait_for_timeout(1_500)
            enable_semantics(page)
        else:
            page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
        result["rendered"] = True

        # The signed-out screen first, while the context has no cookie. It is
        # part of the change and the only guaranteed screen to compare.
        page.screenshot(path=str(out / f"{label}-login.png"))
        (out / f"{label}-login.txt").write_text(
            semantics_text(page, flutter).strip() + "\n", encoding="utf-8"
        )
        (out / f"{label}-url.txt").write_text(page.url + "\n", encoding="utf-8")

        if account:
            result["signed_in"], result["reason"] = sign_in(page, flutter, account)
        else:
            result["reason"] = "the contract declares no account to sign in with"

        if result["signed_in"]:
            # The first screen after sign-in is an API round trip; give the
            # spinner time to be replaced by the real screen.
            page.wait_for_timeout(3_000)
        page.screenshot(path=str(out / f"{label}-signed-in.png"))
        (out / f"{label}-signed-in.txt").write_text(
            semantics_text(page, flutter).strip() + "\n", encoding="utf-8"
        )

        log(f"{label}: signed in: {result['signed_in'] or result['reason']}")
        return result
    except (PlaywrightError, PlaywrightTimeout) as error:
        result["reason"] = str(error).splitlines()[0]
        log(f"{label}: did not render: {result['reason']}")
        try:
            page.screenshot(path=str(out / f"{label}-failure.png"))
        except PlaywrightError:
            pass
        return result
    finally:
        if console:
            (out / f"{label}-console.log").write_text("\n".join(console) + "\n", encoding="utf-8")
        context.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--urls", required=True, help="JSON object: after, and before when comparing")
    parser.add_argument("--config", default="", help="qa.yml; kind, viewport and path come from it")
    parser.add_argument("--path", default="", help="overrides the contract's app entry path")
    parser.add_argument("--accounts", default="[]", help="JSON list, as declared in qa.yml")
    parser.add_argument("--evidence-dir", required=True)
    parser.add_argument("--kind", default="", help="overrides the contract's kind")
    parser.add_argument("--viewport", default="", help="overrides the contract's WIDTHxHEIGHT")
    parser.add_argument("--timeout", type=int, default=60, help="seconds per revision")
    args = parser.parse_args()

    urls = json.loads(args.urls or "{}")
    accounts = json.loads(args.accounts or "[]")
    account = accounts[0] if accounts else None
    out = Path(args.evidence_dir) / "preflight"
    out.mkdir(parents=True, exist_ok=True)

    # The contract is the single source of truth for the product's shape; the
    # flags are for running this by hand against something that has no qa.yml.
    kind, viewport_text, path = args.kind, args.viewport, args.path
    if args.config:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from harness import load_config

        config = load_config(Path(args.config))
        kind = config["kind"]
        viewport_text = config["viewport"]
        path = config["path"]

    path = path if not path or path.startswith("/") else f"/{path}"

    def app_url(base: str) -> str:
        # The base-href a Flutter bundle is built with ends in a slash and the
        # server's try_files redirects to it; dropping the slash costs a
        # redirect at best and a 404 at worst.
        return base.rstrip("/") + (path or "/")
    width, _, height = (viewport_text or "1440x900").partition("x")
    viewport = {"width": int(width or 1440), "height": int(height or 900)}
    timeout_ms = args.timeout * 1000

    results: dict[str, dict] = {}
    with sync_playwright() as playwright:
        browser = launch(playwright)
        try:
            for label in ("after", "before"):
                url = urls.get(label)
                if not url:
                    continue
                results[label] = capture(
                    browser,
                    label,
                    app_url(url),
                    out,
                    kind,
                    viewport,
                    timeout_ms,
                    account,
                )
        finally:
            browser.close()

    (out / "login.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    summary(
        ["### Preflight", ""]
        + [
            f"- **{label}**: {'rendered' if r['rendered'] else 'did not render'}; "
            + ("signed in" if r["signed_in"] else f"no session ({r['reason']})")
            for label, r in results.items()
        ]
        + ["- files: `preflight/` in the evidence directory", ""]
    )

    if not results.get("after", {}).get("rendered"):
        print(
            "::error title=Preflight::the change's own revision never rendered; "
            "this is the environment, not a verdict about the change",
            file=sys.stderr,
        )
        return 1
    if results.get("before") is not None and not results["before"]["rendered"]:
        print(
            "::warning title=Preflight::the baseline did not render; comparing is "
            "not possible this run, and the agent will be told so"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
