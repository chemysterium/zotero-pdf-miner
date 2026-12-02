"""Regression tests for export control flow, paths and scientific formatting."""

import contextlib
import io
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import extract
import sciformat
import zotero_pdf_miner as miner


def export_args(**overrides):
    values = dict(max_minutes=None, force=False, dry_run=False,
                  linked_attachment_base_dir=None, guess_glyphs=False, equations="warn",
                  scripts="unicode", keep_figure_text=False,
                  page_separators=False, no_front_matter=False)
    return SimpleNamespace(**(values | overrides))


class CliTests(unittest.TestCase):
    def test_writer_reports_formula_loss_recovery_and_plain_text_fallback(self):
        result = extract.Result(
            markdown="Scientific text\n", pages=3, edits_applied=0, edits_found=0,
            metadata={}, textless_pages=[], ocr_layer_pages=[],
            omitted_formulas=2, omitted_formula_pages=[2, 3], recovered_formulas=1,
            text_fallback_pages=[1],
        )
        with tempfile.TemporaryDirectory(prefix="zotero-miner-test-") as folder, \
                patch.object(extract, "pdf_to_markdown", return_value=result) as converter, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            miner.write_markdown(Path("sample.pdf"), Path(folder) / "sample.md", {},
                                 export_args(equations="text"))
            self.assertTrue((Path(folder) / "sample.md").is_file())
        self.assertEqual(converter.call_args.kwargs["equation_mode"], "text")
        self.assertIn("2 detected formula region(s) omitted on page(s) 2-3", output.getvalue())
        self.assertIn("1 formula region(s) retained", output.getvalue())
        self.assertIn("1 page(s) restored as plain text", output.getvalue())

    def run_cli(self, arguments):
        with patch.object(sys, "argv", ["zotero_pdf_miner.py", *arguments]), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            miner.main()
        return output.getvalue()

    def test_pdf_dry_run_never_calls_writer(self):
        with patch.object(Path, "is_file", return_value=True), \
                patch.object(Path, "exists", return_value=False), \
                patch.object(miner, "write_markdown") as writer:
            output = self.run_cli(["--pdf", "sample.pdf", "--dry-run"])
        writer.assert_not_called()
        self.assertIn("sample.md", output)

    def test_pdf_force_dry_run_never_overwrites(self):
        with patch.object(Path, "is_file", return_value=True), \
                patch.object(Path, "exists", return_value=True), \
                patch.object(miner, "write_markdown") as writer:
            self.run_cli(["--pdf", "sample.pdf", "--force", "--dry-run"])
        writer.assert_not_called()

    def test_single_pdf_failure_has_readable_exit(self):
        with patch.object(Path, "is_file", return_value=True), \
                patch.object(Path, "exists", return_value=False), \
                patch.object(miner, "write_markdown", side_effect=extract.ExtractionError("no text")):
            with self.assertRaisesRegex(SystemExit, "Failed to extract.*no text"):
                self.run_cli(["--pdf", "sample.pdf"])

    def test_batch_failure_returns_nonzero_exit(self):
        with patch.object(miner, "build_client"), \
                patch.object(miner, "get_all_papers", return_value=[{"key": "A"}, {"key": "B"}]), \
                patch.object(miner, "process_papers", return_value=1):
            with self.assertRaises(SystemExit) as raised:
                self.run_cli(["--local", "--all"])
        self.assertEqual(raised.exception.code, 1)


class LocalApiTests(unittest.TestCase):
    def probe(self, status, text=""):
        import httpx

        response = httpx.Response(status, text=text, request=httpx.Request("GET", miner.LOCAL_API))
        with patch("httpx.get", return_value=response):
            return miner.build_client(local=True)

    def test_running_zotero_with_disabled_local_api_exits_with_hint(self):
        with self.assertRaisesRegex(SystemExit, "(?s)local API is disabled.*Allow other applications"):
            self.probe(403, "Local API is not enabled")

    def test_other_http_errors_exit_readably(self):
        with self.assertRaisesRegex(SystemExit, "(?s)HTTP 404.*Zotero 7"):
            self.probe(404, "Not found")

    def test_enabled_local_api_builds_client(self):
        self.assertTrue(self.probe(200, "[]").local)

    def test_unreachable_zotero_exits_with_hint(self):
        import httpx

        with patch("httpx.get", side_effect=httpx.ConnectError("refused")), \
                self.assertRaisesRegex(SystemExit, "(?s)Cannot reach.*Start Zotero"):
            miner.build_client(local=True)


class ItemLookupTests(unittest.TestCase):
    def test_unknown_key_falls_back_to_a_title_search(self):
        from pyzotero.zotero_errors import ResourceNotFoundError

        zot = Mock()
        zot.item.side_effect = ResourceNotFoundError("404")
        zot.everything.return_value = []
        with self.assertRaisesRegex(SystemExit, "No Zotero items matched: 'ZZZZ9999'"):
            miner.resolve_item(zot, "ZZZZ9999")
        self.assertEqual(zot.items.call_args.kwargs["q"], "ZZZZ9999")

    def test_key_shaped_title_is_found_by_search(self):
        from pyzotero.zotero_errors import ResourceNotFoundError

        zot = Mock()
        zot.item.side_effect = ResourceNotFoundError("404")
        zot.everything.return_value = [
            {"key": "PAPER001", "data": {"itemType": "journalArticle", "title": "ABSTRACT"}}]
        self.assertEqual(miner.resolve_item(zot, "ABSTRACT")["key"], "PAPER001")

    def test_existing_key_is_used_directly(self):
        zot = Mock()
        zot.item.return_value = {"data": {"title": "Paper"}}
        self.assertEqual(miner.resolve_item(zot, "PAPER001"), {"title": "Paper", "key": "PAPER001"})
        zot.items.assert_not_called()


class RenamedTitleTests(unittest.TestCase):
    def run_batch(self, folder, **args):
        papers = [{"key": "PAPER001", "title": "New title"}]

        def writer(pdf, out_path, item, args):
            out_path.write_text("new", encoding="utf-8")

        with contextlib.redirect_stdout(io.StringIO()) as output, \
                patch.object(miner, "find_pdf_attachment", return_value={}), \
                patch.object(miner, "local_pdf_path", return_value=Path("paper.pdf")), \
                patch.object(miner, "write_markdown", side_effect=writer) as write:
            failures = miner.process_papers(Mock(), papers, folder, export_args(**args))
        return failures, write.call_count, output.getvalue()

    def test_file_under_an_old_title_is_not_extracted_again(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "Old title (PAPER001).md").write_text("old", encoding="utf-8")
            (folder / "Other paper (OTHER001).md").write_text("other", encoding="utf-8")
            failures, writes, output = self.run_batch(folder)
            self.assertEqual((failures, writes), (0, 0))
            self.assertIn("already extracted as 'Old title (PAPER001).md'", output)
            self.assertFalse((folder / "New title (PAPER001).md").exists())

    def test_force_replaces_the_old_title_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "Old title (PAPER001).md").write_text("old", encoding="utf-8")
            (folder / "Other paper (OTHER001).md").write_text("other", encoding="utf-8")
            failures, writes, output = self.run_batch(folder, force=True)
            self.assertEqual((failures, writes), (0, 1))
            self.assertEqual(sorted(p.name for p in folder.iterdir()),
                             ["New title (PAPER001).md", "Other paper (OTHER001).md"])
            self.assertIn("removed the old-title file Old title (PAPER001).md", output)

    def test_force_dry_run_keeps_the_old_title_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "Old title (PAPER001).md").write_text("old", encoding="utf-8")
            failures, writes, output = self.run_batch(folder, force=True, dry_run=True)
            self.assertEqual((failures, writes), (0, 0))
            self.assertTrue((folder / "Old title (PAPER001).md").exists())
            self.assertIn("would remove the old-title file", output)


def make_pdf(path, text="Scientific text", metadata=None):
    import pymupdf

    path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_textbox((60, 60, 520, 700), text + "\n" +
                            "This scientific article has enough text for extraction. " * 12,
                            fontsize=11)
        if metadata:
            document.set_metadata(metadata)
        document.save(path)
    return path


class AttachmentChoiceTests(unittest.TestCase):
    @staticmethod
    def zotero(children):
        zot = Mock()
        zot.everything.return_value = [
            {"key": key, "data": {"itemType": "attachment", "contentType": "application/pdf"} | data}
            for key, data in children
        ]
        return zot

    def test_stored_pdf_beats_linked_and_oldest_wins(self):
        zot = self.zotero([
            ("LINKED01", {"linkMode": "linked_file", "dateAdded": "2019-01-01T00:00:00Z"}),
            ("NEWER001", {"linkMode": "imported_file", "dateAdded": "2024-01-01T00:00:00Z"}),
            ("OLDER001", {"linkMode": "imported_url", "dateAdded": "2020-01-01T00:00:00Z"}),
        ])
        best = miner.find_pdf_attachment(zot, "PARENT01")
        self.assertEqual(best["key"], "OLDER001")
        self.assertEqual([a["key"] for a in best["_alternatives"]], ["NEWER001", "LINKED01"])

    def test_web_link_is_not_a_pdf_file(self):
        zot = self.zotero([("WEBLINK1", {"linkMode": "linked_url"})])
        with self.assertRaisesRegex(miner.ProcessingError, "only a web link"):
            miner.find_pdf_attachment(zot, "PARENT01")

    def test_unsynced_pdf_falls_back_to_another_attachment(self):
        attachment = {"key": "MISSING1", "_alternatives": [{"key": "PRESENT1"}]}

        def local(candidate, base):
            if candidate["key"] == "MISSING1":
                raise miner.ProcessingError("PDF is not on this computer")
            return Path("present.pdf")

        with tempfile.TemporaryDirectory() as temporary, \
                contextlib.redirect_stdout(io.StringIO()) as output, \
                patch.object(miner, "find_pdf_attachment", return_value=attachment), \
                patch.object(miner, "local_pdf_path", side_effect=local), \
                patch.object(miner, "write_markdown") as writer:
            failures = miner.process_papers(Mock(), [{"key": "PAPER001", "title": "T"}],
                                            Path(temporary), export_args())
        self.assertEqual(failures, 0)
        self.assertEqual(writer.call_args.args[0], Path("present.pdf"))
        self.assertIn("2 PDF attachments, using present.pdf", output.getvalue())


class StandaloneMetadataTests(unittest.TestCase):
    def test_publisher_metadata_fills_the_front_matter(self):
        item = miner.standalone_item(Path("x.pdf"), {
            "title": "  Lithium  isotope separation ", "author": "Jan Novák; Petr Svoboda",
        }, "10.1016/j.example.2019.01.001")
        self.assertEqual(item["title"], "Lithium isotope separation")
        self.assertEqual([c["name"] for c in item["creators"]], ["Jan Novák", "Petr Svoboda"])
        front = miner.front_matter(item, Path("x.pdf"), 1)
        self.assertIn('doi: "10.1016/j.example.2019.01.001"', front)
        self.assertNotIn("zotero_link", front)

    def test_file_and_tool_names_are_not_titles(self):
        for title in ("Microsoft Word - draft.docx", "paper.pdf", "j.watres.2019.01.001",
                      "PII: S0043-1354(19)30001-1", "Untitled", ""):
            with self.subTest(title=title):
                self.assertEqual(miner.standalone_item(Path("stem.pdf"), {"title": title})["title"],
                                 "stem")

    def test_author_lists(self):
        cases = {
            "Smith, J. and Jones, K.": ["Smith, J.", "Jones, K."],
            "Jan Novák, Petr Svoboda": ["Jan Novák", "Petr Svoboda"],
            "Smith, J.": ["Smith, J."],
            "Administrator": [],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(miner._metadata_authors(text), expected)

    def test_doi_from_document_info_or_marked_on_the_first_page(self):
        import pymupdf

        with tempfile.TemporaryDirectory() as temporary:
            marked = make_pdf(Path(temporary) / "marked.pdf",
                              "Cite as https://doi.org/10.1234/abc.5678.")
            unmarked = make_pdf(Path(temporary) / "unmarked.pdf", "See 10.9999/other.1 in ref 3.")
            with pymupdf.open(marked) as document:
                self.assertEqual(extract.find_doi(document, {}), "10.1234/abc.5678")
                self.assertEqual(extract.find_doi(document, {"subject": "J. Chem. doi:10.5555/x1"}),
                                 "10.5555/x1")
            with pymupdf.open(unmarked) as document:
                self.assertIsNone(extract.find_doi(document, {}))

    def test_standalone_pdf_export_uses_its_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            pdf = make_pdf(Path(temporary) / "file.pdf", "doi: 10.1234/real.1",
                           {"title": "A real paper title", "author": "Jan Novák"})
            with patch.object(sys, "argv", ["zotero_pdf_miner.py", "--pdf", str(pdf)]), \
                    contextlib.redirect_stdout(io.StringIO()):
                miner.main()
            text = (Path(temporary) / "file.md").read_text(encoding="utf-8")
        self.assertIn('title: "A real paper title"', text)
        self.assertIn('  - "Jan Novák"', text)
        self.assertIn('doi: "10.1234/real.1"', text)


class PdfBatchTests(unittest.TestCase):
    def run_cli(self, arguments):
        with patch.object(sys, "argv", ["zotero_pdf_miner.py", *arguments]), \
                contextlib.redirect_stdout(io.StringIO()) as output, \
                self.assertRaises(SystemExit) as stopped:
            miner.main()
        return stopped.exception.code, output.getvalue()

    def test_folder_export_keeps_subfolders_and_skips_existing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            make_pdf(root / "in" / "a.pdf")
            make_pdf(root / "in" / "sub" / "b.PDF")
            (root / "in" / "notes.txt").write_text("not a PDF", encoding="utf-8")
            out = root / "out"
            code, output = self.run_cli(["--pdf", str(root / "in"), "-o", str(out)])
            self.assertEqual((code, sorted(p.name for p in out.rglob("*.md"))), (0, ["a.md"]))
            self.assertIn("Found 1 PDF file(s).", output)
            code, output = self.run_cli(["--pdf", str(root / "in"), "--recursive", "-o", str(out)])
            self.assertEqual(code, 0)
            self.assertTrue((out / "sub" / "b.md").is_file())
            self.assertIn("1 extracted, 1 already there, 0 failed", output)

    def test_beside_each_pdf_by_default_and_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as temporary:
            first = make_pdf(Path(temporary) / "one" / "a.pdf")
            second = make_pdf(Path(temporary) / "two" / "b.pdf")
            code, output = self.run_cli(["--pdf", str(first), str(second), "--dry-run"])
            self.assertEqual(code, 0)
            self.assertIn("2 would extract", output)
            self.assertIn("Output: beside each PDF", output)
            self.assertFalse(list(Path(temporary).rglob("*.md")))

    def test_same_name_from_two_folders_cannot_overwrite_each_other(self):
        with tempfile.TemporaryDirectory() as temporary:
            first = make_pdf(Path(temporary) / "one" / "paper.pdf", "First paper")
            second = make_pdf(Path(temporary) / "two" / "paper.pdf", "Second paper")
            out = Path(temporary) / "out"
            code, output = self.run_cli(["--pdf", str(first), str(second), "-o", str(out)])
            self.assertEqual(code, 1)
            self.assertIn("already the output of", output)
            self.assertIn("First paper", (out / "paper.md").read_text(encoding="utf-8"))

    def test_empty_folder_and_bad_jobs_are_reported(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(sys, "argv", ["zotero_pdf_miner.py", "--pdf", temporary]), \
                    self.assertRaisesRegex(SystemExit, "No PDF files found"):
                miner.main()
        for jobs in ("0", "62"):
            with self.subTest(jobs=jobs), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as stopped:
                with patch.object(sys, "argv", ["zotero_pdf_miner.py", "--all", "--jobs", jobs]):
                    miner.main()
            self.assertEqual(stopped.exception.code, 2)

    def test_parallel_jobs_extract_in_worker_processes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in "abc":
                make_pdf(root / "in" / f"{name}.pdf", f"Paper {name} body")
            (root / "in" / "broken.pdf").write_text("not a PDF", encoding="utf-8")
            code, output = self.run_cli(["--pdf", str(root / "in"), "--jobs", "2",
                                         "-o", str(root / "out")])
            self.assertEqual(code, 1, output)
            self.assertIn("3 extracted, 0 already there, 1 failed", output)
            for name in "abc":
                self.assertIn(f"Paper {name} body",
                              (root / "out" / f"{name}.md").read_text(encoding="utf-8"))
            # Each paper's report stays in one piece under its own header.
            self.assertRegex(output, r"\] a\.pdf\n  wrote a\.md")


class ModelThreadTests(unittest.TestCase):
    """Each case extracts a PDF in a fresh interpreter: PyMuPDF 2.0 creates
    the layout-model sessions on import, 2.2 on the first extraction."""

    def sessions(self, threads=None):
        import json
        import os
        import subprocess

        env = {k: v for k, v in os.environ.items() if k != "ZOTERO_PDF_MINER_MODEL_THREADS"}
        env["PYTHONUTF8"] = "1"
        if threads is not None:
            env["ZOTERO_PDF_MINER_MODEL_THREADS"] = threads
        with tempfile.TemporaryDirectory() as temporary:
            pdf = make_pdf(Path(temporary) / "paper.pdf")
            script = ("import json, sys, extract, model_threads\n"
                      "from pathlib import Path\n"
                      "extract.pdf_to_markdown(Path(sys.argv[1]))\n"
                      "print(json.dumps(model_threads.sessions))")
            output = subprocess.run([sys.executable, "-c", script, str(pdf)],
                                    cwd=Path(miner.__file__).parent, env=env,
                                    capture_output=True, text=True, timeout=180)
        self.assertEqual(output.returncode, 0, output.stderr)
        return json.loads(output.stdout.strip().splitlines()[-1])

    def test_layout_model_sessions_use_one_thread_by_default(self):
        sessions = self.sessions()
        self.assertTrue(sessions, "no layout-model sessions were seen")
        self.assertEqual(set(sessions), {1})

    def test_thread_count_comes_from_the_environment(self):
        self.assertEqual(set(self.sessions(threads="3")), {3})
        self.assertEqual(self.sessions(threads="0"), [])  # onnxruntime's default

    def test_install_is_idempotent(self):
        import model_threads

        with patch.dict("os.environ", {"ZOTERO_PDF_MINER_MODEL_THREADS": "1"}):
            self.assertTrue(model_threads.install())
            first = __import__("onnxruntime").InferenceSession
            self.assertTrue(model_threads.install())
            self.assertIs(__import__("onnxruntime").InferenceSession, first)

    def test_cli_option_reaches_the_environment_of_workers(self):
        import os

        with patch.dict(os.environ), \
                patch.object(sys, "argv", ["zotero_pdf_miner.py", "--pdf", "missing.pdf",
                                           "--model-threads", "2"]):
            with self.assertRaises(SystemExit):
                miner.main()
            self.assertEqual(os.environ["ZOTERO_PDF_MINER_MODEL_THREADS"], "2")
        with contextlib.redirect_stderr(io.StringIO()), \
                patch.object(sys, "argv", ["zotero_pdf_miner.py", "--all", "--model-threads", "-1"]), \
                self.assertRaises(SystemExit) as stopped:
            miner.main()
        self.assertEqual(stopped.exception.code, 2)


class AttachmentPathTests(unittest.TestCase):
    def setUp(self):
        self.relative = {"linkMode": "linked_file", "path": "attachments:sub/paper.pdf"}

    def test_relative_link_uses_configured_base(self):
        with patch.object(miner, "ZOTERO_LINKED_ATTACHMENT_BASE_DIR", "configured"), \
                patch.object(miner, "ZOTERO_STORAGE_DIR", "unrelated/storage"), \
                patch.object(Path, "is_file", return_value=True):
            self.assertEqual(miner.local_pdf_path(self.relative), Path("configured/sub/paper.pdf"))

    def test_command_line_base_overrides_config(self):
        with patch.object(miner, "ZOTERO_LINKED_ATTACHMENT_BASE_DIR", "configured"), \
                patch.object(Path, "is_file", return_value=True):
            self.assertEqual(miner.local_pdf_path(self.relative, Path("override")),
                             Path("override/sub/paper.pdf"))

    def test_relative_link_without_base_fails_explicitly(self):
        with patch.object(miner, "ZOTERO_LINKED_ATTACHMENT_BASE_DIR", ""):
            with self.assertRaisesRegex(miner.ProcessingError, "Linked Attachment Base Directory"):
                miner.local_pdf_path(self.relative)

    def test_absolute_link_and_stored_pdf_paths(self):
        absolute = str(Path("paper.pdf").resolve())
        with patch.object(Path, "is_file", return_value=True), \
                patch.object(miner, "ZOTERO_STORAGE_DIR", "storage"):
            self.assertEqual(miner.local_pdf_path({"linkMode": "linked_file", "path": absolute}),
                             Path(absolute))
            self.assertEqual(miner.local_pdf_path({"key": "ABCD1234", "filename": "paper.pdf"}),
                             Path("storage/ABCD1234/paper.pdf"))


class PaginationTests(unittest.TestCase):
    def test_title_search_considers_later_pages_before_selecting(self):
        zot = Mock()
        first = {"key": "FIRST001", "data": {"itemType": "journalArticle", "title": "Same title"}}
        later = {"key": "SECOND02", "data": {"itemType": "journalArticle", "title": "Same title"}}
        zot.items.return_value = [first]
        zot.everything.return_value = [first, later]
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as raised:
            miner.resolve_item(zot, "Same title")
        self.assertEqual(raised.exception.code, 1)
        zot.everything.assert_called_once_with([first])

    def test_title_search_ignores_notes_and_annotations(self):
        zot = Mock()
        zot.everything.return_value = [
            {"key": "NOTE0001", "data": {"itemType": "note"}},
            {"key": "ANNOT001", "data": {"itemType": "annotation"}},
            {"key": "PAPER001", "data": {"itemType": "journalArticle", "title": "Title"}},
        ]
        self.assertEqual(miner.resolve_item(zot, "Title")["key"], "PAPER001")

    def test_pdf_found_on_later_attachment_page(self):
        zot = Mock()
        first_page = [{"data": {"itemType": "note"}}]
        pdf = {"key": "PDFKEY01", "data": {"itemType": "attachment",
                                            "contentType": "application/pdf"}}
        zot.children.return_value = first_page
        zot.everything.return_value = first_page + [pdf]
        self.assertEqual(miner.find_pdf_attachment(zot, "PARENT01")["key"], "PDFKEY01")
        zot.everything.assert_called_once_with(first_page)

    def test_all_subcollections_are_fetched_before_recursing(self):
        class PaginatedZotero:
            def collection_items_top(self, key, **kwargs):
                return ("items", key)

            def collections_sub(self, key, **kwargs):
                return ("collections", key)

            def everything(self, request):
                kind, key = request
                if kind == "collections":
                    return [{"key": "FIRST"}, {"key": "LATER"}] if key == "ROOT" else []
                return [{"key": key, "data": {"itemType": "journalArticle"}},
                        {"key": "SHARED", "data": {"itemType": "journalArticle"}}]

        papers = miner.get_collection_papers(PaginatedZotero(), "ROOT", recursive=True)
        self.assertEqual([paper["key"] for paper in papers], ["ROOT", "SHARED", "FIRST", "LATER"])


class BatchTests(unittest.TestCase):
    def test_one_paper_collection_without_pdf_is_still_a_skip(self):
        for single_item in (False, True):
            with self.subTest(single_item=single_item), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    patch.object(Path, "exists", return_value=False), \
                    patch.object(miner, "find_pdf_attachment",
                                 side_effect=miner.ProcessingError("no PDF")):
                failures = miner.process_papers(
                    Mock(), [{"key": "FIRST"}], Path("out"), export_args(),
                    missing_pdf_is_error=single_item,
                )
            self.assertEqual(failures, int(single_item))

    def run_batch(self, finder, writer):
        papers = [{"key": "FIRST", "title": "First"}, {"key": "SECOND", "title": "Second"}]
        with contextlib.redirect_stdout(io.StringIO()), \
                patch.object(Path, "exists", return_value=False), \
                patch.object(miner, "find_pdf_attachment", side_effect=finder), \
                patch.object(miner, "local_pdf_path", return_value=Path("paper.pdf")), \
                patch.object(miner, "write_markdown", side_effect=writer) as write:
            failures = miner.process_papers(Mock(), papers, Path("out"), export_args())
        return failures, write.call_count

    def test_attachment_api_failure_does_not_stop_batch(self):
        self.assertEqual(self.run_batch([RuntimeError("API failed"), {}], None), (1, 1))

    def test_extraction_failure_does_not_stop_batch(self):
        self.assertEqual(self.run_batch([{}, {}], [extract.ExtractionError("bad PDF"), None]), (1, 2))

    def test_missing_pdfs_are_normal_batch_skips(self):
        self.assertEqual(self.run_batch([miner.ProcessingError("no PDF"), {}], None), (0, 1))


class MetadataTests(unittest.TestCase):
    def test_personal_library_link(self):
        with patch.object(miner, "ZOTERO_LIBRARY_TYPE", "user"):
            metadata = miner.front_matter({"key": "PAPER001"}, Path("paper.pdf"), 2)
        self.assertIn("zotero://select/library/items/PAPER001", metadata)

    def test_group_library_link_uses_group_id(self):
        with patch.object(miner, "ZOTERO_LIBRARY_TYPE", "group"), \
                patch.object(miner, "ZOTERO_LIBRARY_ID", "12345"):
            metadata = miner.front_matter({"key": "PAPER001"}, Path("paper.pdf"), 2)
        self.assertIn("zotero://select/groups/12345/items/PAPER001", metadata)
        self.assertNotIn("select/library/", metadata)

    def test_standalone_pdf_has_no_zotero_link(self):
        self.assertNotIn("zotero_link:", miner.front_matter({"title": "Paper"}, Path("paper.pdf"), 2))

    def test_missing_group_id_does_not_make_a_misleading_personal_link(self):
        with patch.object(miner, "ZOTERO_LIBRARY_TYPE", "group"), \
                patch.object(miner, "ZOTERO_LIBRARY_ID", ""):
            self.assertIsNone(miner.zotero_select_link({"key": "PAPER001"}))


class FormattingPipelineTests(unittest.TestCase):
    def test_guessed_charge_obeys_html_script_mode(self):
        self.assertEqual(sciformat.postprocess("Cl<sup>\ufffd</sup>", scripts="html",
                                              guess_glyphs=True),
                         "Cl<sup>\u2212</sup>\n")

    def test_postprocess_defaults_preserve_unknown_glyphs(self):
        source = "Cl<sup>\ufffd</sup>"
        self.assertEqual(sciformat.postprocess(source), source + "\n")

    def test_generated_exponent_obeys_script_mode(self):
        source = "1.5 x 10\u22123 M"
        self.assertEqual(sciformat.postprocess(source, scripts="html"),
                         "1.5 \u00d7 10<sup>\u22123</sup> M\n")
        self.assertEqual(sciformat.postprocess(source), "1.5 \u00d7 10\u207b\u00b3 M\n")

    def test_html_isotope_and_footnote_spacing(self):
        self.assertEqual(sciformat.postprocess("<sup>6</sup> Li/<sup>7</sup> Li", scripts="html"),
                         "<sup>6</sup>Li/<sup>7</sup>Li\n")
        self.assertEqual(sciformat.postprocess("result.<sup>1</sup> In this", scripts="html"),
                         "result.<sup>1</sup> In this\n")

    def test_uncertain_symbols_can_be_preserved(self):
        source = "OH<sup>\ufffd</sup> and unknown \ufffd"
        self.assertEqual(sciformat.postprocess(source, guess_glyphs=False, fffd_guess="\u2212"),
                         source + "\n")
        guessed = sciformat.postprocess(source, guess_glyphs=True, fffd_guess="\u2212")
        self.assertNotIn("\ufffd", guessed)


class ExtractionTests(unittest.TestCase):
    def test_plain_page_fallback_distinguishes_visible_text_from_ocr(self):
        import pymupdf
        import pymupdf4llm
        import pdf_hints

        for render_mode in (0, 3):
            with self.subTest(render_mode=render_mode):
                document = pymupdf.open()
                page = document.new_page()
                page.insert_textbox((72, 72, 520, 600), "Scientific text " * 30,
                                    fontsize=11, render_mode=render_mode)
                chunks = [{"text": "", "page_boxes": [{"class": "formula", "pos": (0, 0)}]}]
                with patch.object(pymupdf, "open", return_value=document), \
                        patch.object(pymupdf4llm, "to_markdown", return_value=chunks), \
                        patch.object(pdf_hints, "collect_hints", return_value=pdf_hints.PdfHints()):
                    result = extract.pdf_to_markdown(Path("memory.pdf"), equation_mode="text")
                self.assertIn("Scientific text", result.markdown)
                self.assertEqual(result.ocr_layer_pages, [1] if render_mode == 3 else [])
                self.assertEqual(result.text_fallback_pages, [1] if render_mode == 0 else [])
                self.assertEqual(result.recovered_formulas, 0)  # No duplicated recovery.

    def test_invalid_equation_mode_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "equation_mode"):
            extract.pdf_to_markdown(Path("missing.pdf"), equation_mode="guess")

    def test_omitted_formulas_are_reported_and_recovery_is_explicit(self):
        import pymupdf
        import pymupdf4llm
        import pdf_hints
        import equations

        for mode in ("warn", "text"):
            with self.subTest(mode=mode):
                document = pymupdf.open()
                document.new_page()
                before = "Scientific text " * 20
                text = before + "\n\nAfter the equation."
                chunks = [{"text": text, "page_boxes": [{"class": "formula",
                           "pos": (len(before), len(before) + 2), "bbox": (0, 0, 100, 20)}]}]
                with patch.object(pymupdf, "open", return_value=document), \
                        patch.object(pymupdf4llm, "to_markdown", return_value=chunks), \
                        patch.object(pdf_hints, "collect_hints", return_value=pdf_hints.PdfHints()), \
                        patch.object(equations, "formula_text", return_value="x^2 = \u00bc + \x01"):
                    result = extract.pdf_to_markdown(Path("memory.pdf"), equation_mode=mode)
                if mode == "warn":
                    self.assertEqual(result.omitted_formulas, 1)
                    self.assertEqual(result.omitted_formula_pages, [1])
                    self.assertEqual(result.recovered_formulas, 0)
                else:
                    self.assertEqual(result.omitted_formulas, 0)
                    self.assertEqual(result.recovered_formulas, 1)
                    self.assertIn("x^2 = \u00bc + \ufffd", result.markdown)
                    self.assertIn("original layout is not reconstructed", result.markdown)
                    self.assertEqual(result.unresolved_glyphs, 1)
                    self.assertNotIn("ZOTEROPDFFORMULA", result.markdown)

    def test_unknown_control_and_private_glyphs_are_visible_and_counted(self):
        import pymupdf
        import pymupdf4llm
        import pdf_hints

        document = pymupdf.open()
        document.new_page()
        text = "Scientific text " * 20 + " bad \x01 \x7f \ue123 \U000f0001 \U00100001\n\tgood"
        with patch.object(pymupdf, "open", return_value=document), \
                patch.object(pymupdf4llm, "to_markdown", return_value=[{"text": text}]), \
                patch.object(pdf_hints, "collect_hints", return_value=pdf_hints.PdfHints()):
            result = extract.pdf_to_markdown(Path("memory.pdf"))
        self.assertEqual(result.unresolved_glyphs, 5)
        self.assertIn("\n\tgood", result.markdown)
        self.assertNotIn("\x01", result.markdown)
        self.assertNotIn("\ue123", result.markdown)

    def test_font_fallback_does_not_replace_real_fraction_by_default(self):
        import pymupdf
        import pymupdf4llm
        import pdf_hints

        document = pymupdf.open()
        document.new_page()
        text = "Scientific text " * 20 + " pH \u00bc 7; a real fraction \u00bc."
        hints = pdf_hints.PdfHints(
            glyph_edits={0: [pdf_hints.Edit("pH ", "\u00bc", " 7", "=")]},
            residual={"\u00bc": Counter({"=": 1})},
        )
        with patch.object(pymupdf, "open", return_value=document), \
                patch.object(pymupdf4llm, "to_markdown",
                             return_value=[{"metadata": {"page_number": 1}, "text": text}]), \
                patch.object(pdf_hints, "collect_hints", return_value=hints):
            result = extract.pdf_to_markdown(Path("memory.pdf"))
        self.assertIn("pH = 7", result.markdown)
        self.assertIn("a real fraction \u00bc", result.markdown)

    def test_real_pdf_cli_export_and_nonwriting_dry_run(self):
        import pymupdf

        with tempfile.TemporaryDirectory(prefix="zotero-miner-test-") as folder:
            root = Path(folder)
            pdf = root / "paper.pdf"
            out = root / "export"
            with pymupdf.open() as document:
                for number in (1, 2):
                    page = document.new_page()
                    page.insert_text((72, 72), f"Scientific article page {number}", fontsize=16)
                    page.insert_textbox(
                        (72, 110, 520, 500),
                        "Results and discussion. The concentration was measured under "
                        "controlled laboratory conditions. " * 12,
                        fontsize=11,
                    )
                document.save(pdf)

            cli = CliTests()
            output = cli.run_cli(["--pdf", str(pdf), "-o", str(out), "--dry-run"])
            self.assertIn("Would extract", output)
            self.assertFalse(out.exists())

            for scripts in ("unicode", "html"):
                with self.subTest(scripts=scripts):
                    cli.run_cli(["--pdf", str(pdf), "-o", str(out), "--force",
                                 "--scripts", scripts, "--page-separators"])
                    markdown = (out / "paper.md").read_text(encoding="utf-8")
                    self.assertIn("pages: 2", markdown)
                    self.assertIn("Results and discussion.", markdown)
                    self.assertIn("<!-- page 1 -->", markdown)
                    self.assertIn("<!-- page 2 -->", markdown)
                    self.assertFalse((out / "paper.md.part").exists())

    def test_extraction_defaults_preserve_and_count_unknown_glyphs(self):
        import pymupdf
        import pymupdf4llm
        import pdf_hints

        def extract_text(guess):
            document = pymupdf.open()
            document.new_page()
            text = "Scientific text " * 20 + " OH<sup>\ufffd</sup>"
            chunks = [{"metadata": {"page_number": 1}, "text": text}]
            with patch.object(pymupdf, "open", return_value=document), \
                    patch.object(pymupdf4llm, "to_markdown", return_value=chunks), \
                    patch.object(pdf_hints, "collect_hints", return_value=pdf_hints.PdfHints()):
                return extract.pdf_to_markdown(Path("memory.pdf"), guess_glyphs=guess)

        conservative = extract_text(False)
        guessed = extract_text(True)
        self.assertEqual(conservative.unresolved_glyphs, 1)
        self.assertIn("\ufffd", conservative.markdown)
        self.assertEqual(guessed.unresolved_glyphs, 0)


if __name__ == "__main__":
    unittest.main()
