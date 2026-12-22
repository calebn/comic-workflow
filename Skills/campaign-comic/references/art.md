# Review one image at a time

For narrative panels, distribute these checks across the [four reviewers](identity.md) on one frozen proof. For standalone studies, include the series character cards and their source images in the reference check.

Follow the [rigid geometry pass](geometry.md) for campaign-designated features. Inspect the projected layer and final drawing.

For a panel, run `python3 tools/comic.py frame "$ed" "$panel"` with its actual ID. Read the prior and next actions. Open the actual render, the selected clean painting and the final lettered page. Read inserts.json to find replacements. A missing final proof during production is expected. Never use an obsolete base painting as proof. For a standalone image, run `python3 tools/comic.py art "$image" --prepare "$study" "$other_reference"` with one or more real references. Review the resulting IMAGE.review.json, then run `python3 tools/comic.py art "$image"`. Preserve an older report alongside its image before changing either one.

## Distinct visual passes

- **Evidence and acting.** Describe the frame without looking at the prompt. Who is speaking or acting, on what, with what visible consequence? Is the important simultaneous action actually visible? Compare to source, board and the [Director’s intended beat](director.md#read-the-ink). Follow what the listener does as the line lands. No added clues or later knowledge.
- **Identity and model.** Compare facial likeness against the approved portrait first, then compare body shape, hair, silhouette and costume with the approved studies. Use the Blender view for pose and contact. Record facial likeness independently of hair and wardrobe. Account for foreshortening and viewpoint. Check both profiles, reverse views and light direction. Count each recurring attachment and confirm its body side.
- **Anatomy and grip.** For a head turn or a hand at the throat, follow the jaw into the neck, collarbone and shoulder. Check the silhouette and hand contact against the character study. Watch for a shadow that reads as a raised cord. Trace shoulder, sleeve, elbow, wrist, palm or back to each fingertip. Mirror the gesture with your own hand. Count four fingers and one thumb when fully exposed. Accept a hidden thumb when the wrist angle and overlap explain it. Record what hides it. Reject duplicated arms, reversed thumbs, fused fingers, backwards elbows, disconnected wrists, floating grips, unbalanced feet and impossible weight bearing. Zoom in, then check silhouette at reading size. Use the [hand record format](#hand-records). Use separate entries for multiple views on a turnaround, e.g. `actor-front` and `actor-profile`. Avoid inventing exact counts at tiny scales.
  - For a flat push, rotate the view mentally until the fingers point up. With the back of the hand visible, a left thumb falls on the reader’s right and a right thumb on the reader’s left. Reverse that for a visible palm. Trace the thumb web to the index. A surface behind the palm cannot hide the thumb by itself.
- **Space and props.** Compare side by side with the preceding and following frames. Track landmarks, camera line, sightline, distance, scale, screen direction, light, possession, orientation, wear and state. A released object leaves its old socket. Motion lines trail back to the source. Check the physical opening, underside, hinge, attachment and empty space. Preserve the direction and timing of the setup and payoff.
- **Legibility and finish.** Check line weight, crosshatching, palette, shadow edges, depth, joints, background tangents and unintended symbols. Protect faces, gestures and clues from balloons, seams and cropping. Read actual text at phone size. If a study has no lettering, record that observation.

For a new item or character, record the source, unresolved design choices, and approved angles. Add a detachable model when the item recurs in different poses.

Keep the relevant observations in evidence, model, anatomy, staging, lettering, hands and continuity. Each entry records what was seen. Mark pass only after all applicable checks succeed. If an edit changes one detail, inspect the rest again and compare both neighbors.

## Hand records

Set `hands` to `"none"` if no hand appears. Otherwise use one string per hand, such as `"Morgan right back 4 thumb occluded by the rail"`. Record a single-word owner, the anatomical side (`left`, `right` or `obscured`), the view (`palm`, `back`, `edge` or `obscured`), a visible count of 1 to 5 or `hidden`, and an explanation mentioning `thumb`. When fewer than five digits are visible, include `occluded` and explain what hides them.
