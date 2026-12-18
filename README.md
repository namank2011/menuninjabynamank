# Menu Ninja — Restaurant Menu Digitizer

Menu Ninja is a full-stack **FastAPI + Vanilla JS** application that extracts restaurant menus from images, PDFs, Word documents, Excel spreadsheets, CSV, and plain text into validated POS bulk-upload sheets (**ShopVerse**, **Petpooja**, **SlickPOS**, **UrbanPiper**, or **JSON**).

## Features

- **Multi-format ingestion:** `.jpg`, `.jpeg`, `.png`, `.webp`, `.bmp`, `.tif`, `.tiff`, `.pdf`, `.xlsx`, `.xlsm`, `.xls`, `.csv`, `.docx`, `.doc`, and `.txt`. (Legacy `.doc` requires LibreOffice.)
- **Multiple extraction engines:**
  - **Tabular bypass** for `.xlsx` / `.xlsm` / `.xls` / `.csv`.
  - **Google Gemini Cloud** (text and vision, defaulting to `gemini-2.5-flash` with fallback model rotation).
  - **Ollama Local** (`llama3.1:latest` / `llava:latest`).
  - **Offline fallback** using RapidOCR / Tesseract + heuristic parsing.
- **3-step review UI:** Verify & Clean (inline editing, `#`-delimited variations, category merge, bulk/single AI descriptions), Visual Preview, and Approve & Export (`.xlsx`/`.json` + `.txt`/`.json` audit reports).
- **Learning memory & validation:** Persists human corrections in `learning_memory` and validates mandatory fields, dietary tags, tax types, variation sequences, and duplicates.
- **POS API & Webhooks:** `POST /api/v1/pos/extract` with `X-POS-API-Key` authentication and optional webhook delivery.

## Setup (macOS / Linux)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

On Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

### Configuration (`.env`)

See [`.env.example`](.env.example) for all options:

- `GEMINI_API_KEY` / `GEMINI_MODEL` (default `gemini-2.5-flash`) — or enter your key in the UI **Settings / API Key** modal.
- `OLLAMA_BASE_URL`, `OLLAMA_TEXT_MODEL`, `OLLAMA_VISION_MODEL`, `OLLAMA_TIMEOUT` — for local Ollama inference.
- `ENABLE_AUTH` (default `false` for local single-user use; set `true` for multi-user deployments alongside `AUTH_SECRET_KEY`, `SUPER_ADMIN_EMAIL`, `SUPER_ADMIN_PASSWORD`).
- `ALLOWED_ORIGINS` — comma-separated CORS allowlist (defaults to `http://127.0.0.1:8000,http://localhost:8000`).
- `DATABASE_URL` — optional PostgreSQL connection string (defaults to local SQLite in `outputs/shopverse_agent.db`, or `/tmp/shopverse_agent.db` on Vercel).

## Running the App

```bash
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

- **Web App:** `http://127.0.0.1:8000`
- **API Docs (Swagger):** `http://127.0.0.1:8000/docs`
- **Health Check:** `GET /api/health`

### Running via CLI

```bash
.venv/bin/python -m backend.main \
  --input "menu.jpg" \
  --template "backend/templates/Bulk_Upload_Sheet_Format.xlsx" \
  --output "outputs/final_bulk_upload.xlsx" \
  --review "outputs/review.json"
```

## Testing

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Output Mapping (ShopVerse)

Variations and prices use `#` as the separator:

```text
Variation      = Small#Medium#Large
Selling Price* = 99#149#199
Listing Price  = 99#149#199
```
