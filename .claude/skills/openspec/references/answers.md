# Answers to common questions

Use this when the user asks how OpenSpec works or how to set it up. Run `openspec --version` and rely on `openspec <command> --help` for supported flags. If help is unavailable, report the limitation and avoid guessing.

## Where things live

- `openspec/specs/<capability>/spec.md`: how the system behaves today, as requirements with scenarios.
- `openspec/changes/<name>/`: one planned change. Usually `proposal.md`, `specs/` (the spec updates), `design.md` (optional), and `tasks.md`.
- `openspec/changes/archive/`: finished changes.
- `openspec/config.yaml`: the project's schema, `context` lines every agent reads, and per-artifact `rules`.

## Checking things

- See [Checking progress](where-things-stand.md) for listing and inspecting changes and specs.
- Run `openspec validate "<change-id>"` after checking the ID is lowercase kebab case and passing it as a literal argument. To validate everything, use `openspec validate --all`.
- A dashboard of everything: `openspec view`.

## Setting things up

- Set up a project, or add an agent to it: `openspec init`.
- Choose which skills are installed: `openspec config profile`, then `openspec update` in each project.
- To refresh this repository's skills, follow the root README and carry forward the project changes.
- Teach agents something about this project: add a short line under `context` in `openspec/config.yaml`. Edit the file only after the user approves the wording.
- See or change the artifact workflow: `openspec schemas` lists the schemas, `openspec templates` shows where each artifact's template comes from.

## Stores

A store is a separate OpenSpec repository registered on this machine, for specs that live outside the code. `openspec store --help` lists its commands. Most commands accept `--store <id>` to work in a store instead of this project.

## Something is wrong

- Run `openspec doctor` and read what it reports.
- For feedback, show the user the exact text to send and omit credentials and private project details. If they explicitly approve sending it, pass the text as one literal argument to `openspec feedback` without building shell source from it.
