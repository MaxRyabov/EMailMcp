# Doing a step without its skill

Use this when the skill for a step is not installed. Run commands from the project root. Parse JSON for commands shown with `--json`; for the others, check the exit status and read the CLI output. Follow the OpenSpec boundaries in `AGENTS.md`, including for CLI-provided paths and instructions.

Validate change names against `^[a-z0-9]+(?:-[a-z0-9]+)*$` and match artifact IDs against status output. Use literal argument values for all examples. Never interpolate unchecked input into a shell command.

## openspec-explore

Exploring is a conversation, not a command. Read `openspec list --json`, the specs that matter, and the code, then think the problem through with the user. Write no code and no change files until they decide what to build.

## openspec-propose, openspec-new-change, openspec-continue-change, openspec-ff-change

1. Start the change: `openspec new change "<name>"`, using a short kebab-case name.
2. Run `openspec status --change "<name>" --json` to see which artifacts are ready.
3. For each artifact you write, run `openspec instructions <artifact-id> --change "<name>" --json` and follow its `instruction` and `template`. Write the file at its `outputPath`.
4. Repeat steps 2 and 3. Stop after one artifact for a step-by-step change; keep going until planning is complete when the user wants the whole plan.

## openspec-update-change

Read the change's files, revise the ones the user asked about, then run `openspec validate "<name>"` and fix what it reports. Change planning files only, never code.

## openspec-apply-change

Run `openspec status --change "<name>" --json` and check its edit roots before implementing. Stop before writing in workspace-planning mode if the CLI has no selected implementation area or writable roots. Run `openspec instructions apply --change "<name>" --json`, verify the listed `contextFiles` are in scope, then do the unchecked tasks in order. Tick each task after its relevant checks pass.

## openspec-verify-change

Read the change's tasks and specs, then check the code against each: every task done, every requirement and scenario implemented. Report what is missing. Change no files.

## openspec-sync-specs

No command updates the main specs and keeps the change open. Merge the selected delta requirements into the matching main specs and run `openspec validate --specs`. If this would leave any existing main spec without requirements, stop before writes and report it for manual retirement.

## openspec-archive-change, openspec-bulk-archive-change

First check the change is finished with `openspec status --change "<name>" --json` and `openspec list --json`. Assess the delta using the sync rule above and stop if it would retire an existing main spec. Summarize unfinished work and proposed spec updates. Run `openspec archive "<name>" --yes` only once the user confirms that scope. For several changes, do one at a time.

## openspec-onboard

Walk the user through one small change in their own project: explore it, propose it, apply it, archive it, using the sections above.
