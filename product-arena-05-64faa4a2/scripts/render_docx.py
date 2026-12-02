#!/usr/bin/env python3
"""Attempt a real DOCX-to-PDF preview; report unavailable instead of faking it."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True


def write_report(out_dir: Path, status: str, pdf: str = "", error: str = "") -> dict:
    report = {"schema": "method-experiment-writer/render-report/2.0", "status": status,
              "pdf": pdf, "png": "", "error": error, "at": datetime.now(timezone.utc).isoformat()}
    (out_dir / "render_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def try_soffice(docx: Path, out_dir: Path) -> tuple[bool, str]:
    executable = shutil.which("soffice") or shutil.which("libreoffice")
    if not executable:
        return False, "no LibreOffice executable on PATH"
    try:
        process = subprocess.run([executable, "--headless", "--convert-to", "pdf", "--outdir", str(out_dir), str(docx)],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        pdf = out_dir / (docx.stem + ".pdf")
        if process.returncode == 0 and pdf.is_file() and pdf.stat().st_size > 0:
            return True, ""
        return False, f"LibreOffice exited {process.returncode}: {(process.stderr or process.stdout).strip()}"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"LibreOffice failed: {type(exc).__name__}: {exc}"


def try_word_com(docx: Path, out_dir: Path) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Word COM is only available on Windows"
    pdf = out_dir / (docx.stem + ".pdf")
    quote = lambda value: str(value).replace("'", "''")
    script = ("$ErrorActionPreference='Stop';$w=$null;$d=$null;try{"
              "$w=New-Object -ComObject Word.Application;$w.Visible=$false;$w.DisplayAlerts=0;"
              f"$pdf='{quote(pdf)}';$d=$w.Documents.Open('{quote(docx)}');$d.SaveAs([ref]$pdf,[ref]17);$d.Close($false)"
              "}finally{if($d-ne$null){$d.Close($false)};if($w-ne$null){$w.Quit()}}")
    try:
        process = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)
        if process.returncode == 0 and pdf.is_file() and pdf.stat().st_size > 0:
            return True, ""
        return False, f"Word COM exited {process.returncode}"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Word COM failed: {type(exc).__name__}: {exc}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docx", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--word-com", action="store_true")
    args = parser.parse_args(argv)
    docx, out_dir = Path(args.docx).resolve(), Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    errors = []
    rendered, error = try_soffice(docx, out_dir)
    errors.append(error) if error else None
    if not rendered and args.word_com:
        rendered, error = try_word_com(docx, out_dir)
        errors.append(error) if error else None
    status = "rendered" if rendered else "unavailable"
    report = write_report(out_dir, status, (docx.stem + ".pdf") if rendered else "", "; ".join(errors))
    print(f"render {status} · {report['pdf'] or 'no pdf'}")
    return 0 if rendered else 1


if __name__ == "__main__":
    raise SystemExit(main())
