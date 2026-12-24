#!/usr/bin/env python3
"""Sourcing level 0: what is still to buy, as files a person can upload.

The shopping list says what is missing. This says where a person last saw
each missing part for sale, and writes it out three ways: a list that keeps
everything, a readable text of the same, and one file per distributor in the
shape that distributor's bill-of-materials import takes (ADR-0012).

It is a read. Nothing here opens a file for writing, reaches a network or
holds a key: the files come back as text for the user to save.

Every source named is one a manifest's author wrote down, with the date they
checked it (`distributor_hints`, ADR-0008). Nothing is looked up, and nothing
is filled in: a line no hint covers says so, and so does a hint whose region
or lead time is null. There is no price anywhere, by construction: a manifest
holds none (ADR-0008), and no column here could carry one.

A hint goes stale. Its age is counted from `checked_on` to a date the caller
states, `as_of`, and never to the clock: the same inputs give the same files
on any day. A hint older than the stated `max_age_days` is flagged, and its
lead time with it.
"""
from __future__ import annotations

import csv
import datetime
import io
import re

LEVEL = 0
NONE_RECORDED = "none recorded"

_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

# A spreadsheet reads a cell that starts with one of these as a formula, and
# these files are made to be opened in one or uploaded to a page that does.
_FORMULA_LEADS = ("=", "+", "-", "@")

LIST_COLUMNS = (
    "line", "requirement", "name", "part_kind", "qty", "basis", "projects",
    "refs", "alternates", "source", "hint_kind", "hint_value", "checked_on",
    "age_days", "freshness", "region", "lead_time_days", "note",
)

# One entry per distributor whose import a file is written for (ADR-0012).
# `columns` is the file's header row, in order, each paired with the value it
# carries: maker_part_number, qty, maker, reference or description.
#
# Neither distributor publishes a fixed layout. Both take a spreadsheet and
# then ask the person to say which column is which, so the header names here
# are OpenBuildCore's own, written to be easy to map by eye. Where a name is
# the distributor's own word for the field, the comment says so. What each
# page says, and what it does not, is in ADR-0012; every page was read on
# 2026-12-15.
DISTRIBUTORS: dict[str, dict] = {
    "digikey": {
        "name": "DigiKey",
        "file": "digikey-bom.csv",
        "where": "myLists, Upload a List",
        "columns": (
            ("Manufacturer Part Number", "maker_part_number"),
            ("Quantity", "qty"),
            ("Manufacturer", "maker"),
            # DigiKey's own name for a buyer's part number, in its list
            # management webinar answers.
            ("Customer Reference", "reference"),
            ("Description", "description"),
        ),
        # A list takes up to 1,000 line items, by DigiKey's press release of
        # June 2021 for myLists. TODO(source): the limit today.
        "max_rows": 1000,
        # TODO(source): DigiKey's pages state no file size and no file type.
        "max_bytes": None,
    },
    "mouser": {
        "name": "Mouser",
        "file": "mouser-bom.csv",
        "where": "BOM Tool, Upload Spreadsheet",
        "columns": (
            # Mouser's own name for the field, in "Mapping Your Data".
            ("Manufacturer Part Number", "maker_part_number"),
            ("Quantity", "qty"),
            ("Manufacturer", "maker"),
            ("Customer Part Number", "reference"),
            ("Description", "description"),
        ),
        # TODO(source): Mouser's help page says a file can have more lines
        # than are allowed and does not give the number.
        "max_rows": None,
        # Under 4 megabytes, by Mouser's help page. Read as the smaller
        # megabyte.
        "max_bytes": 4_000_000,
    },
}


def parse_date(text, what: str) -> datetime.date:
    """A calendar date written YYYY-MM-DD, or a ValueError that names `what`."""
    if not isinstance(text, str) or not _DATE_RE.fullmatch(text):
        raise ValueError(f"{what} must be a date written YYYY-MM-DD, not {text!r}")
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{what} is not a calendar date: {text!r}") from None


def hint_freshness(age_days: int, max_age_days: int) -> str:
    """Whether a hint checked `age_days` before `as_of` is still to be trusted.

    `age_days` is `as_of` minus the hint's `checked_on`, so it is negative
    when the hint is dated after `as_of`. `max_age_days` is the age the caller
    stated, zero or more. Returns one word that the list, the text and the
    counts all carry.

    The rule is Benji's (2026-12-15, ADR-0012): a hint exactly `max_age_days`
    old is still "fresh", since the plan flags one "older than the stated
    age"; one older is "stale"; one dated after `as_of` is "postdated", which
    is not trusted either, because a date that has not come yet is more likely
    a mistyped one than a check.
    """
    if age_days < 0:
        return "postdated"
    if age_days > max_age_days:
        return "stale"
    return "fresh"


def _cell(value, where: str) -> str:
    """One CSV cell, refused rather than cleaned (ADR-0008, ADR-0012)."""
    if value is None:
        return ""
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    text = str(value)
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise ValueError(f"{where}: {text!r} holds a control character; "
                         "refused, not cleaned")
    if text.startswith(_FORMULA_LEADS):
        raise ValueError(
            f"{where}: {text!r} starts with {text[0]!r}, which a spreadsheet "
            "reads as a formula; refused, not cleaned")
    return text


def _csv(header: tuple, rows: list, what: str) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(header)
    for number, row in enumerate(rows, start=1):
        writer.writerow([_cell(value, f"{what} row {number}, {column}")
                         for column, value in zip(header, row)])
    return out.getvalue()


def optional_shortfalls(results: list, simultaneous: bool) -> list:
    """Optional bill-of-materials lines that stock does not cover.

    Kept apart from the needs, as the advisor keeps them: no build waits for
    one. Counted on the shopping list's basis (ADR-0004): the worst single
    project when built one at a time, the sum when all exist at once.
    """
    wanted: dict[str, dict] = {}
    for result in results:
        here: dict[str, int] = {}
        for extra in result["optional"]:
            if extra["qty_short"]:
                here[extra["part_id"]] = here.get(extra["part_id"], 0) + extra["qty_short"]
        for part_id, qty in here.items():
            entry = wanted.setdefault(part_id, {"requirement": part_id, "qty": 0, "unlocks": []})
            entry["qty"] = entry["qty"] + qty if simultaneous else max(entry["qty"], qty)
            entry["unlocks"].append(result["project"])
    return sorted(wanted.values(), key=lambda e: e["requirement"])


def _gather(part_id: str, project_ids: list, projects: dict, as_of: datetime.date,
            max_age_days: int) -> tuple[list, list]:
    """The hints and line references a part has in the named projects.

    A hint is read as being for the line's own part, never for an alternate:
    a manifest does not say otherwise. The same hint on two lines is one hint.
    """
    hints: list[dict] = []
    refs: list[str] = []
    seen: dict[tuple, dict] = {}
    for project_id in project_ids:
        for line in projects[project_id].get("bom") or []:
            if line["part_id"] != part_id:
                continue
            where = f"{project_id}:{line['ref']}"
            refs.append(where)
            for hint in line.get("distributor_hints") or []:
                key = (hint["source"], hint["kind"], hint["value"], hint["checked_on"],
                       hint.get("region"), hint.get("lead_time_days"))
                if key in seen:
                    seen[key]["refs"].append(where)
                    continue
                checked = parse_date(hint["checked_on"], f"{where}: a hint's checked_on")
                age = (as_of - checked).days
                seen[key] = {
                    "source": hint["source"],
                    "kind": hint["kind"],
                    "value": hint["value"],
                    "checked_on": hint["checked_on"],
                    "age_days": age,
                    "freshness": hint_freshness(age, max_age_days),
                    "region": hint.get("region"),
                    "lead_time_days": hint.get("lead_time_days"),
                    "refs": [where],
                }
                hints.append(seen[key])
    return hints, refs


def _alternates(part_id: str, kind: str, results: list, registry: dict) -> list:
    """The stand-ins each project's bill of materials allows for a part."""
    allowed: dict[str, list] = {}
    for result in results:
        records = (result["gaps"] if kind == "need" else result["optional"])
        for record in records:
            named = record.get("requirement", record.get("part_id"))
            if named != part_id:
                continue
            for alternate in record.get("alternates") or []:
                projects = allowed.setdefault(alternate, [])
                if result["project"] not in projects:
                    projects.append(result["project"])
    return [
        {"part_id": alternate,
         "name": registry[alternate]["name"] if alternate in registry else None,
         "allowed_by": projects}
        for alternate, projects in allowed.items()
    ]


def _part_line(kind: str, item: dict, results: list, projects: dict, registry: dict,
               as_of: datetime.date, max_age_days: int) -> dict:
    requirement = item["requirement"]
    line = {
        "line": kind,
        "requirement": requirement,
        "part_id": None,
        "name": None,
        "part_kind": None,
        "qty": item["qty"],
        # A project that asks for a part in two requirements is still one project.
        "projects": list(dict.fromkeys(item["unlocks"])),
        "refs": [],
        "alternates": [],
        "hints": [],
        "note": "",
    }
    if requirement.startswith("capability:"):
        # A version 0 need for "any part that does this". No part is chosen,
        # so there is nothing a hint could have been written for.
        line["suggestions"] = list(item.get("suggestions") or [])
        line["note"] = ("No source recorded: this is a capability, not a part. "
                        "Choose a part that provides it first.")
        return line

    entry = registry.get(requirement) or {}
    line["part_id"] = requirement
    line["name"] = entry.get("name")
    line["part_kind"] = entry.get("part_kind")
    line["hints"], line["refs"] = _gather(
        requirement, line["projects"], projects, as_of, max_age_days)
    line["alternates"] = _alternates(requirement, kind, results, registry)
    notes = []
    if not line["hints"]:
        notes.append("No source recorded: no bill-of-materials line naming this "
                     "part carries a hint that a person checked.")
    if line["alternates"]:
        notes.append("A hint is for the part named, not for an alternate.")
    if kind == "optional":
        notes.append("Optional: no build waits for it.")
    line["note"] = " ".join(notes)
    return line


def _filament_line(item: dict) -> dict:
    return {
        "line": "filament",
        "requirement": item["requirement"],
        "part_id": None,
        "name": None,
        "part_kind": None,
        "qty": None,
        "projects": list(dict.fromkeys(item["unlocks"])),
        "refs": [],
        "alternates": [],
        "hints": [],
        "suggestions": list(item.get("suggestions") or []),
        "note": ("No source recorded: a filament class, matched to any spool of "
                 "it. How much is needed is not estimated."),
    }


def _list_rows(lines: list, basis: str) -> list:
    rows = []
    for line in lines:
        head = [
            line["line"], line["requirement"], line["name"], line["part_kind"],
            line["qty"], basis, "; ".join(line["projects"]), "; ".join(line["refs"]),
            "; ".join(a["part_id"] for a in line["alternates"]),
        ]
        if not line["hints"]:
            rows.append([*head, NONE_RECORDED, None, None, None, None, None, None,
                         None, line["note"]])
        for hint in line["hints"]:
            rows.append([
                *head, hint["source"], hint["kind"], hint["value"], hint["checked_on"],
                hint["age_days"], hint["freshness"],
                hint["region"] if hint["region"] is not None else NONE_RECORDED,
                (hint["lead_time_days"] if hint["lead_time_days"] is not None
                 else NONE_RECORDED),
                line["note"],
            ])
    return rows


def _pick(line: dict) -> dict | None:
    """The hint a distributor file is keyed by: a maker's own part number.

    The first fresh one in the manifest's order. Only one, because each names
    a different maker's product and a row for each would order the part
    twice. A flagged one is never picked: the list shows it with its flag,
    but a file made to be uploaded and paid for cannot carry the flag along.
    """
    for hint in line["hints"]:
        if hint["kind"] == "maker-part-number" and hint["freshness"] == "fresh":
            return hint
    return None


def _distributor_rows(lines: list, include_optional: bool) -> tuple[list, list]:
    """One row per part a maker's part number is recorded for, and the rest."""
    rows: dict[str, dict] = {}
    left_out = []
    for line in lines:
        reason = None
        if line["line"] == "filament":
            reason = "a filament class, with no amount and no source"
        elif line["part_id"] is None:
            reason = "a capability, with no part chosen"
        elif line["line"] == "optional" and not include_optional:
            reason = "optional; pass include_optional to add it"
        hint = None if reason else _pick(line)
        if not reason and hint is None:
            if not line["hints"]:
                reason = "no source recorded"
            elif any(h["kind"] == "maker-part-number" for h in line["hints"]):
                reason = "every maker's part number recorded for it is flagged for age"
            else:
                reason = "no maker's part number recorded"
        if reason:
            left_out.append({"line": line["line"], "requirement": line["requirement"],
                             "reason": reason})
            continue
        row = rows.setdefault(line["part_id"], {
            "qty": 0,
            "maker_part_number": hint["value"],
            "maker": hint["source"],
            "reference": line["part_id"],
            "description": line["name"],
        })
        row["qty"] += line["qty"]
    return list(rows.values()), left_out


def _phrase(hint: dict) -> str:
    kind = "maker part number" if hint["kind"] == "maker-part-number" else "listing name"
    if hint["age_days"] >= 0:
        age = f"{hint['age_days']} day(s) before"
    else:
        age = f"{-hint['age_days']} day(s) AFTER"
    region = hint["region"] if hint["region"] is not None else NONE_RECORDED
    lead = (f"{hint['lead_time_days']} day(s), as stated on that date"
            if hint["lead_time_days"] is not None else NONE_RECORDED)
    flag = "" if hint["freshness"] == "fresh" else f"  [{hint['freshness'].upper()}]"
    return (f"{hint['source']}, {kind} {hint['value']}, checked {hint['checked_on']} "
            f"({age}); region: {region}; lead time: {lead}{flag}")


def swap_line(swap: dict) -> str:
    """What a list made for a swapped project says of itself (ADR-0041)."""
    return (f"This list is for {swap['project']} with {swap['ref']} swapped: "
            f"{swap['to']} in place of {swap['from']}. Note that {swap['basis']}.")


def render_text(export: dict) -> str:
    """The same list as prose, for a person to read before they buy."""
    basis = "all at once" if export["basis"] == "simultaneous" else "one at a time"
    out = [
        f"Sourcing, level 0 (assuming you build them {basis}).",
        f"Hints are judged as of {export['as_of']}; one checked more than "
        f"{export['max_age_days']} day(s) before that is flagged, and its lead time with it.",
        "Each source is what a person saw on the date shown. Nothing here is a "
        "price, a stock level or a promise.",
        "",
    ]
    if export.get("swap"):
        out.insert(-1, swap_line(export["swap"]))  # before the blank line
    if not export["lines"]:
        out.append("Nothing to buy: every project chosen is buildable from stock.")
    titles = {"need": "Needed", "optional": "Optional (no build waits for these)",
              "filament": "Filament no spool in stock supplies"}
    for kind in ("need", "optional", "filament"):
        chosen = [line for line in export["lines"] if line["line"] == kind]
        if not chosen:
            continue
        out += [f"{titles[kind]}:", ""]
        for line in chosen:
            qty = f"{line['qty']:>3}x" if line["qty"] is not None else "    "
            module = f"  [{line['part_kind']}]" if line["part_kind"] else ""
            out.append(f"  {qty}  {line['requirement']}{module}")
            if line["name"]:
                out.append(f"        {line['name']}")
            where = ", ".join(line["refs"]) or ", ".join(line["projects"])
            out.append(f"        for: {where}")
            for hint in line["hints"]:
                out.append(f"        source: {_phrase(hint)}")
            if not line["hints"]:
                out.append("        source: NONE RECORDED")
            for alternate in line["alternates"]:
                out.append(f"        alternate allowed: {alternate['part_id']} "
                           f"- {alternate['name']} (no source recorded for it)")
            for suggestion in (line.get("suggestions") or [])[:3]:
                out.append(f"        e.g. {suggestion['part_id']} - {suggestion['name']}")
            if line["note"]:
                out.append(f"        note: {line['note']}")
            out.append("")
    counts = export["counts"]
    out.append(
        f"{counts['lines_with_source']} of {counts['lines']} line(s) name a source; "
        f"{counts['hints_not_fresh']} of {counts['hints']} hint(s) are flagged for age.")
    uploads = [file for file in export["files"] if file.get("distributor")]
    if uploads:
        out += ["", "Files to upload (say which column is which when the page asks; "
                    "the column names are OpenBuildCore's own):"]
    for file in uploads:
        out.append(f"  {file['name']}: {file['rows']} row(s), for {file['upload_at']}.")
        out += [f"    WARNING: {warning}" for warning in file["warnings"]]
    if export["left_out_of_distributor_files"]:
        out += ["", "Left out of those files:"]
    for left in export["left_out_of_distributor_files"]:
        out.append(f"  {left['requirement']}: {left['reason']}")
    return "\n".join(out) + "\n"


def export(items: list, filament: list, results: list, projects: list, registry: dict,
           simultaneous: bool, as_of: str, max_age_days: int,
           include_optional: bool = False, swap: dict | None = None) -> dict:
    """Build the level 0 export from what the advisor already worked out.

    `items` and `filament` are advisor.shopping_list() and
    advisor.filament_shopping() over `results`; `projects` are the manifests
    those results came from. `as_of` and `max_age_days` are stated by the
    caller and returned with the answer, so nobody has to infer which
    question was answered.

    `swap` is the block plan_build.swapped_project gives, when `projects`
    holds the manifest it swapped (ADR-0041). The export then carries it under
    `swap`, and the readable text says it; left out, there is no such key.
    """
    as_of_date = parse_date(as_of, "as_of")
    if type(max_age_days) is not int or max_age_days < 0:
        raise ValueError(
            f"max_age_days must be a whole number of days, 0 or more, not {max_age_days!r}")
    basis = "simultaneous" if simultaneous else "sequential"
    by_id = {project["id"]: project for project in projects}

    lines = [_part_line("need", item, results, by_id, registry, as_of_date, max_age_days)
             for item in items]
    lines += [_part_line("optional", item, results, by_id, registry, as_of_date,
                         max_age_days)
              for item in optional_shortfalls(results, simultaneous)]
    lines += [_filament_line(item) for item in filament]

    hints = [hint for line in lines for hint in line["hints"]]
    rows, left_out = _distributor_rows(lines, include_optional)

    files = [{
        "name": "shopping-list.csv",
        "media_type": "text/csv",
        "distributor": None,
        "rows": None,
        "content": _csv(LIST_COLUMNS, _list_rows(lines, basis), "shopping-list.csv"),
    }]
    for distributor, spec in DISTRIBUTORS.items():
        header = tuple(name for name, _ in spec["columns"])
        content = _csv(header, [[row[field] for _, field in spec["columns"]]
                                for row in rows], spec["file"])
        warnings = []
        if spec["max_rows"] is not None and len(rows) > spec["max_rows"]:
            warnings.append(f"{len(rows)} rows, over the {spec['max_rows']} "
                            f"{spec['name']} states for one list")
        size = len(content.encode("utf-8"))
        if spec["max_bytes"] is not None and size >= spec["max_bytes"]:
            warnings.append(f"{size} bytes, not under the {spec['max_bytes']} "
                            f"{spec['name']} states for one file")
        files.append({
            "name": spec["file"],
            "media_type": "text/csv",
            "distributor": distributor,
            "rows": len(rows),
            "upload_at": spec["where"],
            "map_columns_by_hand": True,
            "warnings": warnings,
            "content": content,
        })

    result = {
        "level": LEVEL,
        "basis": basis,
        "as_of": as_of,
        "max_age_days": max_age_days,
        "include_optional": include_optional,
        "lines": lines,
        "left_out_of_distributor_files": left_out,
        "counts": {
            "lines": len(lines),
            "lines_with_source": sum(1 for line in lines if line["hints"]),
            "lines_without_source": sum(1 for line in lines if not line["hints"]),
            "hints": len(hints),
            "hints_not_fresh": sum(1 for h in hints if h["freshness"] != "fresh"),
            "hints_with_region": sum(1 for h in hints if h["region"] is not None),
            "hints_with_lead_time": sum(1 for h in hints if h["lead_time_days"] is not None),
            "distributor_rows": len(rows),
        },
        "files": files,
    }
    if swap is not None:
        result["swap"] = swap  # before the text is rendered, which says it
    result["files"].insert(1, {
        "name": "shopping-list.txt",
        "media_type": "text/plain",
        "distributor": None,
        "rows": None,
        "content": render_text(result),
    })
    return result
