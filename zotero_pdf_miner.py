"""
Extract the text of PDFs in a Zotero library into Markdown files, keeping
the formatting scientific papers depend on: sub/superscripts (CaSO₄, Ca²⁺,
10⁻³), Greek letters, degree signs, accented author names, tables.

Read-only: nothing is written back to Zotero.

Setup:
    pip install -r requirements.txt

    Either run Zotero 7 with its local API enabled (Settings -> Advanced ->
    "Allow other applications on this computer to communicate with Zotero")
    and pass --local, or copy config.example.ini to config.ini and fill in
    your Zotero web API credentials.

Usage:
    python zotero_pdf_miner.py --collection "Thesis Reading"
    python zotero_pdf_miner.py --collection "Thesis Reading" --recursive -o notes/
    python zotero_pdf_miner.py --local --collection WXYZ9876
    python zotero_pdf_miner.py ABCD1234
    python zotero_pdf_miner.py "partial title of the paper"
    python zotero_pdf_miner.py --all --max-minutes 60 --jobs 4
    python zotero_pdf_miner.py --pdf paper.pdf
    python zotero_pdf_miner.py --pdf papers/ --recursive -o notes/
"""

from __future__ import annotations

import argparse
import configparser
import contextlib
import datetime as dt
import io
import json
import os
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

CONFIG_PATH = Path(__file__).resolve().parent / "config.ini"
_CONFIG = configparser.ConfigParser()
if CONFIG_PATH.exists():
    _CONFIG.read(CONFIG_PATH, encoding="utf-8")


def _setting(section: str, key: str, default: str = "") -> str:
    """Resolve a setting: environment variable first, then config.ini, then default."""
    env_value = os.environ.get(key.upper())
    if env_value:
        return env_value
    return _CONFIG.get(section, key, fallback=default)


ZOTERO_LIBRARY_ID = _setting("zotero", "zotero_library_id")
ZOTERO_LIBRARY_TYPE = _setting("zotero", "zotero_library_type", "user")
ZOTERO_API_KEY = _setting("zotero", "zotero_api_key")
ZOTERO_STORAGE_DIR = _setting(
    "zotero", "zotero_storage_dir", str(Path.home() / "Zotero" / "storage")
)
OUTPUT_DIR = _setting("output", "output_dir", "markdown")
ZOTERO_LINKED_ATTACHMENT_BASE_DIR = _setting("zotero", "zotero_linked_attachment_base_dir")

ITEM_KEY_RE = re.compile(r"^[A-Z0-9]{8}$")
LOCAL_API = "http://localhost:23119/api"

# Every Zotero request costs about the same couple of seconds whatever it
# returns, so a large page size keeps library-wide listings fast.
PAGE_SIZE = 100


class ProcessingError(Exception):
    """Raised for per-item failures that shouldn't abort a whole collection run."""


# --------------------------------------------------------------------------
# Zotero
# --------------------------------------------------------------------------

def build_client(local: bool):
    from pyzotero import zotero

    if local:
        import httpx

        enable_hint = (
            "Check Settings -> Advanced -> 'Allow other applications on this "
            "computer to communicate with Zotero'."
        )
        try:
            response = httpx.get(f"{LOCAL_API}/users/0/items", params={"limit": 1}, timeout=10)
        except httpx.HTTPError:
            sys.exit(
                "Cannot reach Zotero's local API at http://localhost:23119.\n"
                f"Start Zotero. {enable_hint}"
            )
        # Zotero answers on this port even with the local API switched off;
        # it then refuses API requests with 403 "Local API is not enabled".
        if response.status_code == 403:
            sys.exit(f"Zotero is running, but its local API is disabled.\n{enable_hint}")
        if not response.is_success:
            sys.exit(
                f"Zotero's local API answered HTTP {response.status_code} "
                f"({response.text.strip()[:200] or 'no details'}).\n"
                "Zotero 7 or later is required for --local."
            )
        return zotero.Zotero(ZOTERO_LIBRARY_ID or "0", ZOTERO_LIBRARY_TYPE, local=True)

    if not (ZOTERO_LIBRARY_ID and ZOTERO_API_KEY):
        sys.exit(
            "Missing Zotero credentials. Either start Zotero and use --local, or "
            "copy config.example.ini to config.ini and fill in zotero_library_id "
            "and zotero_api_key (from https://www.zotero.org/settings/keys)."
        )
    return zotero.Zotero(ZOTERO_LIBRARY_ID, ZOTERO_LIBRARY_TYPE, ZOTERO_API_KEY)


def resolve_item(zot, query: str) -> dict:
    if ITEM_KEY_RE.match(query):
        from pyzotero.zotero_errors import ResourceNotFoundError

        try:
            item = zot.item(query)
        except ResourceNotFoundError:
            # Not a key after all, or a mistyped one; a short all-caps title
            # ("ABSTRACT1") is searched for like any other.
            item = None
        if item:
            return item["data"] | {"key": query}

    matches = zot.everything(zot.items(q=query, qmode="titleCreatorYear",
                                      itemType="-attachment", limit=PAGE_SIZE))
    matches = [m for m in matches if m["data"].get("itemType") not in ("note", "annotation")]
    if not matches:
        sys.exit(f"No Zotero items matched: {query!r}")
    if len(matches) > 1:
        print(f"Multiple matches for {query!r}, pick one and rerun with its key:")
        for m in matches:
            print(f"  {m['key']}  {m['data'].get('title', '(no title)')}")
        sys.exit(1)
    return matches[0]["data"] | {"key": matches[0]["key"]}


def resolve_collection(zot, query: str) -> dict:
    collections = zot.everything(zot.collections(limit=PAGE_SIZE))
    if ITEM_KEY_RE.match(query):
        for c in collections:
            if c["key"] == query:
                return c
    matches = [c for c in collections if c["data"]["name"].lower() == query.lower()]
    if not matches:
        matches = [c for c in collections if query.lower() in c["data"]["name"].lower()]
    if not matches:
        sys.exit(f"No collection matched: {query!r}")
    if len(matches) > 1:
        print(f"Multiple collections matched {query!r}, pick one and rerun with its key:")
        for c in matches:
            print(f"  {c['key']}  {c['data']['name']}")
        sys.exit(1)
    return matches[0]


def _papers(items: list[dict]) -> list[dict]:
    return [
        it["data"] | {"key": it["key"]}
        for it in items
        if it["data"].get("itemType") not in ("attachment", "note", "annotation")
    ]


def get_collection_papers(zot, collection_key: str, recursive: bool = False) -> list[dict]:
    papers = _papers(zot.everything(zot.collection_items_top(collection_key, limit=PAGE_SIZE)))
    if recursive:
        seen = {p["key"] for p in papers}
        children = zot.everything(zot.collections_sub(collection_key, limit=PAGE_SIZE))
        for child in children:
            for paper in get_collection_papers(zot, child["key"], recursive=True):
                if paper["key"] not in seen:
                    seen.add(paper["key"])
                    papers.append(paper)
    return papers


def get_all_papers(zot) -> list[dict]:
    return _papers(zot.everything(zot.top(limit=PAGE_SIZE)))


# Stored copies first, then linked files; "linked_url" is only a web address.
_LINK_ORDER = {"imported_file": 0, "imported_url": 0, "linked_file": 1}


def find_pdf_attachment(zot, parent_key: str) -> dict:
    """The item's best PDF attachment; the others under "_alternatives".

    Like Zotero, the oldest stored file is preferred, so the choice doesn't
    depend on the order the API happens to list attachments in. The
    alternatives are tried when the preferred file isn't on this computer.
    """
    pdfs, web_links = [], 0
    for child in zot.everything(zot.children(parent_key, limit=PAGE_SIZE)):
        data = child["data"]
        if data.get("itemType") != "attachment" or data.get("contentType") != "application/pdf":
            continue
        if data.get("linkMode") == "linked_url":
            web_links += 1
            continue
        pdfs.append(data | {"key": child["key"]})
    if not pdfs:
        raise ProcessingError(
            "only a web link to the PDF, no file" if web_links else "no PDF attachment"
        )
    pdfs.sort(key=lambda a: (_LINK_ORDER.get(a.get("linkMode"), 0), a.get("dateAdded") or ""))
    return pdfs[0] | {"_alternatives": pdfs[1:]}


def local_pdf_path(attachment: dict, linked_base_dir: Path | None = None) -> Path:
    """Where the attachment's PDF lives on disk.

    Stored files sit in <storage>/<attachment key>/<filename>; linked files
    keep their own path, absolute or relative to the base directory as
    "attachments:...".
    """
    if attachment.get("linkMode") == "linked_file":
        raw = attachment.get("path", "")
        if not raw:
            raise ProcessingError("Linked PDF has no file path.")
        if raw.startswith("attachments:"):
            base = linked_base_dir or ZOTERO_LINKED_ATTACHMENT_BASE_DIR
            if not base:
                raise ProcessingError(
                    "Relative linked PDF needs --linked-attachment-base-dir or "
                    "zotero_linked_attachment_base_dir in config.ini. Use Zotero's "
                    "Linked Attachment Base Directory setting."
                )
            path = Path(base).expanduser() / raw[len("attachments:"):]
        else:
            path = Path(raw)
    else:
        path = Path(ZOTERO_STORAGE_DIR) / attachment["key"] / attachment.get("filename", "")
    if not path.is_file():
        raise ProcessingError(
            f"PDF is not on this computer ({path}). Sync it in Zotero, or set "
            "zotero_storage_dir in config.ini."
        )
    return path


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------

def safe_stem(title: str, key: str) -> str:
    """Filename stem: a Windows-safe, trimmed title plus the item key.

    The key is appended after trimming, so two papers with the same opening
    words never overwrite each other.
    """
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", title).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)[:80].rstrip(" .") or "untitled"
    return f"{cleaned} ({key})" if key else cleaned


def existing_outputs(out_dir: Path, key: str) -> list[Path]:
    """Markdown files already written for an item, whatever its title was.

    Item keys are [A-Z0-9]{8}, so the glob pattern needs no escaping.
    """
    if not key or not ITEM_KEY_RE.match(key):
        return []
    return sorted(out_dir.glob(f"* ({key}).md"))


def _authors(item: dict) -> list[str]:
    names = []
    for creator in item.get("creators", []):
        if creator.get("creatorType", "author") != "author":
            continue
        if creator.get("name"):
            names.append(creator["name"])
        else:
            names.append(", ".join(x for x in (creator.get("lastName"), creator.get("firstName")) if x))
    return names


def zotero_select_link(item: dict) -> str | None:
    """Link to an item in the configured personal or group library."""
    if not item.get("key"):
        return None
    if ZOTERO_LIBRARY_TYPE == "group":
        if not ZOTERO_LIBRARY_ID:
            return None
        library = f"groups/{ZOTERO_LIBRARY_ID}"
    else:
        library = "library"
    return f"zotero://select/{library}/items/{item['key']}"


def front_matter(item: dict, pdf: Path, pages: int) -> str:
    """YAML front matter with the item's bibliographic data.

    Values are written as JSON strings, which YAML reads as double-quoted
    scalars, so titles full of colons and quotes need no special handling.
    """
    year = re.search(r"\d{4}", item.get("date", "") or "")
    fields = {
        "title": item.get("title"),
        "authors": _authors(item),
        "year": year.group(0) if year else None,
        "publication": item.get("publicationTitle") or item.get("bookTitle")
        or item.get("proceedingsTitle"),
        # Zotero sometimes keeps a prefix: "Doi 10.1063/...", "https://doi.org/10...."
        "doi": re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:?\s*)", "", item.get("DOI") or "",
                      flags=re.IGNORECASE) or None,
        "url": item.get("url"),
        "item_type": item.get("itemType"),
        "zotero_key": item.get("key"),
        "zotero_link": zotero_select_link(item),
        "source_pdf": pdf.name,
        "pages": pages,
        "extracted": dt.date.today().isoformat(),
    }
    lines = ["---"]
    for name, value in fields.items():
        if value in (None, "", []):
            continue
        if isinstance(value, list):
            lines.append(f"{name}:")
            lines += [f"  - {json.dumps(v, ensure_ascii=False)}" for v in value]
        elif isinstance(value, int):
            lines.append(f"{name}: {value}")
        else:
            lines.append(f"{name}: {json.dumps(value, ensure_ascii=False)}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


# Document-info titles that are file or tool names, not the paper's title.
_JUNK_TITLE = re.compile(
    r"(?i)^(?:microsoft\s+\w+\s*-|untitled\b|pii\b|title\b)"
    r"|\.(?:docx?|pdf|tex|dvi|indd|qxd|ps|eps|rtf|odt)$"
)
_JUNK_AUTHORS = {"administrator", "admin", "user", "owner", "unknown", "author", "anonymous"}


def _metadata_title(title: str, pdf: Path) -> str:
    title = " ".join(title.split())
    # A title without a space is an identifier ("j.watres.2019.01.001").
    if len(title) < 4 or " " not in title or _JUNK_TITLE.search(title):
        return pdf.stem
    return title


def _metadata_authors(text: str) -> list[str]:
    """Author names from the PDF's document info, split as it was written:
    "A. Smith; B. Jones", "Smith, A. and Jones, B." or "Jan Novák, Petr Svoboda"."""
    text = " ".join(text.split())
    if not text:
        return []
    parts = re.split(r"\s*;\s*|\s+and\s+|\s*&\s*", text)
    if len(parts) == 1 and "," in text:
        names = [p.strip() for p in text.split(",")]
        if all(" " in name for name in names):  # "Smith, J." is a single author
            parts = names
    return [p for p in (p.strip(" ,") for p in parts)
            if len(p) > 1 and p.lower() not in _JUNK_AUTHORS]


def standalone_item(pdf: Path, metadata: dict, doi: str | None = None) -> dict:
    """Bibliographic data for a PDF outside Zotero, from its document info.

    Publisher PDFs usually carry the paper's title, authors and DOI; files
    exported from a word processor often carry a file name instead, and
    then the PDF's own name is used.
    """
    item = {"title": _metadata_title(metadata.get("title") or "", pdf)}
    authors = _metadata_authors(metadata.get("author") or "")
    if authors:
        item["creators"] = [{"creatorType": "author", "name": name} for name in authors]
    if doi:
        item["DOI"] = doi
    return item


def write_markdown(pdf: Path, out_path: Path, item: dict, args) -> None:
    import extract

    result = extract.pdf_to_markdown(
        pdf,
        scripts=args.scripts,
        keep_figure_text=args.keep_figure_text,
        page_separators=args.page_separators,
        guess_glyphs=args.guess_glyphs,
        equation_mode=args.equations,
    )
    if not item.get("key"):  # not from Zotero: use what the PDF says about itself
        item = standalone_item(pdf, result.metadata, result.doi)
    text = result.markdown
    if not args.no_front_matter:
        text = front_matter(item, pdf, result.pages) + text
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".md.part")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(out_path)
    print(
        f"  wrote {out_path.name} ({result.pages} pages, {len(result.markdown)} chars, "
        f"{result.edits_applied}/{result.edits_found} layout fixes applied)"
    )
    if result.ocr_layer_pages:
        print(
            f"  note: {len(result.ocr_layer_pages)} page(s) read from an OCR text layer "
            f"({_ranges(result.ocr_layer_pages)}); their text is as good as that OCR was."
        )
    if result.textless_pages:
        print(
            f"  warning: {len(result.textless_pages)} of {result.pages} pages have no "
            f"text layer (scanned?): {_ranges(result.textless_pages)}. OCR the PDF "
            "(e.g. with ocrmypdf) and rerun with --force to get their text."
        )
    if result.text_fallback_pages:
        print(
            f"  warning: {len(result.text_fallback_pages)} page(s) restored as plain text "
            f"({_ranges(result.text_fallback_pages)}) because layout extraction returned "
            "too little text; tables and formula layout may be lost. Check the PDF."
        )

    if result.unresolved_glyphs:
        print(
            f"  warning: {result.unresolved_glyphs} unresolved glyph(s) remain. "
            "Check their context against the PDF; --guess-glyphs enables heuristic replacements."
        )
    if result.omitted_formulas:
        print(
            f"  warning: {result.omitted_formulas} detected formula region(s) omitted "
            f"on page(s) {_ranges(result.omitted_formula_pages)}. "
            "Use --equations text to retain approximate text-layer excerpts; "
            "image-only formulas need OCR or manual transcription."
        )
    if result.recovered_formulas:
        print(
            f"  note: {result.recovered_formulas} formula region(s) retained as marked "
            "text-layer excerpts, not reconstructed equations. Check them against the PDF."
        )


def _ranges(pages: list[int]) -> str:
    """[1, 2, 3, 7] -> "1-3, 7"."""
    out, start = [], None
    for i, page in enumerate(pages):
        if start is None:
            start = page
        if i + 1 == len(pages) or pages[i + 1] != page + 1:
            out.append(str(start) if start == page else f"{start}-{page}")
            start = None
    return ", ".join(out)


# --------------------------------------------------------------------------
# Runs
# --------------------------------------------------------------------------

# ProcessPoolExecutor's limit on Windows.
MAX_JOBS = 61


@dataclass
class Job:
    """One PDF to extract, and the files the new Markdown replaces."""

    pdf: Path
    out_path: Path
    item: dict
    replaces: list[Path] = field(default_factory=list)


def run_job(job: Job, args) -> bool:
    """Extract one PDF, printing its report; False if it failed."""
    try:
        write_markdown(job.pdf, job.out_path, job.item, args)
    except Exception as exc:  # one broken PDF must not stop the run
        print(f"  skipped: {exc}")
        return False
    for old in job.replaces:
        try:
            old.unlink(missing_ok=True)
            print(f"  removed the old-title file {old.name}")
        except OSError as exc:  # e.g. open in another program on Windows
            print(f"  warning: could not remove the old-title file {old.name}: {exc}")
    return True


def _run_job_captured(job: Job, args) -> tuple[bool, str]:
    """run_job in a worker process. The report comes back in one piece, so
    papers extracted side by side don't interleave their lines."""
    with contextlib.redirect_stdout(io.StringIO()) as output:
        ok = run_job(job, args)
    return ok, output.getvalue()


def run_batch(entries: list, prepare, args) -> Counter:
    """Run prepare(index, entry) -> (status, lines, job) over the entries
    and extract the jobs, up to args.jobs at a time; returns the counts.

    Statuses other than "job" ("skipped", "no_pdf", "failed") need no
    extraction. --max-minutes stops new papers from being started; papers
    already running are finished.
    """
    deadline = time.monotonic() + args.max_minutes * 60 if args.max_minutes else None
    workers = min(max(1, getattr(args, "jobs", 1) or 1), MAX_JOBS, max(1, len(entries)))
    counts: Counter = Counter()
    pending: dict = {}
    pool = None
    if workers > 1 and not args.dry_run:
        from concurrent.futures import ProcessPoolExecutor

        pool = ProcessPoolExecutor(workers)

    def collect(limit: int) -> None:
        """Report finished papers until fewer than `limit` are running."""
        from concurrent.futures import FIRST_COMPLETED, wait

        while pending and len(pending) >= limit:
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in finished:
                header = pending.pop(future)
                try:
                    ok, report = future.result()
                except Exception as exc:  # the worker died, e.g. inside MuPDF
                    ok, report = False, f"  skipped: extraction process failed ({exc!r})\n"
                print(header)
                print(report, end="")
                counts["done" if ok else "failed"] += 1

    try:
        for i, entry in enumerate(entries, 1):
            if pool:
                collect(workers)
            if deadline is not None and time.monotonic() >= deadline:
                print(
                    f"Time limit of {args.max_minutes:g} min reached — "
                    f"{len(entries) - i + 1} paper(s) left. Rerun to continue."
                )
                break
            status, lines, job = prepare(i, entry)
            if job is None:
                print("\n".join(lines))
                counts[status] += 1
            elif args.dry_run:
                print("\n".join(lines))
                print(f"  would extract {job.pdf.name} -> {job.out_path.name}")
                for old in job.replaces:
                    print(f"  would remove the old-title file {old.name}")
                counts["done"] += 1
            elif pool is None:
                print("\n".join(lines))
                counts["done" if run_job(job, args) else "failed"] += 1
            else:
                print(f"{lines[0]} — started")
                pending[pool.submit(_run_job_captured, job, args)] = "\n".join(lines)
        collect(1)
    finally:
        if pool:
            pool.shutdown(wait=True, cancel_futures=True)
    return counts


def process_papers(
    zot, papers: list[dict], out_dir: Path, args, *, missing_pdf_is_error: bool = False
) -> int:
    """Extract every paper; returns the number of failures."""

    def prepare(i: int, paper: dict):
        title = paper.get("title") or "Untitled"
        lines = [f"[{i}/{len(papers)}] {title} ({paper['key']})"]
        out_path = out_dir / f"{safe_stem(title, paper['key'])}.md"
        # A title edited in Zotero changes the file name, but not the key.
        renamed = [p for p in existing_outputs(out_dir, paper["key"]) if p.name != out_path.name]
        if not args.force:
            if out_path.exists():
                return "skipped", lines + ["  already extracted, skipping (use --force to redo)"], None
            if renamed:
                return "skipped", lines + [
                    f"  already extracted as {renamed[0].name!r} (title changed in Zotero?), "
                    "skipping (use --force to redo under the new name)"
                ], None
        try:
            attachment = find_pdf_attachment(zot, paper["key"])
        except ProcessingError as exc:
            return "no_pdf", lines + [f"  {exc}, skipping"], None
        except Exception as exc:
            return "failed", lines + [f"  failed to list attachments: {exc}"], None
        candidates = [attachment, *attachment.get("_alternatives", [])]
        errors = []
        for candidate in candidates:
            try:
                pdf = local_pdf_path(candidate, args.linked_attachment_base_dir)
                break
            except Exception as exc:
                errors.append(exc)
        else:
            return "failed", lines + [f"  skipped: {errors[0]}"], None
        if len(candidates) > 1:
            lines.append(f"  note: {len(candidates)} PDF attachments, using {pdf.name}")
        return "job", lines, Job(pdf, out_path, paper, renamed if args.force else [])

    counts = run_batch(papers, prepare, args)
    verb = "would extract" if args.dry_run else "extracted"
    print(
        f"Done. {counts['done']} {verb}, {counts['skipped']} already there, "
        f"{counts['no_pdf']} without a PDF, {counts['failed']} failed. Output: {out_dir}"
    )
    return counts["failed"] + (counts["no_pdf"] if missing_pdf_is_error else 0)


def collect_pdfs(paths: list[Path], recursive: bool = False) -> list[tuple[Path, Path]]:
    """(PDF, its path relative to the output folder) for the files and
    folders given; folders contribute their PDFs, sorted by path."""
    found, seen = [], set()
    for path in paths:
        if path.is_dir():
            candidates = path.rglob("*") if recursive else path.glob("*")
            pdfs = sorted(p for p in candidates if p.suffix.lower() == ".pdf" and p.is_file())
            entries = [(p, p.relative_to(path)) for p in pdfs]
        elif path.is_file():
            entries = [(path, Path(path.name))]
        else:
            sys.exit(f"File not found: {path}")
        for pdf, relative in entries:
            key = os.path.normcase(str(pdf.resolve()))
            if key not in seen:
                seen.add(key)
                found.append((pdf, relative))
    return found


def process_pdfs(pdfs: list[tuple[Path, Path]], args, output_label: str) -> int:
    """Extract standalone PDFs (see collect_pdfs); returns the number of failures."""
    claimed: dict[str, Path] = {}

    def prepare(i: int, entry: tuple[Path, Path]):
        pdf, relative = entry
        lines = [f"[{i}/{len(pdfs)}] {relative}"]
        folder = args.output_dir / relative.parent if args.output_dir else pdf.parent
        out_path = folder / f"{pdf.stem}.md"
        # "a.pdf" given from two folders with one -o would write one file twice.
        key = os.path.normcase(str(out_path.resolve()))
        if key in claimed:
            return "failed", lines + [
                f"  skipped: {out_path.name} is already the output of {claimed[key]}; "
                "convert this PDF separately with its own --output-dir"
            ], None
        claimed[key] = pdf
        if out_path.exists() and not args.force:
            return "skipped", lines + ["  already extracted, skipping (use --force to redo)"], None
        return "job", lines, Job(pdf, out_path, {})

    counts = run_batch(pdfs, prepare, args)
    verb = "would extract" if args.dry_run else "extracted"
    print(
        f"Done. {counts['done']} {verb}, {counts['skipped']} already there, "
        f"{counts['failed']} failed. Output: {output_label}"
    )
    return counts["failed"]


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("item", nargs="?", help="Zotero item key (8 chars) or a title search")
    parser.add_argument("--collection", "-c", help="Collection name or key: extract every paper in it")
    parser.add_argument("--recursive", "-r", action="store_true",
                        help="With --collection, include subcollections; with a --pdf "
                        "folder, include its subfolders")
    parser.add_argument("--all", "-a", action="store_true", help="Extract every paper in the library")
    parser.add_argument("--pdf", type=Path, nargs="+", metavar="PATH",
                        help="Convert PDF files, or every PDF in a folder, without Zotero")
    parser.add_argument("--jobs", "-j", type=int, default=1, metavar="N",
                        help="Extract N papers at a time in separate processes (default: 1)")
    parser.add_argument("--model-threads", type=int, metavar="N",
                        help="CPU threads per layout-model session in each process "
                        "(default: 1, much faster than onnxruntime's own default; "
                        "0 = onnxruntime's default)")
    parser.add_argument("--local", "-l", action="store_true",
                        help="Read the library through a running Zotero's local API (no API key)")
    parser.add_argument("--output-dir", "-o", type=Path,
                        help=f"Where to write the .md files (default: {OUTPUT_DIR}; "
                        "with --collection, a subfolder named after it)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing .md files")
    parser.add_argument("--dry-run", action="store_true", help="List what would be extracted")
    parser.add_argument("--linked-attachment-base-dir", type=Path,
                        help="Base folder for Zotero's relative linked attachments")
    parser.add_argument("--guess-glyphs", action="store_true",
                        help="Guess unresolved symbols from context (off by default)")
    parser.add_argument("--equations", choices=["warn", "text"], default="warn",
                        help="Warn about omitted layout formulas (default), or retain "
                        "marked text-layer excerpts with approximate layout")
    parser.add_argument("--max-minutes", "-m", type=float, metavar="N",
                        help="Stop starting new papers after N minutes")
    parser.add_argument("--scripts", choices=["unicode", "html"], default="unicode",
                        help="Sub/superscripts as Unicode (CaSO₄, 10⁻³; HTML only where "
                        "Unicode has no glyph) or always as <sub>/<sup> (default: unicode)")
    parser.add_argument("--keep-figure-text", action="store_true",
                        help="Keep text found inside figures (axis labels etc.)")
    parser.add_argument("--page-separators", action="store_true",
                        help="Mark page boundaries with <!-- page N --> comments")
    parser.add_argument("--no-front-matter", action="store_true",
                        help="Leave out the YAML block with bibliographic data")
    args = parser.parse_args()

    if sum(bool(x) for x in (args.item, args.collection, args.all, args.pdf)) != 1:
        parser.error("provide exactly one of: item, --collection, --all, or --pdf")
    if args.recursive and not (args.collection or args.pdf):
        parser.error("--recursive only applies to --collection or a --pdf folder")
    if args.max_minutes is not None and args.max_minutes <= 0:
        parser.error("--max-minutes must be greater than 0")
    if not 1 <= args.jobs <= MAX_JOBS:
        parser.error(f"--jobs must be between 1 and {MAX_JOBS}")
    if args.model_threads is not None:
        if args.model_threads < 0:
            parser.error("--model-threads must be 0 or more")
        # Read when extract.py first imports PyMuPDF, here and in --jobs workers.
        os.environ["ZOTERO_PDF_MINER_MODEL_THREADS"] = str(args.model_threads)

    out_dir = args.output_dir or Path(OUTPUT_DIR)

    if args.pdf and len(args.pdf) == 1 and not args.pdf[0].is_dir():
        pdf = args.pdf[0]
        if not pdf.is_file():
            sys.exit(f"File not found: {pdf}")
        out_path = (args.output_dir or pdf.parent) / f"{pdf.stem}.md"
        if out_path.exists() and not args.force:
            sys.exit(f"{out_path} exists (use --force to overwrite).")
        if args.dry_run:
            print(f"Would extract {pdf} -> {out_path}")
            return
        try:
            write_markdown(pdf, out_path, {}, args)
        except Exception as exc:
            sys.exit(f"Failed to extract {pdf}: {exc}")
        return

    if args.pdf:
        pdfs = collect_pdfs(args.pdf, args.recursive)
        if not pdfs:
            sys.exit("No PDF files found in: " + ", ".join(str(p) for p in args.pdf))
        if args.output_dir:
            label = str(args.output_dir)
        elif len(args.pdf) == 1:
            label = str(args.pdf[0])
        else:
            label = "beside each PDF"
        print(f"Found {len(pdfs)} PDF file(s).")
        sys.exit(1 if process_pdfs(pdfs, args, label) else 0)

    zot = build_client(args.local)

    if args.collection:
        collection = resolve_collection(zot, args.collection)
        name = collection["data"]["name"]
        papers = get_collection_papers(zot, collection["key"], args.recursive)
        print(f"Found {len(papers)} papers in collection {name!r} ({collection['key']}).")
        if not args.output_dir:
            out_dir = out_dir / safe_stem(name, "")
    elif args.all:
        print("Listing every paper in the library...")
        papers = get_all_papers(zot)
        print(f"Found {len(papers)} papers.")
    else:
        paper = resolve_item(zot, args.item)
        print(f"Found: {paper.get('title', 'Untitled')} ({paper['key']})")
        papers = [paper]

    failed = process_papers(zot, papers, out_dir, args, missing_pdf_is_error=bool(args.item))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
