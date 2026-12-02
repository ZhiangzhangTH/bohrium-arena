"""Layout-aware scientific PDF parser.

Public entry point is `pipeline.parse`; the CLI lives in scripts/parse_pdf.py.
"""
from .pipeline import parse, render_markdown, build_result, SCHEMA

__all__ = ["parse", "render_markdown", "build_result", "SCHEMA"]
