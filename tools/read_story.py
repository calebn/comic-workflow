"""Print the narrator's lines or the story without narration for editorial review."""

import argparse
import re
from pathlib import Path


def reading_view(story: str, mode: str) -> str:
    lines = story.splitlines()
    heading = "## Reading draft"
    if heading not in lines:
        raise ValueError(f"Missing {heading}")
    start = lines.index(heading) + 1
    output = []
    page = None
    has_content = False
    for number, line in enumerate(lines[start:], start + 1):
        text = line.strip()
        if text.startswith(("# ", "## ")):
            break
        if not text:
            continue
        if text.startswith("### "):
            page = text
            continue
        has_content = True
        caption = re.fullmatch(r"\*\*Caption\*\* — (.+)", text)
        if re.search(r"\*\*[^*]*caption\*\*", text, re.I) and (
            not caption or re.search(r"\*\*[^*]+\*\* —", caption[1])
        ):
            raise ValueError(f"Use a separate **Caption** — text line at line {number}")
        if bool(caption) == (mode == "captions"):
            if page:
                output.append(page)
                page = None
            output.append(caption[1] if caption else line)
    if not has_content:
        raise ValueError(f"Empty {heading}")
    return "\n".join(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("captions", "without-captions"))
    parser.add_argument("story", type=Path)
    args = parser.parse_args()
    try:
        print(reading_view(args.story.read_text(encoding="utf-8"), args.mode))
    except (ValueError, OSError) as error:
        parser.error(str(error))
