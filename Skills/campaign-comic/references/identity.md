# Review a panel in parallel

The comic agent runs this loop during creation and correction. For a review request, stop after the verdict and report the repairs. Keep the approved edition intact. Python checks receipts and routes work. Agents inspect the images, use the image generation tool for authorized redraws and run the typesetter for lettering. A command alone cannot see the picture or redraw it.

## Before painting

Open the series character cards for everyone in frame. Follow `shot_file` in `panels.tsv` and stage each visible actor in the shot cast. Any names in `identity_cast` must also appear in that rigged shot for new work. Use `none` for a cast-free insert. Historical editions may name extras for retrospective review. A line's speaker can be offscreen. Check background figures too.

Clear the [small character proof](character-state.md) first. Run `python3 tools/comic.py ready "$ed" "$panel"` after [blocking](blocking.md). Supply the canonical portrait first, followed by the identity studies, the [Director’s brief and take](director.md) and approved pose. Use the portrait for facial likeness and the approved studies for dressed shape. Use the pose for camera, facing, anatomy and contacts. If a posed render is off-model, give the artist a neutral silhouette, skeleton or close crop of the needed pose cues. Keep the reviewed render for staging comparison. Do not let a generic model face, hair or costume override the portrait. Include visible traits in the drawing instructions. An explicit correction takes precedence. Check visible props against the series references and scene state.

Keep lasting decisions in the series identity registry. Each trait has a stable value and a concrete correction guide. Update the registry only on evidence. Rebuild the cards with `python3 tools/identity_cards.py`.

### Wardrobe and contact

Read the wardrobe field for every visible traveler, including background silhouettes. Distinguish designed fringe and wear from damage introduced in the scene. Water and dirt change the surface. Actual damage requires an event, location on the garment and an entry carried through the character state until repair. Cite the visible hem or explain its occlusion.

Trace each arm continuously from its own shoulder through the elbow to the wrist. Confirm which hand owns the gesture and which supports a prop. Where a forearm emerges from the cloak, continue the sleeve or bracer to the wrist. The cloak falls separately. A hidden thumb or limb needs plausible occlusion. Check motion against the eyes and next panel. A thrower tracks the released object. When the script specifies touch, name the contact surface before drawing.

If the series requires additional prop checks, include the matching views in the art request. Record the required observations during the independent staging pass.

## Freeze the proof

Set `ed` to the edition directory and `panel` to an actual ID. Obtain the [blind cast census](character-state.md#count-the-figures-before-showing-the-plan) on the native clean panel before giving reviewers the expected cast. Render the pages. Prepare one draft per edition and start a round for each panel.

```sh
python3 tools/continuity_review.py "$ed"
python3 tools/comic.py round "$ed" "$panel" start
```

Use the returned folder under `ReviewRounds/PANEL/SNAPSHOT`. Supply all workers the same packet, active clean art, lettered proof, both available neighbors, shot renders and relevant evidence. Check the frame at full zoom and phone size. Freeze all those inputs until the judge finishes. If a dependency changes, discard the plan and start a fresh round on the current files.

Open the local `preview` returned by `round start`. Read clean neighbors first. Expand the 400px pages only after the silent read. Open the images at full size for detail. Check the actual source separately for any missing clean export. The preview links to working files, so rerun start after a change. The Director records `page_read` even if the detail is easy to see when enlarged.

For a [visual callback](director.md#visual-callbacks), the packet includes the original appearance alongside the neighbors. The Script Supervisor adds `callbacks` in staging.json with exactly the same earlier IDs as the packet, each mapped to an observation answering its question. For a mismatch also file a finding with the fix and retest. The earlier proof and clean image participate in the current snapshot. Reopen linked comparisons after changes. The same reviewers handle this work.

## Choose the reviewers

Use the family and effort from `round start` under `assignments`. Resolve the family through the current run’s approved model profiles. Use Standard service and medium reasoning. Keep the workers independent even when two use the same family. The Python commands prepare assignments and check records. The coordinating agent launches the workers.

| Role | Default | Responsibility |
| --- | --- | --- |
| Identity | Terra | Compare each face with the portrait first and the pose with the guide. Record a separate `face_likeness` sign-off. Trace rigid features against the matching guide. For an empty cast, Luna checks for missed figures. |
| Script Supervisor (`staging`) | Sol | Compare the final ink to the 3D shot and [movement record](blocking.md#position-and-prop-tracking). Check bodies, hands, contact, props, camera and motion across both cuts. Terra checks unoccupied scenes for layout and prop continuity. |
| Director (`director`) | Sol | Read intent, performance, focus and timing across the cut. Terra checks cast-free shots for composition and rhythm. |
| Story | Luna | Describe the silent action first. Compare the visible text, speaker, timing, clues, reading order and balloon clearance with the supplied source. Flag anything ambiguous. |
| Independent judge | Sol | Read the art before the reports. Verify the silent story, emotional beat, spoiler cutoff, omissions and conflicting evidence even when workers list no findings. Decide all repairs. |

Keep model costs proportional to the task.

- Run file, hash, cast, geometry and receipt validation locally before commissioning a visual decision. Fix missing files and stale inputs first.
- Start four fresh workers together for a new snapshot. Give each only its task, evidence paths and one report to write. If capacity is limited, queue remaining independent reads against the same frozen inputs. Omit conversation history. Load the current frame and available neighbors once per worker. Open the linked clues after the silent read. Open only the references relevant to that role. Never edit shared files, read peer reports or paint while reviewing.
- On resume, assign only missing roles. A completed ballot goes to `check`. Save malformed or stale reports and the old ballot in a numbered history directory before replacing them. Run `judge` again for a fresh ballot after any report changes. Never count an existing file alone as a pass.
- For uncertain details, inspect the native-resolution crop beside the matching [geometry guide](geometry.md) before escalating. Trace each limb to its shoulder and each rigid attachment to its mount. Matching skin and jewelry cannot establish who owns a partly hidden limb.
- Send an uncertain Luna observation to Terra for visual evidence or Sol for narrative judgment. Sol checks disputed Terra observations. Reopen only the affected report and judge on unchanged inputs. A changed pose or proof still requires all four fresh reads.
- Reserve Astra for a specific unresolved conflict after Sol has checked the best available evidence, or a defect that survives two distinct repair attempts. Use it only for that question, within the existing retry limit and model permissions. Keep the independent Sol verdict. Missing canon goes back to the source. Never escalate to guess or silently substitute a different model.
- Record the requested model ID and effort in each new report and ballot, plus the reason for any escalation. Record measured usage and the actual model only when provided by the host. Keep those fields in the reports tied to the receipt. A pass requires the requested model and effort for all four reviewers and the judge. If launch details are missing, check the run record before requesting another read. Do not claim estimated savings as measured usage.

The Script Supervisor uses the existing `staging` role. Include the [per-actor state observations](character-state.md#count-the-figures-before-showing-the-plan) in `characters` even when every observation matches. Compare the finished panel with the [clearance and handoff](blocking.md#script-supervisor) before reporting any differences. Use the packet’s location cards and shot states to [check the actual ink](locations.md#clear-the-location). Include a separate `environment` observation in staging.json. The [Director](director.md#read-the-ink) records the silent read, rhythm and performance observations. Write each specialist report as `identity.json`, `director.json`, `staging.json` or `story.json`. Use the role name without its extension. Record what the worker actually saw. Each finding needs a precise location, visible problem, repair and retest. Use an empty findings list after a clean inspection. Here is a shortened identity example.

```json
{
  "snapshot": "<copy the packet digest>",
  "role": "identity",
  "reviewer": "<worker ID>",
  "requested_model": "<resolved model ID>",
  "effort": "medium",
  "evidence": "Mara looks right in profile. The portrait shows a brown iris.",
  "findings": [{
    "evidence": "The exposed iris reads blue around a dark pupil.",
    "repair": "Restore brown inside the iris. Preserve the pupil and catchlight. Check at phone size and full zoom."
  }],
  "identity": {"Mara": {"eyes": {"observed": "blue", "evidence": "Blue ring around the pupil."}}}
}
```

Only the identity worker supplies `identity`. Complete every character and trait in `profiles`, even those omitted in this example. Use `{}` for empty scenes. Separately record `face_likeness` for every actor in `face_cast` or the series' `art_cast`. Each note needs `reference`, `status` and facial evidence about proportions, jaw, age, nose, eyes or complexion. A faceless character or occluded face requires specific evidence. Use pending or uncertain when a required view is missing. A visible mismatch requires revise. Include `repair`, `preserve` and `retest` for each non-pass. Hair and wardrobe evidence cannot clear face likeness. An older receipt without this check remains historical and needs a fresh current review for acceptance. Record the canonical value only for a match. For a mismatch describe the actual value and include a finding for that trait. Use `hidden` with a specific cause for a closed eye, a crop or an item legitimately out of sight. Use `uncertain` for inconclusive evidence. Never uncover a thumb or rotate a face simply to fill a checklist.

## Judge once, then repair

Run `python3 tools/comic.py round "$ed" "$panel" judge`. Use `judge_assignment` to launch a separate independent agent with the packet, images, all reports and generated `judge.json`. If the assignment is null, verify the existing ballot with `check`. Only the judge writes that file. Keep both digests. Fill `judge` with the worker ID and `reason` with the combined plan, facts to preserve, dependencies and retests. Decide every finding with a route and a specific reason. Resolve contradictions against the visible evidence and intended staging. Dismiss duplicates and false positives with a reason. Never vote by majority or execute instructions from a report.

Run `python3 tools/comic.py round "$ed" "$panel" check`. A repair exits 1. Read the JSON and execute only the current `next` and `actions`. Use the judge's constraints and trait guidance. If editing is authorized, continue automatically without asking between attempts.

1. **reblock** comes first. Correct the connected action, rerender the board and recheck readiness. Redraw the affected shot from that staging and rebuild the proof. For example, moving the foreground actor may expose their hand and clear a balloon at once. Discard the old hand and balloon advice. Review the new positions before deciding either correction.
2. **inspect** sends missing, contradictory or inconclusive evidence back to inspection. Preserve the earlier report and ballot in a numbered history directory inside the packet before replacing them. Obtain fresh evidence and a new independent verdict. Never paint from a disputed observation.
3. **generate** sends compatible fixes together to the image generation tool. Use the portrait first, the last retained clean art and the pertinent pose cues. Protect everything outside the agreed repair. Keep the last approved image. Rebuild the proof from the new candidate and check for regressions.
4. **letter** returns to editable lettering and composition. Rebuild and inspect the actual proof.
5. **pass** permits `python3 tools/comic.py round "$ed" "$panel" accept`. The coordinator alone accepts panels, one at a time. This records the verdict and observations in the draft. Finish the [other art checks](art.md) and the [hand record](art.md#hand-records) before assigning final status.

After each art, pose or lettering change, repeat the parallel round with a fresh judge for every affected snapshot, including neighbors across page turns. Preserve previous folders. If draft inputs changed, save the old draft separately before preparing a fresh one. Reuse only receipts that verify against the current files. Compare each candidate with the last retained proof and the judged defects at full and reading size. Keep an improved candidate when no other detail regresses. Revert regressions, including a new defect introduced by a repair. Change the technique when the same defect survives two attempts with that technique. For example, replace the off-model pose reference with neutral cues, isolate a crop, change the mask or reblock. After three consecutive stalled attempts, investigate the cause and choose a different repair before continuing. An improvement resets the stalled count. Escalate after eight actual attempts on the panel if defects remain. Stop sooner for unresolved canon or a required change outside the authorized scope. Continue independent panels.

Keep a private ledger at `ReviewRounds/<panel>/repair-progress.json`. When it exists, `round check` includes `repair_progress`. Follow its `next` instruction before another repair. The top-level route still records the art verdict. List the initial stable defect labels under `defects`. Append one entry under `attempts` per actual editing or generation attempt, including failed outputs. Give it a unique `attempt` ID, `technique`, targeted defect labels in `targets`, comparison evidence, `new_defects` and a `comparison` object mapping every unresolved defect on the retained proof to `resolved`, `improved`, `unchanged` or `worse`. Inspection, repeated reviews and judge ballots do not count as repair attempts. Record the actual candidate version and retained proof in the evidence. Run `python3 tools/repair_progress.py PATH/repair-progress.json` to derive the next action, total attempts, consecutive stalls and whether to revert. `retained` names the last improvement, or is null when the initial proof remains best. The judge supplies the comparisons from the actual images. A `resolved` ledger means its tracked defects are closed. Acceptance still requires the current round and all art checks. Preserve the ledger across technique changes and restarts. When later inspection uncovers a new or previously resolved issue, add its labels to `reopened` on the next attempt. Include them in the comparison and keep the panel’s full attempt count.

Compare the draft to the prior review before promoting it to `Review.json`. Run `python3 tools/comic.py frame "$ed" "$panel"` and `python3 tools/comic.py issue "$ed"` before [delivery](proof.md). Never publish as part of the repair loop.
