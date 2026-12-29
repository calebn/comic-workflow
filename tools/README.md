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

The standard panel review requires explicit `face_likeness` observations for every visible character. For additional panel reviews, implement `art_tasks(frame)` and `art_cast(row, profiles)` in the review module. The first returns instructions keyed by assigned reviewer role. The second identifies the visible cast. The workflow includes both in the panel snapshot. The workflow runs the standard `face_likeness` check with `art_cast`. Validate the reports with `check_art(report, cast, check_fields)` and yield repair routes and findings from `art_repairs(report, cast)`.

For standalone studies, supply initial fields with `standalone_template()` and validate the completed evidence with `check_standalone(notes, check_fields)`. The standard standalone cast and face-likeness review also applies when these hooks are present.

Keep these modules importable without Blender. Raise a descriptive `ValueError` for an invalid shot or an incomplete observation. The model subprocess receives the campaign rules directory on its Python search path. Run it through the stage or geometry command.

## Prop handling

[Check the staged support and the ink](../Skills/campaign-comic/references/character-state.md#does-the-pose-carry-the-weight). Use the Blender interpreter for `tools/prop_views.py "$ed" "$panel"` before rough. The Script Supervisor must account for tracked props, additions and empty hands. Series rules can implement `staging.held_items(marks)` to return a mapping from additional item names to holders. Keep character-specific defaults in the campaign. See the [whole-body review](../Skills/campaign-comic/references/character-state.md#whole-body-trace) for beat fields and review records.

### Pose checks

`stage` calls `prop_views.py --skeleton` for shots with humanoids. Standard rigs follow the bone names in [pose_trace.py](pose_trace.py) and have deformed meshes with Foot.L and Foot.R vertex groups. Series rules may name nonhuman rigs in `staging.NON_BIPEDS` and supply additional projected figures through `staging.extra_chains(scene, spec)` as actor → chain → world points. Those figures still need visual review. Keep the studies private.

`rough` and `ready` read the current Blender hash, shot fingerprint, measured pose and projected trace. [Pose checks](pose_check.py) flag extreme bends and near intersections of selected limb and torso segments. They probe the set beneath each boot and compare shared actors in world coordinates. Contact tolerance is 6% of leg length and held-joint tolerance is 8%. These are adjustable screening heuristics in the code. Small gaps, twist, cloth, uneven ground, carried weight and intent require an alternate view and a visual read. No physics simulation or mesh collision proof is implied.

## Page design before blocking

Use the [private sequence record and design commands](../Skills/campaign-comic/references/page-design.md) after script approval. The selected boxes feed direction, photography and proof review. Keep the final layout manifest separate.

For an existing signed edition only, `page_design_migration` binds its script approval to its frozen `layout_review_migration` entry. The digest is SHA-256 of the concatenated ASCII script version and legacy proof digest. Only verification may reuse that exact pair. Never add an exception for new work.

## Page layout review

Use `Layout review.json` in a new or revised edition. The manifest describes drawn art on the final page, in proof pixels measured from the top left. Store one entry for each page. Page dimensions must match the proof image. Paths are relative to the manifest.

```json
{
  "pages": {
    "01": {
      "size": [1024, 1536],
      "proof": "Pages/01.png",
      "style": "traditional",
      "panels": [
        {"id": "S01-001", "source": "Panels/S01-001/clean.png", "box": [10, 10, 1004, 750], "fit": "crop"},
        {"id": "S01-002", "source": "Panels/S01-002/clean.png", "box": [10, 770, 1004, 756], "fit": "crop"}
      ]
    }
  }
}
```

Each `id` must match one panel in `panels.tsv` and occur exactly once on its indexed page. Each `box` gives `[left, top, width, height]`. Use the actual drawing frame. `crop` fills the entire frame with cropped art. `contain` fits the source image inside the frame, preserving its aspect ratio and centering it. `exact` fills a frame that matches the source aspect ratio. Omit solid backgrounds and empty backing layers. The measurement uses the union of the artwork's actual rectangular footprints so overlap cannot artificially increase coverage. The tool checks placement geometry. Inspect the proof for empty areas inside a painting, clipping masks, and reading order.

Run the inspection command.

```sh
.lettering/bin/python tools/layout_review.py "$ed/Layout review.json" --inspect
```

The report gives actual panel bounds, frame fill, page coverage, largest empty rectangle and layout findings. It flags coverage below 85%, contain-fit coverage below 90% of a frame, overlap, and `style: "nontraditional"`. Empty rectangles covering at least 6% of the page trigger a finding when they span at least 10% of both page dimensions. Long blank strips also trigger when they span 75% of one dimension and 7.5% of the other. These are screening thresholds for modest gutters and margins. Review the actual composition as well.

For a deliberate exception, add a `reason` to its page record describing the storytelling purpose. Add a `review` object with `reviewer`, `page` and `phone` strings for the reviewer's name and actual full-page and phone observations. Copy the page's current `digest` from `--inspect` into `review.digest` after writing the reason. The digest binds the placement, source artwork, reason, and final proof. A changed input requires another review. Run the command without `--inspect` to verify the manifest against `panels.tsv` and `Pages/`. For a separate candidate folder, use `--index` and `--pages-dir` to name those inputs explicitly. `comic issue` requires the manifest for delivery.

During migration to this workflow, `Campaign/production.json` may record `layout_review_migration` for exact edition paths that passed the prior signed proof checks. Each value is a frozen SHA-256 digest of the actual signed page proofs, panel index, reader layout and review records. Any change to those inputs requires a complete layout manifest. Never add new migration entries to bypass the layout review on new or revised pages. Unsigned historical editions can be inspected using their existing files.

## Hero rigs, passes, LoRA training, and panel inking

These tools stay importable under system Python without Blender, Pillow, NumPy, or `mflux` installed:

- **`tools/hero_rigs.py`** — Validates and builds MPFB2 hero `.blend` rigs from a JSON spec (`validate` and `build` subcommands with `--spec`, `--out`, `--actors`, `--assets-root`, `--mpfb-data`, `--turnarounds`, `--base-turnarounds`, `--turnaround-views {default,4angle}`), writing `heroes_receipt.json` with SHA-256 hashes. Includes armature-weighted `billowy_sleeves`, ear-vertex-anchored `earrings` (`anchor_to_ears`, `"lobe"`/`"tip"`), cloak-clearing `archery_carry` (`cloak_clearance`, `side_shift`, `back_shift`), `hand_and_eye_clasp` (`build_hand_and_eye_clasp`, splayed thumb viewer-left, 4 upright graduated fingers, centered almond eye), surface-projected `brow_scar`, `round_beard` (`reshape_rounded_beard`), `child_tweaks`, `rigid_cluster` locked hat/prop assemblies, `tuck_under_hat` hair tucking, woven trim fringe tabs on `_build_scarf_mesh`, and optional `ink_backplate` specs on `"blend"` / clasp attachments (`build_ink_outline_backplate`).
- **`tools/render_passes.py`** — Exports aligned Cycles `lit.png`, Raw `depth.png`, Freestyle `lineart.png`, per-actor `mask_<Actor>.png`, optional `--props` masks, and optional `--overlay-props "Name=Pat1+Pat2"` 2x-supersampled Lanczos-downsampled transparent comic-ink RGBA overlays (`overlay_<slug>.png` with Blender `is_holdout` occluders, scene lighting, cel-quantized shading, and material-ID/crease contour ink) plus `passes.json` (with `prop_overlays` bboxes and SHA-256 hashes). Matches both `<Actor>` and `MPFB_<Actor>` armatures, records `camera_azimuth_deg`, `head_azimuth_deg`, `head_view`, and `head_bbox`, and erases background Freestyle strokes behind `--lineart-exclude` meshes.
- **`tools/preflight_scene.py`** — Pre-ink 3D verification gate (`--blend`, `--spec`, `--cel-guide`, `--passes-manifest`, `--out`) checking bone-to-prop `contacts`, signed hand-to-surface `surface_contacts`, BVH `collisions`, `cel_guide.png` `prop_readability`, and camera-raycasted `required_scene_elements` (`min_px`, `max_dark_fraction`), exiting `2` on errors.
- **`tools/prompt_builder.py`** — Pure-Python Edition 5 prompt builder and 3D anatomical side projector (`project_anatomical_side`, `resolve_asymmetric_prop`, `compose_character_prompt`). Uses `DEFAULT_E5_STYLE_PREFIX` (`pop_B_ink_luminous`, `tmr_e5_ink` hand-inked scratchboard hatching with golden-orange rim highlights and cool slate-indigo shadows), projects anatomical `L`/`R` props into viewer space from `camera_azimuth_deg`, splits full/pass1/pass2 prompts via `--pass` (`full|pass1|pass2`), `asymmetric_props[].pass_scope`, and `raised_hood_appearance`/`raised_hood_hair` overrides when `hood_state == "raised"`, and enforces positive-only phrasing, stray-candlelight checks (`scene_has_candle`), and Pass 3 macro-trigger guards (`validate_prop_prompt`).
- **`tools/compile_panel_spec.py`** — Pure-Python deterministic compiler (`--shot`, `--profiles`, `--passes-manifest`, `--out-spec`, `--out-invariants`, optional `--continuity`, `--identity`, `--packet`) with strict unknown-key rejection on shot specs (`shot_spec`, `pass1`, `actors[*]`, `props[*]`). Supports `--packet <packet.json>` ingestion, independent head-orientation rear-facing Pass 2 guards (`rear_head_azimuth_deg=115.0`), Pass 3 `mode: "generative" | "deterministic_overlay"`, mandatory critical craft check `pose_and_silhouette_fidelity`, optional `required_scene_elements` (`required_scene_geometry:<name>`), and explicit critical `actor_expression:<actor>` invariants whenever an actor has a non-empty `expression`. Defaults `pass1.image_strength=0.27` and `pass1.steps=10`, expands Pass 3 prop crops adaptively via `min_crop_px=220` when `pad_px` is omitted, applies calibrated `cel_inside_mask` defaults (`style_scale=1.0, steps=11, image_strength=0.48, dilate_px=3, feather_px=1.5, guide_blend=0.0`), rejects Pass 3 macro/bokeh triggers unless `allow_macro_triggers=true`, and emits `panel_ink.json` and structured `invariants.json` checks.
- **`tools/checkpoint_assets.py`** — Portable asset checkpointer and bundle verifier (`--manifest <spec.json> --out <bundle_dir>` and `--verify <bundle_dir>`). Packages hero `.blend`/specs/turnarounds into `Models/MPFB/<HeroName>/`, character and style LoRAs into `Models/LoRAs/<LoraName>/`, optional pinned environment lockfiles/specs into `Environment/`, optional `model_revisions` metadata, rewrites every `lora_path` and `style_lora.path` in `Characters/render_profiles.json` to bundle-relative POSIX paths (rejecting absolute paths and `scratch` segments), and writes/verifies SHA-256 checksums and byte sizes in `checkpoint_manifest.json`.
- **`tools/train_lora.py`** — Prepares `dataset/` + `train.json` from a curated character JSON `--spec` or a Series Style `--panels-tsv` + `--panels-dir`, optionally runs `mflux-train` (`--prepare-only`, `--train`, `--mflux-bin`, `--mflux-root`), and safely extracts checkpoint `.zip` archives into `loras/` + `lora_receipt.json` (`--extract-only RUN_DIR`).
- **`tools/ink_panel.py`** — Runs the two-pass (plus optional Pass 3 prop micro-crop or `mode="deterministic_overlay"` local-lighting/ink-floor-matched composite) Apple Silicon `ZImage` panel inking pipeline from a JSON `--spec` (`passes_manifest` or explicit `lit`, `lineart`, `masks`, with multiple-of-16 panel dimensions):
  1. Converts `lit.png`, `lineart.png`, and actor masks into a flattened, darkened `cel_guide.png` and computes non-overlapping square actor head boxes (`square_head_box_from_bbox` from `passes.json` `actors.<Actor>.head_bbox` when `use_3d_head_bbox` is `true` [default], falling back to thresholded `v > 128` mask `compute_head_box` with `head_fraction` when absent or `use_3d_head_bbox: false`, honoring optional `pad_top_px` headroom on both paths for tall crowns, horns, or hats). `--prepare-only` writes `cel_guide.png` + `plan.json` without MLX, falling back to `sys.executable` when the `mflux` venv is absent and Pillow/NumPy are available; `--dry-run` validates spec, prompts, paths, and `bake_lora=false` only.
  2. Runs Pass 1 full-frame img2img with `style_lora` and unbaked weights (`bake_lora=false`), Pass 2 per-actor head refinement (optional `guide_blend` and stacked `[style_lora, character_lora]` with `style_scale` defaulting to `1.0`, grouped by LoRA stack to avoid redundant model reloads), and optional Pass 3 targeted prop micro-crop refinement (`props` resolved against `prop_masks` and `prop_bboxes`), compositing heads and props in spec order with `composite_head_opaque_interior` so dilated silhouettes stay 100% opaque while outer edges feather smoothly (`box_margin_px` auto-defaults to `max(0, min(20, pad_px - dilate_px // 2))` and skips edges flush with the canvas border). Writes `ink_receipt.json` with input, LoRA, and output SHA-256 hashes and timings. Pass `--mflux-python` or `--mflux-root` to override `runtime.mflux.resolve_mflux_bin("python")`. Prompts reject negative phrasing traps (`no`, `not`, `without`, `never`, `avoid`, and negative contractions such as `do not`, `don't`, `cannot`, `can't`) unless `allow_negative_phrases` is `true` because `Z-Image-Turbo` (`guidance=0.0`) activates forbidden tokens.
- **`tools/panel_tournament.py`** — Unattended multi-seed panel tournament runner, binary invariant scorer, and Golden Benchmark TSV tracker (`--spec`, `--invariants`, `--out`, `--seeds`, `--judgments-dir` or `--judge-cmd`, `--benchmark-tsv`, `--dry-run`, `--skip-render`, `--summarize-tsv` with `--min-pass-rate`). Renders each seed deterministically (skipping seeds with an existing `final_composite.png` for crash-safe idempotency), scores candidate judgments, copies the winning composite to `winner.png`, writes `tournament_receipt.json`, and atomically appends rows to the Golden Benchmark TSV.

Pipeline ownership and calibration rules:
- Keep facial landmarks (scars, eyes, expressions) in Pass 2 (`guide_blend`), while rigid props use Pass 3 `cel_inside_mask` (with `ink_backplate` + grouped `--props "Name=Mesh+Mesh_InkBackplate"` and tight `dilate_px=1, feather_px=1.0` when small Freestyle-excluded props need crisp ink outlines).
- Calibrate `image_strength` to `mflux` preservation semantics (`init_time_step = max(1, int(steps * image_strength))`; `time_steps = range(init_time_step, steps)`), keeping Pass 1 in `0.25-0.28` (`PASS1_MAX_IMAGE_STRENGTH = 0.34`) for organic drapery, Pass 2 `guide_blend` low (`0.05-0.14`) whenever Pass 1 shifts hats or horns to prevent double-exposure silhouettes, and Pass 3 `cel_inside_mask` in `0.40-0.54` (6-7 steps at `steps=11`, with `render_passes.py` masking background Freestyle lines behind excluded foreground props) so rigid micro-props preserve exact 3D counts, digits, and spokes with true hand-inked linework rather than raw cel sticker pastes (`0.58+`). Validate pipeline defaults against held-out unseen camera angles and poses rather than tuning solely on one panel.

### Per-actor portrait style

In a character profile, set `style_lora_path` to a `.safetensors` file relative to the profile catalog. Include extra portrait weights in the checkpoint's `loras` map. The compiler uses that file for the actor's Pass 2 head crop. Actors without a custom style, the full scene and generated props keep the panel style.

Set `pass2_style_prefix` to the portrait adapter's trigger and style description. Omit it to inherit the shot prefix, or use an empty string to omit the prefix on that head.

Set `style_scale` and `pass2_guide_blend` in the profile to tune the crop. The shot's actor fields `style_scale` and `guide_blend` take precedence, including zero. Without either setting, the compiler uses 0.50 for style and 0.18 for the guide. A style scale of zero disables the style for that head.

Check `loras.actor_style_loras` in the dry run or receipt for each active override's path, scale and SHA-256. The prepared plan also lists each crop's effective `lora_paths` and `lora_scales`.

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
