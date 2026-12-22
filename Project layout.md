# Comic project layout

Each series has its own checkout. Git holds the series rules, templates, and released pages. The Studio submodule supplies the shared production tools. Start with the [new series instructions](README.md#start-another-comic). A local project can start with a script and built-in fonts. Projects with managed storage use DVC for private artwork and working editions.

## Where files belong

| Path | Contents | Storage |
| --- | --- | --- |
| `README.md`, `Issue guide.md`, `AGENTS.md` | Reader entry, production workflow, and project instructions | Git |
| `.agents/skills/<name>` | Relative links to the shared workflow and series skills | Git |
| `comic` | Series launcher copied from [starter/comic](starter/comic). The checker lives in [runtime/files.py](runtime/files.py). | Git |
| `Campaign/` | Series bible, direction, identity profiles, style, production settings, and asset pointers | Git |
| `Campaign/rules/`, `Campaign/tests/`, `Campaign/skills/` | Series checks, regression tests, and reviewer instructions | Git |
| `Templates/` | Blank story, writing, and panel records | Git |
| `Issues/NNN/` | One approved public release per issue | Git |
| `Studio/runtime/`, `Studio/tools/`, `Studio/Skills/` | Shared workflow at the pinned revision | Studio Git |
| `Studio/Art/` | Reusable source images, design references, models, sets, and fonts | Private, optionally DVC |
| `Studio/Issues/` | Working editions, generated files, and review history | Private, optionally DVC |
| `Studio/Examples/` | Reproducible production examples used by tests | Private, optionally DVC |
| `Studio/Private/` | Local notes and preview records. Back up separately. | Local only |

Keep recordings, transcripts, and raw session exports in a separate private archive. Keep credentials in the credential manager. For managed storage, the private save covers only the three DVC directories above.

## Shared art

| Under `Studio/Art/` | Put here |
| --- | --- |
| `Sources/` | Original portraits, maps, photographs, and supplied designs. Preserve the originals. |
| `Characters/` | Character sheets, the production identity profiles, and reference cards |
| `Lettering/` | Font files and licenses |
| `Locations/` | Location cards that identify the set and its state |
| `Models/` | Editable Blender masters, build scripts, and reusable model packages |
| `Models/Exports/` | Portable GLB exports of the base models. A versioned model package keeps its own exports. |
| `Models/Atelier/` | Optional collection of detailed cast models and action studies. |

Use one directory per new model package. Keep the editable master and build instructions together. Put renders in `Views/`, generated pose data in `Measurements/`, and comparisons and verdicts in `Review/`. Give related files the same stem, such as `Reach.blend`, `Measurements/Reach.json`, and `Views/Reach-1.png`. Keep older studies that a review cites.

## Working editions

Start with `Campaign/production.json`. Its `edition` path is relative to Studio. A higher folder number can belong to an experiment. Use the configured edition for production checks.

A new issue can start in `Studio/Issues/NNN - Title/`. Use `Edition N/` inside it for a separate revision. Paths below are relative to the edition. A folder becomes necessary when its stage begins.

| Stage | Inputs and records | Generated work |
| --- | --- | --- |
| Writing | `Story.md`, `panels.tsv` | `Script review/` |
| Staging | `Scenes/`, indexed shot specifications in `Blocking/` | Matching boards, `Geometry/`, `Photography/`, and `Roughs/` |
| Illustration | `Studies/`, `Art/`, and panel instructions | `Panels/<panel-id>/`, `Census/`, `Passes/`, and `ReviewRounds/` |
| Assembly | `Lettering/`, `reader-layout.json`, and `Layout review.json` | `Pages/`, `Read.html`, and proof files |
| Issue-specific work | `Production/` | Build scripts, experiments, and dated or versioned outputs |

Keep the shot path in `panels.tsv` current. A geometry folder identifies the exact rendering inputs. Preserve earlier versions while receipts point to them. A generated image can be the source for a later review.

## Published issues

Use three digits for each issue directory. Each released `Issues/NNN/` contains a README, `Cover.png`, and `reader-layout.json`. Each layout entry needs a matching pair, starting with `Pages/01.png` and `Lettering/01.json`. Keep working files and review notes private.

## Agent setup

For an existing comic, keep the series instructions in `AGENTS.md` and link to [the shared instructions](AGENTS.md#using-any-agent). The [starter](starter/AGENTS.md) shows the paths as they appear in a series. Keep the shared skill in Studio and each series skill in `Campaign/skills/<name>/SKILL.md`. Put provider settings in the skill’s optional `agents/` directory. Keep personal skills and private sources outside the series repository.

Declare the required skills in `Campaign/production.json`. A new series starts with `"agent_skills": ["campaign-comic"]`. To add a series skill such as `wardrobe`, add its name to the list and link its directory from the series root.

```sh
ln -s ../../Campaign/skills/wardrobe .agents/skills/wardrobe
./comic files
```

Both file checks validate the series entry point, declared skill links and local file references in the skill instructions. A missing or misdirected link needs repair even if the agent can open the original file. Use a checkout that preserves symbolic links. Older series without `agent_skills` keep their existing file checks.

## Check a checkout

Run the checks from the series root after initializing the Studio submodule. The [starter launcher](starter/comic) runs them without installing dependencies or downloading private files. For a series with a custom launcher, run `python3 -B Studio/runtime/files.py` directly. Add `--production` to include private files.

The public check requires `Campaign/style.json`. Add `edition` in `Campaign/production.json` to check the script and panel index. Add `master`, `proof_page`, fonts and character references as you create them. Managed storage also requires `Campaign/Identity.json` and `Campaign/assets.lock`. Keep custom rules disabled unless you trust the series code. The geometry check loads that code when `rules` is enabled.

| Command | What it checks |
| --- | --- |
| `./comic files` | Missing Git files, core campaign configuration, and the cover, layout, pages, and lettering for each public issue. Works without a private asset restore. |
| `./comic files --production` | Also checks missing Git files inside Studio, the local DVC inventories, configured master, identity references, fonts, active story, proof page, and indexed shots. Once those files are present, it resolves current geometry paths for configured editions and examples with plans and campaign rules. |
| `./comic doctor` | For managed projects, checks the working profiles and staging, then reproduces the configured proof. |

The file checks are read-only. They print missing paths and exit with a failure status when files are missing or the inventory cannot be read. They check presence. They cannot certify image quality, approval, or the contents of a file. Unregistered work outside Git, saved DVC inventories, and the checked references needs its own backup.

For a fresh managed checkout, run `./comic setup` with private access. For an existing checkout, preserve local changes before using `./comic restore`. If only a versioned geometry path is missing, follow the [geometry workflow](Skills/campaign-comic/references/geometry.md) to regenerate it and review the overlay. Never copy an old receipt onto a changed view.

For managed projects, before `./comic save`, check each missing path against your intended moves. Update generators, links, and review references together. After saving, run the production check again and inspect the change to `Campaign/assets.lock`. Keep installed environments, DVC caches, and local recovery files out of Git.
