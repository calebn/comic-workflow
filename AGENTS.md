# Comic workflow

This repository owns production tools and review skills. Keep story decisions, cast data, private evidence and approved artwork in the campaign workspace. For work on a comic, use the [campaign-comic skill](Skills/campaign-comic/SKILL.md) and the parent campaign's instructions.

Run `python3 -m unittest discover -s runtime` and the [standalone checks](tools/README.md). Run the campaign regression suite from a populated Studio before updating its pin. For a campaign checkout read `../Campaign/Direction.md` before producing art. Check new public files for private data and credentials. The ignored Art, Issues, Examples, Private and DVC cache directories can contain irreplaceable files. Never clean them as part of a tool update.
