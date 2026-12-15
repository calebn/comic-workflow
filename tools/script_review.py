"""Keep the user-facing draft and each explicit editorial decision together."""

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from read_story import reading_view

ROOT = Path(__file__).resolve().parents[1]
FIRST = ROOT / "Issues/001 - Five Hours Left"
ARCHIVE = {FIRST, FIRST / "Edition 2"}
DEMO = ROOT / "Examples/Gate"


def draft(issue):
    path = issue / "Story.md"
    if not path.is_file():
        raise ValueError(
            "Write Story.md and present the script for user approval first"
        )
    text = path.read_text(encoding="utf-8")
    reading_view(text, "captions")
    if text.splitlines().count("## Reading draft") != 1:
        raise ValueError("Keep one Reading draft")
    body = re.split(
        r"^#{1,2} ",
        text.split("## Reading draft\n", 1)[1],
        maxsplit=1,
        flags=re.MULTILINE,
    )[0].strip()
    pages = re.findall(r"^### (\d+) · .+", body, re.MULTILINE)
    if (
        not pages
        or pages != [str(i + 1) for i in range(len(pages))]
        or "Replace these instructions" in body
    ):
        raise ValueError(
            "Replace the template with consecutive pages starting at ### 1 · Title"
        )
    return text.splitlines()[0] + "\n\n" + body + "\n"


def revision(issue):
    root = issue / "Script review"
    count = max(
        (int(p.name) for p in root.glob("[0-9]*") if p.is_dir() and p.name.isdecimal()),
        default=0,
    )
    return root / f"{count:03d}"


def version(issue, folder, text):
    issue = issue.resolve()
    scope = issue.relative_to(ROOT) if issue.is_relative_to(ROOT) else issue
    return hashlib.sha256(f"{scope}\n{folder.name}\n{text}".encode()).hexdigest()


def present(issue):
    text = draft(issue)
    folder = revision(issue)
    path = folder / "Script.md"
    if (
        not path.exists()
        or path.read_text(encoding="utf-8") != text
        or (folder / "decision.json").exists()
    ):
        folder = folder.parent / f"{int(folder.name) + 1:03d}"
        folder.mkdir(parents=True)
        path = folder / "Script.md"
        path.write_text(text, encoding="utf-8")
    return version(issue, folder, text), path


def current(issue):
    folder = revision(issue)
    path = folder / "Script.md"
    text = draft(issue)
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        raise ValueError("Present the current script and wait for user approval")
    return folder, version(issue, folder, text)


def check_reply(action, reply):
    if not reply or not reply.strip():
        raise ValueError("Record the user's actual reply")
    if action == "approve" and reply.strip().casefold().rstrip(".!") not in {
        "approve this script",
        "i approve this script",
        "i approve the script",
        "script approved",
    }:
        raise ValueError(
            "Ask the user to select ‘Approve this script’ or give revision notes"
        )


def decide(issue, action, token, reply):
    folder, expected = current(issue)
    if token != expected or action not in ("approve", "revise"):
        raise ValueError("Use the version shown to the user for the current draft")
    check_reply(action, reply)
    record = {
        "version": token,
        "decision": action,
        "reply": reply,
        "time": datetime.now(timezone.utc).isoformat(),
    }
    with (folder / "decision.json").open("x", encoding="utf-8") as out:
        json.dump(record, out, ensure_ascii=False, indent=2)
        out.write("\n")
    return (
        "Script approved"
        if action == "approve"
        else "Revise the script, present it again and wait"
    )


def require_script(issue):
    issue = issue.resolve()
    if issue in ARCHIVE or issue == DEMO:
        return None
    folder, expected = current(issue)
    path = folder / "decision.json"
    record = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if record.get("version") != expected or record.get("decision") != "approve":
        raise ValueError("Waiting for explicit user approval of this script revision")
    check_reply("approve", record.get("reply"))
    return expected
