## AI OCR

A small Typer-based utility that rasterizes PDF pages and feeds them to
[Tesseract](https://github.com/tesseract-ocr/tesseract) via `pytesseract`, making it
easy to turn scans into searchable PDFs with embedded text layers.

### Prerequisites

- [uv](https://github.com/astral-sh/uv) installed on your system
- [Tesseract OCR](https://tesseract-ocr.github.io/tessdoc/Installation.html)
- [Poppler](https://poppler.freedesktop.org/) utilities (needed by `pdf2image`)

On macOS both dependencies can be installed with Homebrew:
```bash
brew install tesseract poppler
```

### Setup

```bash
cd ai_ocr
uv sync
```

This creates a virtual environment in `.venv` with all runtime dependencies, including the libraries used to build searchable PDFs.

### Python version

The `.python-version` file pins CPython 3.12.7. Without a patch version uv defaults to the
newest 3.12 release (currently 3.12.12), which triggered the `No interpreter found for
Python 3.12.12` error. Install the pinned runtime (or change the file to match the
interpreter you already have) with:

```bash
uv python install 3.12.7
```

If you've already activated `.venv`, reuse it with `uv run --active ...` to avoid the
warning about `VIRTUAL_ENV` not matching uv's managed environment.

### Usage

```bash
uv run python main.py ocr path/to/input.pdf \
  --output ./ocr-output \
  --languages eng+spa \
  --dpi 300
```

Key options:

- `--output` can be either a directory or the final `.pdf` file path. By default results go to `./out/<input-name>.pdf` so they never overwrite the source file.
- `--languages` accepts the same codes you would use with the `tesseract` CLI
- `--dpi` controls rasterization quality (higher is sharper but slower)
- `--tessdata-dir` (or the `TESSDATA_PREFIX` env var) lets you point to custom language data when Tesseract can't find files like `eng.traineddata`. If you omit it, the CLI searches common install paths such as `/usr/share/tesseract-ocr/5/tessdata` and `/opt/homebrew/share/tessdata` automatically, then downloads any missing languages into the bundled `tessdata/` directory right beside `main.py`.

The result is a new searchable PDF that preserves the original page images and adds an invisible text layer for selection/search.

The tool embeds text using Tesseract word bounding boxes, so copied text positions line up closely with the underlying scan (no external PDF assets required).

If you need shell completions, install them through Typer/Click as documented at
https://typer.tiangolo.com/typer-cli/completion/.

### Troubleshooting

- **Missing traineddata files**: If the run fails with `Error opening data file /usr/share/tessdata/eng.traineddata` (or similar), install the appropriate `tesseract-ocr-<lang>` package for your OS, or simply rerun the command and let the tool download the language data into `tessdata/` automatically, or point at an existing directory via `--tessdata-dir /path/to/tessdata` / `TESSDATA_PREFIX`.

