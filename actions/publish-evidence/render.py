#!/usr/bin/env python3
"""Repoint a QA report's local file references at their published URLs.

The report is written by an agent against a directory on disk, so its links look
like `./after-home.png`, `output/after-home.png`, or an absolute path. This maps
each one to the object that publish.sh just uploaded and writes a second copy of
the document with public URLs, which is what gets posted.

Markdown links and HTML `src`/`href` are both repointed, so a recording, a PDF
or a trace archive travels the same road as a screenshot.

Anything that cannot be resolved is an error: a report that points at a capture
nobody uploaded renders as a broken image, and a broken image where evidence
should be is worse than a missing one.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

MAPPING = Path(os.environ["MAPPING"])
REPORT = Path(os.environ["REPORT_PATH"])
ROOT = Path(os.environ["EVIDENCE_ROOT"]).resolve()
RENDERED = Path(os.environ["RENDERED"])

# ![alt](target) and [text](target), target optionally carrying a "title".
MARKDOWN = re.compile(r"(!?\[[^\]]*\]\()([^)\s]+)((?:\s+\"[^\"]*\")?\))")
# src="target" and href='target', in any HTML tag: <img>, <video>, <source>, <a>.
# A recording and a PDF are linked, not embedded, so both attributes matter.
HTML_ATTR = re.compile(r"""(\b(?:src|href)\s*=\s*)(["'])([^"']+)(\2)""", re.IGNORECASE)
ABSOLUTE = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)
VIDEO = re.compile(r"\.(?:mp4|webm|mov)$", re.IGNORECASE)
# What a reader can look at inline. A link to one of these is an embed that was
# written without its `!`, and it renders as a filename with a URL attached.
IMAGE = re.compile(r"\.(?:png|jpe?g|gif|webp|avif|svg|bmp|apng)$", re.IGNORECASE)


def load_mapping() -> dict[str, str]:
    urls: dict[str, str] = {}
    for line in MAPPING.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rel, url = line.split("\t", 1)
        urls[rel] = url
    return urls


def resolve(target: str, urls: dict[str, str]) -> str | None:
    """Map a link as written to an uploaded object, or None."""
    key = resolve_key(target, urls)
    return None if key is None else urls[key]


def resolve_key(target: str, urls: dict[str, str]) -> str | None:
    """The mapping key a link as written refers to, or None."""
    if ABSOLUTE.match(target) or target.startswith("#"):
        return None

    candidate = target.split("?")[0].split("#")[0].strip()
    # An absolute path inside the evidence directory is what the workflow tells
    # the agent to use; make it relative again.
    prefix = str(ROOT)
    if candidate.startswith(prefix):
        candidate = candidate[len(prefix):]
    while candidate.startswith("./"):
        candidate = candidate[2:]
    candidate = candidate.lstrip("/")

    for key in (candidate, f"output/{candidate}", f"evidence/{candidate}"):
        if key in urls:
            return key

    # Last resort: the file name alone, which is how an agent usually writes a
    # sibling capture. Ambiguity is refused rather than guessed.
    hits = [rel for rel in urls if Path(rel).name == Path(candidate).name]
    return hits[0] if len(hits) == 1 else None


def refs(doc: str, urls: dict[str, str]) -> list[str]:
    """Every file this report refers to, as mapping keys, in the order it names them."""
    found: list[str] = []
    for match in MARKDOWN.finditer(doc):
        rel = resolve_key(match.group(2), urls)
        if rel is not None and rel not in found:
            found.append(rel)
    for match in HTML_ATTR.finditer(doc):
        rel = resolve_key(match.group(3), urls)
        if rel is not None and rel not in found:
            found.append(rel)
    return found


def main() -> int:
    urls = load_mapping()
    by_url = {url: rel for rel, url in urls.items()}
    doc = REPORT.read_text(encoding="utf-8", errors="replace")

    # "Which files do I have to publish?" asked before the upload, when the
    # mapping still holds relative paths rather than URLs.
    if "--refs" in sys.argv[1:]:
        for rel in refs(doc, urls):
            print(rel)
        return 0

    missing: list[str] = []
    referenced: set[str] = set()

    def substitute(target: str) -> str | None:
        if ABSOLUTE.match(target) or target.startswith("#"):
            return target
        url = resolve(target, urls)
        if url is None:
            missing.append(target)
            return None
        referenced.add(url)
        return url

    def motion_for(url: str) -> str | None:
        """The animated copy published beside this recording, if there is one."""
        rel = by_url.get(url)
        if rel is None:
            return None
        return urls.get(f"motion/{rel.rsplit('.', 1)[0]}.avif")

    def on_markdown(match: re.Match[str]) -> str:
        head, target, tail = match.group(1), match.group(2), match.group(3)
        url = substitute(target)
        if url is None:
            return match.group(0)
        # A video cannot play in a comment, so the link takes the recording's
        # animated copy as its picture and keeps the recording as what it opens:
        # one element, in the place the report put it.
        path = target.split("?")[0].split("#")[0]
        motion = motion_for(url) if VIDEO.search(path) else None
        if motion is not None:
            label = head[:-1].lstrip("!")[1:-1]
            return f"[![{label}]({motion})]({url})"
        # A picture the report linked instead of embedded: the file is uploaded
        # and resolvable, so it is an embed that is missing one character. Only
        # a reference this run published -- `url != target` means it was a local
        # path a moment ago. A link to somebody else's host is left as written:
        # embedding it would put a foreign image in the comment on the strength
        # of a URL the report merely mentioned.
        if url != target and not head.startswith("!") and IMAGE.search(path):
            return f"!{head}{url}{tail}"
        return f"{head}{url}{tail}"

    def on_html(match: re.Match[str]) -> str:
        head, quote, target, close = match.groups()
        url = substitute(target)
        return match.group(0) if url is None else f"{head}{quote}{url}{close}"

    rendered = HTML_ATTR.sub(on_html, MARKDOWN.sub(on_markdown, doc))

    if missing:
        listed = ", ".join(sorted(set(missing)))
        print(
            f"::error title=Broken evidence links::the report references files that"
            f" were not captured: {listed}",
            file=sys.stderr,
        )
        return 1

    # The inline copy of a recording is how it is shown, not an artefact a report
    # is expected to cite: reporting it as "uploaded but not shown" would be noise
    # on every run that captured a video. Keyed on the key, not the URL, so a
    # prefix that happens to contain the word motion changes nothing.
    unreferenced = sorted(
        u
        for rel, u in urls.items()
        if u not in referenced and not rel.startswith("motion/")
    )
    if unreferenced:
        print("Uploaded but not shown in the report: " + ", ".join(unreferenced))

    RENDERED.write_text(rendered, encoding="utf-8")
    print(f"rendered {RENDERED} ({len(urls)} object(s) available)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
