# Configure a comic

The tools resolve settings relative to the checkout containing them. Place the workflow in a directory named `Studio` beside `Campaign`. An independent workflow checkout uses the standard review process and built-in typefaces. Run commands from Studio.

## Series settings

Start with [a title and a reader slug](../README.md#start-another-comic). These additional fields in `Campaign/style.json` are optional.

| Field | Meaning |
| --- | --- |
| `title`, `author`, `creator` | Series and PDF credits. The gallery escapes the series title for HTML. |
| `reader_slug` | One lowercase route segment for the optional panel reader. Use letters, digits and internal hyphens. |
| `portrait_prefix` | Prefer the first reference under this prefix. Otherwise the first reference is the portrait. |
| `fonts` | Map `Voice`, `Story` and `Impact` to TrueType files relative to Studio. Omitted roles use built-in fonts. Boards use the Voice font or ReportLab’s bundled Vera Bold. |
| `introductions` | Map each introduction role to a font and fill. For `Nameplate`, add `echo` and `subtitle_size`. Write the text as `Name\|Role` with a vertical bar between the fields. Use `treatments` keyed by name to override colors, font, caps, edge, rule, rise or slant. |
| `sound_trails` | Map a Sound phrase to one `[dx, dy, scale, degrees]` entry per word. Offsets start at the lettering position with positive Y down. |
| `palette` | Hex colors for `ink`, `paper`, `accent`, `caption`, `plaque`, `border`, `outline` and `board`. |
| `labels`, `in_art` | Extra lettering roles that render as labels and roles permitted to appear in the illustration without coordinates. |
| `label_phrases` | Map an exact phrase to its display role for existing lettering records. Prefer an explicit role for new lettering. |

The standard proof grid is 1024 × 1536. Each actor in `Art/Characters/Identity.json` needs a list of `references` relative to Studio and a `traits` object. Give each trait a `value` and a `guide`. Keep the registry in sync with the campaign's public identity guide when using the managed runtime.

## Production settings

`Campaign/production.json` can be empty for a local project. Set `master` to the cast file relative to `Art/Models` if it differs from `Cast.blend`. The managed runtime also reads the active `edition`, `proof_page`, and storage configuration. Keep keys in a credential manager.

New issues always require script approval. Omit historical exceptions for a new series. The optional `archives` map names exact directories under `Issues/` with the value `proofs` for archived proof receipts or `unreviewed` for a preserved edition without review records. The optional `archive_stories` map links archived editions to historical scripts under `Issues/`. New editions always use their local `Story.md`. The optional `examples` list names exact historical studies under `Examples/`. Treat changes to these settings as changes to approval policy. They never apply to child editions.

## Custom model and review rules

Set `"rules": true` only in a trusted campaign. This loads Python code from `Campaign/rules/__init__.py`. Import the modules your series uses there, for example `from . import review`. Only the named modules below participate. The ordinary cast, movement, storyboard, approval, proof and independent review checks run without custom rules.

| Module | Contract and callers |
| --- | --- |
| `staging` | [Scene checks](scene_review.py) call `shot_inputs` for model hashes, `render_inputs` for extra receipt fields and `check_transfer` for connected poses. [Positions](positions.py) uses `VARIANTS` and `costume_marks`. [Character state](character_state.py) calls `verify_pose`. |
| `review` | [Panel review](panel_review.py) adds `frame_details(spec)` to the snapshot, appends `staging_prompt(frame)`, displays `review_label(frame)` and calls `review_staging(report, frame, check_fields)` to validate the observations. |
| `details` | [Geometry](geometry.py) uses `OWNERS`, `check_cast`, `needs_guide`, `archive_pose`, `assets`, `projection`, `costume_pass`, `renderer` and `check_design` to plan, fingerprint and render rigid features. Keep artist-specific model input files and the approval criteria in the campaign. |

For additional panel reviews, implement `art_tasks(frame)` and `art_cast(row, profiles)` in the review module. The first returns instructions keyed by assigned reviewer role. The second identifies the visible cast. The workflow includes both in the panel snapshot. Validate the reports with `check_art(report, cast, check_fields)` and yield repair routes and findings from `art_repairs(report, cast)`.

For standalone studies, supply initial fields with `standalone_template()` and validate the completed evidence with `check_standalone(notes, check_fields)`. Series without these hooks keep the standard review.

Keep these modules importable without Blender. Raise a descriptive `ValueError` for an invalid shot or an incomplete observation. The model subprocess receives the campaign rules directory on its Python search path. Run it through the stage or geometry command.

## Prop handling

[Check the staged support and the ink](../Skills/campaign-comic/references/character-state.md#does-the-pose-carry-the-weight). Use the Blender interpreter for `tools/prop_views.py "$ed" "$panel"` before rough. The Script Supervisor must account for tracked props, additions and empty hands. Series rules can implement `staging.held_items(marks)` to return a mapping from additional item names to holders. Keep character-specific defaults in the campaign. See the [whole-body review](../Skills/campaign-comic/references/character-state.md#whole-body-trace) for beat fields and review records.

### Pose checks

`stage` calls `prop_views.py --skeleton` for shots with humanoids. Standard rigs follow the bone names in [pose_trace.py](pose_trace.py) and have deformed meshes with Foot.L and Foot.R vertex groups. Series rules may name nonhuman rigs in `staging.NON_BIPEDS` and supply additional projected figures through `staging.extra_chains(scene, spec)` as actor → chain → world points. Those figures still need visual review. Keep the studies private.

`rough` and `ready` read the current Blender hash, shot fingerprint, measured pose and projected trace. [Pose checks](pose_check.py) flag extreme bends and near intersections of selected limb and torso segments. They probe the set beneath each boot and compare shared actors in world coordinates. Contact tolerance is 6% of leg length and held-joint tolerance is 8%. These are adjustable screening heuristics in the code. Small gaps, twist, cloth, uneven ground, carried weight and intent require an alternate view and a visual read. No physics simulation or mesh collision proof is implied.

## Verification

Run the standalone suite with ImageMagick 7, Python 3.12 and [uv](https://docs.astral.sh/uv/). The series test creates a separate comic in a temporary checkout, renders a PDF, and checks that the cast, lettering and approval exceptions stay local.

```sh
uv venv --python 3.12 .venv
uv pip sync --python .venv/bin/python --require-hashes runtime/lettering.lock
.venv/bin/python -B -m unittest discover -s runtime
.venv/bin/python -B -m unittest discover -s tools
```

After restoring a campaign, run its regression suite from Studio using its lettering environment.

```sh
PYTHONPATH=tools .lettering/bin/python -B -m unittest discover -s ../Campaign/tests
```

For actual production checks, install ImageMagick 7 and Poppler. Run the campaign doctor and verify the approved proof. See the [preview guide](../Skills/campaign-comic/references/preview.md) for the optional browser and hosting setup.
