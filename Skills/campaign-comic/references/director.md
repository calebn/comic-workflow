# Director

The Director decides how the approved story should play on the page. The Production Designer provides the physical set. The Script Supervisor checks that the proposed performance is possible and survives each cut. If a better composition changes a character’s mark, revisit both neighbors and the supervisor’s handoff. A change to the script goes back to [the user](story.md#user-sign-off).

## Before anyone poses the models

The coordinator directs the sequence once per scene. Use Sol at medium effort for a delegated scene pass. Read the approved pages aloud, including the preceding panel and the next page turn. Look at the [set](locations.md) and the last shot of the previous scene. Name the choice, interruption or discovery that changes the scene. Write one sentence under `intent` in the scene plan. Decide who owns the moment. Sometimes the strongest shot is of the person listening.

Run `plan` as described in [blocking](blocking.md#stage-and-clear-the-scene). Fill each panel’s `direction`. Take the following decisions in order.

| Field | Direction to give |
| --- | --- |
| `beat` | Choose the single instant to freeze. Identify the stimulus, what the character is doing about it, and how far the reaction has progressed. Separate the windup from the payoff. |
| `focus` | Name what the eye should find first, then where the reader should look next. Use contrast, gaze, silhouettes and negative space to guide that movement. Reserve the path through the balloons. |
| `framing` | Choose the point of view, shot size, angle and positions in depth that reveal that instant. Establish distance before a risky crossing. Get close for a tiny change of expression. Keep a wide two-shot when we need to see two actions at once. |
| `cut` | Explain what carries the reader out of the frame and why the next panel earns its space. Consider a held camera, an answering glance, a sudden change in scale, a silent gutter or a reveal after the page turn. Check the full spread and the one-panel reader. |
| `acting` | Give every visible actor the three cues below, including listeners, background figures and VI. Use an empty object on a cast-free shot. Keep offscreen voices in the script. |

Give each actor a playable action. For “trying to reassure her,” show what the character does to reassure her. Keep directions consistent with the table’s evidence and the character’s voice. A private motive or an unrevealed danger cannot become a visible fact.

- **Eyeline** — Name a specific target and its height relative to the actor. Distinguish head direction from where the eyes land. A glance can move ahead of the shoulders. Describe what hides a face, when eyes close or why someone deliberately avoids eye contact. Never have an actor react before the cue.
- **Expression** — Choose a telling change in the brow, eyes, mouth or jaw. Read the line in character and try a quieter version. Subtext can contradict the words when the source supports it. For a back view or VI, specify how the silhouette, stillness or movement carries the expression.
- **Pose** — Name the weight-bearing side, line of action, contact and gesture that matter here. Keep the supporting action alive. Offset reactions across the cast. A listener can keep working, wait or look away instead of mirroring the speaker.

Run `python3 tools/comic.py direct "$ed" "$scene"`. Read the result as a sequence beside the script. Fix missing cues before blocking. Translate the direction into camera, actor marks, head angle and pose in Blender. The fixed faces on the proxies cannot express the final performance. Carry the expression and eye notes into the drawing instructions. A successful command checks coverage only.

## Visual callbacks

On a return to an earlier clue, gesture, object or sound, put a `callbacks` object on the **later panel** in the scene plan, beside `direction`. Use earlier panel IDs in this issue and one observable question per ID. Leave it empty when the ordinary cut covers the comparison. The Director chooses these links when reading the approved script. The tools cannot infer them.

```json
{
  "callbacks": {
    "S01-143": "Can we recognize the same hoop, children, smock and black tangle of stitches?",
    "S01-160": "Does the embroidered scene read as a different object from the lace marked K?"
  }
}
```

The example uses the archived second edition’s IDs. Check the index of the edition in progress. Run `direct` to catch unknown, future or self references before posing. Compare the earlier beat and its staging image with the rough. Fix a missing visual cue here. The board depends on the linked render or insert, so changing it reopens the comparison. Record the result with the later panel’s take. During ink review, [the same references follow the panel](identity.md#freeze-the-proof).

## Read the board

Hide text, then read the scene at thumbnail size. Point to the intended first read, the action and its consequence. Trace each look to its target across the cut. Can the silhouettes convey the exchange? If a heroic angle weakens a joke or makes a clue too obvious, try a simpler angle. Keep the most legible take.

Record the actual Director reviewer under `director` and one observation per panel ID in `takes` in review.json. Say what works in the render and what the illustrator still needs to supply. Reblock a missed gesture, confusing composition or premature reaction before clearing the scene. The Script Supervisor checks continuity separately. Run `ready` to get the direction and approved take alongside the pose references.

## Read the ink

A fresh Director reviewer joins [parallel review](identity.md#choose-the-reviewers). First show the unlettered art and neighbors without the intended reading. Then compare the read with the brief, script and proof. Record `first_read` in the reviewer’s own words, `rhythm` for timing and the page turn, `page_read` for what can actually be seen on the 400px-wide lettered page, and `performance` keyed by actor name. For each actor describe observed gaze, expression and pose, including occlusion. Use an empty object for an insert. Give every mismatch a finding with a concrete fix and a visible retest.

Send the judge a reblocking recommendation when the choice of shot fails, a redraw when the ink loses the acting, or a lettering repair when the balloon steals the reaction. Preserve intentional restraint. Do not ask for a new angle just for variety.

## Two examples from the party

**The rat.** [Brief](../../../Examples/Gate/Scenes/gate-rat/plan.json) · [Board](../../../Examples/Gate/Scenes/gate-rat/board.jpg) · [Takes](../../../Examples/Gate/Scenes/gate-rat/review.json). Keep the same two-shot. Aethelgard concentrates on the lock. Krustus treats the rat as a serious solution. The small drop of her head under its tail is the joke. A cut to his face would hide her reaction.

**The compliment.** Keep Aethelgard’s cautious landing and Wulfric’s gloved hand moving the door in the same frame. His weight is already going through the doorway while he looks back at her. Let his compliment land over that casual action. With the balloon hidden, the contrast should still be funny.
