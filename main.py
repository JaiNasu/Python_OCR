from __future__ import annotations

import os
from io import BytesIO
from pathlib import Path
from typing import Iterable, Optional
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

import pytesseract
from pytesseract import Output, TesseractError
import typer
from pdf2image import convert_from_path
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas
from rich.console import Console
from rich.progress import track

console = Console()
app = typer.Typer(help="OCR utility for extracting text from PDF files.")

SCRIPT_DIR = Path(__file__).resolve().parent
LOCAL_TESSDATA_DIR = SCRIPT_DIR / "tessdata"
OUTPUT_DIR = SCRIPT_DIR / "out"
TESSDATA_URL_TEMPLATE = (
    os.environ.get("TESSDATA_DOWNLOAD_URL")
    or "https://github.com/tesseract-ocr/tessdata_best/raw/main/{lang}.traineddata"
)
DEFAULT_TESSDATA_LOCATIONS = [
    LOCAL_TESSDATA_DIR,
    Path("/usr/share/tesseract-ocr/5/tessdata"),
    Path("/usr/share/tesseract-ocr/4.00/tessdata"),
    Path("/usr/share/tesseract-ocr/tessdata"),
    Path("/usr/share/tessdata"),
    Path("/usr/local/share/tessdata"),
    Path("/opt/homebrew/share/tessdata"),
]


def _validate_pdf_path(pdf_path: Path) -> Path:
    path = pdf_path.expanduser().resolve()
    if not path.exists():
        raise typer.BadParameter(f"{path} does not exist.")
    if path.is_dir():
        raise typer.BadParameter(f"{path} is a directory. Provide a PDF file.")
    if path.suffix.lower() != ".pdf":
        raise typer.BadParameter(f"{path} is not a PDF file.")
    return path


def _resolve_output_path(pdf_path: Path, output: Optional[Path]) -> Path:
    if output is None:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        return OUTPUT_DIR / f"{pdf_path.stem}.pdf"

    resolved = output.expanduser().resolve()
    if resolved.exists() and resolved.is_dir():
        return resolved / f"{pdf_path.stem}.pdf"

    if resolved.suffix:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        return resolved

    resolved.mkdir(parents=True, exist_ok=True)
    return resolved / f"{pdf_path.stem}.pdf"


def _validate_tessdata_dir(tessdata_dir: Optional[Path]) -> Optional[Path]:
    if tessdata_dir is None:
        return None

    resolved = tessdata_dir.expanduser().resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise typer.BadParameter(
            f"Tesseract data directory {resolved} does not exist or is not a directory."
        )

    return resolved


def _parse_languages(languages: str) -> list[str]:
    return [lang.strip() for lang in languages.replace(",", "+").split("+") if lang.strip()]


def _has_language_files(directory: Path, languages: list[str]) -> bool:
    return all((directory / f"{lang}.traineddata").exists() for lang in languages)


def _auto_detect_tessdata_dir(languages: str) -> tuple[Optional[Path], list[Path]]:
    """Try common install locations to spare the user from wiring TESSDATA every run."""

    tried: list[Path] = []
    requested = _parse_languages(languages)
    env_override = os.environ.get("TESSDATA_DIR") or os.environ.get("TESSDATA_PREFIX")
    if env_override:
        env_path = Path(env_override).expanduser()
        tried.append(env_path)
        if env_path.is_dir() and _has_language_files(env_path, requested):
            return env_path, tried

    for candidate in DEFAULT_TESSDATA_LOCATIONS:
        tried.append(candidate)
        if candidate.is_dir() and _has_language_files(candidate, requested):
            return candidate, tried

    return None, tried


def _build_tesseract_config(tessdata_dir: Optional[Path]) -> str:
    if not tessdata_dir:
        return ""
    return f'--tessdata-dir "{tessdata_dir}"'


def _download_file(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urlopen(url) as response, target.open("wb") as output:
            output.write(response.read())
    except HTTPError as exc:
        raise RuntimeError(f"Failed to download {url}: {exc}") from exc
    except URLError as exc:  # pragma: no cover - depends on network
        raise RuntimeError(f"Failed to reach {url}: {exc}") from exc


def _download_language(lang: str, destination: Path) -> Path:
    target = destination / f"{lang}.traineddata"
    url = TESSDATA_URL_TEMPLATE.format(lang=lang)
    try:
        _download_file(url, target)
    except RuntimeError as exc:
        raise RuntimeError(f"Language '{lang}' was not found at {url}") from exc
    return target


def _ensure_local_languages(languages: str) -> Path:
    requested = _parse_languages(languages)
    missing = [
        lang
        for lang in requested
        if not (LOCAL_TESSDATA_DIR / f"{lang}.traineddata").exists()
    ]

    for lang in missing:
        console.print(f"[yellow]Downloading tessdata for '{lang}'...[/yellow]")
        _download_language(lang, LOCAL_TESSDATA_DIR)

    return LOCAL_TESSDATA_DIR


def _run_ocr(
    images: Iterable,
    languages: str,
    tessdata_dir: Optional[Path],
) -> list[list[tuple[str, int, int, int, int]]]:
    """Return per-page OCR word boxes.

    Each item is (text, left, top, width, height) in pixels (origin top-left).
    """

    pages: list[list[tuple[str, int, int, int, int]]] = []
    config = _build_tesseract_config(tessdata_dir)

    for image in track(images, description="Running OCR"):
        data = pytesseract.image_to_data(
            image,
            lang=languages,
            config=config,
            output_type=Output.DICT,
        )
        words: list[tuple[str, int, int, int, int]] = []
        for i, raw in enumerate(data.get("text", [])):
            if raw is None:
                continue
            text = str(raw).strip()
            if not text:
                continue

            left = int(data["left"][i])
            top = int(data["top"][i])
            width = int(data["width"][i])
            height = int(data["height"][i])
            if width <= 0 or height <= 0:
                continue
            words.append((text, left, top, width, height))

        pages.append(words)

    return pages


def _create_searchable_pdf(
    images: list,
    ocr_pages: list[list[tuple[str, int, int, int, int]]],
    output_path: Path,
    dpi: int,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(output_path))

    font_name = "Helvetica"
    baseline_offset_ratio = 0.15

    for image, words in zip(images, ocr_pages):
        width_pt = image.width / dpi * 72
        height_pt = image.height / dpi * 72
        pdf.setPageSize((width_pt, height_pt))

        buffer = BytesIO()
        image.save(buffer, format="PNG")
        buffer.seek(0)
        pdf.drawImage(ImageReader(buffer), 0, 0, width=width_pt, height=height_pt)

        for text, left, top, width, height in words:
            x_pt = left / dpi * 72
            box_w_pt = width / dpi * 72
            box_h_pt = height / dpi * 72

            y_bottom_pt = (image.height - (top + height)) / dpi * 72
            y_baseline_pt = y_bottom_pt + (box_h_pt * baseline_offset_ratio)

            font_size = max(1.0, box_h_pt * 0.95)
            string_w = pdfmetrics.stringWidth(text, font_name, font_size) or 0.0
            scale_x = (box_w_pt / string_w) if string_w > 0 else 1.0

            pdf.saveState()
            pdf.translate(x_pt, y_baseline_pt)
            pdf.scale(scale_x, 1)
            text_obj = pdf.beginText(0, 0)
            text_obj.setFont(font_name, font_size)
            try:
                text_obj.setTextRenderMode(3)
            except Exception:
                try:
                    pdf.setFillAlpha(0)
                except Exception:
                    pass
            text_obj.textOut(text)
            pdf.drawText(text_obj)
            pdf.restoreState()

        pdf.showPage()

    pdf.save()


@app.command()
def ocr(
    pdf: Path = typer.Argument(..., help="Path to the PDF file to process."),
    output: Optional[Path] = typer.Option(
        None,
        "-o",
        "--output",
        help="Optional file or directory to write the OCR output to.",
    ),
    languages: str = typer.Option(
        "eng",
        "-l",
        "--languages",
        help="Tesseract language codes (e.g. 'eng', 'eng+spa').",
    ),
    dpi: int = typer.Option(
        300,
        "--dpi",
        help="DPI for rasterizing PDF pages. Higher values improve accuracy at the cost of speed.",
    ),
    tessdata_dir: Optional[Path] = typer.Option(
        None,
        "--tessdata-dir",
        envvar=["TESSDATA_DIR", "TESSDATA_PREFIX"],
        help="Override the directory that contains Tesseract language data.",
    ),
):
    """Create a searchable PDF by embedding OCR text over scanned pages."""

    pdf_path = _validate_pdf_path(pdf)
    output_path = _resolve_output_path(pdf_path, output)

    tessdata_path: Optional[Path]
    auto_attempts: list[Path] = []
    if tessdata_dir is not None:
        tessdata_path = _validate_tessdata_dir(tessdata_dir)
    else:
        tessdata_path, auto_attempts = _auto_detect_tessdata_dir(languages)
        if tessdata_path is None:
            try:
                tessdata_path = _ensure_local_languages(languages)
            except RuntimeError as exc:
                attempted = ", ".join(str(path) for path in auto_attempts) or "none"
                raise typer.BadParameter(
                    f"Failed to locate tessdata for {languages}: {exc}. Tried: {attempted}"
                ) from exc

    try:
        images = convert_from_path(str(pdf_path), dpi=dpi)
    except Exception as exc:  # pragma: no cover - pdf/poppler errors escalated
        raise typer.BadParameter(
            f"Failed to convert {pdf_path.name} to images: {exc}"
        ) from exc

    console.print(f"[bold cyan]Processing[/bold cyan] {pdf_path.name}...")
    try:
        ocr_pages = _run_ocr(images, languages, tessdata_path)
    except TesseractError as exc:
        hints = [
            "Tesseract failed to load the requested languages. Install the language data files "
            "or point --tessdata-dir/TESSDATA_PREFIX at the directory that contains them.",
        ]
        if tessdata_dir is None and auto_attempts:
            attempted = ", ".join(str(path) for path in auto_attempts)
            hints.append(f"Tried these directories automatically: {attempted}")
        raise typer.BadParameter(" ".join(hints)) from exc

    _create_searchable_pdf(images, ocr_pages, output_path, dpi)
    console.print(f"[bold green]Done[/bold green]. Searchable PDF saved to {output_path}")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
