#!/usr/bin/env python3
"""The user's store: one folder that holds what a person owns (ADR-0013).

    python scripts/store.py init <folder>
    python scripts/store.py copy-example-machine <machine_id> --measurements keep|drop [--store F]
    python scripts/store.py export <archive.zip> [--store F]
    python scripts/store.py restore <archive.zip> <folder>

The store is found from one variable, OBC_STORE, which names the folder in
full. `resolve` is the one place the advisor, the machine tools, the validator
and obc_mcp ask where the machines file and the inventory are, and its answer
says how the file was found and whether it is the example data shipped here.

A store holds `store.json` (the marker that says the folder is one),
`inventory.json`, and `machines.json` once a machine is declared. Once a
proposal has been applied it also holds `applied/`, one numbered folder per
apply, which `apply_proposal.py` writes and reads, and while an apply or an
undo runs, `inventory.json.new` (ADR-0017). An export is
one zip of every file under the folder with `export-list.json`, which names
each file with its size and SHA-256. A restore writes nothing until the whole
archive has been checked against that list.

Stdlib only, like the rest of `scripts/`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

STORE_ENV = "OBC_STORE"
# The variables obc_mcp read before there was a store. Each still names one
# file when OBC_STORE is unset, and is refused beside it (ADR-0013).
FILE_ENV = {"machines": "OBC_MACHINES", "inventory": "OBC_INVENTORY"}
STORE_FILE = {"machines": "machines.json", "inventory": "inventory.json"}
EXAMPLE = {
    "machines": ROOT / "example" / "machines.json",
    "inventory": ROOT / "example" / "inventory.json",
}

MARKER = "store.json"
MARKER_KIND = "openbuildcore-store"
STORE_VERSIONS = (0,)

EXPORT_LIST = "export-list.json"
EXPORT_KIND = "openbuildcore-store-export"
EXPORT_VERSIONS = (0,)

EXAMPLE_NOTE = (
    "This was computed from the example files shipped with OpenBuildCore. They are "
    f"not the user's records: do not report them as what the user owns. Set {STORE_ENV} "
    "to the user's store to read theirs."
)

# The blocks of a machine record that hold a measurement taken on one machine.
MEASURED_BLOCKS = ("axis_calibration", "measured_throughput", "fit")

# Names Windows hands to a device whatever folder they are in, with or without
# an extension. A file so named cannot be written there.
_WINDOWS_DEVICES = {"con", "prn", "aux", "nul",
                    *(f"com{n}" for n in range(1, 10)),
                    *(f"lpt{n}" for n in range(1, 10))}

_CHUNK = 1 << 20


class StoreError(Exception):
    """A refusal, worded for the person who has to act on it."""


# -- where the user's files are ------------------------------------------------

@dataclass(frozen=True)
class Source:
    """One of the user's files, and how it was found.

    `origin` is `argument` (a path the caller gave), `store` (OBC_STORE),
    `variable` (OBC_MACHINES or OBC_INVENTORY) or `example` (nothing was
    configured). `example` is about the file, not the route: the shipped
    example reached through a variable or an argument is still the example.
    """
    kind: str
    path: Path
    origin: str

    @property
    def example(self) -> bool:
        return self.path.resolve() == EXAMPLE[self.kind].resolve()

    def describe(self) -> dict:
        return {
            "path": str(self.path),
            "origin": self.origin,
            "example": self.example,
            "present": self.path.is_file(),
        }


def open_store(folder: Path) -> Path:
    """The folder, once its marker says it is a store this code can read."""
    marker = folder / MARKER
    if not folder.is_dir():
        raise StoreError(f"no store at {folder}: the folder does not exist. Create one with "
                         f"`python scripts/store.py init <folder>`.")
    if not marker.is_file():
        raise StoreError(f"{folder} is not a store: it holds no {MARKER}. Create a store in "
                         "an empty folder with `python scripts/store.py init <folder>`, or "
                         "restore one from an export.")
    try:
        doc = json.loads(marker.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise StoreError(f"{marker} cannot be read as JSON: {exc}") from None
    if not isinstance(doc, dict) or doc.get("kind") != MARKER_KIND:
        raise StoreError(f"{marker} does not say kind '{MARKER_KIND}', so the folder is "
                         "not read as a store")
    version = doc.get("schema_version")
    if type(version) is not int or version not in STORE_VERSIONS:
        raise StoreError(f"{marker} is schema_version {version!r}; this code reads "
                         f"versions {STORE_VERSIONS} and does not guess at another")
    return folder


def configured_store(env=None) -> Path | None:
    """The store OBC_STORE names, or None when it is unset or empty."""
    env = os.environ if env is None else env
    stated = env.get(STORE_ENV, "").strip()
    if not stated:
        return None
    folder = Path(stated)
    if not folder.is_absolute():
        raise StoreError(f"{STORE_ENV} is '{stated}', which is not a full path. A relative "
                         "one would name a different folder from each place a tool is run.")
    return open_store(folder)


def resolve(kind: str, explicit: Path | None = None, env=None) -> Source:
    """Where the machines file or the inventory is, and how it was found.

    A path the caller gave wins: it was typed for this run. Otherwise the
    store, otherwise the older one-file variable, otherwise the example.
    The store and a one-file variable together are refused: they are two
    answers to one question, and picking one would leave the other file
    out of an export while the tools read it.
    """
    env = os.environ if env is None else env
    if explicit is not None:
        return Source(kind, Path(explicit), "argument")
    one_file = env.get(FILE_ENV[kind], "").strip()
    store = configured_store(env)
    if store is not None:
        if one_file:
            raise StoreError(
                f"{STORE_ENV} and {FILE_ENV[kind]} are both set. The store holds the "
                f"{kind} file, so {FILE_ENV[kind]} names a second one; unset one of them.")
        return Source(kind, store / STORE_FILE[kind], "store")
    if one_file:
        return Source(kind, Path(one_file), "variable")
    return Source(kind, EXAMPLE[kind], "example")


def describe(*sources: Source) -> dict:
    """The `data_source` block an answer carries: one entry per file it read."""
    block = {source.kind: source.describe() for source in sources}
    block["example_data"] = any(source.example for source in sources)
    block["note"] = EXAMPLE_NOTE if block["example_data"] else None
    return block


def example_notice(*sources: Source) -> str | None:
    """One line for a command line's stderr when it read example data."""
    examples = [source for source in sources if source.example]
    if not examples:
        return None
    files = " and ".join(f"{source.kind} ({source.path})" for source in examples)
    return (f"note: reading example data, not a user's store: {files}. "
            f"Set {STORE_ENV} to read yours.")


# -- creating a store ----------------------------------------------------------

def _write_json(path: Path, doc: dict) -> None:
    # "x": never over a file that is already there.
    with open(path, "x", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")


def _require_empty_or_absent(folder: Path, verb: str) -> None:
    if folder.exists() and not folder.is_dir():
        raise StoreError(f"cannot {verb} {folder}: it is a file, not a folder")
    if folder.is_dir() and any(folder.iterdir()):
        raise StoreError(f"cannot {verb} {folder}: the folder is not empty, and nothing "
                         "already there is overwritten or mixed in. Name a new or an "
                         "empty folder.")


def init(folder: Path) -> list:
    """Create an empty store. Returns the files written.

    Empty means empty: the inventory has no items and there is no machines
    file, which every reader already takes as "no machines declared"
    (ADR-0005). No example record is copied in.

    The inventory is version 1, the one version a proposal is applied to
    (ADR-0018). Version 1 writes every field out, and null in place of an
    empty list (ADR-0015); a new store knows no owner and no note.
    """
    _require_empty_or_absent(folder, "create a store in")
    folder.mkdir(parents=True, exist_ok=True)
    _write_json(folder / MARKER, {"schema_version": 0, "kind": MARKER_KIND})
    _write_json(folder / STORE_FILE["inventory"],
                {"schema_version": 1, "owner": None, "note": None, "items": None})
    return [folder / MARKER, folder / STORE_FILE["inventory"]]


def copy_example_machine(folder: Path, machine_id: str, measurements: str) -> Path:
    """Copy one record from the shipped example into the store's machines file.

    `measurements` is `keep` or `drop` and has no default. The example's
    calibration was measured on one particular machine, so only its owner can
    say whether it describes the machine in front of them; `drop` copies what
    the vendor states and leaves every measured block unmeasured.
    """
    if measurements not in ("keep", "drop"):
        raise StoreError("measurements must be 'keep' or 'drop'; neither is assumed")
    import validate  # late: validate imports this module

    open_store(folder)
    shipped = json.loads(EXAMPLE["machines"].read_text(encoding="utf-8"))["machines"]
    record = next((m for m in shipped if m["machine_id"] == machine_id), None)
    if record is None:
        known = ", ".join(m["machine_id"] for m in shipped)
        raise StoreError(f"the example has no machine '{machine_id}'. It has: {known}")
    record = json.loads(json.dumps(record))
    if measurements == "drop":
        for block in MEASURED_BLOCKS:
            if block not in record:
                continue
            if record["schema_version"] == 0:
                del record[block]      # version 0 says "not measured" by absence
            else:
                record[block] = None   # version 1 writes it out as null (ADR-0011)

    target = folder / STORE_FILE["machines"]
    if target.exists():
        problems = validate.check_machines(target)
        if problems:
            raise StoreError(f"{target} does not validate, so nothing is added to it:\n  "
                             + "\n  ".join(problems))
        doc = json.loads(target.read_text(encoding="utf-8"))
        if any(m.get("machine_id") == machine_id for m in doc["machines"]):
            raise StoreError(f"{target} already has a machine '{machine_id}'; it is "
                             "not replaced")
        doc["machines"].append(record)
    else:
        doc = {"schema_version": 0, "machines": [record]}

    # Written beside the file and moved over it, so the machines file is at
    # every moment either the old one or the new one, never half of either.
    candidate = target.with_name(target.name + ".new")
    try:
        _write_json(candidate, doc)
    except FileExistsError:
        raise StoreError(f"{candidate} is in the way, left by an earlier run; look at it "
                         "and remove it") from None
    problems = validate.check_machines(candidate)
    if problems:
        candidate.unlink()
        raise StoreError("the result would not validate, so nothing was changed:\n  "
                         + "\n  ".join(problems))
    os.replace(candidate, target)
    return target


# -- export and restore --------------------------------------------------------

def entry_problem(name: str) -> str | None:
    """Why a file of this name is not written under a store folder, or None.

    Names are the archive's: steps joined by '/'. Export holds its own files
    to the same rule, so it never writes an archive that restore refuses.
    """
    if not name:
        return "has an empty name"
    if "\\" in name:
        return "holds a backslash, which Windows reads as a path separator"
    if ":" in name:
        return "holds a colon, which names a drive or a stream and not a file in the folder"
    if name.startswith("/"):
        return "is an absolute path"
    if any(ord(char) < 32 for char in name):
        return "holds a control character"
    steps = name.split("/")
    if ".." in steps:
        return "steps out of the folder with '..'"
    if "" in steps or "." in steps:
        return "has an empty step or a '.' step"
    for step in steps:
        if step != step.rstrip(". ") or step.split(".")[0].lower() in _WINDOWS_DEVICES:
            return (f"has the step '{step}', which Windows cannot hold as written (a "
                    "device name, or an ending dot or space it drops)")
    return None


def _names_problem(names: list) -> str | None:
    """Two names one folder cannot hold apart."""
    seen = {}
    for name in names:
        folded = name.casefold()
        if folded in seen:
            other = seen[folded]
            return (f"names '{name}' twice" if other == name else
                    f"names '{other}' and '{name}', which differ only by case and are one "
                    "file on Windows")
        seen[folded] = name
    return None


def _sha256_of(stream) -> tuple:
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(_CHUNK):
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size


def _is_link(path: str) -> bool:
    return os.path.islink(path) or getattr(os.path, "isjunction", lambda _: False)(path)


def _store_files(folder: Path) -> list:
    """Every file under the store as (archive name, path), sorted by name."""
    found = []
    for base, folders, files in os.walk(folder):
        for name in folders + files:
            full = os.path.join(base, name)
            if _is_link(full):
                raise StoreError(f"{full} is a link. A link can point outside the store, "
                                 "so the export would hold something the store does not; "
                                 "replace it with the file itself.")
        for name in files:
            path = Path(base) / name
            found.append((path.relative_to(folder).as_posix(), path))
    return sorted(found)


def _read_list(archive: zipfile.ZipFile) -> list:
    """The export list's entries, once the archive is known to match them.

    Everything restore refuses about an archive is refused here, before a
    single byte is written: export runs the same check on what it has just
    written, so an archive it reports was restorable when it was made.
    """
    infos = archive.infolist()
    names = [info.filename for info in infos]
    for name in names:
        problem = entry_problem(name)
        if problem:
            raise StoreError(f"the archive entry {name!r} {problem}; nothing was restored")
    problem = _names_problem(names)
    if problem:
        raise StoreError(f"the archive {problem}; nothing was restored")
    if EXPORT_LIST not in names:
        raise StoreError(f"the archive holds no {EXPORT_LIST}, so it is not a store export")

    try:
        doc = json.loads(archive.read(EXPORT_LIST).decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise StoreError(f"{EXPORT_LIST} cannot be read as JSON: {exc}") from None
    if not isinstance(doc, dict) or doc.get("kind") != EXPORT_KIND:
        raise StoreError(f"{EXPORT_LIST} does not say kind '{EXPORT_KIND}'")
    version = doc.get("schema_version")
    if type(version) is not int or version not in EXPORT_VERSIONS:
        raise StoreError(f"{EXPORT_LIST} is schema_version {version!r}; this code reads "
                         f"versions {EXPORT_VERSIONS}")
    entries = doc.get("files")
    well_formed = isinstance(entries, list) and all(
        isinstance(entry, dict) and set(entry) == {"path", "bytes", "sha256"}
        and isinstance(entry["path"], str) and type(entry["bytes"]) is int
        and isinstance(entry["sha256"], str) for entry in entries)
    if not well_formed:
        raise StoreError(f"{EXPORT_LIST}: files must be a list of path, bytes and sha256")

    listed = [entry["path"] for entry in entries]
    problem = _names_problem(listed)
    if problem:
        raise StoreError(f"{EXPORT_LIST} {problem}; nothing was restored")
    unlisted = sorted(set(names) - set(listed) - {EXPORT_LIST})
    if unlisted:
        raise StoreError(f"the archive holds a file the list does not name: {unlisted[0]!r}; "
                         "nothing was restored")
    absent = sorted(set(listed) - set(names))
    if absent:
        raise StoreError(f"the list names {absent[0]!r}, which the archive does not hold; "
                         "nothing was restored")
    if MARKER not in listed:
        raise StoreError(f"the archive holds no {MARKER}, so what it holds is not a store")

    by_name = {info.filename: info for info in infos}
    for entry in entries:
        info = by_name[entry["path"]]
        if info.file_size != entry["bytes"]:
            raise StoreError(f"{entry['path']!r} is {info.file_size} bytes in the archive and "
                             f"{entry['bytes']} in the list; nothing was restored")
        with archive.open(info) as stream:
            sha256, _ = _sha256_of(stream)
        if sha256 != entry["sha256"]:
            raise StoreError(f"{entry['path']!r} does not match its hash in the list (list "
                             f"{entry['sha256']}, archive {sha256}); nothing was restored")
    return entries


def export(folder: Path, archive_path: Path) -> dict:
    """Write the whole store to one archive. Returns the list and the archive's hash.

    The same store gives the same archive, byte for byte: entries are sorted,
    stored uncompressed and stamped with the zip format's earliest date, and
    the clock is not read. Two exports can therefore be compared by one hash.
    """
    open_store(folder)
    archive_path = archive_path.resolve()
    if archive_path.is_relative_to(folder.resolve()):
        raise StoreError(f"{archive_path} is inside the store. The archive would become "
                         "part of what the next export archives; write it elsewhere.")
    if archive_path.exists():
        raise StoreError(f"{archive_path} exists; an export is never written over another")

    files = _store_files(folder)
    for name, _ in files:
        problem = entry_problem(name)
        if problem:
            raise StoreError(f"the store's file {name!r} {problem}; rename it before exporting")
    problem = _names_problem([name for name, _ in files])
    if problem:
        raise StoreError(f"the store {problem}; rename one before exporting")
    if any(name == EXPORT_LIST for name, _ in files):
        raise StoreError(f"the store holds a file named {EXPORT_LIST}, the name the export "
                         "gives its own list; rename it before exporting")

    def entry_header(name: str, size: int = 0) -> zipfile.ZipInfo:
        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        info.file_size = size             # zipfile picks the large-file form from this
        info.compress_type = zipfile.ZIP_STORED
        info.create_system = 3            # the same bytes from Windows and from Linux
        info.external_attr = 0o644 << 16
        return info

    partial = archive_path.with_name(archive_path.name + ".partial")
    entries = []
    try:
        with zipfile.ZipFile(partial, "x") as archive:
            for name, path in files:
                # Hashed while it is copied, so the list describes the bytes
                # that are in the archive and not a second reading of the file.
                digest, size = hashlib.sha256(), 0
                header = entry_header(name, path.stat().st_size)
                with open(path, "rb") as source, archive.open(header, "w") as target:
                    while chunk := source.read(_CHUNK):
                        digest.update(chunk)
                        size += len(chunk)
                        target.write(chunk)
                entries.append({"path": name, "bytes": size, "sha256": digest.hexdigest()})
            listing = {"schema_version": 0, "kind": EXPORT_KIND, "files": entries}
            archive.writestr(entry_header(EXPORT_LIST),
                             json.dumps(listing, indent=2) + "\n")
        with zipfile.ZipFile(partial) as archive:
            _read_list(archive)
        with open(partial, "rb") as stream:
            archive_sha256, _ = _sha256_of(stream)
        os.replace(partial, archive_path)
    except FileExistsError:
        raise StoreError(f"{partial} is in the way, left by an earlier run; look at it "
                         "and remove it") from None
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return {"archive": archive_path, "archive_sha256": archive_sha256, "files": entries}


def _write_entry(archive: zipfile.ZipFile, name: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(name) as source, open(destination, "xb") as target:
        shutil.copyfileobj(source, target, _CHUNK)


def restore(archive_path: Path, folder: Path) -> list:
    """Rebuild a store from an export, into a folder that is absent or empty.

    Nothing is written until the archive has been checked whole. Each file is
    then read back from the disk and matched to the list, and if anything
    fails the folder is left as it was found.
    """
    _require_empty_or_absent(folder, "restore into")
    existed = folder.is_dir()
    try:
        archive = zipfile.ZipFile(archive_path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise StoreError(f"{archive_path} cannot be read as a zip archive: {exc}") from None
    with archive:
        try:
            entries = _read_list(archive)
        except (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError) as exc:
            raise StoreError(f"{archive_path} is damaged or not a plain zip: {exc}; "
                             "nothing was restored") from None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for entry in entries:
                destination = folder.joinpath(*entry["path"].split("/"))
                _write_entry(archive, entry["path"], destination)
                with open(destination, "rb") as stream:
                    sha256, _ = _sha256_of(stream)
                if sha256 != entry["sha256"]:
                    raise StoreError(f"{entry['path']!r} read back from {folder} does not "
                                     "match its hash in the list")
            open_store(folder)
        except BaseException as exc:
            # The folder was empty or absent, so everything in it is ours.
            if folder.is_dir():
                for leftover in folder.iterdir():
                    shutil.rmtree(leftover) if leftover.is_dir() else leftover.unlink()
                if not existed:
                    folder.rmdir()
            if isinstance(exc, OSError):
                raise StoreError(f"could not write the store to {folder}: {exc}; the "
                                 "folder was left as it was found") from None
            raise
    return entries


# -- command line --------------------------------------------------------------

def _store_argument(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit.resolve()
    store = configured_store()
    if store is None:
        raise StoreError(f"no store named: pass --store <folder> or set {STORE_ENV}. The "
                         "example files are not a store and are never exported as one.")
    return store


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create, export and restore the user's store (ADR-0013).")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("init", help="create an empty store in a new or empty folder")
    create.add_argument("folder", type=Path)

    copy = commands.add_parser(
        "copy-example-machine",
        help="copy one machine record from example/machines.json into the store")
    copy.add_argument("machine_id")
    copy.add_argument(
        "--measurements", choices=["keep", "drop"], required=True,
        help="keep: the example record's calibration was measured on this very machine. "
             "drop: it was not, and the measured blocks are left unmeasured")
    copy.add_argument("--store", type=Path, default=None)

    save = commands.add_parser("export", help="write the whole store to one zip archive")
    save.add_argument("archive", type=Path)
    save.add_argument("--store", type=Path, default=None)

    load = commands.add_parser("restore", help="rebuild a store from an export")
    load.add_argument("archive", type=Path)
    load.add_argument("folder", type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            folder = args.folder.resolve()
            for path in init(folder):
                print(f"wrote {path}")
            print(f"An empty store. To use it, set {STORE_ENV}={folder}")
        elif args.command == "copy-example-machine":
            target = copy_example_machine(_store_argument(args.store), args.machine_id,
                                          args.measurements)
            kept = ("with the example's measurements kept" if args.measurements == "keep"
                    else "with every measured block left unmeasured")
            print(f"copied '{args.machine_id}' into {target}, {kept}")
        elif args.command == "export":
            result = export(_store_argument(args.store), args.archive)
            print(f"wrote {result['archive']}: {len(result['files'])} file(s)")
            print(f"sha256 {result['archive_sha256']}")
        else:
            folder = args.folder.resolve()
            entries = restore(args.archive, folder)
            print(f"restored {len(entries)} file(s) into {folder}, each matched to the "
                  "export's list")
    except StoreError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
