# Director of Photography

Join [page design](page-design.md) before choosing cameras. Check that the intended crop protects the first read and the reveal. Read the selected frame from `design` alongside the photography packet. Compare the guides and ink against that frame in the existing direction and continuity observations.

Run the photography pass after the Director and Script Supervisor clear the posed sequence. Use the current Blender shots and approved set states. Give the illustrator a guide for source direction, cast shadows and depth, and have a separate reviewer compare the guide with the finished ink.

## Specify the lighting

Add the shared lights to the edition's `Photography/plan.json`. Define each source once in the set's coordinate system. Give its story evidence, position, color, energy and size. Aim area lights and sunlight toward a set landmark. Use `when` to tie a source to fields in the indexed shot's `environment`. A source without `when` stays active across cuts in that location.

Set an exposure for each lighting state. Set the location's `depth` to the near and far distance in Blender units. Set a tighter range in `depth_overrides` for a close shot whose planes cluster in the location range. Add each required panel to `shots` with its lighting intent. The unfiltered commands process those entries in reading order. You can also request an individual posed panel from a registered location with `--panel`. The reading order comes from `panels.tsv`, including inserted IDs.

Track persistent light sources across transient changes. Tie each source to the relevant set state.

## Render and review

1. Run the render command from the comic root. Point `--blender-python` to Python with `bpy` 5.1.2 installed.

   ```sh
   EDITION='Issues/001 - Example/Edition 1'
   python3 tools/photography.py render "$EDITION" --blender-python /path/to/blender-env/bin/python
   python3 tools/photography.py packet "$EDITION"
   ```

2. Inspect each frame's three PNGs and the neighboring states in the packet. `neutral.png` is a gray studio view of the pose and contacts. `lit.png` keeps the set materials and uses the specified sources. `depth.png` maps the camera distance from near white to far black. Empty space and anything beyond the far distance are black. A shot with every source off can have a black lit guide with readable neutral and depth passes. All three use the indexed pose, camera and aspect ratio. The renderer opens the posed file and writes the guides without saving any changes to the pose.

3. Ask a reviewer other than the lighting author to inspect the guides. Use the `guide.snapshot` in the packet. Record where each source strikes, where the cast shadows land, how the panel reads in value at thumbnail size, which forms overlap, and whether the source state matches the neighboring views. Record observed evidence for each field. If the guide misses the beat, record the repair and retest, correct the pose or lighting plan and generate a new packet.

4. Give the reviewed guides and focus note to the illustrator. Ask an independent reviewer to compare the clean ink and neighboring panels with the guides. Use the `ink.snapshot` in the packet and the exact images listed there. Record departures that affect the story beat, including a reversed key, an invented light source or a lost silhouette. The packet uses the page proof when a clean panel file is unavailable.

5. Record each result and verify the current edition. Use `--phase guide` to check the guide review before illustration. Omit it to require both the guide and ink reviews.

   ```sh
   python3 tools/photography.py review "$EDITION" --review guide-review.json
   python3 tools/photography.py review "$EDITION" --review ink-review.json
   python3 tools/photography.py verify "$EDITION"
   ```

Each review JSON has `panel`, `phase` (`guide` or `ink`), `snapshot`, `reviewer`, and `status` (`pass`, `revise`, or `uncertain`). Write an observation in each of `direction`, `shadow`, `value`, `depth`, and `continuity`. Include `repair` for `revise` or `uncertain`. Use a reviewer identity distinct from the lighting author named in the packet. The review command records an attestation. The reviewer must actually inspect the pixels.

The receipt binds the guide set to the indexed shot, posed Blender bytes, lighting inputs, image hashes and renderer. The review snapshots also bind neighboring location states and, for ink, the target and neighboring images. Rerender stale guides. A fresh render leaves guide and ink review pending until someone records each result.

## Check interior sightlines before ink

A section drawing can establish marks and distances. Label it as a cutaway and keep it out of the illustration references unless the script explicitly calls for that view. For an interior shot, restore the complete enclosing set, including nearer walls, floor slabs, overhead flights and rails. Check render visibility, camera clipping and the actual opening from a second angle. Record the camera position, lens or projection, and which subjects and landmarks remain visible in the enclosed render.

If the camera sees through a solid surface, keep the cast marks and move the camera into the room or a real opening. Use the preceding shot to establish a landmark that falls outside the new view. Document unusually wide projections and check for distorted figures at the edges. Compare the ink and lettered phone proof with the enclosed render. Send exposed floor edges, missing walls and impossible sightlines back to blocking.


## Matching a detail to the wider view

For a close-up that continues an action, compare both shots side by side before inking and repeat on the final crops. Identify the same surface and its fixed landmarks. Trace the visible limb from elbow through wrist to contact, including side, direction and finger count. Explain a changed projection with the camera or a visible intervening action. Reframe a mismatched guide before using it again. Check the recorded description for color, material and motion. Distinguish an inferred lighting color from a stated object color.
