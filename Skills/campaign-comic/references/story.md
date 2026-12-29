# Script and source review

Read the current script, the prior ending and any series guidance on story and captions. For a new title, start with the [script template](../../../starter/Story.md) and [panel index](../../../starter/panels.tsv). Use the session’s actual roster. Check timing against recording time, then the focused transcript, recording transcript or audio around ambiguous turns, corrected player notes and synchronized player-visible chat. Preserve corrections. Distinguish the speaker from the character and the holder from the owner. Compare the nearest preceding and following exchanges when an object changes hands or a plan suddenly succeeds.

1. **Evidence.** Check campaign starting assignments and the last illustration for recurring objects. Record owner, holder and transfers. Keep source cues and player-visible evidence for each beat. Avoid later discoveries and invented motives.
2. **Story.** Read it cold without production notes. Trace a goal, interrupted plan, meaningful choice, response and consequence across each transition. Preserve the odd joke, tense pause or relationship that makes this party recognizable. Recheck any gap against the original session. Stop where play stopped. Keep page count flexible.
3. **Voice.** Apply the series caption guidance. Read the captions alone and the story without them using tools/read_story.py. Check that the captions follow the approved narrative voice and leave room for the performance. Check that inscriptions live on the surface described. Compare the lettering with the script and evidence, including names, punctuation and the complete wording of clues.
4. **User review.** [Present the script and wait](#user-sign-off) before handoff.
5. **Handoff.** Put source, clock, action, stable ID and continuity in panels.tsv. Include silent inserts. Divide the issue at scene boundaries, even across page turns. Record what prompts the first action next, where everyone is and who holds each recurring item.

## Follow the quieter players

Before presenting the first draft, compare the session roster with who the reader actually sees making choices. Include companions. Check the original recording transcript for each player, including passages omitted from the focused edit. Search name variants and neighboring turns. Voice scores can suggest who to check. Listen or leave the attribution open when the evidence disagrees. Keep a private time cue for each restored moment. Stage continuing presence in group views without turning a table joke into a new event. No quota for lines or appearances.

## When a stunt or joke depends on timing

Read the turns immediately before and after the move in the recording transcript, even if the focused version seems complete. Look for an overlap between actions, a missed sound or a player describing another character’s reaction. Put the two performances beside each other. What is each person doing at the start, at the point of contact and on the way out? Cover the punchline and check whether the difference is already funny or unsettling. If the draft starts on the return trip, restore the missing action before requesting approval.

## User sign-off

Pause after the editorial and caption passes on every new issue or revision to its reading draft. This checkpoint belongs to the user. A production request, automated review, approval of a concept, silence or a previous version cannot clear it. Do not plan panels, thumbnail, build issue sets, block, draw, letter or release while waiting.

1. Save the complete script in Story.md. Run `python3 tools/comic.py script "$ed" present`. Keep the printed version with this conversation. Share the numbered Script.md link and a brief account of the opening, turning point, ending, uncertain adaptations and major cuts. On revisions call out what changed. The snapshot contains the title and reading draft, leaving the evidence and private editorial notes out.
2. Ask the user directly whether to approve this exact draft or keep shaping it. Offer **Approve this script** and **Revise the script** with space for notes. Allow discussion, alternatives and as many passes as needed. Wait for their reply. In a chat without choice buttons, invite the explicit phrase “Approve this script”. Never generate the answer yourself. Ask for clarification if the reply mixes approval and requested edits.
3. Pass only an actual reply and the version shown with that draft. For feedback use `python3 tools/comic.py script "$ed" revise --version "$version" --reply "$reply"`. Preserve prior snapshots. Apply the agreed changes to Story.md, reread it, present it again and wait. A question alone calls for discussion. Leave the draft pending.
4. Only after explicit approval run `python3 tools/comic.py script "$ed" approve --version "$version" --reply "$reply"`. Confirm with `python3 tools/comic.py script "$ed" check` and resume the authorized scope. This is a local record of the chat decision. It does not authenticate a person or authorize publication. No additional routine user approval is needed for set design or visual checks.
5. A change to the title, dialogue, action, captions or page breaks reopens the checkpoint. For changes after approval present the revised draft before resuming, update the panel index against that version and rebuild affected staging. Recheck boards against the new approval. Private notes outside the reading draft can change independently. For a purely visual fix keep the approved script. For a new edition, work in its own folder.

After approval, complete [page design](page-design.md) before choosing cameras or blocking.
