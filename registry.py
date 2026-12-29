#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["pyyaml"]
# ///
"""A small file-system registry for large data files. See instructions.md."""

import argparse
import contextlib
import datetime
import fcntl
import getpass
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import urllib.request
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("PyYAML is missing. Use `uv run registry.py ...` or `pip install pyyaml`.")

ROOT = Path(os.environ.get("DATA_REGISTRY_ROOT", Path(__file__).resolve().parent))
DATA = ROOT / "data"
IGNORED = {".DS_Store"}
IMMUTABLE = getattr(stat, "UF_IMMUTABLE", 0)  # macOS only


class RegistryError(Exception):
    pass


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def list_files(folder):
    """All files below `folder`. Links are refused: their target can change."""
    found = []
    for path in sorted(folder.rglob("*")):
        if path.name in IGNORED:
            continue
        if path.is_symlink():
            raise RegistryError(f"Symbolic links are not supported: {path}")
        if path.is_file():
            found.append(path)
    return found


def is_locked(path):
    info = path.stat()
    if info.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH):
        return False
    if IMMUTABLE and hasattr(os, "chflags"):
        return bool(info.st_flags & IMMUTABLE)
    return True


def lock(path):
    os.chmod(path, 0o444)
    if IMMUTABLE and hasattr(os, "chflags"):
        os.chflags(path, path.stat().st_flags | IMMUTABLE)


@contextlib.contextmanager
def write_lock():
    """Stops two agents from writing at the same time."""
    DATA.mkdir(parents=True, exist_ok=True)
    with open(DATA / ".lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def check_key(key):
    parts = key.split("/")
    bad = any(p in ("", "..", "data") or p.startswith(".") or "\\" in p for p in parts)
    if bad:
        raise RegistryError(
            f"Bad key '{key}'. Use e.g. flywire/783/proofread-edges "
            "(no part may be empty, start with a dot, or be called 'data')."
        )
    return key


def entry_dirs():
    if not DATA.exists():
        return []
    found = []
    for folder, subfolders, files in os.walk(DATA):
        subfolders[:] = sorted(s for s in subfolders if not s.startswith("."))
        if "info.yaml" in files:
            found.append(Path(folder))
            subfolders[:] = []  # entries are never nested
    return found


def read_info(folder):
    with open(folder / "info.yaml") as handle:
        info = yaml.safe_load(handle)
    missing = {"key", "description", "source", "files", "projects", "history"} - set(info or {})
    if missing:
        raise RegistryError(f"{folder}/info.yaml lacks: {', '.join(sorted(missing))}")
    return info


def write_info(folder, info):
    handle, temp = tempfile.mkstemp(dir=folder, prefix=".info-")
    with os.fdopen(handle, "w") as out:
        yaml.safe_dump(info, out, sort_keys=False, allow_unicode=True, width=88)
    os.chmod(temp, 0o644)
    os.replace(temp, folder / "info.yaml")


def load(key):
    folder = DATA / check_key(key)
    if not (folder / "info.yaml").exists():
        raise RegistryError(f"No entry '{key}'. Try `find`.")
    return folder, read_info(folder)


def log(info, by, action, **details):
    info["history"].append({"at": now(), "by": by, "action": action, **details})


def record_project(info, project, by):
    for item in info["projects"]:
        if item["name"] == project:
            item["last_used"] = now()
            return
    info["projects"].append({"name": project, "first_used": now(), "last_used": now()})
    log(info, by, "new project", project=project)


def entry_path(folder, info):
    """The single file, or the data folder if there are several."""
    if len(info["files"]) == 1:
        return folder / "data" / info["files"][0]["path"]
    return folder / "data"


def unlock(path):
    if IMMUTABLE and hasattr(os, "chflags"):
        os.chflags(path, path.stat().st_flags & ~IMMUTABLE)
    os.chmod(path, 0o644)


def restorable_file(info):
    """The one file of an entry that can be downloaded again, or an error."""
    if info["kind"] != "download" or not info["source"].startswith(("https://", "http://")):
        raise RegistryError("Only downloads with an http(s) URL as source can be offloaded.")
    if len(info["files"]) != 1:
        raise RegistryError("Only single-file entries can be offloaded.")
    return info["files"][0]


def open_url(url):
    request = urllib.request.Request(url, headers={"User-Agent": "data-registry"})
    return urllib.request.urlopen(request, timeout=60)


def last_used(info):
    times = [info["added"], info.get("restored")]
    times += [project["last_used"] for project in info["projects"]]
    return max(datetime.datetime.fromisoformat(str(t)) for t in times if t)


def size_mb(info):
    return sum(f["size"] for f in info["files"]) / 1e6


def cmd_stale(args):
    cutoff = datetime.datetime.now().astimezone() - datetime.timedelta(days=args.days)
    hits = []
    for folder in entry_dirs():
        info = read_info(folder)
        if not info.get("offloaded") and not info.get("keep") and last_used(info) <= cutoff:
            hits.append(info)
    for info in sorted(hits, key=size_mb, reverse=True):
        try:
            restorable_file(info)
            note = "can offload"
        except RegistryError:
            note = "cannot offload"
        print(f"{size_mb(info):>10,.1f} MB  {last_used(info):%Y-%m-%d}  {note:<14}  {info['key']}")
    print(f"{len(hits)} entries not used for {args.days} days.")


def cmd_keep(args):
    with write_lock():
        folder, info = load(args.key)
        if bool(info.get("keep")) != (not args.off):
            info["keep"] = not args.off
            log(info, args.by, "keep removed" if args.off else "marked keep")
            write_info(folder, info)


def cmd_offload(args):
    with write_lock():
        folder, info = load(args.key)
        if info.get("offloaded"):
            raise RegistryError("Already offloaded.")
        if info.get("keep"):
            raise RegistryError("Marked keep. Remove that first with `keep KEY --off`.")
        record = restorable_file(info)
        path = folder / "data" / record["path"]
        if not path.is_file() or sha256(path) != record["sha256"]:
            raise RegistryError("File is missing or changed. Run `check` first.")
        if not args.force:
            try:
                with open_url(info["source"]) as response:
                    length = response.headers.get("Content-Length")
            except (OSError, ValueError) as error:
                raise RegistryError(f"URL does not answer, so the file is kept: {error}")
            if length is not None and int(length) != record["size"]:
                raise RegistryError(
                    f"URL now serves {length} bytes, not {record['size']}. File is kept."
                )
        # Mark first: if deleting fails, `check` will point out the leftover file
        info["offloaded"] = now()
        log(info, args.by, "offloaded", forced=args.force)
        write_info(folder, info)
        unlock(path)
        path.unlink()
    print(f"Offloaded {args.key} ({record['size'] / 1e6:,.1f} MB).")


def cmd_restore(args):
    folder, info = load(args.key)
    if not info.get("offloaded"):
        raise RegistryError("Not offloaded.")
    record = restorable_file(info)
    staging = Path(tempfile.mkdtemp(dir=DATA, prefix=".staging-"))
    try:
        temp = staging / "download"
        with open_url(info["source"]) as response, open(temp, "wb") as out:
            shutil.copyfileobj(response, out, 8 * 1024 * 1024)
        if temp.stat().st_size != record["size"] or sha256(temp) != record["sha256"]:
            raise RegistryError(
                "Download differs from the original file, so it was thrown away. "
                "The source may have changed."
            )
        with write_lock():
            folder, info = load(args.key)
            path = folder / "data" / record["path"]
            if info.get("offloaded"):
                path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(temp, path)
                lock(path)
                del info["offloaded"]
                info["restored"] = now()
                log(info, args.by, "restored")
                write_info(folder, info)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    print(entry_path(folder, info))


def cmd_add(args):
    source = Path(args.path).expanduser().absolute()
    key = check_key(args.key.strip("/"))
    if source.is_symlink() or not source.exists():
        raise RegistryError(f"Not a file or folder: {source}")
    source = source.resolve()
    if DATA.resolve() == source or DATA.resolve() in source.parents:
        raise RegistryError("That file is already inside the registry.")
    if source.is_dir():
        files = {p.relative_to(source).as_posix(): p for p in list_files(source)}
    else:
        files = {source.name: source}
    if not files:
        raise RegistryError("Nothing to add.")
    records = [
        {"path": name, "size": p.stat().st_size, "sha256": sha256(p)}
        for name, p in files.items()
    ]

    with write_lock():
        folder = DATA / key
        if folder.exists():
            raise RegistryError(
                f"'{key}' is taken. Use a new key (e.g. add -v2). Entries are never replaced."
            )
        if any((parent / "info.yaml").exists() for parent in folder.parents):
            raise RegistryError("That key is inside another entry.")
        wanted = sorted(r["sha256"] for r in records)
        for other in entry_dirs():
            existing = read_info(other)
            if sorted(r["sha256"] for r in existing["files"]) == wanted:
                hint = " (offloaded: use `restore`)" if existing.get("offloaded") else ""
                raise RegistryError(
                    f"Same content is already registered as '{existing['key']}'{hint}."
                )

        staging = Path(tempfile.mkdtemp(dir=DATA, prefix=".staging-"))
        try:
            for record in records:
                target = staging / "data" / record["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(files[record["path"]], target)
                if sha256(target) != record["sha256"]:
                    raise RegistryError(f"Copy failed or file changed: {record['path']}")
            info = {
                "key": key,
                "description": args.description,
                "kind": args.kind,
                "source": args.source,
                "added": now(),
                "added_by": args.by,
                "files": records,
                "projects": [],
                "history": [],
            }
            log(info, args.by, "added")
            if args.project:
                record_project(info, args.project, args.by)
            write_info(staging, info)
            os.chmod(staging, 0o755)
            folder.parent.mkdir(parents=True, exist_ok=True)
            os.rename(staging, folder)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        for record in records:
            lock(folder / "data" / record["path"])

    # Only reached once the checked copy is in place.
    if args.move:
        try:
            shutil.rmtree(source) if source.is_dir() else source.unlink()
        except OSError as error:
            print(f"Registered, but could not remove the original: {error}", file=sys.stderr)
    print(entry_path(folder, info))


def cmd_find(args):
    hits = []
    for folder in entry_dirs():
        try:
            info = read_info(folder)
        except (RegistryError, yaml.YAMLError) as error:
            print(f"Skipped (run `check`): {folder}: {error}", file=sys.stderr)
            continue
        text = " ".join(
            [info["key"], info["description"], info["source"]]
            + [p["name"] for p in info["projects"]]
        ).lower()
        if all(term.lower() in text for term in args.terms):
            hits.append(info)
    if args.json:
        print(json.dumps(hits, indent=2, default=str))
        return
    for info in hits:
        size = sum(f["size"] for f in info["files"]) / 1e6
        state = ", offloaded" if info.get("offloaded") else ""
        print(f"{info['key']}  ({size:,.1f} MB{state})\n    {info['description']}")
    if not hits:
        print("No matches.")


def cmd_show(args):
    folder, _ = load(args.key)
    print((folder / "info.yaml").read_text(), end="")


def cmd_path(args):
    with write_lock():
        folder, info = load(args.key)
        if info.get("offloaded"):
            raise RegistryError(f"Offloaded. Run `restore {args.key}` first.")
        for record in info["files"]:
            path = folder / "data" / record["path"]
            if not path.is_file() or path.stat().st_size != record["size"]:
                raise RegistryError(f"Missing or wrong size: {path}. Run `check {args.key}`.")
        if args.project:
            record_project(info, args.project, args.by)
            write_info(folder, info)
    print(entry_path(folder, info))


def cmd_note(args):
    if args.description is None and args.source is None:
        raise RegistryError("Give --description and/or --source.")
    with write_lock():
        folder, info = load(args.key)
        for field in ("description", "source"):
            new = getattr(args, field)
            if new is not None and new != info[field]:
                log(info, args.by, f"changed {field}", old=info[field])
                info[field] = new
        write_info(folder, info)


def check_entry(folder, quick, relock):
    problems = []
    info = read_info(folder)
    if info["key"] != folder.relative_to(DATA).as_posix():
        problems.append(f"key in info.yaml is '{info['key']}' but the folder differs")
    listed = {record["path"] for record in info["files"]}
    for record in info["files"]:
        path = folder / "data" / record["path"]
        if info.get("offloaded"):
            if path.exists():
                problems.append(f"marked offloaded but still there: {record['path']}")
            continue
        if not path.is_file() or path.is_symlink():
            problems.append(f"missing: {record['path']}")
            continue
        if path.stat().st_size != record["size"]:
            problems.append(f"size changed: {record['path']}")
            continue
        if not quick and sha256(path) != record["sha256"]:
            problems.append(f"CONTENT CHANGED: {record['path']}")
            continue
        if not is_locked(path):
            if relock and not quick:
                lock(path)
                print(f"Locked again: {path}")
            else:
                problems.append(f"not locked: {record['path']}")
    for path in list_files(folder / "data") if (folder / "data").exists() else []:
        name = path.relative_to(folder / "data").as_posix()
        if name not in listed:
            problems.append(f"unregistered file: {name}")
    return info, problems


def cmd_check(args):
    if args.relock and args.quick:
        raise RegistryError("--relock needs a full check, so drop --quick.")
    with write_lock():
        folders = [load(k)[0] for k in args.keys] if args.keys else entry_dirs()
        failures, seen = 0, {}
        for folder in folders:
            name = folder.relative_to(DATA).as_posix()
            try:
                info, problems = check_entry(folder, args.quick, args.relock)
                content = tuple(sorted(r["sha256"] for r in info["files"]))
                if content in seen:
                    problems.append(f"same content as '{seen[content]}'")
                seen[content] = name
            except (RegistryError, yaml.YAMLError, OSError, KeyError, TypeError) as error:
                problems = [f"cannot read entry: {error}"]
            for problem in problems:
                print(f"{name}: {problem}")
            failures += bool(problems)
        # Things in data/ that do not belong to any entry
        if not args.keys:
            known = set(entry_dirs())
            for path in sorted(DATA.rglob("*")):
                if path.is_dir() and path.name.startswith(".staging-"):
                    print(f"left over from a failed add: {path}")
                    failures += 1
                elif (
                    path.is_file()
                    and path.name not in IGNORED | {".lock"}
                    and not any(p in known for p in path.parents)
                    and not any(p.name.startswith(".staging-") for p in path.parents)
                ):
                    print(f"file outside any entry (lost info.yaml?): {path}")
                    failures += 1
    mode = "quick check, contents not read" if args.quick else "full check"
    print(f"{len(folders)} entries, {failures} problem(s) ({mode}).")
    return 1 if failures else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    default_by = os.environ.get("DATA_REGISTRY_USER") or getpass.getuser()

    add = subs.add_parser("add", help="register a file or folder")
    add.add_argument("path")
    add.add_argument("key", help="<dataset>/<version>/<name>")
    add.add_argument("--description", required=True)
    add.add_argument("--source", required=True, help="URL, exact query, or script")
    add.add_argument("--kind", choices=["download", "query", "derived"], required=True)
    add.add_argument("--project")
    add.add_argument("--move", action="store_true", help="remove the original afterwards")
    add.set_defaults(func=cmd_add)

    find = subs.add_parser("find", help="search entries")
    find.add_argument("terms", nargs="*")
    find.add_argument("--json", action="store_true")
    find.set_defaults(func=cmd_find)

    show = subs.add_parser("show", help="print info.yaml")
    show.add_argument("key")
    show.set_defaults(func=cmd_show)

    path = subs.add_parser("path", help="get the location and record who uses it")
    path.add_argument("key")
    who = path.add_mutually_exclusive_group(required=True)
    who.add_argument("--project")
    who.add_argument("--no-record", action="store_true")
    path.set_defaults(func=cmd_path)

    note = subs.add_parser("note", help="correct a description or source")
    note.add_argument("key")
    note.add_argument("--description")
    note.add_argument("--source")
    note.set_defaults(func=cmd_note)

    stale = subs.add_parser("stale", help="list entries not used for a while")
    stale.add_argument("--days", type=int, default=180)
    stale.set_defaults(func=cmd_stale)

    keep = subs.add_parser("keep", help="never offload this entry")
    keep.add_argument("key")
    keep.add_argument("--off", action="store_true")
    keep.set_defaults(func=cmd_keep)

    offload = subs.add_parser("offload", help="delete the data, keep the notes")
    offload.add_argument("key")
    offload.add_argument("--force", action="store_true", help="skip the URL check")
    offload.set_defaults(func=cmd_offload)

    restore = subs.add_parser("restore", help="download an offloaded file again")
    restore.add_argument("key")
    restore.set_defaults(func=cmd_restore)

    check = subs.add_parser("check", help="integrity check")
    check.add_argument("keys", nargs="*")
    check.add_argument("--quick", action="store_true", help="skip checksums")
    check.add_argument("--relock", action="store_true", help="re-lock unchanged files")
    check.set_defaults(func=cmd_check)

    for sub in (add, path, note, keep, offload, restore):
        sub.add_argument("--by", default=default_by, help="who is making the change")

    args = parser.parse_args(argv)
    try:
        return args.func(args) or 0
    except (RegistryError, OSError, yaml.YAMLError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
