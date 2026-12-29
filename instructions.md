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

Run `path` at the start of each task that reads a registry file, even if you
already know where it is. This includes files used by code you run. Never
hard-code a path into `data/`.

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

## Large files found elsewhere

If you come across a large data file outside the registry, tell the user and
suggest adding it. Don't add it without a yes.

- Work out where it came from. If you can't, say so, and record "origin unknown"
  plus the old path as the source. Don't guess.
- Copy by default. Use `--move` only if the user agrees, after checking what else
  uses the old path.
- If `add` says the content is already registered, use that entry. Ask before
  deleting the extra copy.

## Freeing space

`stale --days 180` lists entries not used for a while. `offload <key>` deletes
the data but keeps the notes. It works only for single files downloaded from a
URL. `restore <key>` downloads the file again and checks it is identical.

- Never run `offload` unless the user says yes to those keys. Never use `--force`.
- Use `keep <key>` when the user wants a file protected.
- If `path` says an entry is offloaded, run `restore <key>`. Tell the user first
  if the file is over 1 GB. If `restore` fails, stop and tell the user.

## Rules

- Never edit, unlock, move or delete anything inside `data/`.
- Never edit `info.yaml` by hand. Use `note` to fix a description or source.
- A changed file is a new entry with a new key (e.g. `proofread-edges-v2`).
- If something needs removing, tell the user and let them do it.
- If `path` or `check` reports a problem, stop and tell the user.
