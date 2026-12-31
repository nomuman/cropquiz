"""cropquiz: your photos, revealed a little at a time."""

from .core import Question, build_html, demo_questions, load_manifest, load_question

__version__ = "0.1.0"
__all__ = [
    "Question",
    "__version__",
    "build_html",
    "demo_questions",
    "load_manifest",
    "load_question",
]
