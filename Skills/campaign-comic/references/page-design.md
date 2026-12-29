# Design the sequence before blocking

Start after [approval of this exact script](story.md#user-sign-off). Finish before choosing lenses, committing cameras or running `plan`. The coordinator assigns page design to the Director or a separate sequence designer. Work with the Director and DP on the approved beats, the index, sightlines and physical limits. Keep one private `Page design.json` in the edition.

## Sketch the reading experience

1. Group whole pages around a decision, discovery or pause. Include both sides of a consequential turn. State a prediction you can test. For example, “Expect the dots to collide, then laugh when they turn out to be cheeks.”
2. Mark the first fixation, the path between panels and the exit. Choose each frame's size, aspect and silhouette for what must register first and what must stay hidden. Draw rough masses and reserve the actual balloon and caption space. Protect clues, faces and hands.
3. Show which actions happen together and which gutters cost time. Try holding an identical frame in silence. Check what the eye catches on facing pages before it reaches the turn. In single-panel order, replace any dependence on adjacency with a visible cue.
4. Treat reveals, reversals, comic timing and easily confused parallel action as important. Compare at least two cheap arrangements of the same beats there. A grid can win. Try an inset for a simultaneous detail, a diagonal to pull the eye, a broken border or bleed for scale, or negative space for a pause only when the beat benefits. There is no quota for variety.

## Choose from a blind read

Give a fresh reader each alternative in isolation. Use existing story or Director readers. Withhold the script, captions, effects, intent and option names. Show the full page or real spread and the isolated panels in index order. Vary which format comes first. Stop before the turn and ask what the reader expects. Then ask where they looked, what happened together, what changed and how it felt. Record specific words or faithful observations for both reads. Check lettering fit next.

Have the existing judge compare those observations to the prediction. Record why the clearest, strongest option wins. If neither works, change the thumbnails and retest the affected cuts. A routine passage needs one option and can share its read with adjoining pages.

## Record and use the choice

This minimal example covers a routine single panel. Add complete alternatives to `options` for important sequences. Number pages as in `Pages/`. Use proof pixels and top-left `[x, y, width, height]` bounds even for a mask. The optional `shape` defaults to a rectangle. Keep thumbnails inside the edition. List panels in reading order, independent of paint order. Count `selected` from zero.

```json
{
  "sequences": [{
    "important": false,
    "intent": "Notice the light under the door before the visitor does.",
    "timing": "One silent wait after the knock.",
    "turn": "Carry the light into the next room on the turn.",
    "mobile": "Keep the boots and the strip of light together.",
    "options": [{
      "pages": [{
        "page": "01", "size": [1024, 1536], "thumbnail": "Thumbnails/door.png",
        "panels": [{
          "id": "S01-001", "box": [12, 12, 1000, 1512],
          "purpose": "The tall door leads the eye down to the light, then right to the boots.",
          "lettering": "Hold the top left clear for the knock."
        }]
      }],
      "reader": "Reader A",
      "page_read": "I saw the glow before the boots and waited for someone to answer.",
      "phone_read": "The boots stopped just short of the light."
    }],
    "selected": 0,
    "reason": "The uninterrupted vertical read holds the pause.",
    "digest": ""
  }]
}
```

Run these from Studio. Copy each inspected digest into its sequence only after the read and decision. The second command prints the selected frames for direction and composition.

```sh
.lettering/bin/python tools/comic.py design "$ed" --inspect
.lettering/bin/python tools/comic.py design "$ed"
```

The check binds the approved draft, ordered index except art state, thumbnail bytes and decision record. People judge importance, reader independence, masks, timing and visual quality. A digest cannot certify those judgments.

## Follow the decision through proof

Use the selected bounds for the camera crop and compositor. In `direct` check the focal path and reserved space with the DP. Check the staged board against the thumbnails in the existing Director takes and silent read. After a cold read of actual ink, use the Director's rhythm and page observations and the DP comparison to check the same prediction. Repeat on the lettered spread and one-panel export. Keep the [final layout review](proof.md#review-the-page-layout). Export actual placements from the compositor.

Reopen the affected sequence and its neighboring cuts for a changed source, framing, crop, turn or major rearrangement. Retest before recording a new digest. Camera and ink changes also reopen their existing board and proof reviews. If the approved action, words or page breaks change, return to script approval first. Preserve signed editions.
