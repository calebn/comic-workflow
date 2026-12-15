# Comic workflow

Build a tabletop session into a comic. The workflow starts with a reading draft, records script approval, stages the action in Blender, and checks each panel against its neighbors before lettering.

[Campaign comic skill](Skills/campaign-comic/SKILL.md) · [Tool reference](tools/README.md) · [Runtime](runtime/README.md) · [The Mists Remember](https://github.com/calebn/the-mists-remember)

## Explore the tools

From this checkout, use the standard library with Python 3.12 to inspect commands and test the workspace controls.

```sh
python3 tools/comic.py --help
python3 -m unittest discover -s runtime
```

See [the standalone tests](tools/README.md) for the preview dependencies. Rendering requires the artwork and models for a campaign. The [remaining campaign-specific checks](tools/README.md#campaign-specific-rules) cover the original cast and earlier editions.

## Work on a campaign

Clone the campaign repository as your starting point. It pins a revision of this repository as its `Studio` Git submodule. Run `./comic setup` from the campaign root. It installs the locked dependencies, restores the DVC assets and compares a relettered page with its saved proof. For access requirements, see the [campaign setup](https://github.com/calebn/the-mists-remember#production-setup).

Work on tools and skills in this repository. Commit the tested code here first. Then update the campaign's Studio revision and verify it against the actual assets. Keep the public release, private working art and historical backups separate.

| Owner | Files |
| --- | --- |
| Workflow Git repository | `tools/`, `Skills/`, `runtime/` |
| Campaign Git repository | Creative decisions, identity profiles, published pages, templates, production settings, DVC pointers and the Studio revision |
| Private Space | Versions of `Art/`, `Examples/` and `Issues/` under the production prefix |
| Local machine | Keychain credentials, environments, DVC cache and temporary preview receipts |

## Validate a change

In a restored campaign, run `./comic doctor` from the campaign root. Run the full suite from Studio with `.lettering/bin/python -B -m unittest discover -s tools`. Use the [review procedure](Skills/campaign-comic/references/identity.md) for artwork. A successful page render checks the composition of saved art. A new illustration still needs visual review.
