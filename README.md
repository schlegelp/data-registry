# data-registry

Keeps one locked, documented copy of each large data file, on the file system.

## Setup

    git clone <this repo> ~/data-registry

Add this line to `~/.claude/CLAUDE.md`:

    When working with large data files, read ~/data-registry/instructions.md first.

Needs Python 3.9+ on macOS or Linux, and either [uv](https://docs.astral.sh/uv/)
or PyYAML.

## Layout

    data/<dataset>/<version>/<name>/
        data/        the file(s), locked
        info.yaml    description, source, checksums, projects, dated history

`data/` is ignored by git, so the repo only holds the recipe. Back up `data/`
separately: this is not a backup tool.

## Commands

    registry.py add PATH KEY --kind ... --source ... --description ... [--move]
    registry.py find [WORDS...] [--json]
    registry.py show KEY
    registry.py path KEY --project NAME   (or --no-record)
    registry.py note KEY [--description ...] [--source ...]
    registry.py check [KEY...] [--quick] [--relock]
    registry.py stale [--days 180]
    registry.py keep KEY [--off]
    registry.py offload KEY [--force]
    registry.py restore KEY

Run `check` now and then. It re-reads every file, so it takes a while for large
collections; `--quick` only looks at sizes, locks and stray files.

## Limits

- Locks stop accidents, not a determined user or agent.
- Duplicates are found by identical bytes. The same query saved twice can give
  different bytes, so search before fetching.
- The project list is only as good as the calls to `path`.

## Removing an entry (by hand, on purpose)

    chflags -R nouchg ~/data-registry/data/<key>   # macOS only
    rm -rf ~/data-registry/data/<key>

## Tests

    uv run --with pyyaml python -m unittest discover tests
