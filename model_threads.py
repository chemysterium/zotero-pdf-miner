"""Limit the CPU threads of PyMuPDF's layout model.

pymupdf4llm recognises headings, tables and formulas with neural networks
run by onnxruntime. By default every onnxruntime session uses about one
thread per CPU core. On processors with mixed core types those threads
mostly wait for each other, and with --jobs the worker processes fight
over the same cores. On a 32-paper sample one thread per session gave
byte-identical Markdown 3.5-4x faster with one job, and up to 12x faster
with --jobs 4-12, than the default.

PyMuPDF creates its model sessions when `pymupdf` is first imported, so
this module must be imported before it; extract.py imports it first. The
thread count comes from the environment, which --jobs workers inherit:

    ZOTERO_PDF_MINER_MODEL_THREADS=1   (default) threads per model session
    ZOTERO_PDF_MINER_MODEL_THREADS=0   onnxruntime's own default
"""

from __future__ import annotations

import os
import sys

ENV = "ZOTERO_PDF_MINER_MODEL_THREADS"
DEFAULT = 1
# Intra-op thread count of every model session created in this process.
sessions: list[int] = []


def requested() -> int:
    """Threads per session from the environment; 0 means onnxruntime's default."""
    value = os.environ.get(ENV, "").strip()
    try:
        return max(0, int(value)) if value else DEFAULT
    except ValueError:
        return DEFAULT


def install() -> bool:
    """Make new onnxruntime sessions use the requested thread count.

    Returns False when nothing was changed: the default was requested,
    onnxruntime is not installed, or PyMuPDF already created its sessions.
    """
    threads = requested()
    if not threads:
        return False
    try:
        import onnxruntime as ort
    except ImportError:
        return False
    if getattr(ort.InferenceSession, "_zotero_pdf_miner_threads", None) == threads:
        return True
    if "pymupdf.layout" in sys.modules:
        return False  # too late: the sessions exist already
    base = getattr(ort.InferenceSession, "_zotero_pdf_miner_base", ort.InferenceSession)

    class ThreadLimitedSession(base):
        """An InferenceSession (a subclass, so isinstance and type hints
        keep working) whose options default to `threads` threads."""

        _zotero_pdf_miner_threads = threads
        _zotero_pdf_miner_base = base

        def __init__(self, path_or_bytes, sess_options=None, *args, **kwargs):
            options = sess_options if sess_options is not None else ort.SessionOptions()
            if not options.intra_op_num_threads:  # 0: nobody chose a count
                options.intra_op_num_threads = threads
                options.inter_op_num_threads = 1
            sessions.append(options.intra_op_num_threads)
            super().__init__(path_or_bytes, options, *args, **kwargs)

    ort.InferenceSession = ThreadLimitedSession
    return True


install()
