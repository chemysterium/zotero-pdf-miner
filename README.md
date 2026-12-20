# Zotero PDF Miner

> [!IMPORTANT]
> **Development has moved to [Zotero PDF Toolkit](https://github.com/chemysterium/zotero-pdf-toolkit).**
> This project is no longer maintained. No further updates or bug fixes are planned here.
>
> To export papers from Zotero, choose a Zotero item or collection and select **Full text (Markdown)**. Use **Dry run** to preview the files.
>
> [Installation and setup](https://github.com/chemysterium/zotero-pdf-toolkit#getting-started) · [Report an issue with the toolkit](https://github.com/chemysterium/zotero-pdf-toolkit/issues)

Extract the text of the PDFs in your [Zotero](https://www.zotero.org/) library
into Markdown files — one `.md` per paper — keeping the formatting that
scientific papers depend on:

| In the PDF | Plain extraction gives | Zotero PDF Miner writes |
| --- | --- | --- |
| chemical formulas | `CaSO4`, `Na2SO4` | `CaSO₄`, `Na₂SO₄` |
| ions, charges | `Ca<sup>2+</sup> ,` / `SO42−` | `Ca²⁺,` |
| powers of ten | `8.102× 10<sup>−3 </sup>` | `8.102 × 10⁻³` |
| units | `mmol kg<sup>−1</sup>`, `0.45 µm` | `mmol kg⁻¹`, `0.45 μm` |
| temperatures, angles | `288<sup>◦</sup> C`, `5<sup>◦</sup> –80<sup>◦</sup>` | `288°C`, `5°–80°` |
| TeX-accented names | `Sipila¨`, `Ferreiros´`, `Jelı´nek` | `Sipilä`, `Ferreirós`, `Jelínek` |
| Advent-font symbols (Elsevier, Springer, T&F) | `mg=L`, `pH ¼ 5.5`, `Fe3þ`, `22 �C`, `[13e15]` | `mg/L`, `pH = 5.5`, `Fe³⁺`, `22 °C`, `[13–15]` |
| Pi/Symbol-font Greek | `10 lm`, `h ¼ 44%`, `10 mg` | `10 μm`, `η = 44%`, `10 μg` |
| spaced headings | `H I G H L I G H T S` | `HIGHLIGHTS` |

Each file starts with YAML front matter (title, authors, year, journal, DOI,
Zotero key and a `zotero://` link back to the item), so the output drops
straight into Obsidian, a static site, or an LLM/RAG pipeline.

It is a spin-off of
[zotero-ollama-summarizer](https://github.com/chemysterium/zotero-ollama-summarizer):
the same Zotero plumbing and the same Markdown clean-up ideas, but it produces
the full text instead of a summary, needs no LLM, and never writes to Zotero.

## Requirements

- Python 3.11+ (PyMuPDF 2 no longer supports 3.10)
- Zotero 7 with your PDFs synced to this computer
- Either Zotero running with the local API enabled (Settings → Advanced →
  *Allow other applications on this computer to communicate with Zotero*),
  or a Zotero web API key

## Setup

```
pip install -r requirements.txt
```

`requirements.txt` caps each dependency below its next major version; it was
tested with pyzotero 1.16–1.17, PyMuPDF and pymupdf4llm 2.0–2.2. Since 2.0 the
`pymupdf4llm` module is part of the PyMuPDF wheel, which needs Python 3.11+;
the launchers rebuild a `.venv` made with an older Python. Formula detection
depends on pymupdf4llm's layout metadata, so rerun the tests before raising
those bounds.

With Zotero running, that is all — use `--local`. To use the web API instead,
copy `config.example.ini` to `config.ini` and fill in `zotero_library_id` and
`zotero_api_key` from <https://www.zotero.org/settings/keys> (read access is
enough). Every setting can also be given as an environment variable of the same
name in upper case (`ZOTERO_API_KEY`, `OUTPUT_DIR`, ...).

The PDFs themselves are always read from this computer. Stored attachments use
`~/Zotero/storage` by default (set `zotero_storage_dir` if yours is elsewhere);
linked attachments use their absolute path or the configured linked-file base.

## Desktop GUI (Windows and Linux)

A small Tkinter interface is included, in the same style as
PDF Cleaner. It uses the existing extraction pipeline and supports a standalone
PDF, a folder of PDFs (optionally with subfolders), a Zotero collection
(including subcollections), one item, or the whole library. On Windows it is
DPI-aware, so it stays sharp on scaled displays, and the window fits smaller screens.

**Windows:** double-click `Launch.cmd`. On first launch it creates a local
`.venv` and installs `requirements.txt`; Python 3.11+ with Tcl/Tk and internet
access for installation are required. You can also run `Setup.ps1` in PowerShell.

**Linux:** use Python 3.11+ with Tk, venv and a graphical desktop. On Debian/Ubuntu,
install the system components with `sudo apt install python3 python3-venv python3-tk`,
then run:

```bash
bash ./launch.sh
```

The launcher runs `setup.sh` automatically when dependencies are missing. After
setup, either platform can start the GUI directly with its virtual environment:

```powershell
# Windows
.\.venv\Scripts\python.exe zotero_pdf_miner_gui.py
```

```bash
# Linux
.venv/bin/python zotero_pdf_miner_gui.py
```

1. On **Convert**, choose a source (**PDF file**, **PDF folder**, **Zotero
   collection**, **Zotero item** or **Whole Zotero library**) and, optionally, an
   output folder. An empty output folder follows the CLI defaults: beside a
   standalone PDF, or the configured `markdown/` directory (plus the collection
   name) for Zotero. **Dry run: list the plan, write nothing** previews the work
   without writing any Markdown.
2. For Zotero, **Settings** defaults to the running local API. Enable local API
   access in Zotero first. Web API credentials, storage and linked-file folders
   can be entered in this tab; `config.ini` and environment values are loaded
   automatically. Changes in the window last for the current session only;
   API keys are passed in the child environment, never command-line arguments.
3. **Formatting** contains script/equation modes, metadata and other extraction
   options. **Parallel jobs** sets how many papers are extracted at once (`--jobs`,
   default 4, or half the CPU threads on smaller machines).
4. Click **Start conversion**. The live log includes extraction warnings and errors.
   **Open output folder** opens the folder the run actually wrote to
   (for a collection, its own subfolder).

Existing Markdown is preserved unless **Overwrite existing Markdown** is selected
and confirmed. **Stop** terminates the current export, including parallel
worker processes; completed files remain
and a new run skips them. An interrupted `.md.part` file may remain and will be
replaced when that paper is retried. Original PDFs and Zotero data are not modified.
The CLI remains available as before. Tkinter is a system/Python component, not a
pip dependency; Linux requires an active graphical session (`DISPLAY`/Wayland).

## Usage

A whole collection (by name or key), into `markdown/<collection name>/`:

```
python zotero_pdf_miner.py --local --collection "Isotope separation"
```

Including subcollections, into a folder of your choice:

```
python zotero_pdf_miner.py --local -c "Thesis Reading" --recursive -o notes/
```

One paper, by item key or title search:

```
python zotero_pdf_miner.py --local ABCD1234
python zotero_pdf_miner.py --local "partial title of the paper"
```

The whole library, an hour at a time, four papers at once:

```
python zotero_pdf_miner.py --local --all --max-minutes 60 --jobs 4
```

A PDF that isn't in Zotero:

```
python zotero_pdf_miner.py --pdf paper.pdf
```

This writes `paper.md` beside the PDF unless you choose a folder with `-o`.
The YAML block then uses the PDF's own document info: its title (unless it is
a file or tool name such as `Microsoft Word - draft.docx`), its authors, and a
DOI found there or marked as `doi:` / `doi.org/` on the first page.

Several PDFs, or every PDF in a folder (`--recursive` adds subfolders, whose
structure is kept under `-o`):

```
python zotero_pdf_miner.py --pdf a.pdf b.pdf
python zotero_pdf_miner.py --pdf papers/ --recursive -o notes/ --jobs 4
```

In these batch runs existing Markdown is skipped, as for Zotero collections.

Files are named `<title> (<item key>).md`. Papers that already have a file are
skipped, so rerunning a command only picks up what is new — or what an
interrupted run didn't reach. The check goes by item key: a paper whose title
was edited in Zotero is still recognised by its old-title file. With `--force`
it is extracted under the new title and the old-title file is removed.

An 8-character key that Zotero doesn't know is searched for as a title instead.

When an item has several PDF attachments, the oldest stored copy is used, then
linked files; if that file is not on this computer, the next one is tried.
Attachments that are only a web link to a PDF are not files and are skipped.

With `--jobs N` each paper is extracted in its own worker process; its report
is printed in one piece when it finishes. A worker that crashes counts as a
failed paper, not a failed run.

### Speed

About 93 % of the time goes into pymupdf4llm's layout model (onnxruntime)
and MuPDF's text extraction, both native code; this project's own Python
code takes the rest. What matters is how the model uses the CPU. By default
onnxruntime gives every model session about one thread per core; on CPUs
with mixed core types those threads mostly wait for each other, and parallel
workers fight over the same cores. The miner therefore runs each session on
one thread (`--model-threads 1`, the default). The Markdown is byte-identical
either way. Measured on 32 papers (312 pages) from a real library on a
16-core Intel Core Ultra 7 155H:

| Setup | Time | Peak memory |
| --- | --- | --- |
| 1 job, onnxruntime's default threads (before) | 683–719 s | 0.6 GB |
| 1 job, 1 model thread | 157–202 s | 0.6 GB |
| `--jobs 4`, 1 model thread | 58–108 s | 1.9 GB |
| `--jobs 8`, 1 model thread | 83 s | 2.9 GB |
| `--jobs 8`, onnxruntime's default threads | 979 s | 3.0 GB |

More than 8–12 jobs gained nothing on this machine; each job needs about
0.35–0.45 GB. pymupdf4llm's older rule-based mode (without the model) is not
offered: it was barely faster than the above and lost most headings and
tables. The thread count can also be set with the environment variable
`ZOTERO_PDF_MINER_MODEL_THREADS`; it must be set before PyMuPDF is imported,
which the CLI takes care of.

| Flag | Effect |
| --- | --- |
| `--collection`, `-c` | Extract every paper in a collection |
| `--recursive`, `-r` | With `--collection`, include subcollections; with a `--pdf` folder, its subfolders |
| `--all`, `-a` | Extract every paper in the library |
| `--pdf PATH...` | Convert PDF files or folders of PDFs, without Zotero |
| `--jobs N`, `-j N` | Extract N papers at a time in separate processes (default 1) |
| `--model-threads N` | CPU threads per layout-model session in each process (default 1; 0 = onnxruntime's default) |
| `--local`, `-l` | Use the running Zotero's local API (no API key needed) |
| `--output-dir`, `-o` | Output folder (default `markdown/`, plus the collection name) |
| `--force` | Overwrite existing `.md` files |
| `--dry-run` | Show what would be extracted |
| `--linked-attachment-base-dir DIR` | Base folder for relative linked attachments (`attachments:...`) |
| `--guess-glyphs` | Enable heuristic replacements of unresolved symbols (off by default) |
| `--equations warn\|text` | Warn about omitted formula regions (default), or retain marked text-layer excerpts |
| `--max-minutes N`, `-m N` | Stop starting new papers after N minutes |
| `--scripts unicode\|html` | Sub/superscripts as Unicode (`10⁻³`, falling back to `<sup>` where Unicode has no glyph) or always as `<sub>`/`<sup>` |
| `--keep-figure-text` | Keep text found inside figures (axis labels, legends) |
| `--page-separators` | Mark page boundaries with `<!-- page N -->` |
| `--no-front-matter` | Leave out the YAML bibliographic block |

Scanned PDFs that were OCR-ed carry their text as an invisible layer, which
pymupdf4llm ignores; those pages are read from the layer directly (as plain
paragraphs — OCR has no sub/superscripts to keep), and the run says so.
Scanned PDFs without such a layer have no text to extract. The miner says so, naming the pages
without a text layer; OCR them first (for example with `ocrmypdf`, or with
[sum-ocr-mark](https://github.com/chemysterium/sum-ocr-mark)) and rerun with `--force`.

### Display equations

The layout converter can detect a formula box but emit no Markdown for it.
The default `--equations warn` reports the number of omitted regions and their
page numbers. To retain text from those regions at their original positions:

```
python zotero_pdf_miner.py --local -c "Thesis Reading" --equations text --force
python zotero_pdf_miner.py --pdf paper.pdf --equations text
```

Each recovered region is clearly labelled and placed in a literal `text` block.
These are **approximate text-layer excerpts, not reconstructed equations**:
stacked fractions, reading order, arrows and detached scripts can still be
damaged. Known fonts and baseline scripts are decoded, but prose cleanup and
context guesses are not applied inside these excerpts. Unicode scripts are
used where available; otherwise literal `<sub>`/`<sup>` notation is retained,
regardless of the prose `--scripts` mode. Image-only equations cannot be restored
this way. Compare important formulas with the PDF; this option is not LaTeX
conversion, OCR, or a completeness guarantee. Detection depends on the layout
converter providing formula-region metadata; misclassified regions may remain
undetected or be reported as formulas.

If layout extraction returns almost no text from a text-bearing page, its full
text layer is used as a plain-text fallback. Visible-text fallbacks are reported
separately from invisible OCR layers, since their formatting may have been lost.

## How it works

Three passes per PDF:

1. **Pre-pass** (`pdf_hints.py`) reads the PDF's glyphs directly with PyMuPDF:
   font size and baseline of every span (a smaller span below the baseline
   is a subscript, above it a superscript), the font each glyph comes from
   (Symbol and Advent fonts encode Greek letters and math symbols as
   unrelated characters), and where accent glyphs are drawn (an accent sits
   over the letter it belongs to, whatever order the text stream lists them
   in). From this it builds a list of small, anchored edits per page —
   "`CaSO` + `4` → `CaSO<sub>4</sub>`" — and a table of correctly accented words.
2. **Extraction** with [pymupdf4llm](https://pypi.org/project/pymupdf4llm/),
   page by page, which gets the structure right: headings, paragraphs,
   lists, tables, reading order across columns; running headers and
   footers are dropped.
3. **Post-pass** applies the pre-pass edits to each page's Markdown (each
   one searched for near where the previous one matched, so a fragment is
   fixed where it occurs), then `sciformat.py` normalises what's left:
   sub/superscripts to Unicode, degree signs, isotopes (`⁶Li`), `× 10ⁿ`,
   ligatures, µ → μ, spacing around scripts and punctuation, compound-word
   hyphens lost to line-end dehyphenation, and figure-internal text.

`python -m unittest -v` runs the formatting, CLI, extraction and equation tests;
GitHub Actions runs them on Windows and Linux for every push and pull request.
It also tests GUI export subprocesses, Unicode paths, overwrite protection and
cancellation. Native window tests run when a graphical desktop is available;
GUI tests are skipped if the optional Tkinter system package is absent.

Relative linked attachments use Zotero's **Linked Attachment Base Directory**,
not its storage folder. Set `zotero_linked_attachment_base_dir` in `config.ini`
(or `ZOTERO_LINKED_ATTACHMENT_BASE_DIR`) or pass `--linked-attachment-base-dir`.

Exports warn when unresolved replacement characters remain, including their count.
Unresolved control codes and private-use glyphs are made visible as `�` too,
instead of leaving invisible damage in the Markdown.
Heuristic symbol guesses are disabled by default; use `--guess-glyphs` to enable
them and check the result against the PDF. This also enables unanchored,
document-wide replacements inferred from math fonts; without it, a real `¼`
elsewhere in the text is preserved even if a math font uses that character for `=`.
Font and glyph-position based repairs remain enabled. Batch runs return exit
code 1 when extraction or attachment lookup fails; items without PDF attachments
are ordinary skips in batch runs.
An explicitly requested single Zotero item without a PDF returns exit code 1.
Title searches check every result page before deciding whether a match is unique.
Group-library exports use a `zotero://select/groups/<group ID>/items/<key>` link
instead of pointing to the personal library.

### Fonts without a Unicode mapping

About a third of the PDFs in a typical chemistry/engineering library are
typeset with *Advent* fonts (Elsevier, Springer, Taylor & Francis, Wiley):
math and symbol fonts embedded under hashed names such as `AdvP4C4E74`, with no
information on what their glyphs mean. Plain extraction then gives `mg=L`,
`pH ¼ 5.5`, `Fe3þ`, `22 �C`, `10 lm` for mg/L, pH = 5.5, Fe³⁺, 22 °C, 10 μm.
The character *codes* in these fonts change from paper to paper, so a fixed
lookup table doesn't work. `advent.py` decodes them from what does stay put:

- **TeX-derived fonts** (`AdvP4C4E74` = cmsy, `AdvP4C4E51` = cmmi,
  `AdvP4C4E59` = cmr, `AdvP4C4E46` = cmex, their MathTime cousins, and genuine
  `CMSY10`/`CMEX10`/... without a mapping): each glyph's name in the PDF's
  `/Differences` array (`C14`) or its code gives its position in the TeX font,
  and that position fixes the character (cmsy 14 is the degree ring).
- **Named glyphs**: `uniXXXX`, TeX delimiter names (`parenleftBig`), and
  Linotype Mathematical Pi names (`H9262` is μ, `H11005` is =). The older
  `AdvBMa1` font is decoded using its glyph names for charges, ranges and `=`;
  changing their byte positions does not change their meaning.
- **Pi fonts** (`AdvPi1`, `AdvPSMP13`, `AdvGreekM`, ...) whose glyph names say
  nothing (`m`): per-font tables, read off rendered glyphs from the papers
  in which each font occurs.

Accents drawn by these fonts are composed with the letter they sit on
(`Ro_zej` → Rożej, `Hrub�y` → Hrubý).

## Acknowledgments

Developed with assistance from [OpenAI Codex](https://openai.com/codex/),
including extraction improvements, scientific-formatting fixes, regression
tests, and documentation. AI-assisted output should be checked against the
source PDFs, especially for equations and ambiguous symbols.

## Limitations

- Display equations come through only as well as pymupdf4llm reads them —
  inline chemistry and units are handled, typeset integrals and fractions
  are not rebuilt. Some equations can be omitted entirely by the layout
  extraction. Omitted detected regions produce warnings; `--equations text`
  retains approximate excerpts where a text layer exists. A successful run is
  not proof that every formula was preserved; compare formula-heavy pages with
  the source PDF.
- A superscript stacked over a subscript (`SO₄²⁻`) is sometimes split onto a
  separate line by the extraction, and ends up detached (`SO₄ ... 2−`).
- With `--guess-glyphs`, unmapped glyphs the pre-pass cannot place are guessed
  from context, or left as `�` where there is no safe guess. Rare Pi fonts are
  not in the tables yet; their Greek letters stay Latin (`m` for μ).
