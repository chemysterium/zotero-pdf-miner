"""Small Tk desktop interface for the existing miner CLI (Windows and Linux)."""

from __future__ import annotations

import configparser
import math
import os
import queue
import re
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk


ROOT = Path(__file__).resolve().parent
MODES = {
    "PDF file": "pdf",
    "PDF folder": "pdf_folder",
    "Zotero collection": "collection",
    "Zotero item": "item",
    "Whole Zotero library": "library",
}
PDF_MODES = ("pdf", "pdf_folder")
CONNECTIONS = ("Running Zotero (local API)", "Zotero web API")
MAX_JOBS = 61  # the CLI's limit (ProcessPoolExecutor on Windows)
# Measured on a 32-paper sample: 4 jobs (one model thread each) were 3.5x
# faster than one, at about 0.45 GB of memory per job; more gained little.
DEFAULT_JOBS = max(1, min(4, (os.cpu_count() or 1) // 2))
# The CLI's closing line names the folder it really wrote to.
_OUTPUT_LINE = re.compile(r"^Done\..*\bOutput: (.+?)\s*$")


def read_settings() -> dict[str, str]:
    """Use the same config.ini and environment precedence as the CLI."""
    config = configparser.ConfigParser()
    config.read(ROOT / "config.ini", encoding="utf-8")
    defaults = {
        "zotero_library_id": "",
        "zotero_library_type": "user",
        "zotero_api_key": "",
        "zotero_storage_dir": str(Path.home() / "Zotero" / "storage"),
        "zotero_linked_attachment_base_dir": "",
        "output_dir": "markdown",
    }
    return {
        key: os.environ.get(key.upper()) or config.get(
            "output" if key == "output_dir" else "zotero", key, fallback=value
        )
        for key, value in defaults.items()
    }


def python_executable() -> str:
    """Use the console interpreter for redirected output when launched by pythonw."""
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        console = executable.with_name("python.exe")
        if console.is_file():
            return str(console)
    return str(executable)


@dataclass
class ExportOptions:
    mode: str = "pdf"
    query: str = ""
    output_dir: str = ""
    local: bool = True
    recursive: bool = False
    force: bool = False
    dry_run: bool = False
    scripts: str = "unicode"
    equations: str = "warn"
    keep_figure_text: bool = False
    page_separators: bool = False
    front_matter: bool = True
    guess_glyphs: bool = False
    max_minutes: str = ""
    jobs: str = "1"
    storage_dir: str = ""
    linked_base_dir: str = ""
    library_id: str = ""
    library_type: str = "user"
    api_key: str = ""

    def command(self) -> list[str]:
        command = [python_executable(), "-u", str(ROOT / "zotero_pdf_miner.py")]
        query = self.query.strip()
        if self.mode == "pdf":
            if not query or not Path(query).expanduser().is_file():
                raise ValueError("Choose an existing PDF file.")
            command += ["--pdf", str(Path(query).expanduser().resolve())]
        elif self.mode == "pdf_folder":
            if not query or not Path(query).expanduser().is_dir():
                raise ValueError("Choose an existing folder with PDF files.")
            command += ["--pdf", str(Path(query).expanduser().resolve())]
            if self.recursive:
                command.append("--recursive")
        elif self.mode == "collection":
            if not query:
                raise ValueError("Enter the name or key of a Zotero collection.")
            command.append(f"--collection={query}")
            if self.recursive:
                command.append("--recursive")
        elif self.mode == "item":
            if not query:
                raise ValueError("Enter an item key or part of a paper title.")
        elif self.mode == "library":
            command.append("--all")
        else:
            raise ValueError("Choose what to convert.")

        if self.mode not in PDF_MODES:
            if self.library_type not in ("user", "group"):
                raise ValueError("The library type must be user or group.")
            if not self.local and not (self.library_id.strip() and self.api_key.strip()):
                raise ValueError("For the web API, fill in the library ID and API key on the Settings tab.")
            if self.local:
                command.append("--local")
            if self.linked_base_dir.strip():
                command += ["--linked-attachment-base-dir", str(Path(self.linked_base_dir.strip()).expanduser())]

        if self.output_dir.strip():
            output = Path(self.output_dir.strip()).expanduser().resolve()
            if output.exists() and not output.is_dir():
                raise ValueError("The output must be a folder, not a file.")
            command += ["--output-dir", str(output)]
        if self.max_minutes.strip():
            try:
                minutes = float(self.max_minutes.strip().replace(",", "."))
            except ValueError:
                raise ValueError("The time limit must be a positive number of minutes.") from None
            if not math.isfinite(minutes) or minutes <= 0:
                raise ValueError("The time limit must be a positive, finite number of minutes.")
            if self.mode != "pdf":
                command += ["--max-minutes", str(minutes)]
        try:
            jobs = int(self.jobs.strip() or "1")
        except ValueError:
            raise ValueError(f"Parallel jobs must be a whole number from 1 to {MAX_JOBS}.") from None
        if not 1 <= jobs <= MAX_JOBS:
            raise ValueError(f"Parallel jobs must be a whole number from 1 to {MAX_JOBS}.")
        if jobs > 1 and self.mode != "pdf":
            command += ["--jobs", str(jobs)]
        if self.scripts not in ("unicode", "html") or self.equations not in ("warn", "text"):
            raise ValueError("Invalid scripts or equations setting.")
        command += ["--scripts", self.scripts, "--equations", self.equations]
        for enabled, flag in (
            (self.force, "--force"), (self.dry_run, "--dry-run"),
            (self.keep_figure_text, "--keep-figure-text"),
            (self.page_separators, "--page-separators"),
            (not self.front_matter, "--no-front-matter"),
            (self.guess_glyphs, "--guess-glyphs"),
        ):
            if enabled:
                command.append(flag)
        # A title beginning with '-' is still a positional search, never a CLI flag.
        if self.mode == "item":
            command += ["--", query]
        return command

    def environment(self) -> dict[str, str]:
        environment = os.environ.copy()
        environment.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        if self.mode not in PDF_MODES:
            for key, value in (
                ("ZOTERO_LIBRARY_ID", self.library_id),
                ("ZOTERO_LIBRARY_TYPE", self.library_type),
                ("ZOTERO_API_KEY", self.api_key),
                ("ZOTERO_STORAGE_DIR", self.storage_dir),
            ):
                if value.strip():
                    environment[key] = value.strip()
        return environment

    def output_folder(self, default: str = "markdown") -> Path:
        if self.output_dir.strip():
            return Path(self.output_dir.strip()).expanduser().resolve()
        if self.mode == "pdf":
            return Path(self.query.strip()).expanduser().resolve().parent
        if self.mode == "pdf_folder":
            return Path(self.query.strip()).expanduser().resolve()
        path = Path(default).expanduser()
        return path if path.is_absolute() else ROOT / path


class ExportJob:
    """Run the real CLI in isolation; only the GUI thread touches Tk widgets."""

    def __init__(self, options: ExportOptions):
        self.events: queue.Queue = queue.Queue()
        self.cancelled = False
        self.process = subprocess.Popen(
            options.command(), cwd=ROOT, env=options.environment(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            # Its own process group, so Stop also reaches --jobs workers.
            start_new_session=sys.platform != "win32",
        )
        threading.Thread(target=self._read_output, daemon=True).start()

    def _read_output(self):
        try:
            with self.process.stdout as stream:
                for line in stream:
                    self.events.put(("log", line))
        finally:
            self.events.put(("done", self.process.wait()))

    def stop(self):
        if self.process.poll() is None:
            self.cancelled = True
            try:
                self._signal_tree(force=False)
            except OSError:
                if self.process.poll() is None:
                    raise
            timer = threading.Timer(2, self._kill_if_running)
            timer.daemon = True
            timer.start()

    def _signal_tree(self, force: bool):
        """End the CLI and the worker processes it started for --jobs."""
        if sys.platform == "win32":
            # Terminating only the parent would leave its workers running.
            try:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(self.process.pid)],
                    capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except (OSError, subprocess.SubprocessError):
                pass
            if self.process.poll() is None:
                self.process.kill() if force else self.process.terminate()
        else:
            try:
                os.killpg(self.process.pid, signal.SIGKILL if force else signal.SIGTERM)
            except ProcessLookupError:
                pass
            except OSError:
                self.process.kill() if force else self.process.terminate()

    def _kill_if_running(self):
        if self.process.poll() is None:
            try:
                self._signal_tree(force=True)
            except OSError:
                if self.process.poll() is None:
                    raise


class MinerApp(tk.Tk):
    def __init__(self):
        settings = read_settings()
        super().__init__()
        self.title("Zotero PDF Miner")
        # Pixel sizes are designed at 96 DPI; fonts follow the system scale.
        self.scale = max(1.0, self.winfo_fpixels("1i") / 96)
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        width, height = min(self.px(980), screen_w - 40), min(self.px(800), screen_h - 80)
        self.geometry(f"{width}x{height}")
        self.minsize(min(self.px(820), width), min(self.px(640), height))
        self.configure(background="#f3f5f8")
        self.job: ExportJob | None = None
        self.busy = False
        self.close_when_done = False
        self.last_output: Path | None = None
        self.reported_output: Path | None = None
        self.default_output = settings["output_dir"]
        self.controls: list[tuple[ttk.Widget, str]] = []
        self.source_values = {mode: "" for mode in MODES.values()}
        self.previous_mode = "pdf"
        self.mode_var = tk.StringVar(value="PDF file")
        self.query_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.connection_var = tk.StringVar(value=CONNECTIONS[0])
        self.recursive_var = tk.BooleanVar()
        self.force_var = tk.BooleanVar()
        self.dry_var = tk.BooleanVar()
        self.scripts_var = tk.StringVar(value="unicode")
        self.equations_var = tk.StringVar(value="warn")
        self.figure_var = tk.BooleanVar()
        self.pages_var = tk.BooleanVar()
        self.front_var = tk.BooleanVar(value=True)
        self.guess_var = tk.BooleanVar()
        self.minutes_var = tk.StringVar()
        self.jobs_var = tk.StringVar(value=str(DEFAULT_JOBS))
        self.storage_var = tk.StringVar(value=settings["zotero_storage_dir"])
        self.linked_var = tk.StringVar(value=settings["zotero_linked_attachment_base_dir"])
        self.library_var = tk.StringVar(value=settings["zotero_library_id"])
        self.library_type_var = tk.StringVar(value=settings["zotero_library_type"])
        self.key_var = tk.StringVar(value=settings["zotero_api_key"])
        self.status_var = tk.StringVar(value="Ready. Choose a source and start the conversion.")
        self.hint_var = tk.StringVar()
        self._build()
        self._refresh_source()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.poll_timer = self.after(80, self._poll)

    def px(self, value: int) -> int:
        """A 96-DPI pixel size at the screen's scale."""
        return round(value * self.scale)

    def _control(self, widget, state="normal"):
        self.controls.append((widget, state))
        return widget

    def _build(self):
        family = font.nametofont("TkDefaultFont").actual("family")
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=(family, 10))
        style.configure("TFrame", background="#f3f5f8")
        style.configure("TLabel", background="#f3f5f8", foreground="#1c2940")
        style.configure("TCheckbutton", background="#f3f5f8")
        style.configure("Title.TLabel", font=(family, 22, "bold"))
        style.configure("Section.TLabel", font=(family, 11, "bold"))
        style.configure("TButton", padding=(12, 7))
        style.configure("Primary.TButton", background="#1765ca", foreground="white")
        style.map("Primary.TButton", background=[("disabled", "#a9bad1"), ("active", "#104e9f")])
        outer = ttk.Frame(self, padding=20)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Zotero PDF Miner", style="Title.TLabel").pack(anchor="w")
        ttk.Label(outer, text="Scientific papers from PDF to Markdown", padding=(0, 4, 0, 14)).pack(anchor="w")

        self.tabs = ttk.Notebook(outer)
        self.tabs.pack(fill="x")
        convert = ttk.Frame(self.tabs, padding=16)
        settings = ttk.Frame(self.tabs, padding=16)
        formatting = ttk.Frame(self.tabs, padding=16)
        self.tabs.add(convert, text="  Convert  ")
        self.tabs.add(settings, text="  Settings  ")
        self.tabs.add(formatting, text="  Formatting  ")
        convert.columnconfigure(1, weight=1)
        ttk.Label(convert, text="Source", style="Section.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 14))
        source = self._control(ttk.Combobox(convert, textvariable=self.mode_var, values=list(MODES), state="readonly"), "readonly")
        source.grid(row=0, column=1, columnspan=2, sticky="ew", pady=(0, 10))
        source.bind("<<ComboboxSelected>>", self._refresh_source)
        self.query_label = ttk.Label(convert, text="PDF file")
        self.query_label.grid(row=1, column=0, sticky="w", padx=(0, 14))
        self.query_entry = self._control(ttk.Entry(convert, textvariable=self.query_var))
        self.query_entry.grid(row=1, column=1, sticky="ew", pady=4)
        self.pdf_button = self._control(ttk.Button(convert, text="Choose PDF…", command=self.choose_source))
        self.pdf_button.grid(row=1, column=2, padx=(8, 0))
        ttk.Label(convert, text="Output folder").grid(row=2, column=0, sticky="w", padx=(0, 14))
        self._control(ttk.Entry(convert, textvariable=self.output_var)).grid(row=2, column=1, sticky="ew", pady=8)
        self._control(ttk.Button(convert, text="Choose folder…", command=lambda: self.choose_folder(self.output_var))).grid(row=2, column=2, padx=(8, 0))
        ttk.Label(convert, textvariable=self.hint_var, wraplength=self.px(730)).grid(row=3, column=0, columnspan=3, sticky="w", pady=(0, 10))
        self.recursive_check = self._control(ttk.Checkbutton(convert, text="Include subcollections", variable=self.recursive_var))
        self.recursive_check.grid(row=4, column=0, columnspan=2, sticky="w")
        self._control(ttk.Checkbutton(convert, text="Dry run: list the plan, write nothing", variable=self.dry_var)).grid(row=5, column=0, columnspan=2, sticky="w", pady=4)
        self._control(ttk.Checkbutton(convert, text="Overwrite existing Markdown", variable=self.force_var)).grid(row=6, column=0, columnspan=2, sticky="w")

        settings.columnconfigure(1, weight=1)
        ttk.Label(settings, text="Zotero connection").grid(row=0, column=0, sticky="w", padx=(0, 14), pady=4)
        self.connection_combo = self._control(ttk.Combobox(settings, textvariable=self.connection_var, values=CONNECTIONS, state="readonly"), "readonly")
        self.connection_combo.grid(row=0, column=1, columnspan=2, sticky="ew")
        self.connection_combo.bind("<<ComboboxSelected>>", self._refresh_connection)
        self.library_entry = self._setting_entry(settings, 1, "Library ID", self.library_var)
        self.type_combo = self._control(ttk.Combobox(settings, textvariable=self.library_type_var, values=("user", "group"), state="readonly"), "readonly")
        self.type_combo.grid(row=1, column=2, padx=(8, 0), sticky="ew")
        self.key_entry = self._setting_entry(settings, 2, "API key", self.key_var, show="*")
        self._setting_entry(settings, 3, "Zotero storage", self.storage_var, browse=True)
        self._setting_entry(settings, 4, "Linked PDF base folder", self.linked_var, browse=True)
        ttk.Label(settings, text="Local API: start Zotero and allow other applications to communicate with it.\n"
                  "Settings are read from config.ini / the environment. Changes here apply only to this session.",
                  wraplength=self.px(790)).grid(row=5, column=0, columnspan=3, sticky="w", pady=(5, 12))
        options = ttk.Frame(formatting)
        options.pack(fill="x")
        ttk.Label(options, text="Sub/superscripts").grid(row=0, column=0, sticky="w")
        self._control(ttk.Combobox(options, textvariable=self.scripts_var, values=("unicode", "html"), state="readonly", width=10), "readonly").grid(row=0, column=1, padx=(8, 20))
        ttk.Label(options, text="Equations").grid(row=0, column=2, sticky="w")
        self._control(ttk.Combobox(options, textvariable=self.equations_var, values=("warn", "text"), state="readonly", width=8), "readonly").grid(row=0, column=3, padx=8)
        ttk.Label(options, text="Time limit (min)").grid(row=0, column=4, padx=(12, 0))
        self._control(ttk.Entry(options, textvariable=self.minutes_var, width=8)).grid(row=0, column=5, padx=8)
        ttk.Label(options, text="Parallel jobs").grid(row=0, column=6, padx=(12, 0))
        self.jobs_spin = self._control(ttk.Spinbox(
            options, textvariable=self.jobs_var, from_=1, to=min(os.cpu_count() or 1, MAX_JOBS), width=4))
        self.jobs_spin.grid(row=0, column=7, padx=8)
        for row, (label, variable) in enumerate((
            ("Bibliographic metadata (YAML front matter)", self.front_var),
            ("Keep text inside figures", self.figure_var),
            ("Mark page boundaries", self.pages_var),
            ("Guess unrecognised symbols", self.guess_var),
        ), 1):
            self._control(ttk.Checkbutton(options, text=label, variable=variable)).grid(
                row=row, column=0, columnspan=8, sticky="w", pady=(3, 0))
        ttk.Label(options, text="Equations: warn = flag omitted equations, text = approximate text extract.\n"
                  "The time limit is checked between papers; empty = no limit.\n"
                  "Parallel jobs: how many papers are converted at once (about 0.5 GB of memory each). "
                  "Applies to folders and Zotero, not to a single PDF file.",
                  wraplength=self.px(770)).grid(row=5, column=0, columnspan=8, sticky="w", pady=(7, 0))

        actions = ttk.Frame(outer)
        actions.pack(fill="x", pady=12)
        self.start_button = ttk.Button(actions, text="Start conversion", style="Primary.TButton", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(actions, text="Stop", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=8)
        self.open_button = ttk.Button(actions, text="Open output folder", command=self.open_output, state="disabled")
        self.open_button.pack(side="right")
        self.progress = ttk.Progressbar(outer, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 12))
        ttk.Label(outer, text="Progress and warnings", style="Section.TLabel").pack(anchor="w", pady=(0, 6))
        log_frame = ttk.Frame(outer)
        log_frame.pack(fill="both", expand=True)
        # A small requested height lets the window fit short screens; the log
        # still takes all the room the window has.
        self.log = tk.Text(log_frame, height=5, wrap="word", state="disabled", relief="flat",
                           background="white", foreground="#24344c", padx=12, pady=10,
                           font=font.nametofont("TkFixedFont"), selectbackground="#c7def8")
        self.log.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(log_frame, command=self.log.yview)
        scrollbar.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=scrollbar.set)
        ttk.Label(outer, textvariable=self.status_var, wraplength=self.px(900)).pack(anchor="w", pady=(10, 0))

    def _setting_entry(self, parent, row, label, variable, browse=False, **kwargs):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=5)
        entry = self._control(ttk.Entry(parent, textvariable=variable, **kwargs))
        entry.grid(row=row, column=1, columnspan=1 if browse or row == 1 else 2, sticky="ew")
        if browse:
            self._control(ttk.Button(parent, text="Browse…", command=lambda: self.choose_folder(variable))).grid(row=row, column=2, padx=(8, 0))
        return entry

    def _refresh_source(self, event=None):
        mode = MODES[self.mode_var.get()]
        if mode != self.previous_mode:
            self.source_values[self.previous_mode] = self.query_var.get()
            self.query_var.set(self.source_values[mode])
            self.previous_mode = mode
        self.query_label.configure(text={"pdf": "PDF file", "pdf_folder": "PDF folder",
                                         "collection": "Collection name / key",
                                         "item": "Item key / paper title", "library": "All papers"}[mode])
        self.query_entry.configure(state="normal" if mode != "library" and not self.busy else "disabled")
        self.pdf_button.configure(
            text="Choose folder…" if mode == "pdf_folder" else "Choose PDF…",
            state="normal" if mode in PDF_MODES and not self.busy else "disabled")
        self.recursive_check.configure(
            text="Include subfolders" if mode == "pdf_folder" else "Include subcollections",
            state="normal" if mode in ("collection", "pdf_folder") and not self.busy else "disabled")
        if mode == "pdf":
            hint = "Empty output folder: Markdown is written next to the PDF."
        elif mode == "pdf_folder":
            hint = "Empty output folder: Markdown next to each PDF. Otherwise the subfolders are kept."
        else:
            hint = f"Empty output folder: {self.default_output}" + (
                " / collection name." if mode == "collection" else ".")
        self.hint_var.set(hint)
        self._refresh_connection()

    def _refresh_connection(self, event=None):
        zotero = MODES[self.mode_var.get()] not in PDF_MODES and not self.busy
        self.connection_combo.configure(state="readonly" if zotero else "disabled")
        self.library_entry.configure(state="normal" if zotero else "disabled")
        self.type_combo.configure(state="readonly" if zotero else "disabled")
        web = zotero and self.connection_var.get() == CONNECTIONS[1]
        self.key_entry.configure(state="normal" if web else "disabled")

    def choose_source(self):
        if MODES[self.mode_var.get()] == "pdf_folder":
            self.choose_folder(self.query_var)
        else:
            self.choose_pdf()

    def choose_pdf(self):
        filename = filedialog.askopenfilename(parent=self, title="Choose PDF", filetypes=[("PDF", "*.pdf"), ("All files", "*")])
        if filename:
            self.query_var.set(filename)

    def choose_folder(self, variable):
        folder = filedialog.askdirectory(parent=self, title="Choose folder", mustexist=True)
        if folder:
            variable.set(folder)

    def _export_options(self) -> ExportOptions:
        return ExportOptions(
            mode=MODES[self.mode_var.get()], query=self.query_var.get(), output_dir=self.output_var.get(),
            local=self.connection_var.get() == CONNECTIONS[0], recursive=self.recursive_var.get(),
            force=self.force_var.get(), dry_run=self.dry_var.get(), scripts=self.scripts_var.get(),
            equations=self.equations_var.get(), keep_figure_text=self.figure_var.get(),
            page_separators=self.pages_var.get(), front_matter=self.front_var.get(),
            guess_glyphs=self.guess_var.get(), max_minutes=self.minutes_var.get(), jobs=self.jobs_var.get(),
            storage_dir=self.storage_var.get(), linked_base_dir=self.linked_var.get(),
            library_id=self.library_var.get(), library_type=self.library_type_var.get(), api_key=self.key_var.get(),
        )

    def _append(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text)
        # Keep long library exports responsive without accumulating an unlimited log.
        excess = int(self.log.index("end-1c").split(".")[0]) - 5000
        if excess > 0:
            self.log.delete("1.0", f"{excess + 1}.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def start(self):
        if self.busy:
            return
        try:
            options = self._export_options()
            options.command()
            if options.force and not options.dry_run and not messagebox.askyesno(
                "Overwrite Markdown", "Existing Markdown files in the destination may be overwritten. Continue?", parent=self
            ):
                return
            self.job = ExportJob(options)
        except (ValueError, OSError) as exc:
            self.status_var.set("The conversion could not be started.")
            messagebox.showerror("Zotero PDF Miner", str(exc), parent=self)
            return
        self.last_output = options.output_folder(self.default_output)
        self.reported_output = None
        self.busy = True
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self._append("Dry run — no files are written.\n" if options.dry_run else "Starting the conversion…\n")
        self.status_var.set("Working… Details and any warnings are in the log.")
        for control, _ in self.controls:
            control.configure(state="disabled")
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.open_button.configure(state="disabled")
        self.progress.start(12)

    def _poll(self):
        if self.job:
            # Bound each batch so a chatty subprocess cannot starve Tk's event loop.
            for _ in range(200):
                try:
                    kind, value = self.job.events.get_nowait()
                except queue.Empty:
                    break
                if kind == "log":
                    self._append(value)
                    self._note_output(value)
                else:
                    self._finished(value)
                    if self.close_when_done:
                        self.destroy()
                        return
                    break
        self.poll_timer = self.after(80, self._poll)

    def _note_output(self, line: str):
        """Remember the folder the CLI reports, e.g. markdown/<collection name>."""
        match = _OUTPUT_LINE.match(line)
        if match:
            path = Path(match.group(1)).expanduser()
            self.reported_output = path if path.is_absolute() else ROOT / path

    def _finished(self, code):
        self.busy = False
        self.progress.stop()
        for control, state in self.controls:
            control.configure(state=state)
        self._refresh_source()
        if self.reported_output and self.reported_output.is_dir():
            self.last_output = self.reported_output
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")
        self.open_button.configure(state="normal" if self.last_output and self.last_output.is_dir() else "disabled")
        if self.job.cancelled:
            text = "Stopped. Finished files were kept; you can start the conversion again."
        elif code == 0:
            text = "Dry run finished. Nothing was written." if self.dry_var.get() else "Done. Check the log for any warnings."
        else:
            text = "The conversion failed. See the log above for details."
        self.status_var.set(text)
        self._append("\n" + text + "\n")

    def stop(self):
        if self.busy and self.job:
            try:
                self.job.stop()
                self.stop_button.configure(state="disabled")
                self.status_var.set("Stopping… Finished files will be kept.")
            except OSError as exc:
                messagebox.showerror("Zotero PDF Miner", str(exc), parent=self)

    def open_output(self):
        if self.last_output and self.last_output.is_dir():
            try:
                if sys.platform == "win32":
                    os.startfile(self.last_output)
                else:
                    subprocess.Popen(["xdg-open", str(self.last_output)])
            except OSError as exc:
                messagebox.showerror("Open folder", str(exc), parent=self)

    def close(self):
        if self.busy:
            if messagebox.askyesno("Quit", "A conversion is running. Stop it and close the application?", parent=self):
                self.close_when_done = True
                self.stop()
        else:
            self.destroy()

    def destroy(self):
        if getattr(self, "poll_timer", None) is not None:
            self.after_cancel(self.poll_timer)
            self.poll_timer = None
        super().destroy()


def enable_dpi_awareness():
    """Render sharply on scaled Windows displays instead of being stretched
    as a bitmap; Tk then sizes its fonts for the real DPI (as IDLE does)."""
    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # system DPI aware
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()  # Windows 7
        except (AttributeError, OSError):
            pass


def main():
    enable_dpi_awareness()
    try:
        app = MinerApp()
    except (tk.TclError, configparser.Error, OSError) as exc:
        error = f"The application cannot start: {exc}\nLinux: install python3-tk and run it in a graphical session."
        try:
            messagebox.showerror("Zotero PDF Miner", error)
        except tk.TclError:
            pass  # A headless session cannot display an error dialog either.
        raise SystemExit(error) from None
    app.mainloop()


if __name__ == "__main__":
    main()
