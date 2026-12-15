# Director of Photography

Run the photography pass after the Director and Script Supervisor clear the posed sequence. Use the current Blender shots and approved set states. Give the illustrator a guide for source direction, cast shadows and depth, and have a separate reviewer compare the guide with the finished ink.

## Specify the lighting

Add the shared lights to the edition's `Photography/plan.json`. Define each source once in the set's coordinate system. Give its story evidence, position, color, energy and size. Aim area lights and sunlight toward a set landmark. Use `when` to tie a source to fields in the indexed shot's `environment`. A source without `when` stays active across cuts in that location.

Set an exposure for each lighting state. Set the location's `depth` to the near and far distance in Blender units. Set a tighter range in `depth_overrides` for a close shot whose planes cluster in the location range. Add each required panel to `shots` with its lighting intent. The unfiltered commands process those entries in reading order. You can also request an individual posed panel from a registered location with `--panel`. The reading order comes from `panels.tsv`, including inserted IDs.

Trace every source whose state changes. For example, keep a lantern by its post through a lightning flash and let window light enter only after a curtain opens.

## Render and review

1. Run the render command from the comic root. Point `--blender-python` to Python with `bpy` 5.1.2 installed.

   ```sh
   EDITION='Issues/001 - Example/Edition 1'
   python3 tools/photography.py render "$EDITION" --blender-python /path/to/blender-env/bin/python
   python3 tools/photography.py packet "$EDITION"
   ```

2. Inspect each frame's three PNGs and the neighboring states in the packet. `neutral.png` is a gray studio view of the pose and contacts. `lit.png` keeps the set materials and uses the specified sources. `depth.png` maps the camera distance from near white to far black. Empty space and anything beyond the far distance are black. The blackout panel can have a black lit guide with readable neutral and depth passes. All three use the indexed pose, camera and aspect ratio. The renderer opens the posed file and writes the guides without saving any changes to the pose.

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
