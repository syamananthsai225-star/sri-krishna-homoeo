# Sri Krishna Homoeo - Classical 28-Volume Case Analyzer

Ready-to-deploy web application backed by **16 classical homeopathy books (28 volumes / 6,253,679 words / 806,816 lines)** pre-indexed into `db_parts/` (auto-reconstructed into `classical_28vols.db` on startup by `ensure_db_ready()`).

## Repository structure

| Path | What it is |
| --- | --- |
| `app.py` | Streamlit web app. Sarvam AI `sarvam-105b` is the default provider; Google Gemini API is an optional sidebar toggle. |
| `engine.py` | Deterministic SQLite FTS5 search engine over all 28 volumes, locked `temperature = 0.0`, strictly 3 remedies, Output 1 Doctor's Clinical Analysis PDF and Output 2 Patient Return Sheet PDF. |
| `db_parts/classical_28vols.db.gz.part1..part3` | The pre-indexed database split into 3 parts (16 MB + 16 MB + 10.9 MB). Rebuilt into `classical_28vols.db` on first startup. |
| `V4_Case_Sheets/` | The 3 final Men's, Women's and Children's V4 case-taking PDFs. Do not modify these files. |
| `requirements.txt`, `Dockerfile` | Dependencies and a container build for Google Cloud Run. |
| `SARVAM_INDUS_PROMPT.txt` | The verification prompt used with Sarvam AI Indus. |

## Clinical rules locked in the code

- 100% of all 28 volumes in `classical_28vols.db` are scanned before any remedy is selected.
- Strictly 3 remedies only, ranked by deterministic repertory and Materia Medica evidence.
- Both Output 1 (Doctor's Clinical Analysis Sheet, with book/volume citations and Organon principles) and Output 2 (plain-English Patient Return Sheet) are always generated as downloadable PDFs.
- `temperature = 0.0` for consistent remedy selection.

## Quick Deploy (Streamlit Community Cloud - free)

1. Push this folder to a private GitHub repository (each file is under 17 MB, so browser drag-and-drop also works).
2. Go to [share.streamlit.io](https://share.streamlit.io), pick the repository, set Main file path to `app.py`.
3. In **Advanced Settings -> Secrets**, add:
   ```
   SARVAM_API_KEY = "your_sarvam_key"
   ```
   Optionally add `GEMINI_API_KEY = "your_gemini_key"` and `APP_PASSWORD = "clinic_password"` (a login gate).
4. Click **Deploy**. First startup takes a minute while `ensure_db_ready()` rebuilds the 192 MB database from `db_parts/`.

## Deploy on Google Cloud Run (Docker)

```
gcloud run deploy sri-krishna-homoeo --source . --port 8080 \
  --set-env-vars SARVAM_API_KEY=your_sarvam_key
```
