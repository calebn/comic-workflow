# Comic workflow

This repository owns production tools and review skills. Keep story decisions, cast data, private evidence and approved artwork in the campaign workspace. For work on a comic, use the [campaign-comic skill](Skills/campaign-comic/SKILL.md) and the parent campaign's instructions.

## Using any agent

Start with the series root `AGENTS.md` when working on a comic. If your tool skips automatic discovery, open these files directly. A skill name such as `$campaign-comic` means read and follow the matching `SKILL.md`. Use [the pinned workflow](Skills/campaign-comic/SKILL.md) and the series skills under `Campaign/skills/<name>/`. Resolve links from the original document, even when you entered through a shortcut. Provider metadata such as `agents/openai.yaml` supplies optional display names and prompts.

Run `./comic` commands from the series root and Studio commands from `Studio/`. Use the available shell, image viewer and art tools. If a required capability is unavailable, record what remains pending. Never infer a visual pass from a file check.

Use separate reviewers for independent judgments. If your tool cannot delegate, prepare private review packets for other people or independent sessions. Give blind reviewers only the inputs their role permits. Keep approval pending until the required reviewers return evidence for the exact files. A second pass by the author cannot count as independent review.

## Maintaining the workflow

Use the [project layout](Project%20layout.md) for new series. Run the [file checks](Project%20layout.md#check-a-checkout) before reorganizing assets and after saving. Keep original sources, generated files, and published pages separate.

Run `python3 -m unittest discover -s runtime` and the [standalone checks](tools/README.md). Run the campaign regression suite from a populated Studio before updating its pin. For a campaign checkout read `../Campaign/Direction.md` before producing art. Check new public files for private data and credentials. The ignored Art, Issues, Examples, Private and DVC cache directories can contain irreplaceable files. Never clean them as part of a tool update.
