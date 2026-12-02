#!/usr/bin/env python3
"""Attempt a real DOCX -> PDF preview without faking a preview.

Order tried:
  1. LibreOffice `soffice` on PATH (headless export to PDF).
  2. Microsoft Word COM via PowerShell (Windows only, opt-in with --word-com).
  3. Otherwise write an honest render_report.json with status "unavailable".

The platform's office-renderer may provide the authoritative preview at scoring
time; this script only records what this runtime could genuinely produce.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_report(out_dir: Path, status: str, pdf: str = "", error: str = "") -> dict:
    report = {
        "schema": "intro-related-work-writer/render-report/2.0",
        "status": status,
        "pdf": pdf,
        "png": "",
        "error": error,
        "at": now(),
    }
    (out_dir / "render_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def try_soffice(docx: Path, out_dir: Path) -> bool:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return False
    try:
        proc = subprocess.run([soffice, "--headless", "--convert-to", "pdf",
                               "--outdir", str(out_dir), str(docx)],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=180)
        pdf = out_dir / (docx.stem + ".pdf")
        if proc.returncode == 0 and pdf.is_file() and pdf.stat().st_size > 0:
            return True
    except (OSError, subprocess.TimeoutExpired):
        return False
    return False


def _ps_quote(path: str) -> str:
    return path.replace("'", "''")


def try_word_com(docx: Path, out_dir: Path) -> bool:
    if sys.platform != "win32":
        return False
    pdf = out_dir / (docx.stem + ".pdf")
    docx_q = _ps_quote(str(docx))
    pdf_q = _ps_quote(str(pdf))
    script = (
        "$ErrorActionPreference='Stop';"
        "$w=$null; $d=$null;"
        "try {"
        "$w=New-Object -ComObject Word.Application;"
        "$w.Visible=$false;"
        "$w.DisplayAlerts=0;"
        "try { $w.AutomationSecurity=3 } catch {};"
        f"$pdf='{pdf_q}';"
        f"$d=$w.Documents.Open('{docx_q}');"
        "$d.SaveAs([ref]$pdf, [ref]17);"
        "$d.Close($false);"
        "} finally {"
        "if ($d -ne $null) { $d.Close($false) };"
        "if ($w -ne $null) { $w.Quit() };"
        "if ($d -ne $null) { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($d)|Out-Null };"
        "if ($w -ne $null) { [System.Runtime.InteropServices.Marshal]::ReleaseComObject($w)|Out-Null };"
        "}"
    )
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=45)
        if proc.returncode == 0 and pdf.is_file() and pdf.stat().st_size > 0:
            return True
    except (OSError, subprocess.TimeoutExpired):
        return False
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--docx", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--word-com", action="store_true",
                    help="also try Microsoft Word COM (Windows only, opt-in)")
    args = ap.parse_args(argv)

    docx = Path(args.docx).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    status, error = "unavailable", "no LibreOffice on PATH; preview must be produced by the runtime office-renderer"
    if try_soffice(docx, out_dir):
        status, error = "rendered", ""
    elif args.word_com and try_word_com(docx, out_dir):
        status, error = "rendered", ""
    else:
        error = "no LibreOffice on PATH; Word COM not attempted or unavailable"
    report = write_report(out_dir, status, (out_dir / (docx.stem + ".pdf")).name if status == "rendered" else "", error)
    print(f"render {status} · {report.get('pdf') or 'no pdf'}")
    return 0 if status == "rendered" else 1


if __name__ == "__main__":
    raise SystemExit(main())
