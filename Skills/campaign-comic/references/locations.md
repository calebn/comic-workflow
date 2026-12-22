# Production Designer

After [script sign-off](story.md#user-sign-off), establish each place once before blocking its action. This is a scene preparation role. The coordinator can do it. Reuse the existing Script Supervisor and parallel staging review for inspection.

## Build the set

1. Read the approved pages, prior visit and player-visible evidence up to this beat. Find the matching location card in the series workspace by place, even on a return in another issue. Read the last cleared exit and the most recent state of this set. Check the room from the doorway and the reverse. Never expose unrevealed rooms or connections. If the script needs a different action to fit the geography, reopen script review.
2. Use one card per physical space. Record the source and separate what play established, the working design, and unknowns. Establish origin, axes, units, fixed landmarks and credible routes in and out. Identify at least two recognizable anchors, such as a join in the roof and a lantern. Keep a landmark or a motivated transition through the cut. An unseen surface may stay outside the crop. Unknown geography stays unknown.
3. Build a lightweight Blender collection with that exact name. Model walls, openings, posts, floor, major furniture, changes in elevation and any needed hinges. Give each actor somewhere to stand and trace the entrance path. Use detail only where it affects a shot. Save a floor plan or reverse views for ambiguous movement. Save the library under Art/Models and pin the inspected file's SHA-256 in the card. A return visit uses that same set. For an intentional redesign, preserve earlier assets and name a new version. Explain the change and carry the last marks forward.
4. Record the visible states that matter. The card lists permitted values under `states`, including light and weather. Add fields for a broken window, moved chair or other persistent change. Keep the keys stable. Block moving geometry at the correct location, using the existing tracked props for loose objects. Map a state to alternate meshes with the optional card field `variants`. Use environment keys, then state values, then lists of Blender object names. The loader shows the selected objects and their children, and hides the alternatives. Each object name can occur once. Omit a value when it has no visible objects. State labels alone cannot move a mesh. The current loader turns registered hinges. Extend the rig for other moving architecture before it appears.

## Use it on every cut

- Set `space` in the scene plan to the exact card name. Keep one location per scene. A new camera on the same action keeps the same set. For each shot use the matching `set`, `continuity_version` of 1, and every `environment` key on the card. Use `door_angle` in radians for hinged sets, zero when closed. Hinge directions come from the card.
- Render rooms and establishing shots in Blender even without people. Use an empty cast object and `identity_cast` of `none`. Reserve rough inserts for isolated details, handouts and black frames. Set `insert_kind` to `detail`, `handout` or `black`. They carry the same state on the plan beat, including the angle even when the door is outside the crop.
- Keep the camera inside a plausible sightline. Check side walls, eyelines, occlusion, relative scale and screen order. On a true reverse, fixed actors and landmarks usually swap screen sides. Never move a wall to improve a composition. If you need a different camera, return to the set and render it.
- The board records changed states across scenes and cutaways. Explain each movement from play or visible action. In the first scene of a new issue manually check the prior issue's last view and describe the carryover in entry. Give the cleared shot, set references and state to the illustrator. A different model, card or shot requires a fresh render and board.

## Follow an action through a doorway

Build the stationary surround as well as the moving leaf. Include the approach, hinge, latch, side rails, far jamb, paving and the destination. From above, check the swing arc and both lanes. Then compare the actual camera views. If the open leaf merges with a fence or the far wall, find an angle that exposes the hinge and free end. Put every visible carried or waiting object in each shot until its state changes.

For a repeated viewpoint, put `"camera_match": "<earlier panel ID>"` on the returning beat and add the same earlier shot to `callbacks` with a question naming the landmarks. The board checks the lens, frame, position, target and set across intervening cuts. This permits the actors to walk and the leaf to move. Use `locked` only when marks also stay fixed. Ink the setting once, reuse it for the remaining poses and compare the unlettered pictures at equal size. Reject extra bars, changed latch sides, shifted posts, new stairs and early light even when the model passes.

## Trace stairs and landings

Before blocking, trace each visible flight to its landing and onward route in the set. Check the walking path, elevation changes and clearance from a plan and a side view. At a stairwell, identify the open edge and the path into each adjoining room. Trace each guardrail and handrail through its turns and changes in height. Show a supported end where a rail terminates. Do not put a railing across the walking path.

At an intermediate landing, follow the floor independently of the handrail. Trace both edges of the last lower tread across the level floor to the first upper tread and into the hallway. Sample the walking surface across its width in the model. Show the foot of the upper flight and the clear turning space. Follow guards along exposed edges. Keep the whole entrance to each flight clear between the inner post and the outer wall. If any tread appears to end over the void, change the camera or drawing even when the rail endpoints match.

Compare the board, ink and lettered phone proof with the set and adjacent shots. A reader should be able to follow the visible route without a floor plan. If a crop hides a connection, establish it in a neighboring view. If the drawing breaks a route or leaves a rail unsupported, repair the affected shot and recheck both neighbors.

## Clear the location

On the board and again on finished art, record `environment` evidence. Describe the landmarks, entrances, visibility and current state that actually agree or conflict. Check a silent walk from shot to shot. Can we tell where a character came from, which way a door swung, and what still lies beyond it? Recheck the last and next view of the same place, including returns after cutaways. A close insert can cite the enclosing shot and what the crop hides.

If the board breaks geography, send it back to blocking. If only the ink invents an opening, regenerate against the approved render. If balloons hide the landmark, reletter. Each finding names the exact mismatch, the smallest repair and what must match on retest. The judge rechecks affected neighbors after any camera or position change.

## Moving surfaces and construction marks

Before blocking, separate fixed landmarks from moving forms and construction aids. Use continuous curves with changing thickness for flexible organic forms. Hide rig joints, guide beads and seams in illustration references. Verify the depth order in a side view whenever glass or another barrier separates the action.

For a material or motion at risk of misreading, add a `surface_cues` map to the location card. Under each selected environment field give every allowed state one visible instruction including any hold or hidden state. Copy only the active instructions into the shot’s `surface_cues` map. Staging checks the match and the panel brief prints it. Choose distinct states for visible motion. Preserve a deliberate hold when the script calls for one.

At board, ink and lettered phone size, compare adjacent views without dialogue. Have an independent reader name what moves, what stays fixed and which side of a barrier each element occupies. Record the evidence in the environment review. If joints read as fittings, or intended motion reads as fixed scenery, revise the model or ink and repeat the check. Matching text alone cannot clear the art.
