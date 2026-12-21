# Comic workflow

Turn a script into a staged, illustrated comic. The tools track approval of each draft, check character and location continuity across panels, prepare review packets, and compare lettered pages with their approved proofs.

[Project layout](Project%20layout.md) · [Production skill](Skills/campaign-comic/SKILL.md) · [Series settings and rules](tools/README.md) · [Runtime](runtime/README.md)

## Start another comic

Start in a Git repository for the new comic. Give it its own series directory and pin this workflow as `Studio`.

```sh
git submodule add https://github.com/calebn/comic-workflow.git Studio
cp Studio/starter/comic ./comic
cp Studio/starter/AGENTS.md ./AGENTS.md
mkdir -p Campaign .agents/skills
ln -s ../../Studio/Skills/campaign-comic .agents/skills/campaign-comic
printf '%s\n' '{"title":"North & South","reader_slug":"north-south"}' > Campaign/style.json
printf '%s\n' '{"edition":"Issues/Pilot","agent_skills":["campaign-comic"]}' > Campaign/production.json
./comic files
```

Commit the root `AGENTS.md`, skill link, launcher, campaign settings and Studio pin together. If your agent skips automatic discovery, ask it to read the root `AGENTS.md`. See [agent setup](Project%20layout.md#agent-setup) to upgrade an existing series or add reviewers.

Use a new directory for each issue. Keep working art and drafts outside public Git history. Record your cast in `Campaign/Identity.json`, your visual and editorial decisions in `Campaign/Direction.md`, and your production choices in `Campaign/production.json`. See the [configuration guide](tools/README.md) before adding custom model checks.

Copy the [starter files](starter/) into your first issue. Replace the template instructions with the story before presenting the draft.

```sh
mkdir -p Studio/Issues/Pilot
cp Studio/starter/Story.md Studio/starter/panels.tsv Studio/Issues/Pilot/
./comic files --production
```

Run `(cd Studio && python3 tools/comic.py script Issues/Pilot present)` from the series root after writing the draft. Follow the [approval procedure](Skills/campaign-comic/references/story.md#user-sign-off). Use the same Studio-relative issue directory on every machine so the approval digest stays valid.

### Inputs for a lettered proof

After script approval and art review, place the full artwork in `Art/01.png` inside the issue. Store its lettering as a JSON array in `Lettering/01.json` with records such as `["Caption", "One train left.", 220, 80, 22]`. The fields are the role, exact script text, center x, center y and type size. For speech, append the two tail coordinates. Set `inserts.json` to `{}` for a page with no extra art layers. Repeat the numbered files per page. Use the [lettering environment](runtime/README.md) to run `python3 tools/letter_issue.py Issues/Pilot proof.pdf 01` from Studio. Keep the proof private. See [proof review](Skills/campaign-comic/references/proof.md) for the full delivery checks.

## Work on an existing comic

Clone its repository with `--recurse-submodules`. Run `./comic files` to check the public checkout. For existing launchers, use `python3 -B Studio/runtime/files.py` or route the `files` command as shown in [starter/comic](starter/comic). Keep existing series commands intact. Read its campaign instructions and restore its private production assets. Run the commands in the [skill](Skills/campaign-comic/SKILL.md) from Studio. Campaigns using the [managed runtime](runtime/README.md) provide a launcher and the corresponding storage configuration. A standalone workflow checkout needs neither a storage account nor another comic's files.

## Update the workflow

Run the [standalone and campaign tests](tools/README.md#verification) before changing a campaign's Studio pin. Compare the active issue's readiness report and rerender a saved page. Commit the workflow first, then record the tested Studio commit in the campaign repository. Keep the public release, private working art and historical backups separate.
