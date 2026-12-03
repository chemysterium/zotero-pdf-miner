"""Headless integration tests for GUI exports through the real CLI."""

import contextlib
import io
import os
import queue
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from zotero_pdf_miner_gui import ExportJob, ExportOptions, MinerApp
except ModuleNotFoundError as exc:
    if exc.name not in ("tkinter", "_tkinter"):
        raise
    raise unittest.SkipTest("GUI tests require the optional Tkinter system package") from exc


def wait_for_job(job, timeout=30):
    deadline = time.monotonic() + timeout
    lines = []
    while time.monotonic() < deadline:
        try:
            kind, value = job.events.get(timeout=0.1)
        except queue.Empty:
            continue
        if kind == "done":
            return value, "".join(lines)
        lines.append(value)
    job.stop()
    raise AssertionError("Export subprocess did not finish in time")


class ExportOptionsTests(unittest.TestCase):
    def test_zotero_modes_route_to_the_existing_cli(self):
        cases = [
            ("collection", "My collection", ["--collection=My collection", "--recursive"]),
            ("item", "Ångström naïve title", ["--", "Ångström naïve title"]),
            ("library", "", ["--all"]),
        ]
        for mode, query, expected in cases:
            with self.subTest(mode=mode):
                command = ExportOptions(mode=mode, query=query, recursive=True).command()
                for value in expected:
                    self.assertIn(value, command)
                self.assertIn("--local", command)
                self.assertEqual("--recursive" in command, mode == "collection")

    def test_item_starting_with_dash_stays_a_positional_search(self):
        command = ExportOptions(mode="item", query="--all").command()
        self.assertEqual(command[-2:], ["--", "--all"])

    def test_collection_starting_with_dash_reaches_cli_resolver(self):
        import zotero_pdf_miner as miner

        command = ExportOptions(mode="collection", query="--research", recursive=True).command()
        collection = {"key": "COLLECT1", "data": {"name": "--research"}}
        with patch.object(sys, "argv", command[2:]), \
                patch.object(miner, "build_client") as client, \
                patch.object(miner, "resolve_collection", return_value=collection) as resolver, \
                patch.object(miner, "get_collection_papers", return_value=[]) as papers, \
                patch.object(miner, "process_papers", return_value=0), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as stopped:
                miner.main()
        self.assertEqual(stopped.exception.code, 0)
        resolver.assert_called_once_with(client.return_value, "--research")
        papers.assert_called_once_with(client.return_value, "COLLECT1", True)

    def test_required_sources_and_web_credentials_fail_before_spawning(self):
        cases = [ExportOptions(), ExportOptions(mode="collection"), ExportOptions(mode="item"),
                 ExportOptions(mode="library", local=False), ExportOptions(mode="unknown")]
        for options in cases:
            with self.subTest(options=options), patch("subprocess.Popen") as popen:
                with self.assertRaises(ValueError):
                    ExportJob(options)
                popen.assert_not_called()

    def test_time_limit_is_positive_finite_and_accepts_decimal_comma(self):
        for value in ("0", "-1", "nan", "inf", "not a number"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ExportOptions(mode="library", max_minutes=value).command()
        command = ExportOptions(mode="library", max_minutes="1,5").command()
        self.assertEqual(command[command.index("--max-minutes") + 1], "1.5")

    def test_pdf_folder_mode_and_parallel_jobs(self):
        with tempfile.TemporaryDirectory(prefix="miner-folder-") as temporary:
            command = ExportOptions(mode="pdf_folder", query=temporary, recursive=True,
                                    jobs="3", local=False).command()
            self.assertEqual(command[command.index("--pdf") + 1], str(Path(temporary).resolve()))
            self.assertIn("--recursive", command)
            self.assertEqual(command[command.index("--jobs") + 1], "3")
            self.assertNotIn("--local", command)  # no Zotero connection needed
            self.assertEqual(ExportOptions(mode="pdf_folder", query=temporary).output_folder(),
                             Path(temporary).resolve())
            with self.assertRaises(ValueError):
                ExportOptions(mode="pdf_folder", query=str(Path(temporary) / "missing")).command()
        self.assertNotIn("--jobs", ExportOptions(mode="library", jobs="1").command())
        for value in ("0", "62", "1.5", "many"):
            with self.subTest(jobs=value), self.assertRaises(ValueError):
                ExportOptions(mode="library", jobs=value).command()

    def test_web_key_only_goes_into_child_environment(self):
        options = ExportOptions(mode="library", local=False, library_id="123", api_key="test-secret",
                                library_type="group", storage_dir="local storage")
        with patch.dict(os.environ, {"ZOTERO_API_KEY": "inherited-key"}):
            command = options.command()
            environment = options.environment()
            self.assertEqual(os.environ["ZOTERO_API_KEY"], "inherited-key")
        self.assertNotIn("test-secret", command)
        self.assertNotIn("--local", command)
        self.assertEqual(environment["ZOTERO_API_KEY"], "test-secret")
        self.assertEqual(environment["ZOTERO_LIBRARY_TYPE"], "group")
        self.assertEqual(environment["ZOTERO_STORAGE_DIR"], "local storage")


class ExportJobTests(unittest.TestCase):
    def test_unicode_paths_dry_run_export_and_overwrite_protection(self):
        import pymupdf

        with tempfile.TemporaryDirectory(prefix="miner-gui-") as temporary:
            folder = Path(temporary)
            source = folder / "Ångström paper with spaces.pdf"
            with pymupdf.open() as document:
                page = document.new_page()
                page.insert_textbox(
                    pymupdf.Rect(60, 60, 520, 650),
                    "GUI integration sample\n" +
                    "This scientific article contains enough text to exercise the real PDF extraction pipeline. " * 10,
                    fontsize=11,
                )
                document.save(source)
            original = source.read_bytes()
            destination = folder / "Output folder – naïve"
            options = ExportOptions(query=str(source), output_dir=str(destination), dry_run=True)
            code, log = wait_for_job(ExportJob(options))
            self.assertEqual(code, 0, log)
            self.assertIn(source.name, log)
            self.assertFalse(destination.exists())
            options.dry_run = False
            code, log = wait_for_job(ExportJob(options))
            self.assertEqual(code, 0, log)
            markdown = destination / (source.stem + ".md")
            self.assertIn("GUI integration sample", markdown.read_text(encoding="utf-8"))
            self.assertEqual(source.read_bytes(), original)
            markdown.write_text("Existing export must survive", encoding="utf-8")
            code, log = wait_for_job(ExportJob(options))
            self.assertNotEqual(code, 0)
            self.assertIn("exists", log)
            self.assertEqual(markdown.read_text(encoding="utf-8"), "Existing export must survive")
            options.force = True
            code, log = wait_for_job(ExportJob(options))
            self.assertEqual(code, 0, log)
            self.assertIn("GUI integration sample", markdown.read_text(encoding="utf-8"))

    def test_failed_pdf_returns_cli_error_and_no_export(self):
        with tempfile.TemporaryDirectory(prefix="miner-gui-") as temporary:
            source = Path(temporary) / "broken.pdf"
            source.write_text("This is not a PDF", encoding="utf-8")
            code, log = wait_for_job(ExportJob(ExportOptions(query=str(source))))
            self.assertNotEqual(code, 0)
            self.assertIn("Failed to extract", log)
            self.assertFalse(source.with_suffix(".md").exists())

    def test_stop_reaps_child_and_retains_live_unicode_output(self):
        import sys

        command = [sys.executable, "-u", "-c",
                   "import time; print('Live progress – Ångström', flush=True); time.sleep(60)"]
        with patch.object(ExportOptions, "command", return_value=command):
            job = ExportJob(ExportOptions())
        try:
            kind, value = job.events.get(timeout=10)
            self.assertEqual(kind, "log")
            self.assertIn("Live progress – Ångström", value)
            job.stop()
            code, _ = wait_for_job(job, timeout=10)
            self.assertTrue(job.cancelled)
            self.assertIsNotNone(job.process.poll())
            self.assertNotEqual(code, 0)
        finally:
            job.stop()

    def test_stop_also_ends_worker_processes(self):
        with tempfile.TemporaryDirectory(prefix="miner-tree-") as temporary:
            beat = Path(temporary) / "beat"
            worker = ("import pathlib, sys, time\n"
                      "while True:\n"
                      "    pathlib.Path(sys.argv[1]).write_text(str(time.time()))\n"
                      "    time.sleep(0.05)\n")
            parent = ("import subprocess, sys, time\n"
                      f"subprocess.Popen([sys.executable, '-c', {worker!r}, sys.argv[1]])\n"
                      "print('workers started', flush=True)\n"
                      "time.sleep(60)\n")
            command = [sys.executable, "-u", "-c", parent, str(beat)]
            with patch.object(ExportOptions, "command", return_value=command):
                job = ExportJob(ExportOptions())
            try:
                deadline = time.monotonic() + 10
                while not beat.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(beat.exists(), "worker did not start")
                job.stop()
                wait_for_job(job, timeout=10)
                time.sleep(0.5)  # let a surviving worker write again
                before = beat.read_text()
                time.sleep(0.5)
                self.assertEqual(beat.read_text(), before, "a worker survived Stop")
            finally:
                job.stop()


@unittest.skipUnless(sys.platform == "win32" or os.environ.get("DISPLAY"), "requires a graphical desktop")
class WindowTests(unittest.TestCase):
    def setUp(self):
        self.app = MinerApp()
        self.app.withdraw()
        self.errors = []
        self.dialogs = patch("zotero_pdf_miner_gui.messagebox.showerror",
                             side_effect=lambda *args, **kwargs: self.errors.append(args))
        self.dialogs.start()

    def tearDown(self):
        if self.app.busy:
            self.app.job.stop()
            self.app.job.process.wait(timeout=5)
        self.app.destroy()
        self.dialogs.stop()

    def settle(self):
        deadline = time.monotonic() + 30
        while self.app.busy and time.monotonic() < deadline:
            self.app.update()
            time.sleep(0.02)
        self.app.update()
        self.assertFalse(self.app.busy)
        self.assertFalse(self.errors, self.errors)

    def test_modes_preserve_queries_and_disable_inapplicable_controls(self):
        self.app.query_var.set("paper.pdf")
        self.app.mode_var.set("Zotero collection")
        self.app._refresh_source()
        self.app.query_var.set("My collection")
        self.assertFalse(self.app.recursive_check.instate(["disabled"]))
        self.assertTrue(self.app.pdf_button.instate(["disabled"]))
        self.app.mode_var.set("PDF file")
        self.app._refresh_source()
        self.assertEqual(self.app.query_var.get(), "paper.pdf")
        self.assertTrue(self.app.recursive_check.instate(["disabled"]))
        self.app.mode_var.set("Zotero collection")
        self.app._refresh_source()
        self.assertEqual(self.app.query_var.get(), "My collection")
        self.app.mode_var.set("Whole Zotero library")
        self.app._refresh_source()
        self.assertTrue(self.app.query_entry.instate(["disabled"]))

    def test_pdf_folder_mode_switches_browse_button_and_subfolder_option(self):
        self.app.mode_var.set("PDF folder")
        self.app._refresh_source()
        self.assertFalse(self.app.pdf_button.instate(["disabled"]))
        self.assertEqual(self.app.pdf_button.cget("text"), "Choose folder…")
        self.assertFalse(self.app.recursive_check.instate(["disabled"]))
        self.assertEqual(self.app.recursive_check.cget("text"), "Include subfolders")
        self.assertTrue(self.app.connection_combo.instate(["disabled"]))

    def test_open_folder_follows_the_folder_the_cli_reports(self):
        with tempfile.TemporaryDirectory(prefix="miner-output-") as temporary:
            collection = Path(temporary) / "My collection"
            collection.mkdir()
            command = [sys.executable, "-u", "-c",
                       f"print('Done. 0 extracted. Output: ' + {str(collection)!r})"]
            options = ExportOptions(mode="library", output_dir=temporary)
            with patch.object(ExportOptions, "command", return_value=command), \
                    patch.object(self.app, "_export_options", return_value=options):
                self.app.start_button.invoke()
            self.settle()
            self.assertEqual(self.app.last_output, collection)
            self.assertFalse(self.app.open_button.instate(["disabled"]))

    def test_parallel_jobs_default_reaches_the_command(self):
        from zotero_pdf_miner_gui import DEFAULT_JOBS

        self.assertEqual(self.app.jobs_var.get(), str(DEFAULT_JOBS))
        self.app.mode_var.set("Whole Zotero library")
        self.app._refresh_source()
        command = self.app._export_options().command()
        if DEFAULT_JOBS > 1:
            self.assertEqual(command[command.index("--jobs") + 1], str(DEFAULT_JOBS))
        else:
            self.assertNotIn("--jobs", command)

    def test_validation_is_visible_without_starting_a_job(self):
        self.app.start_button.invoke()
        self.assertFalse(self.app.busy)
        self.assertIsNone(self.app.job)
        self.assertEqual(len(self.errors), 1)
        self.assertIn("PDF", self.errors[0][1])

    def test_native_window_runs_dry_run_and_reports_extraction_error(self):
        with tempfile.TemporaryDirectory(prefix="miner-window-") as temporary:
            source = Path(temporary) / "Broken ångström document.pdf"
            source.write_text("not a PDF", encoding="utf-8")
            self.app.query_var.set(str(source))
            self.app.dry_var.set(True)
            self.app.start_button.invoke()
            self.assertTrue(self.app.busy)
            self.assertTrue(self.app.start_button.instate(["disabled"]))
            self.settle()
            self.assertIn("Nothing was written", self.app.status_var.get())
            self.assertFalse(source.with_suffix(".md").exists())
            self.app.dry_var.set(False)
            self.app.start_button.invoke()
            self.settle()
            self.assertIn("failed", self.app.status_var.get())
            self.assertIn("Failed to extract", self.app.log.get("1.0", "end"))
            self.assertFalse(self.app.start_button.instate(["disabled"]))

    def test_stop_button_ends_child_and_restores_controls(self):
        command = [sys.executable, "-u", "-c", "import time; print('started'); time.sleep(60)"]
        options = ExportOptions(mode="library")
        with patch.object(ExportOptions, "command", return_value=command), \
                patch.object(self.app, "_export_options", return_value=options):
            self.app.start_button.invoke()
        self.assertTrue(self.app.busy)
        self.app.stop_button.invoke()
        self.settle()
        self.assertIn("Stopped", self.app.status_var.get())
        self.assertIsNotNone(self.app.job.process.poll())
        self.assertFalse(self.app.start_button.instate(["disabled"]))


if __name__ == "__main__":
    unittest.main()
