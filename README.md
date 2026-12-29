# Sri Krishna Homoeo - Classical 28-Volume Case Analyzer

Ready-to-deploy web application backed by **16 classical homeopathy books (28 volumes / 6,253,679 words / 806,816 lines)** pre-indexed into `db_parts/` (auto-reconstructed into `classical_28vols_v2.db` on startup by `ensure_db_ready()`).

## Repository structure

| Path | What it is |
| --- | --- |
| `app.py` | Streamlit web app. One "Select AI Model" dropdown with exactly 4 models: `deepseek-flash` (Budget, DeepSeek API, default), `gemini-3.8-flash` (Budget), `gemini-4-neon` (Super Accurate) and `gemini-4-carbon` (Super Accurate). Reports stay in session state, so a download click never loses them, and three download buttons appear: Output 1 PDF, Output 2 PDF, and a ZIP with both. |
| `engine.py` | Deterministic SQLite FTS5 search engine over all 28 volumes, locked `temperature = 0.0`, strictly 3 remedies, Output 1 Doctor's Clinical Analysis PDF and Output 2 Patient Return Sheet PDF. |
| `db_parts/classical_28vols.db.gz.part1..part3` | The pre-indexed database split into 3 parts (15 MB + 15 MB + 12 MB, each under 16 MB). Rebuilt into `classical_28vols_v2.db` on first startup. |
| `V4_Case_Sheets/` | The 3 final Men's, Women's and Children's V4 case-taking PDFs. Do not modify these files. |
| `requirements.txt`, `Dockerfile` | Dependencies and a container build for Google Cloud Run. |
| `SARVAM_INDUS_PROMPT.txt` | The verification prompt used with Sarvam AI Indus. |

## Brand palette

Sampled from the Sri Krishna Homoeo logo (`assets/sri_krishna_homoeo_logo.png`):

| Role | Colour |
| --- | --- |
| Deep teal (headings, table header, primary buttons, running header) | `#093633` |
| Soft teal (sub-headings, hover) | `#14524C` |
| Gold (header rule, callout border, secondary button outline) | `#C8A561` |
| Cream (page background) | `#F8F7F3` |
| Sand (sidebar, table stripe) | `#EFEBDF` / `#F4F0E4` |
| Body text / muted text | `#1E2B29` / `#6E7B76` |

The Streamlit theme lives in `.streamlit/config.toml` and the PDF palette in the colour constants at the top of the PDF section of `engine.py`.

### Light and dark

`.streamlit/config.toml` defines both `[theme.light]` and `[theme.dark]`, so the app follows the viewer's system setting and can be switched from the app's ⋮ menu, Settings, Appearance (System / Light / Dark). Light: teal ink on cream. Dark: cream ink `#E8F1ED` on deep teal `#0B2B28`, sidebar `#123A35`, gold accents `#C8A561`, muted text `#9FB5AF`. The app swaps the logo for the transparent dark-mode wordmark (`assets/sri_krishna_homoeo_logo_dark.png`) and the CSS variables switch with the theme. Contrast ratios: 12.3 light, 13.1 dark body, 6.5 gold on dark, all above WCAG AA. The PDFs stay light (they are printed).

## Clinical rules locked in the code

- 100% of all 28 volumes in `classical_28vols_v2.db` are scanned before any remedy is selected.
- Strictly 3 remedies only, ranked by deterministic repertory and Materia Medica evidence.
- Both Output 1 (Doctor's Clinical Analysis Sheet, with book/volume citations and Organon principles) and Output 2 (plain-English Patient Return Sheet) are always generated as downloadable PDFs.
- `temperature = 0.0` for consistent remedy selection.
- Models and prices in `PRICING_USD_PER_1M` (USD per 1M in/out): `deepseek-flash` (0.30, 1.20), `gemini-3.8-flash` (0.75, 3.75), `gemini-4-neon` (3.00, 15.00), `gemini-4-carbon` (4.00, 20.00).

## Quick Deploy (Streamlit Community Cloud - free)

1. Push this folder to a private GitHub repository (each file is under 17 MB, so browser drag-and-drop also works).
2. Go to [share.streamlit.io](https://share.streamlit.io), pick the repository, set Main file path to `app.py`.
3. In **Advanced Settings -> Secrets**, add:
   ```
   DEEPSEEK_API_KEY = "your_deepseek_key"
   GEMINI_API_KEY = "your_gemini_key"
   ```
   Optionally add `APP_PASSWORD = "clinic_password"` (a login gate).
4. Click **Deploy**. First startup takes a minute while `ensure_db_ready()` rebuilds the 192 MB database from `db_parts/`.

## Deploy on Google Cloud Run (Docker)

```
gcloud run deploy sri-krishna-homoeo --source . --port 8080 \
  --set-env-vars DEEPSEEK_API_KEY=your_deepseek_key
```

## Clinical accuracy upgrade

- **Re-tagged database.** Every `book_lines` row carries a clean `folder` and `remedy`: Organon books and Relationship of Remedies are 100% `General / Philosophy`, the repertory volumes (and Boericke's second-half repertory) are 100% `Repertory Rubric`, and Materia Medica chapters are locked with strict full-name heading detection (no 3-4 letter abbreviations, TOC and cross-reference lines rejected, alphabetical volume bounds for Clarke and Hering, unlisted ALL-CAPS headings reset the chapter, OCR-garbled running headers tolerated).
- **Dual-track retrieval.** Track A parses repertory rubrics and credits only the remedies listed after the `:` (with Kent/Boericke abbreviation mapping). Track B searches chapter-locked Materia Medica and quotes a 3-line context window. No single-word OR fallback anywhere.
- **Honest scoring.** Totality-coverage score 0-100 from weighted categories plus Repertory+MM corroboration; thermal tiers fixed (Tuberculinum, Natrum Muriaticum, Argentum Nitricum no longer counted as hot); a nosode reaches slot #3 only with chronic suppression/miasmatic triggers and at least 60% of the #1 raw score.
- **Stage 2.5 verification gate.** The top 8 candidates go through one deterministic (temperature 0.0) LLM pass that can downgrade contradictions and must lock the final 3 remedies, each with a `missing_or_watchout` note shown in Section 4 of Output 1.
- **Clinic-grade PDFs.** Markdown horizontal rules become ReportLab rules, Markdown tables become shaded tables, Gate B and Red-Flag blocks render as tinted callout boxes, every page carries a running header and "Page X of Y", and em dashes are stripped everywhere.
