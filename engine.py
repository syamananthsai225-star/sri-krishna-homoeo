import io
import json
import os
import re
import sqlite3
import gzip
import glob
import requests

def ensure_db_ready(db_path="classical_28vols.db", parts_dir="db_parts"):
    """Reconstruct classical_28vols.db from compressed GitHub-safe parts if needed."""
    if os.path.exists(db_path) and os.path.getsize(db_path) > 10_000_000:
        return db_path
    parts = sorted(glob.glob(os.path.join(parts_dir, "classical_28vols.db.gz.part*")))
    if not parts:
        return db_path
    tmp_gz = db_path + ".tmp.gz"
    with open(tmp_gz, "wb") as out_gz:
        for p in parts:
            with open(p, "rb") as pf:
                out_gz.write(pf.read())
    with gzip.open(tmp_gz, "rb") as f_in, open(db_path, "wb") as f_out:
        while True:
            buf = f_in.read(1024 * 1024)
            if not buf:
                break
            f_out.write(buf)
    os.remove(tmp_gz)
    return db_path


def _extract_json_object(raw_text):
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start:end + 1]
    return json.loads(text)


def _call_llm_json(provider, api_key, model_name, prompt_text, file_bytes=None, file_mime=None):
    provider = (provider or "sarvam").strip().lower()
    if provider == "sarvam":
        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "api-subscription-key": api_key.strip(),
            "Content-Type": "application/json",
        }
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": "Return ONLY a single valid JSON object with no markdown fences and no extra prose."},
                {"role": "user", "content": prompt_text},
            ],
            "temperature": 0.0,
            "max_tokens": 8192,
        }
        resp = requests.post(
            "https://api.sarvam.ai/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=180,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Sarvam AI API error ({resp.status_code}): {resp.text[:400]}")
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        in_tok = usage.get("prompt_tokens", 0) or 0
        out_tok = usage.get("completion_tokens", 0) or 0
        return _extract_json_object(content), in_tok, out_tok
    else:
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=api_key.strip())
        contents = [prompt_text]
        if file_bytes and file_mime:
            contents.append(types.Part.from_bytes(data=file_bytes, mime_type=file_mime))
        resp = client.models.generate_content(
            model=model_name,
            contents=contents,
            config=types.GenerateContentConfig(temperature=0.0, response_mime_type="application/json"),
        )
        in_tok = getattr(resp.usage_metadata, "prompt_token_count", 0) or 0
        out_tok = getattr(resp.usage_metadata, "candidates_token_count", 0) or 0
        return _extract_json_object(resp.text), in_tok, out_tok

import time
from collections import defaultdict
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

USD_TO_INR = 92.84
PRICING_USD_PER_1M = {
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-4-hydrogen": (1.50, 7.50),
}

CANONICAL_REMEDIES = [
    "Aconitum Napellus", "Actaea Racemosa", "Aesculus Hippocastanum", "Aethusa Cynapium",
    "Agaricus Muscarius", "Agnus Castus", "Allium Cepa", "Aloe Socotrina", "Alumina",
    "Ambra Grisea", "Ammonium Carbonicum", "Ammonium Muriaticum", "Anacardium Orientale",
    "Antimonium Crudum", "Antimonium Tartaricum", "Apis Mellifica", "Apocynum Cannabinum",
    "Argentum Metallicum", "Argentum Nitricum", "Arnica Montana", "Arsenicum Album",
    "Arsenicum Iodatum", "Arum Triphyllum", "Asafoetida", "Aurum Metallicum", "Aurum Muriaticum",
    "Bacillinum", "Baptisia Tinctoria", "Baryta Carbonica", "Baryta Muriatica", "Belladonna",
    "Bellis Perennis", "Benzoicum Acidum", "Berberis Vulgaris", "Bismuthum", "Borax",
    "Bovista", "Bromium", "Bryonia Alba", "Bufo Rana", "Cactus Grandiflorus", "Cadmium Sulphuratum",
    "Caladium Seguinum", "Calcarea Arsenica", "Calcarea Carbonica", "Calcarea Fluorica",
    "Calcarea Phosphorica", "Calcarea Sulphurica", "Calendula Officinalis", "Camphora",
    "Cannabis Indica", "Cannabis Sativa", "Cantharis", "Capsicum", "Carbo Animalis",
    "Carbo Vegetabilis", "Carbolicum Acidum", "Carcinosinum", "Carduus Marianus", "Caulophyllum",
    "Causticum", "Cedron", "Chamomilla", "Chelidonium Majus", "Cicuta Virosa", "Cimicifuga",
    "Cina", "Cinchona Officinalis", "Cinnabaris", "Clematis Erecta", "Cocculus Indicus",
    "Coccus Cacti", "Coffea Cruda", "Colchicum Autumnale", "Collinsonia Canadensis",
    "Colocynthis", "Conium Maculatum", "Crocus Sativus", "Crotalus Horridus", "Croton Tiglium",
    "Cuprum Metallicum", "Cyclamen Europaeum", "Digitalis Purpurea", "Dioscorea Villosa",
    "Drosera Rotundifolia", "Dulcamara", "Echinacea", "Equisetum", "Eupatorium Perfoliatum",
    "Euphrasia Officinalis", "Ferrum Metallicum", "Ferrum Phosphoricum", "Fluoricum Acidum",
    "Formica Rufa", "Gambogia", "Gelsemium Sempervirens", "Glonoinum", "Graphites",
    "Gratiola", "Grindelia", "Guaiacum", "Hamamelis Virginica", "Helleborus Niger",
    "Helonias Dioica", "Hepar Sulphuris", "Hydrastis Canadensis", "Hydrocyanicum Acidum",
    "Hyoscyamus Niger", "Hypericum Perforatum", "Ignatia Amara", "Iodum", "Ipecacuanha",
    "Iris Versicolor", "Jalapa", "Kali Arsenicosum", "Kali Bichromicum", "Kali Bromatum",
    "Kali Carbonicum", "Kali Iodatum", "Kali Muriaticum", "Kali Nitricum", "Kali Phosphoricum",
    "Kali Sulphuricum", "Kalmia Latifolia", "Kreosotum", "Lac Caninum", "Lac Defloratum",
    "Lachesis Mutus", "Lapis Albus", "Laurocerasus", "Ledum Palustre", "Lilium Tigrinum",
    "Lithium Carbonicum", "Lobelia Inflata", "Lycopodium Clavatum", "Lyssinum",
    "Magnesia Carbonica", "Magnesia Muriatica", "Magnesia Phosphorica", "Mancinella",
    "Manganum Aceticum", "Medorrhinum", "Melilotus", "Menyanthes", "Mephitis",
    "Mercurius Corrosivus", "Mercurius Cyanatus", "Mercurius Dulcis", "Mercurius Iodatus Flavus",
    "Mercurius Iodatus Ruber", "Mercurius Solubilis", "Mercurius Vivus", "Mezereum",
    "Millefolium", "Moschus", "Murex Purpurea", "Muriaticum Acidum", "Naja Tripudians",
    "Natrum Arsenicum", "Natrum Carbonicum", "Natrum Muriaticum", "Natrum Phosphoricum",
    "Natrum Sulphuricum", "Nitricum Acidum", "Nux Moschata", "Nux Vomica", "Oleander",
    "Opium", "Oxalicum Acidum", "Paeonia", "Palladium", "Pareira Brava", "Paris Quadrifolia",
    "Petroleum", "Petroselinum", "Phosphoricum Acidum", "Phosphorus", "Physostigma",
    "Phytolacca Decandra", "Picricum Acidum", "Plantago Major", "Platina", "Plumbum Metallicum",
    "Podophyllum Peltatum", "Psorinum", "Pulsatilla Nigricans", "Pyrogenium", "Ranunculus Bulbosus",
    "Raphanus Sativus", "Ratanhia", "Rheum", "Rhododendron", "Rhus Toxicodendron",
    "Robinia", "Rumex Crispus", "Ruta Graveolens", "Sabadilla", "Sabal Serrulata",
    "Sabina", "Sambucus Nigra", "Sanguinaria Canadensis", "Sanicula Aqua", "Sarsaparilla",
    "Secale Cornutum", "Selenium", "Senecio Aureus", "Senega", "Sepia Officinalis",
    "Silicea Terra", "Spigelia Anthelmia", "Spongia Tosta", "Squilla Maritima",
    "Stannum Metallicum", "Staphysagria", "Stramonium", "Strontium Carbonicum",
    "Sulphur", "Sulphur Iodatum", "Sulphuricum Acidum", "Symphytum", "Syphilinum",
    "Tabacum", "Taraxacum", "Tarentula Cubensis", "Tarentula Hispanica", "Tellurium",
    "Terebinthina", "Teucrium", "Theridion", "Thlaspi Bursa Pastoris", "Thuja Occidentalis",
    "Trillium Pendulum", "Tuberculinum", "Urtica Urens", "Ustilago Maydis", "Valeriana",
    "Veratrum Album", "Veratrum Viride", "Verbascum", "Viburnum Opulus", "Vinca Minor",
    "Viola Odorata", "Viola Tricolor", "Vipera", "Wyethia", "Xanthoxylum", "Zincum Metallicum"
]

REMEDY_ALIASES = {
    "acon": "Aconitum Napellus", "aconite": "Aconitum Napellus", "apis": "Apis Mellifica",
    "arg nit": "Argentum Nitricum", "arnica": "Arnica Montana", "ars": "Arsenicum Album",
    "arsenicum": "Arsenicum Album", "aurum": "Aurum Metallicum", "baryta carb": "Baryta Carbonica",
    "bell": "Belladonna", "bry": "Bryonia Alba", "bryonia": "Bryonia Alba",
    "calc carb": "Calcarea Carbonica", "calc phos": "Calcarea Phosphorica",
    "calc fluor": "Calcarea Fluorica", "calc sulph": "Calcarea Sulphurica",
    "carbo veg": "Carbo Vegetabilis", "carcinosin": "Carcinosinum", "caust": "Causticum",
    "cham": "Chamomilla", "china": "Cinchona Officinalis", "coloc": "Colocynthis",
    "conium": "Conium Maculatum", "ferrum met": "Ferrum Metallicum", "ferrum phos": "Ferrum Phosphoricum",
    "gels": "Gelsemium Sempervirens", "graph": "Graphites", "hepar": "Hepar Sulphuris",
    "ign": "Ignatia Amara", "ignatia": "Ignatia Amara", "ipecac": "Ipecacuanha",
    "kali bich": "Kali Bichromicum", "kali carb": "Kali Carbonicum", "kali phos": "Kali Phosphoricum",
    "lac can": "Lac Caninum", "lach": "Lachesis Mutus", "lachesis": "Lachesis Mutus",
    "lyc": "Lycopodium Clavatum", "lycopodium": "Lycopodium Clavatum", "mag phos": "Magnesia Phosphorica",
    "med": "Medorrhinum", "merc": "Mercurius Solubilis", "mercurius": "Mercurius Solubilis",
    "nat mur": "Natrum Muriaticum", "nat sulph": "Natrum Sulphuricum", "nitric acid": "Nitricum Acidum",
    "nux vom": "Nux Vomica", "phos": "Phosphorus", "phos acid": "Phosphoricum Acidum",
    "plat": "Platina", "psor": "Psorinum", "puls": "Pulsatilla Nigricans",
    "pulsatilla": "Pulsatilla Nigricans", "rhus tox": "Rhus Toxicodendron",
    "sep": "Sepia Officinalis", "sepia": "Sepia Officinalis", "sil": "Silicea Terra",
    "silicea": "Silicea Terra", "staph": "Staphysagria", "sulph": "Sulphur",
    "syph": "Syphilinum", "thuja": "Thuja Occidentalis", "tub": "Tuberculinum",
    "zinc": "Zincum Metallicum"
}

REMEDY_LOOKUP = {}
for r in CANONICAL_REMEDIES:
    REMEDY_LOOKUP[r.lower()] = r
    first_word = r.split()[0].lower()
    if len(first_word) >= 5 and first_word not in (
        "calcarea", "kali", "natrum", "magnesia", "mercurius", "ferrum",
        "argentum", "arsenicum", "baryta", "carbo", "ammonium", "acidum",
        "lac", "nux", "rhus", "veratrum", "viola", "tarentula"
    ):
        REMEDY_LOOKUP.setdefault(first_word, r)
for k, v in REMEDY_ALIASES.items():
    REMEDY_LOOKUP[k.lower()] = v

SORTED_REMEDY_KEYS = sorted(REMEDY_LOOKUP.keys(), key=len, reverse=True)

INCOMPATIBLE_PAIRS = {
    "Lachesis Mutus": {"Sepia Officinalis", "Psorinum", "Ammonium Carbonicum", "Dulcamara", "Nitricum Acidum"},
    "Sepia Officinalis": {"Lachesis Mutus", "Bryonia Alba", "Pulsatilla Nigricans"},
    "Apis Mellifica": {"Rhus Toxicodendron"},
    "Rhus Toxicodendron": {"Apis Mellifica"},
    "Causticum": {"Phosphorus"},
    "Phosphorus": {"Causticum"},
    "Mercurius Solubilis": {"Silicea Terra"},
    "Silicea Terra": {"Mercurius Solubilis"},
    "Mercurius Vivus": {"Silicea Terra"},
    "Nux Vomica": {"Zincum Metallicum"},
    "Zincum Metallicum": {"Nux Vomica"},
    "Coffea Cruda": {"Ignatia Amara", "Cantharis", "Causticum", "Cocculus Indicus"},
    "Ignatia Amara": {"Coffea Cruda", "Nux Vomica", "Tabacum"},
    "Calcarea Carbonica": {"Bryonia Alba", "Kali Bichromicum"},
    "Bryonia Alba": {"Calcarea Carbonica"},
    "Baryta Carbonica": {"Calcarea Carbonica"},
}

CHILLY_REMEDIES = {
    "Arsenicum Album", "Baryta Carbonica", "Calcarea Carbonica", "Calcarea Phosphorica",
    "Capsicum", "Carbo Vegetabilis", "Causticum", "Cinchona Officinalis", "Dulcamara",
    "Ferrum Metallicum", "Graphites", "Hepar Sulphuris", "Ignatia Amara", "Kali Arsenicosum",
    "Kali Carbonicum", "Kali Phosphoricum", "Magnesia Carbonica", "Magnesia Phosphorica",
    "Nitricum Acidum", "Nux Moschata", "Nux Vomica", "Petroleum", "Phosphoricum Acidum",
    "Phosphorus", "Psorinum", "Rhus Toxicodendron", "Rumex Crispus", "Sabadilla",
    "Sepia Officinalis", "Silicea Terra", "Spigelia Anthelmia", "Staphysagria",
    "Strontium Carbonicum", "Thuja Occidentalis", "Zincum Metallicum"
}

HOT_REMEDIES = {
    "Apis Mellifica", "Argentum Nitricum", "Aurum Metallicum", "Bryonia Alba",
    "Fluoricum Acidum", "Glonoinum", "Iodum", "Kali Iodatum", "Kali Sulphuricum",
    "Lachesis Mutus", "Ledum Palustre", "Lilium Tigrinum", "Lycopodium Clavatum",
    "Medorrhinum", "Natrum Muriaticum", "Natrum Sulphuricum", "Opium", "Platina",
    "Pulsatilla Nigricans", "Sabina", "Secale Cornutum", "Sulphur", "Sulphur Iodatum",
    "Tuberculinum"
}

NOSODES = {
    "Tuberculinum", "Medorrhinum", "Psorinum", "Syphilinum", "Carcinosinum",
    "Bacillinum", "Pyrogenium", "Lyssinum"
}


def detect_remedy_heading(line_text):
    clean = re.sub(r"[^A-Za-z\s]", " ", line_text).strip()
    clean_lower = re.sub(r"\s+", " ", clean).lower()
    if not clean_lower or len(clean_lower) > 45:
        return None
    if clean_lower in REMEDY_LOOKUP:
        return REMEDY_LOOKUP[clean_lower]
    if len(line_text.strip()) <= 55:
        for key in SORTED_REMEDY_KEYS:
            if clean_lower == key or clean_lower.startswith(key + " "):
                if len(clean_lower.split()) <= 4:
                    return REMEDY_LOOKUP[key]
    return None


def get_db_stats(db_path):
    if not os.path.exists(db_path):
        return None
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    try:
        books = cur.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        lines = cur.execute("SELECT COUNT(*) FROM book_lines").fetchone()[0]
        words = cur.execute("SELECT COALESCE(SUM(words_count), 0) FROM books").fetchone()[0]
        remedies = cur.execute("SELECT COUNT(DISTINCT remedy) FROM book_lines").fetchone()[0]
        conn.close()
        return {"books": books, "lines": lines, "words": words, "remedies": remedies}
    except Exception:
        conn.close()
        return None


def index_local_books_folder(books_dir, db_path, progress_callback=None):
    t0 = time.time()
    target_files = []
    for root, _, filenames in os.walk(books_dir):
        for fn in sorted(filenames):
            ext = os.path.splitext(fn)[1].lower()
            if ext in (".txt", ".md", ".pdf"):
                target_files.append(os.path.join(root, fn))

    if not target_files:
        raise FileNotFoundError(f"No .txt, .md, or .pdf book files found inside '{books_dir}'.")

    if os.path.exists(db_path):
        os.remove(db_path)

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode = WAL;")
    cur.execute("PRAGMA synchronous = NORMAL;")
    cur.execute("""
        CREATE TABLE books (
            book_id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            folder TEXT,
            lines_count INTEGER,
            words_count INTEGER
        )
    """)
    cur.execute("""
        CREATE TABLE book_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER,
            book_title TEXT,
            folder TEXT,
            page_ref TEXT,
            line_no INTEGER,
            remedy TEXT,
            text TEXT
        )
    """)
    cur.execute("""
        CREATE VIRTUAL TABLE book_lines_fts USING fts5(
            text,
            remedy,
            book_title,
            content='book_lines',
            content_rowid='id',
            tokenize='porter unicode61'
        )
    """)

    total_lines = 0
    total_words = 0

    for idx, fpath in enumerate(target_files, start=1):
        title = os.path.basename(fpath)
        folder = os.path.relpath(os.path.dirname(fpath), books_dir)
        ext = os.path.splitext(title)[1].lower()
        if progress_callback:
            progress_callback(idx, len(target_files), title)

        sections = []
        if ext == ".pdf":
            reader = PdfReader(fpath)
            for p_idx, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                if txt.strip():
                    sections.append((f"Page {p_idx}", txt))
        else:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as fh:
                sections.append(("Text", fh.read()))

        cur.execute("INSERT INTO books (title, folder, lines_count, words_count) VALUES (?, ?, 0, 0)", (title, folder))
        book_id = cur.lastrowid
        current_remedy = "General / Philosophy"
        book_lines = 0
        book_words = 0
        batch = []

        for page_ref, raw_text in sections:
            for lno, line in enumerate(raw_text.splitlines(), start=1):
                cleaned = re.sub(r"\s+", " ", line).strip()
                if len(cleaned) < 3:
                    continue
                maybe_rem = detect_remedy_heading(cleaned)
                if maybe_rem:
                    current_remedy = maybe_rem
                batch.append((book_id, title, folder, page_ref, lno, current_remedy, cleaned))
                book_lines += 1
                book_words += len(cleaned.split())
                if len(batch) >= 5000:
                    cur.executemany(
                        "INSERT INTO book_lines (book_id, book_title, folder, page_ref, line_no, remedy, text) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        batch
                    )
                    batch.clear()
        if batch:
            cur.executemany(
                "INSERT INTO book_lines (book_id, book_title, folder, page_ref, line_no, remedy, text) VALUES (?, ?, ?, ?, ?, ?, ?)",
                batch
            )
        cur.execute("UPDATE books SET lines_count = ?, words_count = ? WHERE book_id = ?", (book_lines, book_words, book_id))
        total_lines += book_lines
        total_words += book_words

    cur.execute("INSERT INTO book_lines_fts(book_lines_fts) VALUES('rebuild');")
    cur.execute("CREATE INDEX idx_book_lines_remedy ON book_lines(remedy);")
    conn.commit()
    remedies = cur.execute("SELECT COUNT(DISTINCT remedy) FROM book_lines").fetchone()[0]
    conn.close()
    return {
        "books": len(target_files),
        "lines": total_lines,
        "words": total_words,
        "remedies": remedies,
        "seconds": round(time.time() - t0, 1)
    }


def sanitize_fts_query(q):
    tokens = re.findall(r"[A-Za-z0-9]+", q.lower())
    stop = {"the", "and", "with", "from", "for", "that", "this", "very", "more", "most", "after", "before"}
    keep = [t for t in tokens if len(t) >= 3 and t not in stop]
    if not keep:
        keep = [t for t in tokens if len(t) >= 2]
    return " AND ".join(keep[:4]) if keep else ""


def sanitize_fts_or_query(q):
    tokens = re.findall(r"[A-Za-z0-9]+", q.lower())
    keep = [t for t in tokens if len(t) >= 4]
    return " OR ".join(keep[:4]) if keep else ""


def build_pdf_bytes(md_text, doc_title):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        leftMargin=16 * mm, rightMargin=16 * mm,
        topMargin=16 * mm, bottomMargin=16 * mm
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("TitleCustom", parent=styles["Heading1"], fontSize=14, textColor=colors.HexColor("#1B365D"), spaceAfter=8)
    h2_style = ParagraphStyle("H2Custom", parent=styles["Heading2"], fontSize=11.5, textColor=colors.HexColor("#2C5282"), spaceBefore=8, spaceAfter=4)
    body_style = ParagraphStyle("BodyCustom", parent=styles["BodyText"], fontSize=9.5, leading=13.5, spaceAfter=4)

    story = [Paragraph(doc_title, title_style), Spacer(1, 4)]
    for raw_line in md_text.splitlines():
        line = raw_line.strip()
        if not line:
            story.append(Spacer(1, 3))
            continue
        safe = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        safe = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", safe)
        safe = re.sub(r"\*(.+?)\*", r"<i>\1</i>", safe)
        if safe.startswith("### ") or safe.startswith("## ") or safe.startswith("# "):
            story.append(Paragraph(re.sub(r"^#+\s*", "", safe), h2_style))
        elif safe.startswith("- ") or safe.startswith("* "):
            story.append(Paragraph("&bull; " + safe[2:], body_style))
        else:
            story.append(Paragraph(safe, body_style))
    doc.build(story)
    return buf.getvalue()


def analyze_patient_case(
    api_key,
    model_name,
    db_path,
    file_bytes=None,
    file_mime=None,
    case_text="",
    extra_comments="",
    provider="sarvam"
):
    ensure_db_ready(db_path)
    if not os.path.exists(db_path):
        raise RuntimeError(
            "Classical 28-volume database not found. Upload db_parts/classical_28vols.db.gz.part1 "
            "to part3 next to app.py so ensure_db_ready() can rebuild classical_28vols.db."
        )

    combined_text = (case_text or "").strip()
    if extra_comments and extra_comments.strip():
        combined_text = (combined_text + "\n\nADDITIONAL OPEN COMMENTS:\n" + extra_comments.strip()).strip()

    # Stage 1: Parse filled V4 sheet (Men's / Women's / Children's) + open comments
    parse_prompt = """You are a classical homeopathy intake parser. Extract all clinical facts from this filled V4 Case-Taking Sheet (Men's, Women's, or Children's Edition) AND any open comments or newly described diseases.
Return ONLY valid JSON with these exact keys:
{
  "patient_name": "string",
  "age_sex": "string",
  "edition": "Men's Edition | Women's Edition | Children's Edition",
  "case_type": "Acute | Chronic | Deep Chronic Constitutional",
  "thermal_state": "Chilly | Hot | Ambithermal | Unknown",
  "thermal_details": "string",
  "recent_homeopathic_remedies": ["Canonical Remedy Name if any"],
  "suppressions_and_root_triggers": ["short clinical phrase"],
  "mental_generals": ["short clinical phrase"],
  "pqrs_modalities": ["short clinical phrase"],
  "chief_complaints_and_open_comments": ["short clinical phrase"],
  "miasmatic_clues": ["short clinical phrase"],
  "red_flags_and_pathology": ["short clinical phrase"],
  "low_vitality_or_advanced_pathology": true or false,
  "search_queries": [
    {"weight": 3, "category": "Thermal/General", "query": "2 to 4 word classical phrase"},
    {"weight": 3, "category": "Mental", "query": "..."},
    {"weight": 3, "category": "PQRS", "query": "..."},
    {"weight": 2, "category": "Chief/OpenComment", "query": "..."},
    {"weight": 2, "category": "Trigger/Suppression", "query": "..."}
  ]
}
Include 18 to 24 high-value classical search_queries covering EVERY chief complaint, open comment, thermal, mental, sleep/dream, food, and PQRS modality."""

    full_parse_prompt = parse_prompt + ("\n\nPATIENT CASE SHEET:\n" + combined_text if combined_text else "")
    case_json, in_1, out_1 = _call_llm_json(
        provider=provider,
        api_key=api_key,
        model_name=model_name,
        prompt_text=full_parse_prompt,
        file_bytes=file_bytes if provider == "gemini" else None,
        file_mime=file_mime if provider == "gemini" else None,
    )

    # Stage 2: 100% deterministic line-by-line scan across classical_28vols.db
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    total_books = cur.execute("SELECT COUNT(*) FROM books").fetchone()[0]
    total_lines = cur.execute("SELECT COUNT(*) FROM book_lines").fetchone()[0]

    remedy_scores = defaultdict(float)
    remedy_categories = defaultdict(set)
    remedy_evidence = defaultdict(list)

    for sq in case_json.get("search_queries", []):
        raw_q = sq.get("query", "")
        weight = float(sq.get("weight", 2))
        cat = sq.get("category", "Symptom")
        fts_q = sanitize_fts_query(raw_q)
        if not fts_q:
            continue
        rows = []
        try:
            rows = cur.execute("""
                SELECT bl.remedy, bl.book_title, bl.page_ref, bl.line_no, bl.text, bm25(book_lines_fts) AS rank
                FROM book_lines_fts
                JOIN book_lines bl ON bl.id = book_lines_fts.rowid
                WHERE book_lines_fts MATCH ? AND bl.remedy != 'General / Philosophy'
                ORDER BY rank LIMIT 80
            """, (fts_q,)).fetchall()
        except Exception:
            rows = []

        if len(rows) < 5:
            or_q = sanitize_fts_or_query(raw_q)
            if or_q:
                try:
                    rows = cur.execute("""
                        SELECT bl.remedy, bl.book_title, bl.page_ref, bl.line_no, bl.text, bm25(book_lines_fts) AS rank
                        FROM book_lines_fts
                        JOIN book_lines bl ON bl.id = book_lines_fts.rowid
                        WHERE book_lines_fts MATCH ? AND bl.remedy != 'General / Philosophy'
                        ORDER BY rank LIMIT 60
                    """, (or_q,)).fetchall()
                except Exception:
                    rows = []

        seen = set()
        for rem, book_title, page_ref, line_no, text_line, _ in rows:
            if rem not in seen:
                remedy_scores[rem] += weight * 3.0
                seen.add(rem)
                remedy_categories[rem].add(cat)
                if len(remedy_evidence[rem]) < 10:
                    remedy_evidence[rem].append({
                        "query": raw_q,
                        "category": cat,
                        "book": book_title,
                        "loc": f"{page_ref}, Line {line_no}",
                        "quote": text_line[:240]
                    })
            else:
                remedy_scores[rem] += weight * 0.25
    conn.close()

    # Hard Gates A to D
    thermal = (case_json.get("thermal_state") or "Unknown").strip().lower()
    recent_rems = set()
    for r in (case_json.get("recent_homeopathic_remedies") or []):
        rl = r.strip().lower()
        for k, v in REMEDY_LOOKUP.items():
            if k in rl or rl in v.lower():
                recent_rems.add(v)

    blocked_incompat = {}
    for rec in recent_rems:
        for inc in INCOMPATIBLE_PAIRS.get(rec, set()):
            blocked_incompat[inc] = rec

    candidates = []
    for rem, raw_score in remedy_scores.items():
        if rem in blocked_incompat:
            continue
        score = raw_score + len(remedy_categories[rem]) * 4.5
        thermal_note = "Neutral/Flexible"
        if thermal == "chilly":
            if rem in CHILLY_REMEDIES:
                score *= 1.25
                thermal_note = "Matches Chilly Thermal"
            elif rem in HOT_REMEDIES:
                score *= 0.55
                thermal_note = "Thermal Mismatch (Hot Remedy vs Chilly Patient)"
        elif thermal == "hot":
            if rem in HOT_REMEDIES:
                score *= 1.25
                thermal_note = "Matches Hot Thermal"
            elif rem in CHILLY_REMEDIES:
                score *= 0.55
                thermal_note = "Thermal Mismatch (Chilly Remedy vs Hot Patient)"

        candidates.append({
            "remedy": rem,
            "raw_score": round(score, 2),
            "is_nosode": rem in NOSODES,
            "categories_covered": sorted(list(remedy_categories[rem])),
            "thermal_note": thermal_note,
            "evidence": remedy_evidence[rem][:8]
        })

    candidates.sort(key=lambda x: (-x["raw_score"], x["remedy"]))
    max_raw = candidates[0]["raw_score"] if candidates else 1.0
    for c in candidates:
        c["score_100"] = round((c["raw_score"] / max_raw) * 96.0, 1)

    non_nosodes = [c for c in candidates if not c["is_nosode"]]
    nosodes = [c for c in candidates if c["is_nosode"]]
    locked_top_3 = []
    if len(non_nosodes) >= 1:
        c1 = dict(non_nosodes[0]); c1["slot"] = "#1 Primary Constitutional Match"
        locked_top_3.append(c1)
    if len(non_nosodes) >= 2:
        c2 = dict(non_nosodes[1]); c2["slot"] = "#2 Constitutional Differential"
        locked_top_3.append(c2)
    if len(non_nosodes) >= 2 and nosodes:
        c3 = dict(nosodes[0]); c3["slot"] = "#3 Deep Intercurrent / Block-Clearer Nosode"
        locked_top_3.append(c3)
    elif len(non_nosodes) >= 3:
        c3 = dict(non_nosodes[2]); c3["slot"] = "#3 Deep Intercurrent / Backup Constitutional"
        locked_top_3.append(c3)

    # Stage 3: Generate exact Output 1 + Output 2 (temperature = 0)
    writer_prompt = f"""You are the Homeopathy Software Expert classical clinical writer.
CRITICAL RULES:
1. NEVER use em dashes (the long dash character) anywhere in your output. Use commas, colons, parentheses, or hyphens instead.
2. Prescribe and analyze ONLY the 3 locked remedies below (strictly 3 remedies total, NEVER 4, 5, or 6).
3. Enforce the Single-Remedy Rule (never combine remedies).
4. Ground every remedy explanation in the verbatim classical book passages provided below, citing exact Book Title and Page/Line.
5. Include any Gate B Classical Incompatibility Alerts provided.
6. Return ONLY valid JSON with two keys: "output_1_doctor_markdown" and "output_2_patient_markdown".

FORMAT FOR "output_1_doctor_markdown":
- Section 1: Case Header, Edition & Ticks Verification
- Section 2: Ranked Totality of Symptoms
- Section 3: Top 3 Indicated Remedies ONLY (with Classical Grounding + Incompatibility Alert)
- Section 4: Remedy Differentiation & 2 Quick Tie-Breaker Questions
- Section 5: Complete Classical Prescription Plan (Single Remedy Only, Organon §§245-248, Day-28 Follow-Up, Red-Flag Safety & Diagnostic Workup)

FORMAT FOR "output_2_patient_markdown":
- Complete Medicine List (3 Bottles Total: Bottle 1 Main, Bottle 2 Block-Clearing Backup, Bottle 3 Alternative Backup; size 30 white pills)
- Before Starting (washout rules)
- Month 1 (Days 1 to 28): Bottle 1 Only
- Day 28 Decision Guide: What to Take Next (4 IF-THEN branches)
- Basic Daily Rules & Essential Health Checks

PARSED CASE JSON:
{json.dumps(case_json, indent=2)}

LOCKED TOP 3 REMEDIES & VERBATIM BOOK EVIDENCE:
{json.dumps(locked_top_3, indent=2)}

GATE B INCOMPATIBILITY BLOCKS:
{json.dumps(blocked_incompat, indent=2)}
"""
    out_json, in_2, out_2 = _call_llm_json(
        provider=provider,
        api_key=api_key,
        model_name=model_name,
        prompt_text=writer_prompt,
    )

    out1_md = out_json["output_1_doctor_markdown"].replace("\u2014", " - ")
    out2_md = out_json["output_2_patient_markdown"].replace("\u2014", " - ")

    total_in = in_1 + in_2
    total_out = out_1 + out_2
    if (provider or "").lower() == "sarvam":
        # Sarvam 105B introductory INR pricing: INR 10 / 1M input, INR 25 / 1M output
        cost_inr = (total_in / 1_000_000) * 10.0 + (total_out / 1_000_000) * 25.0
    else:
        in_rate, out_rate = PRICING_USD_PER_1M.get(model_name, (1.50, 7.50))
        cost_inr = ((total_in / 1_000_000) * in_rate + (total_out / 1_000_000) * out_rate) * 92.82

    patient_name = case_json.get("patient_name") or "Patient"
    safe_name = re.sub(r"[^A-Za-z0-9]+", "_", patient_name).strip("_") or "Patient"

    return {
        "patient_name": patient_name,
        "safe_name": safe_name,
        "edition": case_json.get("edition", "V4 Sheet"),
        "books_scanned": total_books,
        "lines_scanned": total_lines,
        "locked_top_3": locked_top_3,
        "blocked_incompat": blocked_incompat,
        "output_1_md": out1_md,
        "output_2_md": out2_md,
        "output_1_pdf": build_pdf_bytes(out1_md, f"Output 1: Doctor's Clinical Analysis Sheet - {patient_name}"),
        "output_2_pdf": build_pdf_bytes(out2_md, f"Output 2: Patient Return Sheet - {patient_name}"),
        "tokens_in": total_in,
        "tokens_out": total_out,
        "cost_inr": round(cost_inr, 2),
    }
