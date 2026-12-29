---
name: campaign-comic
description: Plan, block, illustrate, review or publish a tabletop campaign comic. Use for comic issues, scripts, scenes, panels, character studies, prop sheets, visual continuity and targeted redraws. For session transcription or Google Doc updates alone use the session workflow.
---

# Campaign comic

For a new series, follow the [starter](../../README.md#start-another-comic) and [project layout](../../Project%20layout.md). Run `./comic files` from the series root before release. Use `./comic files --production` before moving assets and after saving. For custom launchers use the [direct command](../../Project%20layout.md#check-a-checkout).

Find the hydrated production workspace. Read the series direction document for asset paths and delivery defaults (for example, `../Campaign/Direction.md` from a Studio workspace). Run production commands from that workspace. See [tool setup](../../tools/README.md). Review requests yield findings. Creation and correction requests include production, proofing and local delivery within the requested scope. Publish only when requested.

**Script approval is required.** For new or revised scripts follow [user sign-off](references/story.md#user-sign-off). Present the complete reading draft and stop. Discuss and repeat until the user explicitly approves the current revision. Verify the receipt before automated production. Never infer consent from an initial request, a reviewer or an earlier draft.

After exact approval and before camera choices or blocking, require [page and sequence design](references/page-design.md). Compare important turns with blind readers and carry the selected geometry and intent through proof.

After approval, use the [Production Designer](references/locations.md) for each place. Reuse a pinned Blender set across every view. Carry the location card and visible state through the Script Supervisor’s board and ink reviews.

Before blocking, have the [Director](references/director.md) translate the approved script into one beat, focal path, composition, cut and acting cues per panel. Link [visual callbacks](references/director.md#visual-callbacks) to the earlier shots. Run `direct` and use that brief to pose the models. Require the Director’s board observations and carry the performance into the illustration prompt.

Before painting any visible actor, including close crops and background figures, [block the action with the 3D models](references/blocking.md). Carry actor marks and story props across cuts. Require [Script Supervisor clearance](references/blocking.md#script-supervisor) and a successful `ready` check before generating or correcting art. Use the reviewed render as an image reference for the drawing.

Give each new issue a [Director of Photography](references/photography.md) and a Photography plan. Include every staged shot in new issues. An existing issue may start with a named set of retakes. Render neutral, lit and depth guides from the blocked camera before illustration. A separate reader checks light and depth against neighboring shots. The ready command requires a current guide review for each planned shot. Delivery also requires the independent ink comparison.

Reserve balloon space in the thumbnails. Before drawing, mark mouth and off-panel targets and protected faces, hands and clues on the [lettering grid](references/proof.md). Update those marks on the ink. Check the speech tails again at phone size after any pose change.

For every narrative panel, require the [Script Supervisor’s character state and small proof](references/character-state.md). Run the [whole-body trace](references/character-state.md#whole-body-trace) on every staged humanoid. Resolve joint, overlap, contact and cross-panel warnings before inking. Require a fresh trace of each drawn figure. [Check natural prop handling](references/character-state.md#does-the-pose-carry-the-weight) in the shot and alternate Blender views, then repeat on the clean ink. Run `rough` before `ready`. Supply the resulting brief for generation. After drawing, obtain a blind `census` before revealing the roster. Require the staging reviewer to account for every visible character and current field. Run `handoff` after issue verification.

For every narrative panel, follow [parallel review and repair](references/identity.md) from cast selection through final proof. Use the [model assignments](references/identity.md#choose-the-reviewers) from the round commands. Start the missing identity, Director, Script Supervisor (staging) and story workers simultaneously on the same version. A separate judge decides what survives. On authorized edits follow the verdict back to blocking, inspection, generation or lettering and repeat until verified or the stop rule applies. Only the coordinator updates the draft.

## Pick the starting point

For visible costumes and props, consult the series direction and approved studies before blocking and at proof size. Compare each item’s current holder with the shot and scene state. Omit hidden inventory.

For a recurring rigid feature, run [the geometry pass](references/geometry.md) before illustration and at proof review. Check every appearance against the cast list, including figures in the background. Keep the projected silhouette through inking and register the result in the overlay viewer.

- **Story or new issue** — Read [story and evidence](references/story.md). Set the spoiler cutoff and build a readable script before thumbnails. Wait for sign-off before proceeding to the sets, scene blocking, individual art passes and issue review.
- **Scene, action frame or redraw** — Read [blocking](references/blocking.md). Stage the connected action including the incoming and outgoing states first. Reuse a current reviewed board. A single redraw can require checking both neighbors. Change only the requested work.
- **Character, prop, landscape, illustration or frame review** — Use [art review](references/art.md) for each piece. An isolated study needs its reference and orientation checks. A narrative image also needs scene context. If reviewing existing art with missing context, still report what can be seen.
- **Lettering or delivery** — Read [proof and delivery](references/proof.md). Inspect actual pages, including phone size and page turns. Preserve editable sources.
- **Work-in-progress demo** — If the series has preview hosting configured, use the [private preview command](references/preview.md) from this repository. Include linked comparisons and studies. Report verified URLs and expiration only to the user. Renew the reviewed snapshot for an expired link when it is still available. Use only the dedicated preview Space. Configure an expiration rule before uploading. Keep credentials and signed links out of Git.
- **Website export or release** — Follow the campaign delivery direction and verify the exported pages and reader.

Use the passes as separate reads. First describe what the image communicates without relying on the script. Then compare against the evidence and approved references. Review the actual pixels after every change, even after a narrow edit. No pass follows automatically from a prompt or a successful command.

For every narrative sequence, run the silent storytelling check in [blocking](references/blocking.md) on the staged board before lettering, then on the finished unlettered art and phone proof. Track the cause, action, result, gap, correction, and retest in the scene review's `silent` field.

## Close the loop

Record each finding against a panel ID or asset path with visible evidence, consequence, proposed correction and retest. Combine duplicate findings. Use pending, revise, uncertain or pass. Correct clear defects when editing is authorized. Follow the [progress-based repair loop](references/identity.md#judge-once-then-repair). Keep improvements without regressions and record actual repair attempts. Keep genuine uncertainties open and continue independent work. Record new enduring decisions in the appropriate source guide and test their failure mode where practical.

Run the relevant checks from the repository. Report the scope checked, remaining uncertainty and links. Treat staging as an interpretation. A reviewed board permits illustration, never automatic acceptance of the final art.
