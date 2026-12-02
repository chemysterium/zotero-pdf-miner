"""Limit the CPU threads of PyMuPDF's layout model.

pymupdf4llm recognises headings, tables and formulas with neural networks
run by onnxruntime. By default every onnxruntime session uses about one
thread per CPU core. On processors with mixed core types those threads
mostly wait for each other, and with --jobs the worker processes fight
over the same cores. On a 32-paper sample one thread per session gave
byte-identical Markdown 3.5-4x faster with one job, and up to 12x faster
with --jobs 4-12, than the default.

PyMuPDF 2.0 creates its model sessions when `pymupdf` is first imported,
PyMuPDF 2.2 only at the first extraction; either way they must be created
after this module is imported, so extract.py and advent.py import it before
pymupdf. Sessions created earlier keep onnxruntime's default. The thread
count comes from the environment, which --jobs workers inherit:

    ZOTERO_PDF_MINER_MODEL_THREADS=1   (default) threads per model session
    ZOTERO_PDF_MINER_MODEL_THREADS=0   onnxruntime's own default
"""

from __future__ import annotations

import os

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
    """Make onnxruntime sessions created from now on use the requested
    thread count. Returns False when nothing was changed: the default was
    requested, or onnxruntime is not installed.

    Whether PyMuPDF has created its sessions already depends on its version
    (see the module docstring), so `sessions` is what shows the effect.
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
