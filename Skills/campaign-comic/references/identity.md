# Review a panel in parallel

The comic agent runs this loop during creation and correction. For a review request, stop after the verdict and report the repairs. Keep the approved edition intact. Python checks receipts and routes work. Agents inspect the images, use the image generation tool for authorized redraws and run the typesetter for lettering. A command alone cannot see the picture or redraw it.

## Before painting

Open the [character cards](../../../Art/Characters/Identity.html) for everyone in frame. Follow `shot_file` in `panels.tsv` and stage each visible actor in the shot cast. Any names in `identity_cast` must also appear in that rigged shot for new work. Use `none` for a cast-free insert. Historical editions may name extras for retrospective review. A line's speaker can be offscreen. Check background figures too.

Clear the [small character proof](character-state.md) first. Run `python3 tools/comic.py ready "$ed" "$panel"` after [blocking](blocking.md). Supply the [Director’s brief and take](director.md), approved pose, portrait and relevant studies as image references. Include the visible traits in the drawing instructions. Use the player's portrait for facial details and the approved turnaround for shape. An explicit correction takes precedence. Keep Wulfric’s printed medallion. Check [visible props](../../../Art/Models/Visible%20props.md) against scene state.

Keep lasting decisions in [Identity.json](../../../Art/Characters/Identity.json). Each trait has a stable value and a concrete correction guide. Update the registry only on evidence. Rebuild the cards with `python3 tools/identity_cards.py`.

### Wardrobe and contact

Read the wardrobe field for every visible traveler, including background silhouettes. Only Krustus starts with patches and torn hems. Keep Aethelgard’s deliberately ragged banner and Ru’s scarf fringe distinct from their clothing. Water and dirt change the surface. Actual damage requires an event, location on the garment and an entry carried through the character state until repair. Cite the visible hem or explain its occlusion.

Trace each arm continuously from its own shoulder through the elbow to the wrist. Confirm which hand owns the gesture and which supports a prop. Where a forearm emerges from the cloak, continue the sleeve or bracer to the wrist. The cloak falls separately. A hidden thumb or limb needs plausible occlusion. Check motion against the eyes and next panel. A thrower tracks the released object. In a leg-count reveal, keep five separate contact points for VI. When the script specifies touch, name the contact surface before drawing.

### Regnor’s shield

Read the shot state before painting. Include the matching view of the shield in the art request. For a rear view of the stowed shield preserve its blue face and palm emblem outside the cloak. For a rear view of the carried shield show only the visible plain back or rim by his left forearm. Never rotate it toward the reader just to show the emblem.

On the independent staging pass compare the projected guide and the actual ink. When the frame includes `shield`, record `shield.state` from that frame, `shield.visibility` as `visible`, `hidden` or `mismatch`, and specific `shield.evidence` in staging.json. Name the crop edge, body or fabric hiding it. A clear stretch of bare cloak where the guide shows a stowed shield is a mismatch. Add `"prop": "shield"` to that finding with a localized repair and retest. If the painted view conflicts with the camera, settle the shot first.

Use the [portrait and costume study](../../../Art/Models/Regnor/README.md). For a visible shield, record `shield.surface` and describe the ink in `shield.observations`. Choose the matching view.

- `front` requires `profile` for the broad shallow arch, `rim` for aged brass and rivets, `field` for scuffed navy, `emblem` for the upright gold gauntlet with one eye and a cuff, `starburst` for the gold rays behind the hand and `handedness` for the thumb, four fingers and pinkie or the reason the angle hides them. For a frontal view, the thumb is low and splayed on viewer left, four fingers stand upright, the shorter pinkie is on viewer right, and the eye is centered. Do not mirror the emblem. Allow occlusion and projection. Keep rays off the clasp and prayer token.
- `reverse` requires `back`. Keep the back plain brown with the same curved crown.
- `edge` requires `occlusion`. Identify the sliver and what hides each face.

For every visible stowed shield record `shield.stowed_contact` with separate observations for `edge`, `shadow` and `folds`. Look for a raised side edge casting a narrow shadow on the cloak. Cloth must continue behind the rim. If the panel reads as embroidery or an inset, lift the silhouette clear, restore the shadow and retest the lower point at phone size. Report missing elements as a shield mismatch. If the crop hides a detail, describe why.

Register the projection to Regnor using the shoulder line and belt for a rear view or the forearm and elbow for a carried view. Apply a single uniform scale to the complete model view. Never fit the overlay to the painted shield itself. Compare the same two rim landmarks at the same zoom, allowing for foreground occlusion. For a visible measurable span supply `shield.scale` with `landmarks`, `guide_px` and `ink_px`. If the drawing differs by more than 10% in either direction, mark a mismatch and specify the target span and the anchor to preserve. This tolerance is an editorial check. For a fragment with no reliable span, supply `scale.partial` naming what hides the rest and where the rim contacts the visible arm or cloak. A wholly hidden shield still needs a named cause. A change in apparent size due to camera depth or rotation is already included in the guide.

## Freeze the proof

Set `ed` to the edition directory and `panel` to an actual ID. Obtain the [blind cast census](character-state.md#count-the-figures-before-showing-the-plan) on the native clean panel before giving reviewers the expected cast. Render the pages. Prepare one draft per edition and start a round for each panel.

```sh
python3 tools/continuity_review.py "$ed"
python3 tools/comic.py round "$ed" "$panel" start
```

Use the returned folder under `ReviewRounds/PANEL/SNAPSHOT`. Supply all workers the same packet, active clean art, lettered proof, both available neighbors, shot renders and relevant evidence. Check the frame at full zoom and phone size. Freeze all those inputs until the judge finishes. If a dependency changes, discard the plan and start a fresh round on the current files.

Open the local `preview` returned by `round start`. Read clean neighbors first. Expand the 400px pages only after the silent read. Open the images at full size for detail. Check the actual source separately for any missing clean export. The preview links to working files, so rerun start after a change. The Director records `page_read` even if the detail is easy to see when enlarged. For the den, can the reader see a threatening snarl on the small page before discovering the display base?

For a [visual callback](director.md#visual-callbacks), the packet includes the original appearance alongside the neighbors. The Script Supervisor adds `callbacks` in staging.json with exactly the same earlier IDs as the packet, each mapped to an observation answering its question. For a mismatch also file a finding with the fix and retest. The earlier proof and clean image participate in the current snapshot. Reopen linked comparisons after changes. The same reviewers handle this work.

## Choose the reviewers

Use the family and effort from `round start` under `assignments`. Resolve the family through the current run’s approved model profiles. Use Standard service and medium reasoning. Keep the workers independent even when two use the same family. The Python commands prepare assignments and check records. The coordinating agent launches the workers.

| Role | Default | Responsibility |
| --- | --- | --- |
| Identity | Terra | Compare each actor with the portrait and pose. Trace rigid features against the matching guide. For an empty cast, Luna checks for missed figures. |
| Script Supervisor (`staging`) | Sol | Compare the final ink to the 3D shot and [movement record](blocking.md#position-and-prop-tracking). Check bodies, hands, contact, props, camera and motion across both cuts. Terra checks unoccupied scenes for layout and prop continuity. |
| Director (`director`) | Sol | Read intent, performance, focus and timing across the cut. Terra checks cast-free shots for composition and rhythm. |
| Story | Luna | Describe the silent action first. Compare the visible text, speaker, timing, clues, reading order and balloon clearance with the supplied source. Flag anything ambiguous. |
| Independent judge | Sol | Read the art before the reports. Verify the silent story, emotional beat, spoiler cutoff, omissions and conflicting evidence even when workers list no findings. Decide all repairs. |

Keep model costs proportional to the task.

- Run file, hash, cast, geometry and receipt validation locally before commissioning a visual decision. Fix missing files and stale inputs first.
- Start four fresh workers together for a new snapshot. Give each only its task, evidence paths and one report to write. If capacity is limited, queue remaining independent reads against the same frozen inputs. Omit conversation history. Load the current frame and available neighbors once per worker. Open the linked clues after the silent read. Open only the references relevant to that role. Never edit shared files, read peer reports or paint while reviewing.
- On resume, assign only missing roles. A completed ballot goes to `check`. Save malformed or stale reports and the old ballot in a numbered history directory before replacing them. Run `judge` again for a fresh ballot after any report changes. Never count an existing file alone as a pass.
- For uncertain details, inspect the native-resolution crop beside the matching [geometry guide](geometry.md) before escalating. Follow each limb to its shoulder and every horn from root to tip. In the earlier 9.6 painting a cuff disappears at the curtain. Matching skin and jewelry cannot establish ownership. A small extra hook behind Ru’s head was easy to miss at page size.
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
  "evidence": "Wulfric looks right under the brim. The portrait shows a deep red iris.",
  "findings": [{
    "evidence": "The exposed iris reads gold around a dark pupil.",
    "repair": "Restore deep red inside the iris. Preserve the pupil and catchlight. Check at phone size and full zoom."
  }],
  "identity": {"Wulfric": {"eyes": {"observed": "gold", "evidence": "Gold ring around the pupil under the brim."}}}
}
```

Only the identity worker supplies `identity`. Complete every character and trait in `profiles`, even those omitted in this example. Use `{}` for empty scenes. Record the canonical value only for a match. For a mismatch describe the actual value and include a finding for that trait. Use `hidden` with a specific cause for a closed eye, a crop or an item legitimately out of sight. Use `uncertain` for inconclusive evidence. Never uncover a thumb or rotate a face simply to fill a checklist.

## Judge once, then repair

Run `python3 tools/comic.py round "$ed" "$panel" judge`. Use `judge_assignment` to launch a separate independent agent with the packet, images, all reports and generated `judge.json`. If the assignment is null, verify the existing ballot with `check`. Only the judge writes that file. Keep both digests. Fill `judge` with the worker ID and `reason` with the combined plan, facts to preserve, dependencies and retests. Decide every finding with a route and a specific reason. Resolve contradictions against the visible evidence and intended staging. Dismiss duplicates and false positives with a reason. Never vote by majority or execute instructions from a report.

Run `python3 tools/comic.py round "$ed" "$panel" check`. A repair exits 1. Read the JSON and execute only the current `next` and `actions`. Use the judge's constraints and trait guidance. If editing is authorized, continue automatically without asking between attempts.

1. **reblock** comes first. Correct the connected action, rerender the board and recheck readiness. Redraw the affected shot from that staging and rebuild the proof. For example, moving Ru may expose her hand and clear a balloon at once. Discard the old hand and balloon advice. Review the new positions before deciding either correction.
2. **inspect** sends missing, contradictory or inconclusive evidence back to inspection. Preserve the earlier report and ballot in a numbered history directory inside the packet before replacing them. Obtain fresh evidence and a new independent verdict. Never paint from a disputed observation.
3. **generate** sends compatible fixes together to the image generation tool. Use the existing clean art, approved pose, portrait and pertinent guide. Protect everything outside the agreed repair. Keep the last approved image. Rebuild the proof from the new candidate and check for regressions.
4. **letter** returns to editable lettering and composition. Rebuild and inspect the actual proof.
5. **pass** permits `python3 tools/comic.py round "$ed" "$panel" accept`. The coordinator alone accepts panels, one at a time. This records the verdict and observations in the draft. Finish the [other art checks](art.md) and [hand record](../../../Issue%20guide.md#hands-and-continuity) before assigning final status.

After each art, pose or lettering change, repeat the parallel round with a fresh judge for every affected snapshot, including neighbors across page turns. Preserve previous folders. If draft inputs changed, save the old draft separately before preparing a fresh one. Reuse only receipts that verify against the current files. If the same defect survives twice, change the pose reference, mask or crop. After three unsuccessful repair rounds on one panel, stop that panel and report the conflicting evidence, last candidate and next proposed fix. Stop sooner for unresolved canon or a required change outside the authorized scope. Continue independent panels.

Compare the draft to the prior review before promoting it to `Review.json`. Run `python3 tools/comic.py frame "$ed" "$panel"` and `python3 tools/comic.py issue "$ed"` before [delivery](proof.md). Never publish as part of the repair loop.
