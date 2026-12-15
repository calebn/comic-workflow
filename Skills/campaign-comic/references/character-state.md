# Check character continuity

The Script Supervisor owns the state between panels. The Director owns the performance. Start with the approved script and the [scene board](blocking.md). Keep the party’s knowledge at this point in the story separate from the GM’s notes.

## Record changes once

After a character correction, update the [identity registry](../../../Art/Characters/Identity.json) for enduring features. Add the approved reference there and rebuild the [character cards](../../../Art/Characters/Identity.html) with `python3 tools/identity_cards.py`. Use [Visible props](../../../Art/Models/Visible%20props.md) to distinguish the owner of a keepsake from the character carrying it in a particular issue. Record that story state in the issue and keep the visual rule in the registry. Recheck the new brief before drawing. A screen-side description of a symbol assumes a front view. Follow its projection around a turn.

Create `Characters.json` in the edition. Use the following shape.

```json
{
  "previous": null,
  "scenes": {"wind": ["Aethelgard", "Ru", "Wulfric"]},
  "changes": {
    "S01-110": {"Ru": {"scarf": "worn", "source": "Draft 004, S01-110"}},
    "S01-168": {"Ru": {"scarf": "off", "source": "Draft 004, S01-168"}}
  }
}
```

- Use `null` for the opening issue. Otherwise give the preceding completed edition’s directory relative to the comic root. Preserve that edition in Git.
- List the participants in each scene by directory name, including silent companions and offscreen speakers. A scene roster covers the whole sequence. It does not place everyone beside the camera or imply that everyone witnessed a clue.
- In `panels.tsv`, set `identity_cast` to exactly the visible registered actors, including VI, reflections, fragments and background figures. Use `none` for an empty shot. Match the Blender cast and the Director’s acting cues. Keep appearances distinct from who spoke.
- Record persistent changes on the first panel where they take effect. Give each actor’s change a source, such as a transcript turn, approved correction or staging decision. Use stable field names and nonempty text. A later value replaces that field only. The index sets reading order, even when the panel numbers jump. A cutaway preserves the prior state.
- Track story-relevant changes such as injuries, wet clothing, an active magical effect, a clue someone learned or a theory they hold. Mark guesses as guesses. Track a unique prop under one owner and name its current holder. Keep transient grip, expression, pose and gaze in the shot and direction. Keep permanent features in [Identity.json](../../../Art/Characters/Identity.json).
- Use `Ru.scarf` with `worn` or `off`, `Regnor.shield` with `carried`, `raised`, `stowed` or `set-aside`, and `Krustus.hat` with the socket `Head`, `Hand.R`, `Hand.L` or `off`. The check compares these fields with the rig when declared. Review the rest visually.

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
    "Ru": {
      "status": "match",
      "evidence": "Her raised hand stops at her bare throat.",
      "fields": {"scarf": "The silk clears her collar."}
    }
  }
}
```

Use `uncertain` for another inspection or `mismatch` for a correction. Supply `repair` with a location, action and retest. Include the finding for the judge. A clean ballot cannot dismiss contradictory state evidence. Changes to the brief or proof invalidate prior clearance. Changes to the census invalidate the round. Recheck the current version before accepting.

## Close the issue

After the complete issue passes, run `python3 tools/comic.py handoff "$ed"`. Commit `Characters.end.json` with the reviewed edition. It records the closing fields and a receipt tied to the index, state and final review. A changed predecessor requires a fresh verified handoff. Preserve the earlier edition before replacing a snapshot.
