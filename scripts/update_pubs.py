#!/usr/bin/env python3
"""Find, add and check publications using open APIs (standard library only).

  python3 scripts/update_pubs.py check              # offline consistency check
  python3 scripts/update_pubs.py check --online     # also check every DOI resolves to its title
  python3 scripts/update_pubs.py find               # list works missing from this repo
  python3 scripts/update_pubs.py add 10.1234/abcd --to journal --key smith2026-jsv

`find` reads the public university profile (which is fed by Aurora) and asks
ORCID, OpenAlex and Crossref for works linked to the ORCID iD. It writes the
ones not already here to reports/candidates.csv, and also lists the papers here
that the profile lacks. It never edits the data: review the list, then `add` the real ones. Works to leave out for good go
in ignored-works.txt (one DOI or title per line).
"""

from __future__ import annotations

import argparse
import csv
import difflib
import html
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ORCID = "0000-0001-7351-8378"
PROFILE = "https://researchers.adelaide.edu.au/profile/will.robertson"
# Profile sections to read, and the type to report for each. The others
# (posters, datasets, software, media, ...) are not tracked in this repo.
PROFILE_SECTIONS = {"Journals": "journal-article", "Book Chapters": "book-chapter",
                    "Conference Papers": "conference-paper"}
JOURNAL_CSV = Path("wspr-papers-journal.csv")
JOURNAL_BIB = Path("wspr-papers-journal.bib")
CONF_CSV = Path("wspr-papers-conf.csv")
THESES_BIB = Path("wspr-theses.bib")
IGNORED = Path("ignored-works.txt")
REPORT = Path("reports/candidates.csv")


# --- helpers ---------------------------------------------------------------

def norm_title(value: str) -> str:
    value = re.sub(r"<[^>]+>", "", html.unescape(value or ""))
    return re.sub(r"[^a-z0-9]+", "", value.lower().replace("&", "and"))


def norm_doi(value: str) -> str:
    value = urllib.parse.unquote((value or "").strip()).lower()
    return re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", value)


def clean(value: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", "", html.unescape(value or "")).split())


def fetch(url: str, accept: str = "application/json") -> str:
    req = urllib.request.Request(
        url, headers={"Accept": accept, "User-Agent": "publication-list-updater/1.0"}
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
            time.sleep(2 ** (attempt + 1))
    raise AssertionError("unreachable")


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]], str]:
    raw = path.read_bytes().decode("utf-8")
    reader = csv.DictReader(io.StringIO(raw, newline=""))
    rows = [{k: (v or "") for k, v in row.items()} for row in reader]
    return list(reader.fieldnames or []), rows, "\r\n" if "\r\n" in raw else "\n"


def read_bib(path: Path) -> list[dict[str, str]]:
    """Cite key, title, year and DOI of each entry (brace-aware)."""
    text = path.read_text(encoding="utf-8-sig")
    entries = []
    starts = list(re.finditer(r"^@(\w+)\{([^,\s]+)\s*,", text, re.M))
    for i, m in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        body = text[m.end():end]
        entry = {"key": m[2]}
        for field in ("title", "year", "doi"):
            fm = re.search(rf"(?:^|,)\s*{field}\s*=\s*\{{", body, re.M | re.I)
            value = ""
            if fm:
                depth, pos = 1, fm.end()
                while pos < len(body) and depth:
                    depth += {"{": 1, "}": -1}.get(body[pos], 0)
                    pos += 1
                value = body[fm.end():pos - 1]
            entry[field] = " ".join(re.sub(r"[{}\\]", "", value).split())
        entries.append(entry)
    return entries


def known_works() -> tuple[set[str], set[str]]:
    dois, titles = set(), set()
    for path in (JOURNAL_CSV, CONF_CSV):
        for row in read_csv(path)[1]:
            dois.add(norm_doi(row["DOI"]))
            titles.add(norm_title(row["Title"]))
    for path in (JOURNAL_BIB, THESES_BIB):
        for entry in read_bib(path):
            dois.add(norm_doi(entry["doi"]))
            titles.add(norm_title(entry["title"]))
    if IGNORED.exists():
        for line in IGNORED.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                dois.add(norm_doi(line))
                titles.add(norm_title(line))
    return dois - {""}, titles - {""}


# --- sources: each returns a list of doi/title/year/venue/type dicts ----------

def from_orcid(orcid: str) -> list[dict[str, str]]:
    data = json.loads(fetch(f"https://pub.orcid.org/v3.0/{orcid}/works"))
    works = []
    for group in data.get("group", []):
        summary = group["work-summary"][0]
        ids = (group.get("external-ids") or {}).get("external-id", [])
        date = summary.get("publication-date") or {}
        works.append({
            "doi": next((i["external-id-value"] for i in ids
                         if i["external-id-type"] == "doi"), ""),
            "title": summary["title"]["title"]["value"],
            "year": (date.get("year") or {}).get("value", ""),
            "venue": (summary.get("journal-title") or {}).get("value", ""),
            "type": summary.get("type", ""),
        })
    return works


def from_openalex(orcid: str) -> list[dict[str, str]]:
    works, cursor = [], "*"
    while cursor:
        query = urllib.parse.urlencode({
            "filter": f"author.orcid:{orcid}", "per-page": 200, "cursor": cursor,
        })
        data = json.loads(fetch(f"https://api.openalex.org/works?{query}"))
        for w in data["results"]:
            source = (w.get("primary_location") or {}).get("source") or {}
            works.append({
                "doi": w.get("doi") or "",
                "title": w.get("title") or "",
                "year": str(w.get("publication_year") or ""),
                "venue": source.get("display_name") or "",
                "type": w.get("type") or "",
            })
        cursor = data["meta"].get("next_cursor") if data["results"] else None
    return works


def crossref_fields(w: dict) -> dict[str, str]:
    issued = ((w.get("issued") or {}).get("date-parts") or [[None]])[0]
    return {
        "doi": w.get("DOI", ""),
        "title": (w.get("title") or [""])[0],
        "year": str(issued[0] or "") if issued else "",
        "venue": (w.get("container-title") or [""])[0],
        "type": w.get("type", ""),
    }


def from_crossref(orcid: str) -> list[dict[str, str]]:
    works, cursor = [], "*"
    while True:
        query = urllib.parse.urlencode(
            {"filter": f"orcid:{orcid}", "rows": 200, "cursor": cursor}
        )
        message = json.loads(fetch(f"https://api.crossref.org/works?{query}"))["message"]
        works += [crossref_fields(w) for w in message["items"]]
        cursor = message.get("next-cursor")
        if len(message["items"]) < 200 or not cursor:
            return works


def parse_profile(page: str) -> list[dict[str, str]]:
    """Read the citation tables of a researchers.adelaide.edu.au profile page."""
    works = []
    # Splitting on the accordion headings gives [before, name, body, name, body, ...].
    parts = re.split(r"accordion-button[^>]*>\s*([^<]+?)\s*</button>", page)
    sections = {html.unescape(n): b.split("</table>")[0]
                for n, b in zip(parts[1::2], parts[2::2])}
    for section, kind in PROFILE_SECTIONS.items():
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", sections.get(section, ""), re.S)
        for row in rows:
            # APA style: Authors (Year). Title. <i>Journal</i>, ...  or  Title. In Book ...
            cite = re.search(r"<span>(.*?\((\d{4})[^)]*\)\.\s*(.*?))</span>", row, re.S)
            if not cite:
                if "<td" in row:
                    raise ValueError(f"unrecognised citation in profile section {section}")
                continue
            if kind == "journal-article":
                title, _, rest = cite[3].partition("<i>")
                venue = rest.partition("</i>")[0]
            else:
                split = re.split(r"(?<=[.?!])\s+In\s+", cite[3], maxsplit=1)
                title, venue = split[0], split[1] if len(split) > 1 else ""
                venue = re.sub(r"^.*?\(Eds?\.\),\s*", "", venue).partition(" (pp.")[0]
            doi = re.search(r'href="https?://(?:dx\.)?doi\.org/([^"]+)"', row)
            works.append({"doi": html.unescape(doi[1]) if doi else "",
                          "title": clean(title).rstrip("."), "year": cite[2],
                          "venue": clean(venue), "type": kind})
    if not any(w["type"] == "journal-article" for w in works):
        raise ValueError("no journal papers found; the profile page layout may have changed")
    return works


def from_profile(_orcid: str) -> list[dict[str, str]]:
    return parse_profile(fetch(PROFILE, "text/html"))


SOURCES = {"profile": from_profile, "orcid": from_orcid, "openalex": from_openalex, "crossref": from_crossref}


def merge_missing(found: dict[str, list[dict[str, str]]], dois: set[str],
                  titles: set[str]) -> list[dict[str, str]]:
    """Merge works across sources and drop those already known."""
    merged: list[dict] = []
    for source, works in found.items():
        for work in works:
            doi, title = norm_doi(work["doi"]), norm_title(work["title"])
            if not (doi or title) or doi in dois or title in titles:
                continue
            match = next((m for m in merged if (doi and doi in m["_dois"])
                          or (title and title == m["_title"])), None)
            if match is None:
                match = {"_dois": set(), "_title": title, "_sources": [],
                         "year": "", "type": "", "title": "", "venue": "", "doi": ""}
                merged.append(match)
            if doi:
                match["_dois"].add(doi)
            if source not in match["_sources"]:
                match["_sources"].append(source)
            for field in ("year", "type", "title", "venue"):
                match[field] = match[field] or clean(work[field])
            match["doi"] = match["doi"] or doi
    merged.sort(key=lambda m: (m["year"], m["title"]), reverse=True)
    return [{**{k: v for k, v in m.items() if not k.startswith("_")},
             "sources": "+".join(m["_sources"])} for m in merged]


# --- commands ----------------------------------------------------------------

def write_issue(missing: list[dict[str, str]], seen_path: str, out_path: str) -> None:
    """Write a Markdown issue body for works not mentioned in an earlier issue."""
    seen = norm_title(Path(seen_path).read_text(encoding="utf-8")) if seen_path else ""
    new = [m for m in missing if norm_title(m["title"]) not in seen]
    print(f"\n{len(new)} of these not reported in an earlier issue")
    if not new:
        return
    lines = ["These papers were found online but are not in this repository:", ""]
    for m in new:
        doi = f"https://doi.org/{m['doi']}" if m["doi"] else "no DOI"
        lines.append(f"- [ ] **{m['title']}** ({m['year'] or 'no year'}, {m['type']}) "
                     f"{(m['venue'] or 'Venue unknown').rstrip('.')}. {doi} (from {m['sources']})")
    lines += ["", "See \"Updating the data\" in the README for how to add them. Each paper is "
              "reported once, so closing this issue will not bring them back."]
    # Break up @ so that a title can never notify a GitHub user.
    Path(out_path).write_text("\n".join(lines).replace("@", "@\u200b") + "\n",
                              encoding="utf-8")


def cmd_find(args: argparse.Namespace) -> int:
    found, failed = {}, []
    for name, source in SOURCES.items():
        try:
            found[name] = source(args.orcid)
            print(f"{name}: {len(found[name])} works")
        except (OSError, ValueError, KeyError) as exc:
            failed.append(name)
            print(f"{name}: FAILED ({exc})", file=sys.stderr)
    if not found:
        print("ERROR: every source failed; no report written.", file=sys.stderr)
        return 2
    missing = merge_missing(found, *known_works())
    REPORT.parent.mkdir(exist_ok=True)
    fields = ["year", "type", "title", "venue", "doi", "sources"]
    with REPORT.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(missing)
    print(f"\n{len(missing)} not in this repo (written to {REPORT}):")
    for m in missing:
        print(f"  {m['year']}  [{m['type']}] {m['title']}\n"
              f"        {m['venue'] or '-'} | {m['doi'] or 'no DOI'} | {m['sources']}")
    if args.issue_body:
        write_issue(missing, args.seen, args.issue_body)
    if "profile" in found:
        dois = {norm_doi(w["doi"]) for w in found["profile"]} - {""}
        titles = {norm_title(w["title"]) for w in found["profile"]}
        absent = [r for p in (JOURNAL_CSV, CONF_CSV) for r in read_csv(p)[1]
                  if norm_doi(r["DOI"]) not in dois and norm_title(r["Title"]) not in titles]
        print(f"\n{len(absent)} in this repo but not on the university profile "
              "(may need adding to Aurora):")
        for r in absent:
            print(f"  {r['Year']}  {r['Cite key']}: {r['Title']}")
    if failed:
        print(f"\nWARNING: list is incomplete, no answer from: {', '.join(failed)}",
              file=sys.stderr)
    return 1 if failed else 0


def next_index(rows: list[dict[str, str]]) -> str:
    # Errata use fractional indices (e.g. 3.1), so take the integer part.
    return str(max((int(float(r["Index"])) for r in rows), default=0) + 1)


def cmd_add(args: argparse.Namespace) -> int:
    doi = norm_doi(args.doi)
    path = JOURNAL_CSV if args.to == "journal" else CONF_CSV
    headers, rows, eol = read_csv(path)
    keys = {r["Cite key"] for p in (JOURNAL_CSV, CONF_CSV) for r in read_csv(p)[1]}
    keys |= {e["key"] for e in read_bib(JOURNAL_BIB)}
    if args.key in keys:
        print(f"ERROR: cite key already used: {args.key}", file=sys.stderr)
        return 2

    quoted = urllib.parse.quote(doi, safe="")
    try:
        work = json.loads(fetch(f"https://api.crossref.org/works/{quoted}"))["message"]
        bibtex = fetch(f"https://api.crossref.org/works/{quoted}/transform/application/x-bibtex",
                       "application/x-bibtex") if args.to == "journal" else ""
    except OSError as exc:
        print(f"ERROR: Crossref lookup failed for {doi}: {exc}", file=sys.stderr)
        return 2
    info = crossref_fields(work)
    dois, titles = known_works()
    if doi in dois or norm_title(info["title"]) in titles:
        print(f"ERROR: already in this repo (or ignored): {clean(info['title'])}",
              file=sys.stderr)
        return 2
    if bibtex:
        bibtex, count = re.subn(r"^\s*@(\w+)\{[^,]*,", rf"@\1{{{args.key},", bibtex, count=1)
        if not count:
            print("ERROR: Crossref returned unexpected BibTeX.", file=sys.stderr)
            return 2
        # Crossref sends one long line; put each field on its own.
        bibtex = re.sub(r",\s+(\w+)=(?=[{\w])", r",\n\t\1 = ", bibtex.strip())
        bibtex = re.sub(r"\s*\}$", "}", bibtex)
        # BibTeX month macros have three letters, but Crossref sends e.g. "Sept".
        bibtex = re.sub(r"(\bmonth = )([A-Za-z]{3})[a-z]*",
                        lambda m: m[1] + m[2].lower(), bibtex)
        bibtex = re.sub(r"(\bpages = \{[^}\u2013]*)\u2013", r"\1--", bibtex)

    first = (work.get("author") or [{}])[0]
    row = dict.fromkeys(headers, "")
    row.update({
        "Index": next_index(rows),
        "First Author Last Name": first.get("family") or first.get("name", ""),
        "Year": info["year"], "Cite key": args.key, "Title": clean(info["title"]),
        "Journal" if args.to == "journal" else "Conference": clean(info["venue"]),
        "DOI": info["doi"],
    })
    # Append only, so the existing rows keep their exact bytes.
    needs_eol = not path.read_bytes().endswith(b"\n")
    with path.open("a", newline="", encoding="utf-8") as f:
        f.write(eol if needs_eol else "")
        csv.DictWriter(f, fieldnames=headers, lineterminator=eol).writerow(row)
    if bibtex:
        with JOURNAL_BIB.open("a", encoding="utf-8") as f:
            f.write("\n" + bibtex.strip() + "\n")
    print(f"Added to {path}: {row['Index']}, {row['First Author Last Name']} "
          f"{row['Year']}, {row['Title']}")
    return 0


def doi_problem(row: dict[str, str]) -> str:
    """Look up a row's DOI; return a description of the problem, or ''."""
    label, quoted = f"{row['Cite key']}: DOI {row['DOI']}", urllib.parse.quote(
        norm_doi(row["DOI"]), safe="/")
    try:
        data = json.loads(fetch(f"https://doi.org/{quoted}",
                                "application/vnd.citationstyles.csl+json"))
    except (OSError, ValueError) as exc:
        # Not every registrar serves metadata, so ask whether the DOI exists at all.
        try:
            fetch(f"https://doi.org/api/handles/{quoted}")
        except urllib.error.HTTPError as handle_exc:
            if handle_exc.code == 404:
                return f"{label} does not exist"
            return f"{label} could not be checked ({handle_exc})"
        except OSError as handle_exc:
            return f"{label} could not be checked ({handle_exc})"
        print(f"note: {label} exists, but its title could not be checked ({exc})")
        return ""
    title = data.get("title") or ""
    title = title[0] if isinstance(title, list) else title
    a, b = norm_title(title), norm_title(row["Title"])
    # Tolerate subtitles and British/American spelling.
    if a and (a.startswith(b) or b.startswith(a)
              or difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() > 0.9):
        return ""
    return f"{label} is titled {clean(title)!r}"


def cmd_check(args: argparse.Namespace) -> int:
    problems: list[str] = []
    journal, conf = read_csv(JOURNAL_CSV)[1], read_csv(CONF_CSV)[1]
    bib = {e["key"]: e for e in read_bib(JOURNAL_BIB)}

    for path, rows in ((JOURNAL_CSV, journal), (CONF_CSV, conf)):
        for column, norm in (("Cite key", str), ("DOI", norm_doi), ("Title", norm_title)):
            counts = Counter(norm(r[column]) for r in rows if r[column])
            for r in rows:
                if counts.get(norm(r[column]), 0) > 1:
                    problems.append(f"{path}: duplicate {column}: {r['Cite key']}")
    for r in journal:
        entry = bib.get(r["Cite key"])
        if entry is None:
            problems.append(f"{r['Cite key']}: in CSV but not in {JOURNAL_BIB}")
            continue
        for column, field, norm in (("Title", "title", norm_title), ("Year", "year", str),
                                    ("DOI", "doi", norm_doi)):
            if norm(r[column]) != norm(entry[field]):
                problems.append(f"{r['Cite key']}: {field} differs: "
                                f"CSV {r[column]!r}, bib {entry[field]!r}")
    for key in bib.keys() - {r["Cite key"] for r in journal}:
        problems.append(f"{key}: in {JOURNAL_BIB} but not in CSV")

    if args.online:
        with_doi = [r for r in journal + conf if r["DOI"]]
        with ThreadPoolExecutor(max_workers=6) as pool:
            for problem in pool.map(doi_problem, with_doi):
                if problem:
                    problems.append(problem)

    print("\n".join(problems) if problems else "No problems found.")
    print(f"\n{len(journal)} journal papers, {len(conf)} conference papers, "
          f"{len(problems)} problem(s)")
    return 1 if problems else 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("find", help="list works missing from this repo")
    p.add_argument("--orcid", default=ORCID)
    p.add_argument("--issue-body", default="", metavar="FILE",
                   help="write a GitHub issue body here if there is anything new")
    p.add_argument("--seen", default="", metavar="FILE",
                   help="text of earlier issues; works mentioned there are not reported again")
    p.set_defaults(func=cmd_find)
    p = sub.add_parser("add", help="add one work by DOI")
    p.add_argument("doi")
    p.add_argument("--to", choices=["journal", "conf"], required=True)
    p.add_argument("--key", required=True, help="cite key, e.g. smith2026-jsv")
    p.set_defaults(func=cmd_add)
    p = sub.add_parser("check", help="check the data for inconsistencies")
    p.add_argument("--online", action="store_true", help="also look up every DOI")
    p.set_defaults(func=cmd_check)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
