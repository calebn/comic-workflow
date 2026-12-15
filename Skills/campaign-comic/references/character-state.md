# Check character continuity

The Script Supervisor owns the state between panels. The Director owns the performance. Start with the approved script and the [scene board](blocking.md). Keep the party’s knowledge at this point in the story separate from the GM’s notes.

## Record changes once

After a character correction, update the series identity registry for enduring features. Add the approved reference there and rebuild the character cards with `python3 tools/identity_cards.py`. Check the series prop register for the starting owner and the issue state for the current holder. Record that story state in the issue and keep the visual rule in the registry. Recheck the new brief before drawing. A screen-side description of a symbol assumes a front view. Follow its projection around a turn.

Create `Characters.json` in the edition. Use the following shape.

```json
{
  "previous": null,
  "scenes": {"wind": ["Mara", "Jon"]},
  "changes": {
    "P001": {"Mara": {"letter": "held", "source": "Approved draft, page 1"}},
    "P002": {"Mara": {"letter": "delivered", "source": "Approved draft, page 2"}}
  }
}
```

- Use `null` for the opening issue. Otherwise give the preceding completed edition’s directory relative to the comic root. Preserve that edition in Git.
- List the participants in each scene by directory name, including silent companions and offscreen speakers. A scene roster covers the whole sequence. It does not place everyone beside the camera or imply that everyone witnessed a clue.
- In `panels.tsv`, set `identity_cast` to exactly the visible registered actors, including reflections, fragments and background figures. Use `none` for an empty shot. Match the Blender cast and the Director’s acting cues. Keep appearances distinct from who spoke.
- Record persistent changes on the first panel where they take effect. Give each actor’s change a source, such as a transcript turn, approved correction or staging decision. Use stable field names and nonempty text. A later value replaces that field only. The index sets reading order, even when the panel numbers jump. A cutaway preserves the prior state.
- Track story-relevant changes such as injuries, wet clothing, an active magical effect, a clue someone learned or a theory they hold. Mark guesses as guesses. Track a unique prop under one owner and name its current holder. Keep transient grip, expression, pose and gaze in the shot and direction. Keep permanent features in the series identity registry.
- Use the series field names and values when a series rule checks them against the rig. Inspect all recorded state against the finished artwork.

## Clear a small proof before spending a final illustration

Complete the issue index, plans, shot specifications and rosters first. Clear the board for the scene you are drawing. New Blender blocking renders use at most 640 pixels on the long side and four Cycles samples. Larger existing renders and inserts get proportional review copies. Keep the originals, full-size geometry studies and publication settings.

```sh
python3 tools/comic.py rough "$ed" "$panel"
```

The `rough` output includes the current `profiles` for every visible actor. Give those references and trait guides to the supervisor and artist with the brief. Read them at proof scale, allowing genuine occlusion and projection. The profile digest in the brief ties clearance to those decisions.

Read the small image silently against the neighboring shots. Then inspect the brief. Compare the visible cast, off-camera participants, previous marks, held objects and acting with the script. The earlier mark is a reference for the cut. Never put an off-camera actor into a panel to fill space.

In the returned `Roughs/PANEL/VERSION/review.json`, keep the digest. Record `supervisor`, the action read under `silent`, the handoff under `continuity` and one observation in `actors` per visible actor. Check anatomy and small details on the full guides. If the action or casting fails, mark `revise`, describe the fix and retest, and return to the board. Set `pass` only after inspection. The supervisor handles this review without another script approval.

```sh
python3 tools/comic.py ready "$ed" "$panel"
```

Only a successful check releases the panel for illustration or redraw. Give the artist the returned brief, acting cues, approved render and character references. Save these with the prompt. Keep the final clean panel at native resolution. Never enlarge a rough for delivery. Omitting the panel runs the proof step or readiness check across the issue.

## Count the figures before showing the plan

```sh
python3 tools/comic.py census "$ed" "$panel"
```

Give a fresh independent reader only the clean art, the task and the blank report. Use Terra at medium effort and the general identity sheets if needed. Withhold the brief, expected roster, other reviews and conversation. Keep the image digest. Enter the reader ID, overall evidence and an `observed` map from character names to visible evidence. Use an empty map for an empty frame. Put unidentified figures in `uncertain`, or enter `[]` after checking. A new clean image requires a new read.

```sh
python3 tools/comic.py census "$ed" "$panel" --check
```

An extra, missing or uncertain figure blocks acceptance. Inspect at full size. Send disagreements through [parallel review](identity.md) and the independent judge. Correct a mistaken census with fresh visual evidence. Reblock an intended extra or redraw an unintended one. Never edit the roster solely to clear a warning.

The staging reviewer compares the finished ink with `continuity.brief` in the round packet. In `staging.json`, record `characters` with exactly the visible names. Use `{}` for a cast-free insert. For each name include a status, evidence and one observation for every carried field. Identify the occluder, crop or reason a fact has no visible effect. Do not illustrate an unspoken theory. For example, a cropped frame might yield this entry.

```json
{
  "characters": {
    "Mara": {
      "status": "match",
      "evidence": "Her open hand is empty after the delivery.",
      "fields": {"letter": "Jon holds the envelope at the edge of the frame."}
    }
  }
}
```

Use `uncertain` for another inspection or `mismatch` for a correction. Supply `repair` with a location, action and retest. Include the finding for the judge. A clean ballot cannot dismiss contradictory state evidence. Changes to the brief or proof invalidate prior clearance. Changes to the census invalidate the round. Recheck the current version before accepting.

## Close the issue

After the complete issue passes, run `python3 tools/comic.py handoff "$ed"`. Commit `Characters.end.json` with the reviewed edition. It records the closing fields and a receipt tied to the index, state and final review. A changed predecessor requires a fresh verified handoff. Preserve the earlier edition before replacing a snapshot.

## Does the pose carry the weight?

The Script Supervisor checks every panel before ink and again on the clean drawing. Read the pose at phone width first. Can you tell what carries the weight? Compare the approved study and adjoining shots. A correct attachment can still leave an object floating, balanced on an implausible surface or crossing the body. Inspect all visible contact, including unregistered characters, shared loads, handoffs and cropped hands. Allow natural occlusion. Do not force a thumb into view or impose a universal angle.

Before running rough on a panel with visible handling, run the following with the pinned Blender Python. This renders two small alternate views of the **same saved pose** in Studies/Handling. It does not move the actors or save over the scene. Inspect the actual support from another angle. If the camera target is far from the hands, rerun with `--focus ACTOR` to center two more views on the character. If both views are blocked, make a clearer study and keep the shot on hold. A changed pose or changed study requires a fresh rough review.

```sh
.blender/bin/python -B tools/prop_views.py "$ed" "$panel"
```

Fill in the rough report’s handling section. The form seeds tracked attachments and series requirements. Add other items by stable name, including objects carried by extras. If no one carries anything, leave items empty and describe what the hands are doing in survey. For an obscured object give its holder, status hidden and an occlusion reason. For visible objects record observations like these.

```json
{
  "handling": {
    "survey": "Only Mara carries anything. Her other hand holds the door.",
    "items": {
      "prop basket": {
        "holder": "Mara",
        "status": "natural",
        "contact": "The handle rests inside the curled fingers.",
        "anatomy": "The wrist continues the visible forearm through the cuff.",
        "weight": "The shoulder dips on the loaded side.",
        "clearance": "The rim clears the hip as she turns into the doorway.",
        "view": "The side view shows the far edge below the wrist."
      }
    }
  }
}
```

For a shared load or rescue, record each carrier and each brace as a separate item. Follow every shoulder, elbow and wrist to its contact in the shot and a second view. Check which limb passes in front and what actually bears weight. Look for a sag, a compressed fold or another visible effect of the load. Hands merely touching clothing do not establish support. If an occluded limb leaves the action ambiguous, return it to blocking.

At ink review, read the image independently before comparing continuity.handling. Use the same handling structure in staging.json, checking the phone proof and full-size ink instead of repeating view. Confirm which limb supports each object, gravity, wrist and elbow continuity, clearance, shadows and the preceding and following pose. For uncertain or mismatch, record evidence, repair and retest. Include source set to pose for a staging error or ink for drawing drift. An unresolved observation returns to inspection. A faulty pose goes back to blocking. Drift in the artwork goes back to generation. Recheck the replacement against the new evidence before clearing it.

### Whole-body trace

**Director, before staging.** Specify who bears weight and which bodies must remain still. Use the incoming beat in the scene plan. A camera change alone never moves the skeleton. A held pose can refer across cutaways to an earlier shot on the same set.

```json
{
  "hold_from": {"Mara": "P001"},
  "support": {
    "Mara": {"mode": "both"},
    "Jon": {"mode": "airborne", "reason": "Mid-leap over the gap before landing."}
  }
}
```

The default expects either foot planted. Use `left`, `right` or `both` for a specific plant, from the performer’s perspective. For `airborne` or `supported` give a reason identifying the action or actual support, such as a bench, wall or another person. This changes only the foot test. Inspect the substitute contact and the load through the supporting body. Use `hold_from` for individual actors. An existing whole-shot `hold` compares the cast with the preceding panel. A locked camera alone allows acting.

**Blender, at stage.** Each humanoid gets a color-coded camera projection, depth coordinates, world joints, sole probes and two alternate views in the private edition under `Studies/Handling`. To refresh a study for an existing pose run the following with the Blender interpreter.

```sh
"$blender_python" tools/prop_views.py "$ed" "$panel" --skeleton
```

For additional set figures supply `staging.extra_chains` and set `trace_required` on the beat when there is no standard biped. Inspect passive figures and nonhuman rigs against their own geometry. Keep their body and contact checks in the visual review.

**Script Supervisor, at rough.** Read `brief.pose_check` before approving the proof. Missing or stale evidence requires a new study. For each actor follow the head and neck through the spine and pelvis. Trace both shoulders, elbows, wrists and hands, then both hips, knees, ankles and feet. Check the load, balance and negative space in the shot and side views. Verify hidden joints using depth in `skeleton.json`. A naturally concealed digit or joint can stay concealed. Check the whole body even in a tight crop.

- Fill `handling.skeleton` for the overall action and `handling.poses` by actor. Compare each shared performer on consecutive shots of the same set in `handling.comparisons`, keyed by source panel then actor. Check changes of facing, planted feet, supports and whether the action actually explains the motion.
- Treat each flag as an instruction to inspect and retest. Correct faults in the rig, restage and repeat rough. A broken declared hold requires reblocking. If the story calls for movement, correct the plan and repeat review.
- For a demonstrated false alarm, record the exact current angle image path from `brief.prop_views` in `handling.exceptions[flag].view` and a distinct visible explanation in `evidence`. If the view cannot establish clearance, get a closer angle with `--focus` or restage. Never waive an uncertain contact. Changing a study or compared source invalidates the rough.

**Independent readers, at ink.** The blind reader first uses only the actual ink and records `support_read` with status `clear` or `uncertain` and evidence. The staging reviewer separately traces the finished bodies, compares them to the reference and adjacent drawings, and supplies fresh `handling.skeleton` and `handling.poses` observations. Recheck rough exceptions at phone and full size. Route ambiguity to inspection, faulty staging to blocking and drawing drift to regeneration. Repeat on the replacement.
