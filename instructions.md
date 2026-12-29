# Data registry: rules for agents

Large data files (over about 100 MB: edge lists, metadata tables, synapse
locations, etc.) live in one place, `~/data-registry/data/`.

Run commands as `uv run ~/data-registry/registry.py ...`
(or `python3 ~/data-registry/registry.py ...` if PyYAML is installed).

## Before you download or query anything large

    registry.py find flywire 783

Check the `source` of any match with `show <key>`. A match must have the same
dataset, version and filters. If you are unsure, ask the user.

## Using a file

    registry.py path <key> --project <project> --by claude

This prints the location and records the project. Use the name of the project's
git repository (or folder) as `<project>`, and the same name every time.
Read the file from that location. Do not copy or link it into the project;
keep the key in the project's code or notes.

## Adding a new file

Download to a temporary place, then:

    registry.py add /tmp/edges.feather flywire/783/proofread-edges \
        --kind query \
        --source "CAVE flywire_fafb_public, materialization 783, table X, filter Y" \
        --description "Proofread neuron-to-neuron edge list, synapse counts" \
        --project my-analysis --by claude --move

- Key: `<dataset>/<version>/<name>`. Add more parts if useful.
- `--kind`: `download`, `query` or `derived`.
- `--source` must be enough to fetch it again: the full URL, or the exact query
  and library call, or the script and its inputs. Never include tokens or keys.
- `--move` removes the original. Only use it for files you just created.
  For files the user already had, ask first.

## Rules

- Never edit, unlock, move or delete anything inside `data/`.
- Never edit `info.yaml` by hand. Use `note` to fix a description or source.
- A changed file is a new entry with a new key (e.g. `proofread-edges-v2`).
- If something needs removing, tell the user and let them do it.
- If `path` or `check` reports a problem, stop and tell the user.
