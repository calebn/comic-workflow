# Scene first

## Script Supervisor

The Script Supervisor owns continuity from the 3D board to the final panel. Use the existing staging reviewer for this role. Follow the [model assignments](identity.md#choose-the-reviewers). Verify [script approval](story.md#user-sign-off) before production. The [Production Designer](locations.md) establishes each shared set. The [Director](director.md) plans the performance. Check that each proposed eyeline and movement works from the chosen camera.

**Before drawing**, inspect the complete board and the individual renders. Compare the entry with the preceding scene and follow the action through the exit. Check cast, scale, facing, eyelines, camera side, costume, grip and prop locations. Compare with the script and explain each recorded movement. For a close crop, inspect the entire posed character first. If a character is missing from the shot, correct the cast and restage.

Record three fields in `Scenes/<scene>/review.json` alongside the existing board observations.

- `script_supervisor` names the reviewer or agent that actually inspected the board.
- `environment` identifies the set landmarks, openings, sightlines and weather or lighting changes checked across the cut.
- `handoff` describes the state that must survive the cut. Name the actors, their positions and any prop or landmark that the next shot depends on. For a cast-free insert record where it sits in the action.

Set `status` to `pass` only after the checks below. Then [inspect the small character proof](character-state.md) and record what you saw. Run `ready` before any illustration or redraw. Supply the approved render to the image tool. A pending, unsigned or stale board stops production. Preserve archived editions and stage revisions in a new edition.

**After drawing**, the Script Supervisor checks the actual ink against the cleared blocking during the parallel `staging` review. Report misplaced figures, reversed hands, unexplained transfers and broken eyelines to the judge. If the board is wrong, reblock and clear it again. If only the drawing drifted, retain the board and correct the drawing.

## Stage and clear the scene

Run the [page design check](page-design.md#record-and-use-the-choice) before scene planning.

Resolve the [cast and visual references](identity.md#before-painting) before staging. Update the shot and all affected neighbors whenever a judge sends a panel back to blocking.

Follow the [rigid geometry pass](geometry.md) for campaign-designated features. Inspect the projected layer and final drawing.

Check the series direction for posing conventions and any additional staging requirements. All paths in the plan are relative to the issue directory. Use fresh filenames for new shots. Run commands from the comic root.

1. **Map the space.** Establish geography using the DM’s descriptions, current handouts and already revealed references. Mark the origin, camera side, fixed landmarks, paths, bright sources and sightlines. Use the [location card and pinned 3D set](locations.md) or build a simple registered proxy before proceeding. Sketch a floor plan when movement or sightlines are ambiguous. Mark which details are estimates. Preserve the last shot’s exit state.
2. **Direct the scene.** Declare each visible cast member in `identity_cast` before the shot files exist. Use `none` on an empty shot. Set ed to the issue directory. Set `first_panel` and `next_panel` to actual IDs in reading order. The scene can span pages. Keep all beats of a continuous action together.

```sh
python3 tools/comic.py plan "$ed" arrival "$first_panel" "$next_panel"
```

Fill Scenes/arrival/plan.json. Enter source, landmarks, entry and exit. Use the same named set, origin, units and axes each time you return to a place. Require the same registered name for plan `space` and each shot’s `set`. Record [environment states](locations.md#use-it-on-every-cut) on every shot or insert. Copy the last positions before moving the camera. For the first scene of an issue, check the preceding issue’s last relevant shot and prop holders. Include actual paths in references for the studies, set or handout being used. Describe each change. For a shotless insert provide its rough image path and reason. On the incoming beat set locked to true for fixed actor marks, camera and set. Use reversal to explain any screen-side change, transfer to explain a prop attachment change and hold to justify an identical image. Each explanation describes what the audience sees. Check other prop transfers visually. Follow [position and prop tracking](#position-and-prop-tracking) across the whole issue.

Complete the [Director’s brief](director.md#before-anyone-poses-the-models) in the same plan. Check the sequence against the approved script before posing.

```sh
python3 tools/comic.py direct "$ed" arrival
```

3. **Block the action.** Copy the closest shot specification from the series examples or an approved scene. Set the current evidence, cast, camera, limb poses and prop states in each new JSON. Point each shot_file at its JSON. Use the pinned master, matching costume views and prop assets. For visible hand action identify the supporting and acting sides from the performer’s perspective. Stage the start, release/contact, reaction and end as needed. Use one set across cuts. Avoid arbitrary left/right swaps. Show or motivate a crossing. Distinguish light sources, trajectories, foreground occlusion and spaces between objects. Every visible actor must be in the 3D shot, including silent panels, background silhouettes and details of a hand or neck. Stage the owning body even if the final crop hides most of it. Supplement fixed fingers or cloth with a close study. Render empty establishing shots with the same set. Reserve rough-only inserts for an isolated object, handout or black frame.
4. **Render before art.** Use the [Blender environment](../../../runtime/README.md) pinned by `runtime/blender.lock`. Stage runs each missing shot in a fresh process and assembles a labeled board. For renders already produced by block_panel.py, use board instead. Keep the JSON, PNG and .render.json together. A changed shot needs a fresh version. All new scenes start pending.

```sh
python3 tools/comic.py stage "$ed" arrival --python "$blender_python"
```

   Staging generates a [whole-body trace](character-state.md#whole-body-trace) and alternate views for every humanoid shot. Set each actor’s expected support and any held poses on the incoming beat. Inspect the skeleton against the full lit pose before signing the board. Restore missing studies for earlier shots before a comparison. Fix any impossible pose at the source and restage it.
5. **Read it silently.** Hide dialogue, captions, and sound effects. Look at the scene and its neighboring frames in order. Record whether cause, action, and result are legible from the art alone, what is missing, and the blocking change plus retest. If an essential beat only makes sense from the script, add or revise a shot before lettering. Repeat this read on the finished unlettered art and the phone proof. Record the observation under `silent` in `review.json` so `ready` can verify that the board has a written assessment.
6. **Review the board as a sequence.** Open board.jpg and each render, then compare the neighboring scenes. Read the silhouettes at thumbnail size. Can you follow the gaze, release, crossing, impact and reaction without narration? Check hand contact, lighting and negative space for dialogue. Add an angle or grip study when the proxy cannot show the detail. Try rough lettering before final art. Repair unclear blocking first. Preserve earlier boards and reviews outside the active Scenes folder. Keep one active plan per scene.
7. **Obtain Director and Script Supervisor clearance.** Record `director` and `takes` for the [performance read](director.md#read-the-board). Fill the [reviewer, environment and handoff](#script-supervisor) fields along with evidence, axis, action, readability and silent observations in review.json. Only set status to pass after visual inspection. Explain each generated move against the action or correct the shot. Keep the generated digest. Ask for a user decision only when a genuinely unresolved choice matters. Run the check immediately before drawing each narrative frame.

```sh
python3 tools/comic.py rough "$ed" "$first_panel"
```

Inspect the image and fill the returned proof record. Run one of these checks.

```sh
python3 tools/comic.py ready "$ed" "$first_panel"
python3 tools/comic.py ready "$ed"
```

The first command verifies the current character proof, checks the entire scene and prints the direction, take, reviewer, handoff, board path and selected 3D reference when available. The second requires exactly one reviewed scene per panel across the issue. If a prerequisite fails, resolve it or report the blocker. A board review cannot infer what the final model will draw. Supply the direction, take, reviewed render, neighboring continuity, costume and prop references and ink sample when illustrating. Then run the art pass.

## Position and prop tracking

Work in reading order, including cutaways. The board records changes in `Scenes/<scene>/review.json` under `moves`. Check the previous and incoming IDs against the renders. Fill only each `reason` with the visible action or source cue that explains it. If a mark drifted, restore the prior shot position and rebuild the board. Never invent a crossing to clear a warning. Run `ready` again after changing an earlier shot.

- Actor marks use world position and body yaw. A camera move or a head turn alone leaves the mark unchanged. A new space needs an explained arrival. Compare screen direction separately.
- Existing shot props use the collection name, position, yaw and either attachment owner and bone or world space. Keep the same identity across model variants. Attachment, prop state and set state carry forward across cuts. A prop attached to a hand follows its rig. An empty frame leaves the last observed state intact.
- If several instances use the same model, add a stable `track` to each prop, such as `"track": "desk-key"`. Keep the same name through handoffs. For an important drawn object without a rig, add `"items": {"letter": "Mara, right hand"}` to its visible beats in the scene plan. Reuse the same text until the state changes. Record a table or floor position relative to a landmark. Keep hidden inventory out.
- When actors stay put and a prop changes hands, the handoff names the object, the previous panel and both positions. Compare the grip and path with the board.
- The comparison uses declared objects and planned shots within the issue. It cannot see omitted actors, detect an unrecorded item or establish that the ink matches the layout. During the staging review compare the actual final panel with its 3D render, moves and adjacent frames. Send spatial errors back to blocking before correcting the artwork.
