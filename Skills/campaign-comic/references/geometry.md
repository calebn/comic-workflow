# Rigid geometry before ink

Use the [approved sheet and mounting rules](../../../Art/Models/Rigid/README.md) for every shot, redraw or illustration featuring Ru’s head, Krustus’s hat, Aethelgard’s cloak silhouette, Regnor’s shield, Wulfric’s tooth or Garrik’s right strap cog. Check background figures, reflections and prop-only crops against the cast list. A detail omitted from the cast cannot be discovered from the image by these commands. Give it a shot with its owner before drawing. Use the same check for standalone studies by staging their camera as a shot and attaching the projected reference to the art review.

## Before drawing

Read [the costume poses](../../../Art/Models/Visible%20props.md#before-drawing-and-at-proof). Carry Regnor’s shield state across cutaways. Record changes and set-aside marks. Check Aethelgard at rear, profile and front. Inspect the single silhouette against the cloak, hood and neighboring figures. A phone-size check of 12.4 is the regression example. Treat a legitimate crop as hidden and a visible swap as revise.

1. Pose the actor and the camera in the indexed blocking JSON. Turn the head bone, never the horns. Resolve the line of sight, apparent height, camera elevation, hand contact and occlusion. Use the approved study for finish. Compare the close-up to the head tilt, ear, eyes and jaw or to the mounting seam.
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
4. For one correction, append `--panel "$panel"` to render and check. For a new issue also run the whole issue check. The two archived Issue 001 editions keep their historic delivery checks. Use the separate geometry check to see unresolved work there. Reconstructed poses in the archive are estimates for comparison. New work uses the indexed shot directly.

```sh
python3 tools/comic.py geometry "$ed" overlay
python3 tools/comic.py geometry "$ed" check
python3 tools/comic.py issue "$ed"
```

For another rigid feature, add one versioned mesh and mounting rule, include its owner in the coverage list, add a matching portrait and detail camera, and test both occluded and visible cases. Keep flexible hair, fabric and chains outside the rigid outline.
