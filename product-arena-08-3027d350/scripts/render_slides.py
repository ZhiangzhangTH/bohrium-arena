#!/usr/bin/env python3
"""Really export a PPTX to PDF, then render page PNGs and a contact sheet.

    python render_slides.py --pptx deck.pptx --out-dir preview

LibreOffice (soffice/libreoffice on PATH) is preferred. On Windows without
LibreOffice, an existing pywin32 installation is used for PowerPoint COM;
otherwise a PowerShell subprocess drives PowerPoint COM. Every COM path closes
the presentation, quits the application, and releases COM objects in finally
blocks. Missing or failed renderers produce a failed render_report.json and a
nonzero exit; no preview success is claimed.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True

import pymupdf
from PIL import Image, ImageDraw, ImageStat
from pptx import Presentation


class RenderError(RuntimeError):
    """Rendering or artifact validation failed."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_process(command: list[str], *, env=None) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=240,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RenderError(f"renderer process failed to start or timed out: {exc}") from exc
    if result.returncode != 0:
        details = (result.stderr or result.stdout or "no process output").strip()
        raise RenderError(f"renderer exited with code {result.returncode}: {details}")
    return result


def export_libreoffice(executable: str, pptx_path: Path, pdf_path: Path) -> dict:
    result = run_process([
        executable,
        "--headless",
        "--convert-to",
        "pdf",
        "--outdir",
        str(pdf_path.parent),
        str(pptx_path),
    ])
    if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
        raise RenderError(
            "LibreOffice reported success but did not create a nonempty PDF: "
            + (result.stdout or result.stderr or "no process output").strip()
        )
    return {
        "renderer": "libreoffice",
        "renderer_executable": executable,
        "renderer_stdout": result.stdout.strip(),
        "renderer_stderr": result.stderr.strip(),
    }


def export_powerpoint_pywin32(pptx_path: Path, pdf_path: Path) -> dict:
    try:
        import pythoncom
        import win32com.client
    except ImportError as exc:
        raise RenderError("pywin32 is unavailable") from exc

    application = None
    presentation = None
    pythoncom.CoInitialize()
    try:
        try:
            application = win32com.client.DispatchEx("PowerPoint.Application")
            # ReadOnly=True, Untitled=False, WithWindow=False.
            presentation = application.Presentations.Open(str(pptx_path), -1, 0, 0)
            presentation.SaveAs(str(pdf_path), 32)  # ppSaveAsPDF
        except Exception as exc:
            raise RenderError(f"PowerPoint pywin32 export failed: {exc}") from exc
    finally:
        try:
            if presentation is not None:
                try:
                    presentation.Close()
                finally:
                    presentation = None
        finally:
            try:
                if application is not None:
                    try:
                        application.Quit()
                    finally:
                        application = None
            finally:
                pythoncom.CoUninitialize()
    if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
        raise RenderError("PowerPoint pywin32 did not create a nonempty PDF")
    return {"renderer": "powerpoint-com-pywin32", "renderer_executable": "PowerPoint.Application"}


POWERSHELL_EXPORT = r"""
$ErrorActionPreference = 'Stop'
$inputPath = [System.IO.Path]::GetFullPath($env:PES_INPUT_PPTX)
$outputPath = [System.IO.Path]::GetFullPath($env:PES_OUTPUT_PDF)
$application = $null
$presentation = $null
try {
    $application = New-Object -ComObject PowerPoint.Application
    # Positional arguments: ReadOnly=true, Untitled=false, WithWindow=false.
    $presentation = $application.Presentations.Open($inputPath, -1, 0, 0)
    $presentation.SaveAs($outputPath, 32)
    Write-Output 'PowerPoint COM export completed.'
}
finally {
    try {
        if ($null -ne $presentation) {
            try { $presentation.Close() } finally { }
        }
    }
    finally {
        try {
            if ($null -ne $application) {
                try { $application.Quit() } finally { }
            }
        }
        finally {
            if ($null -ne $presentation) {
                [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($presentation)
            }
            if ($null -ne $application) {
                [void][System.Runtime.InteropServices.Marshal]::FinalReleaseComObject($application)
            }
            [GC]::Collect()
            [GC]::WaitForPendingFinalizers()
        }
    }
}
"""


def export_powerpoint_powershell(pptx_path: Path, pdf_path: Path) -> dict:
    executable = shutil.which("powershell.exe") or shutil.which("powershell") or shutil.which("pwsh")
    if not executable:
        raise RenderError("neither pywin32 nor a PowerShell executable is available for PowerPoint COM")
    env = os.environ.copy()
    env["PES_INPUT_PPTX"] = str(pptx_path)
    env["PES_OUTPUT_PDF"] = str(pdf_path)
    result = run_process(
        [executable, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", POWERSHELL_EXPORT],
        env=env,
    )
    if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
        raise RenderError("PowerPoint PowerShell COM did not create a nonempty PDF")
    return {
        "renderer": "powerpoint-com-powershell",
        "renderer_executable": executable,
        "renderer_stdout": result.stdout.strip(),
        "renderer_stderr": result.stderr.strip(),
    }


def export_pdf(pptx_path: Path, pdf_path: Path) -> dict:
    office = shutil.which("soffice") or shutil.which("libreoffice")
    if office:
        return export_libreoffice(office, pptx_path, pdf_path)
    if os.name == "nt":
        if importlib.util.find_spec("win32com") and importlib.util.find_spec("pythoncom"):
            return export_powerpoint_pywin32(pptx_path, pdf_path)
        return export_powerpoint_powershell(pptx_path, pdf_path)
    raise RenderError("no renderer found: install/expose soffice or libreoffice on PATH")


def inspect_png(path: Path) -> dict:
    if not path.is_file() or path.stat().st_size <= 0:
        raise RenderError(f"PNG is missing or empty: {path}")
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            rgb = image.convert("RGB")
            width, height = rgb.size
            if width <= 0 or height <= 0:
                raise RenderError(f"PNG has invalid dimensions: {path}")
            extrema = ImageStat.Stat(rgb).extrema
            if not any(low != high for low, high in extrema):
                raise RenderError(f"PNG is a blank single-color image: {path}")
    except RenderError:
        raise
    except Exception as exc:
        raise RenderError(f"PNG cannot be decoded: {path}: {exc}") from exc
    return {"path": str(path), "bytes": path.stat().st_size, "width": width, "height": height}


def make_contact_sheet(png_paths: list[Path], output_path: Path) -> None:
    columns = 3
    cell_width, cell_height = 400, 255
    rows = (len(png_paths) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * cell_width, rows * cell_height), "white")
    draw = ImageDraw.Draw(sheet)
    for index, png_path in enumerate(png_paths):
        with Image.open(png_path) as source:
            image = source.convert("RGB")
            image.thumbnail((376, 212))
            x = (index % columns) * cell_width + (cell_width - image.width) // 2
            y = (index // columns) * cell_height + 26
            sheet.paste(image, (x, y))
        draw.text(((index % columns) * cell_width + 12, (index // columns) * cell_height + 7), f"Slide {index + 1}", fill="black")
    sheet.save(output_path, format="PNG")
    if not output_path.is_file() or output_path.stat().st_size <= 0:
        raise RenderError(f"contact sheet is missing or empty: {output_path}")


def render(pptx_path: Path, out_dir: Path) -> dict:
    if not pptx_path.is_file():
        raise RenderError(f"PPTX does not exist or is not a file: {pptx_path}")
    if pptx_path.suffix.lower() != ".pptx":
        raise RenderError("--pptx must point to a .pptx file")
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        slide_count = len(Presentation(pptx_path).slides)
    except Exception as exc:
        raise RenderError(f"cannot reopen PPTX to count slides: {exc}") from exc
    if slide_count < 1:
        raise RenderError("PPTX contains no slides")

    final_pdf = out_dir / f"{pptx_path.stem}.pdf"
    with tempfile.TemporaryDirectory(prefix=".render-slides-", dir=out_dir) as temporary:
        temporary_pdf = Path(temporary) / final_pdf.name
        renderer_details = export_pdf(pptx_path, temporary_pdf)
        if not temporary_pdf.is_file() or temporary_pdf.stat().st_size <= 0:
            raise RenderError("renderer did not produce a nonempty PDF")
        os.replace(temporary_pdf, final_pdf)

    png_records: list[dict] = []
    png_paths: list[Path] = []
    try:
        pdf = pymupdf.open(final_pdf)
    except Exception as exc:
        raise RenderError(f"cannot open exported PDF {final_pdf}: {exc}") from exc
    try:
        pdf_page_count = pdf.page_count
        if pdf_page_count != slide_count:
            raise RenderError(
                f"PDF page count {pdf_page_count} does not match PPTX slide count {slide_count}"
            )
        for index, page in enumerate(pdf, start=1):
            png_path = out_dir / f"slide-{index:03d}.png"
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
            pixmap.save(png_path)
            png_records.append(inspect_png(png_path))
            png_paths.append(png_path)
    finally:
        pdf.close()

    contact_sheet = out_dir / "contact-sheet.png"
    make_contact_sheet(png_paths, contact_sheet)
    return {
        "status": "success",
        "timestamp_utc": utc_now(),
        "pptx": str(pptx_path),
        "pdf": str(final_pdf),
        "out_dir": str(out_dir),
        "pptx_slide_count": slide_count,
        "pdf_page_count": pdf_page_count,
        "pdf_bytes": final_pdf.stat().st_size,
        "pngs": png_records,
        "contact_sheet": str(contact_sheet),
        **renderer_details,
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pptx", required=True, help="input PPTX to render")
    parser.add_argument("--out-dir", required=True, help="directory for PDF, slide PNGs, contact sheet, and report")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    pptx_path = Path(args.pptx).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    report_path = out_dir / "render_report.json"
    report = {
        "status": "failed",
        "timestamp_utc": utc_now(),
        "pptx": str(pptx_path),
        "out_dir": str(out_dir),
    }
    try:
        report = render(pptx_path, out_dir)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        report["status"] = "failed"
        report["error"] = str(exc)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            report["report"] = str(report_path)
        except OSError as report_exc:
            report["report_error"] = str(report_exc)
        print(f"ERROR: {exc}", file=sys.stderr)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
