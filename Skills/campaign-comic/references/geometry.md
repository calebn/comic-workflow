# Rigid geometry before ink

Use the campaign’s approved sheet and mounting rules for each designated rigid feature. Check background figures, reflections and prop-only crops against the cast list. Stage standalone studies as shots and attach the projected reference to the art review.

## Before drawing

Read the series costume poses. Carry each prop state across cutaways. Record transfers and set-aside marks. Check the silhouette against adjacent garments and figures at phone size. Treat a legitimate crop as hidden and a visible swap as revise.

1. Pose the actor and the camera in the indexed blocking JSON. Pose the owning bone so the rigid feature follows its mount. Resolve the line of sight, apparent height, camera elevation, hand contact and occlusion. Use the approved study for finish. Compare the close-up to the head tilt, ear, eyes and jaw or to the mounting seam.
2. Run the normal scene stage command. It mounts detailed fittings and produces the board plus separate geometry files per actor. When using existing compatible shots, run the first two commands below. A changed input creates a new version. Inspect the newest matching files, never select a directory by date.
3. Open guide.png and layer.png in the active folder. Import trace.svg at the original camera dimensions as a locked layer in the rough. Its image is the actor’s projected part with the body masked out. Apply foreground occlusion from the scene separately. Preserve this layer through clean-up. If using a painting model, supply the trace, the close-up, the scene board and the approved study as actual image references. Require it to follow the trace and inspect its result. A prompt cannot enforce geometry. If the renderer cannot load SVG, rasterize the trace for reference or use layer.png with frame.json. In a layered editor keep the original projection available beneath the ink.
4. Review the board and run ready before final art. If the head, camera, held item or angle changes, make a new shot version, reblock and render again. A single uniform scale and translation can register a cropped drawing. Never skew, mirror, bend or independently rotate the part to hide a mismatch.

```sh
python3 tools/comic.py geometry "$ed" plan
python3 tools/comic.py geometry "$ed" render --python "$blender_python"
python3 tools/comic.py ready "$ed" "$panel"
```

## On the proof

1. In Geometry/plan.json set each visible box to `[centre x, centre y, width]` in 1024 × 1536 page coordinates. The centre and width refer to the square **guide**, including its margin. Use the actor’s face or garment to align it. Add a specific hidden reason for a genuinely cropped or obscured feature and omit its box. Leave unresolved placements pending.
2. Run the overlay command below. Open Geometry/Review.html locally. Compare model, proof and registration at full size and reading size. Drag or nudge with arrows, toggle the aqua mask off to see bands and relief, and vary opacity. Adjustments are temporary. Write the placement shown under the viewer back to plan.json and regenerate the proof before judging it. Inspect the neighboring frames.
3. Record a concrete reason and status per appearance. Use pass for a verified fit, hidden for a documented occlusion, revise for a visible mismatch, uncertain for insufficient evidence. Record which layer guided the ink and what you saw at the roots, crest, tips and attachments or equivalent landmarks. After inspection only, copy the matching digest from Geometry/proofs.json into that entry’s proof field. Regenerate the overlay to refresh its displayed state. A stale page, pose, asset, layer or registration invalidates the check. New work cannot pass with unresolved entries. Never sign off from a hash alone.
4. For one correction, append `--panel "$panel"` to render and check. For a new issue also run the whole issue check. Use the indexed shot for new work. Follow the series archive policy for editions made before the geometry checks.

```sh
python3 tools/comic.py geometry "$ed" overlay
python3 tools/comic.py geometry "$ed" check
python3 tools/comic.py issue "$ed"
```

For another rigid feature, add one versioned mesh and mounting rule, include its owner in the coverage list, add a matching portrait and detail camera, and test both occluded and visible cases. Keep flexible hair, fabric and chains outside the rigid outline.
