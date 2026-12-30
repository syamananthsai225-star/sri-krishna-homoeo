import io
import json
import os
import re
import sqlite3
import gzip
import glob
import requests

def ensure_db_ready(db_path="classical_28vols_v2.db", parts_dir="db_parts"):
    """Reconstruct classical_28vols_v2.db from compressed GitHub-safe parts if needed."""
    if os.path.exists(db_path) and os.path.getsize(db_path) > 10_000_000:
        return db_path
    parts = sorted(glob.glob(os.path.join(parts_dir, "classical_28vols.db.gz.part*")))
    if not parts:
        parts = sorted(glob.glob("classical_28vols.db.gz.part*"))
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
    provider = (provider or "deepseek").strip().lower()
    if provider == "deepseek":
        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model_name or "deepseek-flash",
            "messages": [
                {"role": "system", "content": "Return ONLY a single valid JSON object with no markdown fences and no extra prose."},
                {"role": "user", "content": prompt_text},
            ],
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "max_tokens": 8192,
        }
        resp = requests.post(
            "https://api.deepseek.com/chat/completions",
            headers=headers,
            json=payload,
            timeout=180,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"DeepSeek API error ({resp.status_code}): {resp.text[:400]}")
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
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle, HRFlowable
from reportlab.pdfgen import canvas as pdfcanvas

USD_TO_INR = 92.84
PRICING_USD_PER_1M = {
    "deepseek-flash": (0.30, 1.20),
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-4-neon": (3.00, 15.00),
    "gemini-4-carbon": (4.00, 20.00),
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
    "Apis Mellifica", "Aurum Metallicum", "Bryonia Alba",
    "Fluoricum Acidum", "Glonoinum", "Iodum", "Kali Iodatum", "Kali Sulphuricum",
    "Lachesis Mutus", "Ledum Palustre", "Lilium Tigrinum", "Lycopodium Clavatum",
    "Medorrhinum", "Natrum Sulphuricum", "Opium", "Platina",
    "Pulsatilla Nigricans", "Sabina", "Secale Cornutum", "Sulphur", "Sulphur Iodatum"
}

NOSODES = {
    "Tuberculinum", "Medorrhinum", "Psorinum", "Syphilinum", "Carcinosinum",
    "Bacillinum", "Pyrogenium", "Lyssinum"
}


# ---------------------------------------------------------------------------
# Strict remedy chapter detection, folder separation and database re-tagging
# ---------------------------------------------------------------------------

# Full classical spellings / unambiguous full names only.  Three or four letter
# abbreviations ("phos.", "ars.", "zinc." ...) are NEVER used to switch a chapter.
FULL_ALIASES = {
    "staphisagria": "Staphysagria",
    "natrum mur": "Natrum Muriaticum",
    "natr mur": "Natrum Muriaticum",
    "calcarea phos": "Calcarea Phosphorica",
    "calcarea ostrearum": "Calcarea Carbonica",
    "calcarea ostr": "Calcarea Carbonica",
    "silica": "Silicea Terra",
    "silicea": "Silicea Terra",
    "zincum": "Zincum Metallicum",
    "sulfur": "Sulphur",
    "arsenicum": "Arsenicum Album",
    "hepar sulph": "Hepar Sulphuris",
    "hepar sulphuris": "Hepar Sulphuris",
    "aconite": "Aconitum Napellus",
    "china": "Cinchona Officinalis",
    "china officinalis": "Cinchona Officinalis",
    "colocynth": "Colocynthis",
    "pulsatilla": "Pulsatilla Nigricans",
    "sepia": "Sepia Officinalis",
    "thuja": "Thuja Occidentalis",
    "spongia": "Spongia Tosta",
    "rhus tox": "Rhus Toxicodendron",
    "nux vomica": "Nux Vomica",
    "veratrum": "Veratrum Album",
    "calcarea": None,
}

# Lookup used ONLY by the strict heading detector: full canonical names plus the
# full classical spellings above.  Abbreviation aliases (REMEDY_ALIASES) are
# deliberately excluded here.
STRICT_HEADING_LOOKUP = {r.lower(): r for r in CANONICAL_REMEDIES}
for _k, _v in FULL_ALIASES.items():
    if _v:
        STRICT_HEADING_LOOKUP[_k] = _v

CROSS_REF_WORDS = (
    "compare", "relations", "antidotes", "compatible", "complementary",
    "followed", "page", "chapter", "index", "contents",
)

SECTION_HEADINGS = {
    "MIND", "HEAD", "EYES", "EARS", "NOSE", "FACE", "MOUTH", "THROAT", "STOMACH",
    "ABDOMEN", "STOOL", "URINE", "MALE", "FEMALE", "RESPIRATORY", "CHEST", "HEART",
    "BACK", "EXTREMITIES", "SLEEP", "FEVER", "SKIN", "GENERALITIES", "GENERALS",
    "MODALITIES", "RELATIONS", "CLINICAL", "SYMPTOMS", "CHARACTERISTICS", "DOSE",
    "COMPARE", "ANTIDOTES", "KEYNOTES",
}

UNLISTED_CAPS_RE = re.compile(r"^[A-Z][A-Z\s\-]{4,28}\.?$")

VOLUME_BOUNDS = [
    ("13_Dictionary_MM_Clarke_Vol1", "A", "H"),
    ("13_Dictionary_MM_Clarke_Vol2", "I", "P"),
    ("13_Dictionary_MM_Clarke_Vol3", "Q", "Z"),
    ("16_Guiding_Symptoms_Hering_Vol01", "A", "A"),
    ("16_Guiding_Symptoms_Hering_Vol02", "A", "B"),
    ("16_Guiding_Symptoms_Hering_Vol03", "B", "C"),
    ("16_Guiding_Symptoms_Hering_Vol04", "C", "C"),
    ("16_Guiding_Symptoms_Hering_Vol05", "C", "H"),
    ("16_Guiding_Symptoms_Hering_Vol06", "H", "L"),
    ("16_Guiding_Symptoms_Hering_Vol07", "L", "N"),
    ("16_Guiding_Symptoms_Hering_Vol08", "N", "P"),
    ("16_Guiding_Symptoms_Hering_Vol09", "P", "S"),
    ("16_Guiding_Symptoms_Hering_Vol10", "S", "Z"),
]

ORGANON_PREFIXES = (
    "01_Organon", "02_Lectures_on_Homoeopathic_Philosophy", "03_Genius_of_Homoeopathy",
    "11_Chronic_Diseases_Theory", "12_Principles_and_Art_of_Cure",
)
REPERTORY_PREFIXES = (
    "08_Repertory_Kent_Vol1", "08_Repertory_Kent_Vol2", "09_BBCR_Boenninghausen",
)
RELATIONSHIP_PREFIX = "10_Relationship_of_Remedies"
BOERICKE_PREFIX = "04_Pocket_Manual"


def classify_book(title):
    """Return (folder, mode) for a book title.

    folder is the canonical library folder (Organon / Repertory / Materia Medica)
    and mode is the tagging strategy to apply to its lines.
    """
    t = (title or "").strip()
    if t.startswith(ORGANON_PREFIXES):
        return "Organon", "philosophy"
    if t.startswith(REPERTORY_PREFIXES):
        return "Repertory", "repertory"
    if t.startswith(RELATIONSHIP_PREFIX):
        return "Materia Medica", "philosophy"
    if t.startswith(BOERICKE_PREFIX):
        return "Materia Medica", "boericke"
    return "Materia Medica", "materia_medica"


def volume_bounds(title):
    """Alphabetical bound (lo, hi) for multi-volume materia medicas, else None."""
    t = (title or "").strip()
    for prefix, lo, hi in VOLUME_BOUNDS:
        if t.startswith(prefix):
            return lo, hi
    return None


def _heading_key(raw):
    core = raw.strip().replace("\ufeff", "")
    core = re.sub(r"^[\W\d_]+", "", core)
    core = re.sub(r"[\W\d_]+$", "", core)
    core = re.sub(r"[^A-Za-z\s]", " ", core)
    return re.sub(r"\s+", " ", core).strip().lower()


_FUZZY_HEADING_CACHE = {}


def _fuzzy_heading_remedy(key):
    """OCR-tolerant match for ALL-CAPS running headers only (e.g. "ACONTTUM
    NAPELLUS").  Accepts only a near-exact, unambiguous canonical name."""
    import difflib
    k = re.sub(r"[^a-z]", "", key)
    if len(k) < 5:
        return None
    if k in _FUZZY_HEADING_CACHE:
        return _FUZZY_HEADING_CACHE[k]
    best_r, best_name, second_r = 0.0, None, 0.0
    for name in CANONICAL_REMEDIES:
        n = re.sub(r"[^a-z]", "", name.lower())
        r = difflib.SequenceMatcher(None, k, n).ratio()
        if r > best_r:
            second_r = best_r
            best_r, best_name = r, name
        elif r > second_r:
            second_r = r
    ok = False
    if best_name and best_r >= 0.90 and (best_r - second_r) >= 0.06:
        nlen = len(re.sub(r"[^a-z]", "", best_name.lower()))
        ok = abs(len(k) - nlen) <= 3
    res = best_name if ok else None
    _FUZZY_HEADING_CACHE[k] = res
    return res


def detect_remedy_heading(line_text, bounds=None):
    """Strict remedy chapter-heading detector.

    * ALL-CAPS headings are accepted even when a page number leads or trails
      ("460 NATRUM MURIATICUM", "NATRUM MURIATICUM 461", "69 ARSENICUM.").
    * Title-Case headings are accepted only when the line carries no digit.
    * Lines with "(", ")", ":", ";" or cross-reference words are rejected.
    * Only full canonical names / unambiguous full classical spellings match.
    * When `bounds` (lo, hi) is given the remedy must sit inside that volume.
    """
    raw = (line_text or "").strip()
    if not raw or len(raw) > 60:
        return None
    if any(ch in raw for ch in "():;"):
        return None
    low = raw.lower()
    for w in CROSS_REF_WORDS:
        if w in low:
            return None
    letters = re.sub(r"[^A-Za-z]", "", raw)
    if len(letters) < 4:
        return None
    is_caps = letters.isupper()
    has_digit = any(ch.isdigit() for ch in raw)
    if has_digit and not is_caps:
        return None
    key = _heading_key(raw)
    if not key or len(key.split()) > 4:
        return None
    remedy = STRICT_HEADING_LOOKUP.get(key)
    if not remedy and is_caps:
        remedy = _fuzzy_heading_remedy(key)
    if not remedy:
        return None
    if bounds:
        lo, hi = bounds
        first = remedy[0].upper()
        if not (lo <= first <= hi):
            return None
    return remedy


def is_unlisted_caps_heading(line_text):
    """True for a standalone ALL-CAPS heading that is not a remedy or a section."""
    s = (line_text or "").strip()
    if not s or not UNLISTED_CAPS_RE.match(s):
        return False
    key = re.sub(r"[^A-Z\s\-]", " ", s).strip()
    key = re.sub(r"\s+", " ", key)
    if not key:
        return False
    if _heading_key(s) in STRICT_HEADING_LOOKUP:
        return False
    if key in SECTION_HEADINGS:
        return False
    return True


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


_TITLE_STOP = {"the", "of", "our", "and", "with", "in", "to", "for", "by", "an", "ed", "vol", "on"}


def _title_words(title):
    t = re.sub(r"\.(txt|pdf|md)$", "", (title or "").lower())
    return {w for w in re.findall(r"[a-z]+", t) if len(w) >= 3 and w not in _TITLE_STOP}


def _is_running_header(line_text, title_words):
    """True when an ALL-CAPS line is just this book's own running header
    (e.g. "A CLINICAL MATERIA MEDICA." in Farrington, "GUIDING SYMPTOMS")."""
    if not title_words:
        return False
    toks = [w.lower() for w in re.findall(r"[A-Za-z]+", line_text or "")
            if len(w) >= 3 and w.lower() not in _TITLE_STOP]
    if not toks:
        return True
    hits = sum(1 for w in toks if w in title_words)
    return (hits / float(len(toks))) >= 0.5


def _tag_book_lines(rows, mode, bounds, title=""):
    """Yield (id, remedy) for one book's lines given its tagging mode."""
    current = "General / Philosophy"
    boundary = None
    twords = _title_words(title)
    if mode == "boericke":
        for _id, lno, txt in rows:
            if (txt or "").strip().upper() == "REPERTORY" and lno and lno > 20000:
                boundary = lno
                break
    out = []
    for _id, lno, txt in rows:
        if mode == "philosophy":
            remedy = "General / Philosophy"
        elif mode == "repertory":
            remedy = "Repertory Rubric"
        elif mode == "boericke" and boundary is not None and lno is not None and lno >= boundary:
            remedy = "Repertory Rubric"
        else:
            heading = detect_remedy_heading(txt, bounds=bounds)
            if heading is not None:
                current = heading
            elif _is_running_header(txt, twords):
                pass
            elif is_unlisted_caps_heading(txt):
                current = "General / Philosophy"
            remedy = current
        out.append((_id, remedy))
    return out


def retag_database(db_path="classical_28vols_v2.db"):
    """Re-tag every book_lines row with folder separation and chapter locking."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    books = cur.execute("SELECT book_id, title FROM books ORDER BY book_id").fetchall()
    for book_id, title in books:
        folder, mode = classify_book(title)
        bounds = volume_bounds(title)
        rows = cur.execute(
            "SELECT id, line_no, text FROM book_lines WHERE book_id=? ORDER BY id", (book_id,)
        ).fetchall()
        tagged = _tag_book_lines(rows, mode, bounds, title)
        cur.executemany(
            "UPDATE book_lines SET remedy=?, folder=? WHERE id=?",
            [(rem, folder, _id) for _id, rem in tagged],
        )
        cur.execute("UPDATE books SET folder=? WHERE book_id=?", (folder, book_id))
        conn.commit()
    cur.execute("INSERT INTO book_lines_fts(book_lines_fts) VALUES('rebuild')")
    conn.commit()
    conn.close()
    return get_db_stats(db_path)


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
        folder, mode = classify_book(title)
        bounds = volume_bounds(title)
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

        staged = []  # (page_ref, line_no, text)
        for page_ref, raw_text in sections:
            for lno, line in enumerate(raw_text.splitlines(), start=1):
                cleaned = re.sub(r"\s+", " ", line).strip()
                if len(cleaned) < 3:
                    continue
                staged.append((page_ref, lno, cleaned))

        rows = [(i, s[1], s[2]) for i, s in enumerate(staged, start=1)]
        tagged = _tag_book_lines(rows, mode, bounds, title)

        batch = []
        book_lines = 0
        book_words = 0
        for (i, (page_ref, lno, cleaned)), (_id, remedy) in zip(enumerate(staged, start=1), tagged):
            batch.append((book_id, title, folder, page_ref, lno, remedy, cleaned))
            book_lines += 1
            book_words += len(cleaned.split())
            if len(batch) >= 5000:
                cur.executemany(
                    "INSERT INTO book_lines (book_id, book_title, folder, page_ref, line_no, remedy, text) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    batch,
                )
                batch.clear()
        if batch:
            cur.executemany(
                "INSERT INTO book_lines (book_id, book_title, folder, page_ref, line_no, remedy, text) VALUES (?, ?, ?, ?, ?, ?, ?)",
                batch,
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
        "seconds": round(time.time() - t0, 1),
    }


# ---------------------------------------------------------------------------
# FTS query helpers
# ---------------------------------------------------------------------------

FTS_STOP = {"the", "and", "with", "from", "for", "that", "this", "very", "more", "most", "after", "before"}


def sanitize_fts_query(q):
    tokens = re.findall(r"[A-Za-z0-9]+", q.lower())
    keep = [t for t in tokens if len(t) >= 3 and t not in FTS_STOP]
    if not keep:
        keep = [t for t in tokens if len(t) >= 2]
    return " AND ".join(keep[:4]) if keep else ""


def two_term_fallback_query(q):
    """Fallback used when a strict AND query is too narrow: the two longest
    (rarest) symptom words joined with AND.  Never a single-word OR query."""
    tokens = re.findall(r"[A-Za-z0-9]+", q.lower())
    keep = [t for t in tokens if len(t) >= 3 and t not in FTS_STOP]
    if len(keep) < 2:
        return ""
    keep = sorted(set(keep), key=len, reverse=True)[:2]
    if len(keep) < 2:
        return ""
    return " AND ".join(keep)


# ---------------------------------------------------------------------------
# Repertory rubric parser (Track A)
# ---------------------------------------------------------------------------

REPERTORY_ABBR = {
    "acon": "Aconitum Napellus", "aeon": "Aconitum Napellus", "agar": "Agaricus Muscarius",
    "agn": "Agnus Castus", "alum": "Alumina", "am-c": "Ammonium Carbonicum",
    "am-m": "Ammonium Muriaticum", "anac": "Anacardium Orientale",
    "ant-c": "Antimonium Crudum", "ant-t": "Antimonium Tartaricum", "apis": "Apis Mellifica",
    "arg-met": "Argentum Metallicum", "arg-n": "Argentum Nitricum", "arn": "Arnica Montana",
    "ars": "Arsenicum Album", "ars-i": "Arsenicum Iodatum", "aur": "Aurum Metallicum",
    "aur-m": "Aurum Muriaticum", "bar-c": "Baryta Carbonica", "bar-m": "Baryta Muriatica",
    "bell": "Belladonna", "bov": "Bovista", "brom": "Bromium", "bry": "Bryonia Alba",
    "calc": "Calcarea Carbonica", "calc-p": "Calcarea Phosphorica",
    "calc-ph": "Calcarea Phosphorica", "calc-f": "Calcarea Fluorica",
    "calc-s": "Calcarea Sulphurica", "camph": "Camphora", "cann-i": "Cannabis Indica",
    "cann-s": "Cannabis Sativa", "canth": "Cantharis", "caps": "Capsicum",
    "carb-ac": "Carbolicum Acidum", "carb-an": "Carbo Animalis",
    "carb-v": "Carbo Vegetabilis", "caust": "Causticum", "chel": "Chelidonium Majus",
    "chin": "Cinchona Officinalis", "cic": "Cicuta Virosa", "cimic": "Cimicifuga",
    "cina": "Cina", "coc-c": "Coccus Cacti", "coccul": "Cocculus Indicus",
    "coff": "Coffea Cruda", "colch": "Colchicum Autumnale", "coloc": "Colocynthis",
    "con": "Conium Maculatum", "crot-c": "Croton Tiglium", "crot-h": "Crotalus Horridus",
    "cupr": "Cuprum Metallicum", "dig": "Digitalis Purpurea", "dros": "Drosera Rotundifolia",
    "dulc": "Dulcamara", "ferr": "Ferrum Metallicum", "ferr-p": "Ferrum Phosphoricum",
    "ferr-m": "Ferrum Metallicum", "fl-ac": "Fluoricum Acidum", "gels": "Gelsemium Sempervirens",
    "glon": "Glonoinum", "graph": "Graphites", "grat": "Gratiola", "guaj": "Guaiacum",
    "ham": "Hamamelis Virginica", "hell": "Helleborus Niger", "hep": "Hepar Sulphuris",
    "hydr": "Hydrastis Canadensis", "hyos": "Hyoscyamus Niger", "hyper": "Hypericum Perforatum",
    "ign": "Ignatia Amara", "iod": "Iodum", "ip": "Ipecacuanha", "kali-ar": "Kali Arsenicosum",
    "kali-bi": "Kali Bichromicum", "kali-br": "Kali Bromatum", "kali-c": "Kali Carbonicum",
    "kali-i": "Kali Iodatum", "kali-m": "Kali Muriaticum", "kali-n": "Kali Nitricum",
    "kali-p": "Kali Phosphoricum", "kali-s": "Kali Sulphuricum", "kalm": "Kalmia Latifolia",
    "kreos": "Kreosotum", "lac-c": "Lac Caninum", "lac-d": "Lac Defloratum",
    "lach": "Lachesis Mutus", "led": "Ledum Palustre", "lil-t": "Lilium Tigrinum",
    "lith": "Lithium Carbonicum", "lob": "Lobelia Inflata", "lyc": "Lycopodium Clavatum",
    "mag-c": "Magnesia Carbonica", "mag-m": "Magnesia Muriatica",
    "mag-p": "Magnesia Phosphorica", "mang": "Manganum Aceticum", "med": "Medorrhinum",
    "merc": "Mercurius Solubilis", "merc-c": "Mercurius Corrosivus",
    "merc-d": "Mercurius Dulcis", "merc-i-f": "Mercurius Iodatus Flavus",
    "merc-i-r": "Mercurius Iodatus Ruber", "mez": "Mezereum", "mill": "Millefolium",
    "mosch": "Moschus", "mur-ac": "Muriaticum Acidum", "naja": "Naja Tripudians",
    "nat-c": "Natrum Carbonicum", "nat-m": "Natrum Muriaticum",
    "nat-p": "Natrum Phosphoricum", "nat-s": "Natrum Sulphuricum",
    "nit-ac": "Nitricum Acidum", "nux-m": "Nux Moschata", "nux-v": "Nux Vomica",
    "op": "Opium", "petr": "Petroleum", "ph-ac": "Phosphoricum Acidum", "phos": "Phosphorus",
    "phyt": "Phytolacca Decandra", "pic-ac": "Picricum Acidum", "plat": "Platina",
    "plb": "Plumbum Metallicum", "pod": "Podophyllum Peltatum", "psor": "Psorinum",
    "puls": "Pulsatilla Nigricans", "puis": "Pulsatilla Nigricans",
    "ran-b": "Ranunculus Bulbosus", "rheum": "Rheum", "rhus-t": "Rhus Toxicodendron",
    "ruta": "Ruta Graveolens", "sabad": "Sabadilla", "sabin": "Sabina",
    "sang": "Sanguinaria Canadensis", "sars": "Sarsaparilla", "sec": "Secale Cornutum",
    "sel": "Selenium", "seneg": "Senega", "sep": "Sepia Officinalis", "sil": "Silicea Terra",
    "spig": "Spigelia Anthelmia", "spong": "Spongia Tosta", "stann": "Stannum Metallicum",
    "staph": "Staphysagria", "stram": "Stramonium", "sulph": "Sulphur", "syph": "Syphilinum",
    "tab": "Tabacum", "tarent": "Tarentula Hispanica", "tell": "Tellurium",
    "thuj": "Thuja Occidentalis", "tub": "Tuberculinum", "valer": "Valeriana",
    "verat": "Veratrum Album", "verb": "Verbascum", "viol-o": "Viola Odorata",
    "viol-t": "Viola Tricolor", "vip": "Vipera", "zinc": "Zincum Metallicum",
    "carc": "Carcinosinum", "bac": "Bacillinum", "pyrog": "Pyrogenium",
}

_CANONICAL_LOWER = {r.lower(): r for r in CANONICAL_REMEDIES}


def _remedy_from_token(tok):
    t = (tok or "").strip().lower()
    t = t.strip(".,;:()[]{}'\"*")
    t = t.replace(".", "")
    if not t or len(t) < 2 or t.isdigit():
        return None
    if t in REPERTORY_ABBR:
        return REPERTORY_ABBR[t]
    if t in _CANONICAL_LOWER:
        return _CANONICAL_LOWER[t]
    return None


CROSS_REF_LINE_RE = re.compile(r"\(\s*see\b", re.IGNORECASE)


def is_cross_reference_rubric(text):
    """True for a pure cross-reference rubric such as "ABORTION: (See Miscarriage.)"."""
    return bool(CROSS_REF_LINE_RE.search(text or ""))


SEE_PAREN_RE = re.compile(r"\(\s*see[^)]*\)", re.IGNORECASE)


def _remedies_after_colon(text):
    """Remedy tokens after the ':' with any "(See ...)" pointer removed, so a
    pure cross-reference rubric credits nobody."""
    body = text.split(":", 1)[1]
    body = SEE_PAREN_RE.sub(" ", body)
    return _tokens_to_remedies(body)


def parse_repertory_text(text):
    """Canonical remedies listed AFTER the ':' of a single rubric line."""
    if ":" not in (text or ""):
        return []
    return _remedies_after_colon(text)


def _tokens_to_remedies(remedy_text):
    found = []
    for chunk in re.split(r"[,;]", remedy_text or ""):
        for word in chunk.split():
            rem = _remedy_from_token(word)
            if rem and rem not in found:
                found.append(rem)
    return found


def repertory_remedy_text(conn, book_id, row_id, text):
    """The substring AFTER the ':' of one rubric, plus up to two continuation
    lines from the same book that carry no ':' of their own."""
    if ":" not in (text or ""):
        return ""
    remedy_text = SEE_PAREN_RE.sub(" ", text.split(":", 1)[1])
    for nxt in (row_id + 1, row_id + 2):
        row = conn.execute(
            "SELECT text FROM book_lines WHERE id=? AND book_id=?", (nxt, book_id)
        ).fetchone()
        if not row:
            break
        nxt_text = row[0] or ""
        if ":" in nxt_text:
            break
        remedy_text += " " + nxt_text
    return remedy_text


def rubric_lists_remedy(conn, book_id, row_id, text, remedy):
    """Strict check: the matched rubric substring AFTER ':' must itself contain
    a valid abbreviation for this exact remedy (no stray attribution)."""
    return remedy in _tokens_to_remedies(repertory_remedy_text(conn, book_id, row_id, text))


def parse_repertory_remedies(conn, book_id, row_id, text):
    """Return canonical remedies listed AFTER the ':' of one rubric (plus up to
    two continuation lines that carry no ':' of their own)."""
    return _tokens_to_remedies(repertory_remedy_text(conn, book_id, row_id, text))


# ---------------------------------------------------------------------------
# PDF rendering
# ---------------------------------------------------------------------------

# Sri Krishna Homoeo brand palette (sampled from the logo artwork)
BRAND_TEAL = colors.HexColor("#093633")        # logo wordmark
BRAND_TEAL_SOFT = colors.HexColor("#14524C")   # secondary headings
BRAND_GOLD = colors.HexColor("#C8A561")        # logo leaf / accent rule
BRAND_CREAM = colors.HexColor("#F8F7F3")       # page background
GRID = colors.HexColor("#DCD5C4")              # warm hairline
CALLOUT_BG = colors.HexColor("#FBF2E0")        # gold-tinted callout
CALLOUT_BORDER = colors.HexColor("#C8A561")
ROW_ALT = colors.HexColor("#F4F0E4")           # cream table stripe
BODY_TEXT = colors.HexColor("#1E2B29")
MUTED_TEXT = colors.HexColor("#6E7B76")

NAVY = BRAND_TEAL
BLUE = BRAND_TEAL_SOFT

HEADER_TEXT = "Sri Krishna Homoeo | Clinical Analysis"
HR_RE = re.compile(r"^(-{3,}|\*{3,}|_{3,})$")


class _NumberedCanvas(pdfcanvas.Canvas):
    """Canvas that prints 'Page X of Y' on every page."""

    def __init__(self, *args, **kwargs):
        pdfcanvas.Canvas.__init__(self, *args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.setFont("Helvetica", 8)
            self.setFillColor(MUTED_TEXT)
            self.drawCentredString(A4[0] / 2.0, 9 * mm, "Page %d of %d" % (self._pageNumber, total))
            pdfcanvas.Canvas.showPage(self)
        pdfcanvas.Canvas.save(self)


def _draw_page_frame(canv, doc):
    canv.saveState()
    canv.setFont("Helvetica-Bold", 8)
    canv.setFillColor(NAVY)
    canv.drawString(16 * mm, A4[1] - 11 * mm, HEADER_TEXT)
    canv.setStrokeColor(BRAND_GOLD)
    canv.setLineWidth(0.9)
    canv.line(16 * mm, A4[1] - 13 * mm, A4[0] - 16 * mm, A4[1] - 13 * mm)
    canv.restoreState()


def _is_callout_block(text):
    low = text.lower()
    return ("gate b" in low) or ("red-flag" in low) or ("red flag" in low) or ("incompatib" in low)


def _callout_box(text, style, width):
    tbl = Table([[Paragraph(text, style)]], colWidths=[width])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CALLOUT_BG),
        ("BOX", (0, 0), (-1, -1), 0.8, CALLOUT_BORDER),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return tbl


def _build_table(rows, cell_style, head_style, width):
    parsed = []
    for r in rows:
        cells = [c.strip() for c in r.strip().strip("|").split("|")]
        if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c != ""):
            continue  # markdown separator row
        if any(c != "" for c in cells):
            parsed.append(cells)
    if not parsed:
        return Spacer(1, 2)
    ncol = max(len(r) for r in parsed)
    parsed = [r + [""] * (ncol - len(r)) for r in parsed]
    data = []
    for i, r in enumerate(parsed):
        st = head_style if i == 0 else cell_style
        data.append([Paragraph(c, st) for c in r])
    col_w = width / float(ncol)
    tbl = Table(data, colWidths=[col_w] * ncol, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("GRID", (0, 0), (-1, -1), 0.5, GRID),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for i in range(1, len(data)):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), ROW_ALT))
    tbl.setStyle(TableStyle(style))
    return tbl


def build_pdf_bytes(md_text, doc_title):
    md_text = (md_text or "").replace("\u2014", " - ").replace("\u2013", "-")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        leftMargin=16 * mm, rightMargin=16 * mm,
        topMargin=20 * mm, bottomMargin=18 * mm,
        title=doc_title,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("TitleCustom", parent=styles["Heading1"], fontSize=14, textColor=NAVY, spaceAfter=8)
    h2_style = ParagraphStyle("H2Custom", parent=styles["Heading2"], fontSize=11.5, textColor=BLUE, spaceBefore=8, spaceAfter=4)
    body_style = ParagraphStyle("BodyCustom", parent=styles["BodyText"], fontSize=9.5, leading=13.5, spaceAfter=4, textColor=BODY_TEXT)
    cell_style = ParagraphStyle("CellCustom", parent=body_style, fontSize=8.5, leading=11, spaceAfter=0)
    head_cell_style = ParagraphStyle("HeadCellCustom", parent=cell_style, textColor=colors.white, fontName="Helvetica-Bold")
    callout_style = ParagraphStyle("CalloutCustom", parent=body_style, fontSize=9, leading=12, textColor=BODY_TEXT)

    width = A4[0] - 32 * mm
    story = [Paragraph(doc_title.replace("\u2014", " - "), title_style), Spacer(1, 4)]

    def inline(s):
        s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<i>\1</i>", s)
        return s

    lines = md_text.splitlines()
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i].strip()
        if not line:
            i += 1
            continue
        if HR_RE.match(line):
            story.append(Spacer(1, 3))
            story.append(HRFlowable(width="100%", thickness=0.7, color=GRID, spaceBefore=2, spaceAfter=6))
            i += 1
            continue
        if line.startswith("|"):
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            story.append(_build_table(rows, cell_style, head_cell_style, width))
            story.append(Spacer(1, 5))
            continue
        if line.startswith("#"):
            story.append(Paragraph(inline(re.sub(r"^#+\s*", "", line)), h2_style))
            i += 1
            continue
        if line.startswith("- ") or line.startswith("* ") or line.startswith("\u2022 "):
            story.append(Paragraph("&bull; " + inline(line[2:].strip()), body_style))
            i += 1
            continue
        block = [line]
        i += 1
        while i < n:
            nxt = lines[i].strip()
            if (not nxt) or nxt.startswith(("#", "|", "- ", "* ", "\u2022 ")) or HR_RE.match(nxt):
                break
            block.append(nxt)
            i += 1
        text = " ".join(block)
        if _is_callout_block(text):
            story.append(_callout_box(inline(text), callout_style, width))
        else:
            story.append(Paragraph(inline(text), body_style))
        story.append(Spacer(1, 2))

    doc.build(story, onFirstPage=_draw_page_frame, onLaterPages=_draw_page_frame, canvasmaker=_NumberedCanvas)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Case analysis: dual-track retrieval, honest scoring, verification gate
# ---------------------------------------------------------------------------

def _context_quote(conn, row_id, book_id, remedy):
    """3-line context window from the same book and same remedy chapter."""
    rows = conn.execute(
        "SELECT text FROM book_lines WHERE book_id=? AND remedy=? AND id BETWEEN ? AND ? ORDER BY id",
        (book_id, remedy, row_id - 1, row_id + 1),
    ).fetchall()
    joined = " ".join((r[0] or "") for r in rows)
    joined = re.sub(r"-\s+", "", joined)          # rejoin hyphenated OCR line breaks
    joined = re.sub(r"\s+", " ", joined).strip()
    if len(joined) > 280:
        cut = joined[:280]
        ends = list(re.finditer(r"[.!?]\s", cut))
        if ends:
            joined = cut[:ends[-1].end()].strip()
        else:
            joined = cut.rsplit(" ", 1)[0].strip()
    return joined


LOW_BMI_RE = re.compile(r"\bbmi\b\D{0,15}(\d+(?:\.\d+)?)")
LOW_BMI_PHRASE_RE = re.compile(r"\bbmi\b\s*(?:<|below|under|less than)\s*17")
LOW_HB_RE = re.compile(r"\b(?:hb|hgb|haemoglobin|hemoglobin)\b\D{0,15}(\d+(?:\.\d+)?)")
LOW_VITALITY_PHRASE_RE = re.compile(
    r"severely underweight|severe underweight|very underweight|severe anaemia|severe anemia|"
    r"severe haemoglobin|low bmi|underweight child|emaciated"
)


def _apply_low_vitality_flag(case_json, case_text=""):
    """Stage 1 post-processing: force low_vitality_or_advanced_pathology True when
    the case shows BMI < 17, severe underweight or severe anaemia (Hb < 8%)."""
    if not isinstance(case_json, dict):
        return case_json
    blob = (json.dumps(case_json) + " " + (case_text or "")).lower()
    flag = bool(case_json.get("low_vitality_or_advanced_pathology"))
    for m in LOW_BMI_RE.finditer(blob):
        try:
            if float(m.group(1)) < 17.0:
                flag = True
        except ValueError:
            pass
    for m in LOW_HB_RE.finditer(blob):
        try:
            if float(m.group(1)) < 8.0:
                flag = True
        except ValueError:
            pass
    if LOW_BMI_PHRASE_RE.search(blob) or LOW_VITALITY_PHRASE_RE.search(blob):
        flag = True
    case_json["low_vitality_or_advanced_pathology"] = flag
    return case_json


def analyze_patient_case(
    api_key,
    model_name,
    db_path,
    file_bytes=None,
    file_mime=None,
    case_text="",
    extra_comments="",
    provider="deepseek"
):
    ensure_db_ready(db_path)
    if not os.path.exists(db_path):
        raise RuntimeError(
            "Classical 28-volume database not found. Upload db_parts/classical_28vols.db.gz.part1 "
            "to part3 next to app.py so ensure_db_ready() can rebuild classical_28vols_v2.db."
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

    # Stage 1 post-processing: low-vitality flag must match the 30C potency choice
    case_json = _apply_low_vitality_flag(case_json, combined_text)

    # Stage 2: 100% deterministic dual-track scan across classical_28vols_v2.db
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    total_books = cur.execute("SELECT COUNT(*) FROM books").fetchone()[0]
    total_lines = cur.execute("SELECT COUNT(*) FROM book_lines").fetchone()[0]
    book_titles = {bid: t for bid, t in cur.execute("SELECT book_id, title FROM books").fetchall()}

    repertory_scores = defaultdict(float)
    mm_scores = defaultdict(float)
    repertory_cats = defaultdict(set)
    mm_cats = defaultdict(set)
    repertory_evidence = defaultdict(list)
    mm_evidence = defaultdict(list)

    queries = case_json.get("search_queries", []) or []

    for sq in queries:
        raw_q = sq.get("query", "") or ""
        weight = float(sq.get("weight", 2) or 2)
        cat = sq.get("category", "Symptom") or "Symptom"
        fts_q = sanitize_fts_query(raw_q)
        if not fts_q:
            continue
        fb_q = two_term_fallback_query(raw_q)

        # --- Track A: repertory rubrics -----------------------------------
        rows = []
        try:
            rows = cur.execute("""
                SELECT bl.id, bl.book_id, bl.text, bm25(book_lines_fts) AS rank
                FROM book_lines_fts
                JOIN book_lines bl ON bl.id = book_lines_fts.rowid
                WHERE book_lines_fts MATCH ? AND bl.remedy = 'Repertory Rubric'
                ORDER BY rank LIMIT 40
            """, (fts_q,)).fetchall()
        except Exception:
            rows = []
        if len(rows) < 3 and fb_q:
            try:
                rows = cur.execute("""
                    SELECT bl.id, bl.book_id, bl.text, bm25(book_lines_fts) AS rank
                    FROM book_lines_fts
                    JOIN book_lines bl ON bl.id = book_lines_fts.rowid
                    WHERE book_lines_fts MATCH ? AND bl.remedy = 'Repertory Rubric'
                    ORDER BY rank LIMIT 40
                """, (fb_q,)).fetchall()
            except Exception:
                rows = []

        seen_a = set()
        for rid, book_id, text, _rank in rows:
            for rem in parse_repertory_remedies(conn, book_id, rid, text):
                if rem in seen_a:
                    continue
                # strict verification: the text after ":" must list this exact remedy
                if not rubric_lists_remedy(conn, book_id, rid, text, rem):
                    continue
                seen_a.add(rem)
                repertory_scores[rem] += weight * 2.0
                repertory_cats[rem].add(cat)
                if len(repertory_evidence[rem]) < 6:
                    repertory_evidence[rem].append({
                        "track": "Repertory",
                        "query": raw_q,
                        "category": cat,
                        "book": book_titles.get(book_id, ""),
                        "loc": "line %s" % rid,
                        "quote": (text or "")[:240],
                    })

        # --- Track B: chapter-locked materia medica ----------------------
        rows_b = []
        try:
            rows_b = cur.execute("""
                SELECT bl.id, bl.book_id, bl.remedy, bl.text, bm25(book_lines_fts) AS rank
                FROM book_lines_fts
                JOIN book_lines bl ON bl.id = book_lines_fts.rowid
                WHERE book_lines_fts MATCH ?
                  AND bl.folder = 'Materia Medica'
                  AND bl.remedy NOT IN ('General / Philosophy', 'Repertory Rubric')
                ORDER BY rank LIMIT 40
            """, (fts_q,)).fetchall()
        except Exception:
            rows_b = []
        if len(rows_b) < 3 and fb_q:
            try:
                rows_b = cur.execute("""
                    SELECT bl.id, bl.book_id, bl.remedy, bl.text, bm25(book_lines_fts) AS rank
                    FROM book_lines_fts
                    JOIN book_lines bl ON bl.id = book_lines_fts.rowid
                    WHERE book_lines_fts MATCH ?
                      AND bl.folder = 'Materia Medica'
                      AND bl.remedy NOT IN ('General / Philosophy', 'Repertory Rubric')
                    ORDER BY rank LIMIT 40
                """, (fb_q,)).fetchall()
            except Exception:
                rows_b = []

        seen_b = set()
        for rid, book_id, rem, text, _rank in rows_b:
            if rem in seen_b:
                continue
            seen_b.add(rem)
            mm_scores[rem] += weight * 1.5
            mm_cats[rem].add(cat)
            if len(mm_evidence[rem]) < 6:
                mm_evidence[rem].append({
                    "track": "Materia Medica",
                    "query": raw_q,
                    "category": cat,
                    "book": book_titles.get(book_id, ""),
                    "loc": "line %s" % rid,
                    "quote": _context_quote(conn, rid, book_id, rem),
                })
    conn.close()

    # --- Stage 3 scoring ------------------------------------------------
    thermal = (case_json.get("thermal_state") or "Unknown").strip().lower()
    recent_rems = set()
    for r in (case_json.get("recent_homeopathic_remedies") or []):
        rl = str(r).strip().lower()
        for k, v in REMEDY_LOOKUP.items():
            if k in rl or rl in v.lower():
                recent_rems.add(v)

    blocked_incompat = {}
    for rec in recent_rems:
        for inc in INCOMPATIBLE_PAIRS.get(rec, set()):
            blocked_incompat[inc] = rec

    cat_weights = defaultdict(float)
    for sq in queries:
        cat_weights[sq.get("category", "Symptom") or "Symptom"] += float(sq.get("weight", 2) or 2)
    total_cat_weight = sum(cat_weights.values()) or 1.0

    candidates = []
    for rem in set(repertory_scores) | set(mm_scores):
        if rem in blocked_incompat:
            continue
        rep = repertory_scores.get(rem, 0.0)
        mm = mm_scores.get(rem, 0.0)
        cats = repertory_cats[rem] | mm_cats[rem]
        corroboration = 0.0
        both = bool(rep > 0 and mm > 0)
        if both:
            corroboration = 2.0 + 3.0 * len(repertory_cats[rem] & mm_cats[rem])
        raw_score = rep + mm + corroboration + 4.5 * len(cats)

        thermal_note = "Neutral/Flexible"
        if thermal == "chilly":
            if rem in CHILLY_REMEDIES:
                raw_score *= 1.25
                thermal_note = "Matches Chilly Thermal"
            elif rem in HOT_REMEDIES:
                raw_score *= 0.55
                thermal_note = "Thermal Mismatch (Hot Remedy vs Chilly Patient)"
        elif thermal == "hot":
            if rem in HOT_REMEDIES:
                raw_score *= 1.25
                thermal_note = "Matches Hot Thermal"
            elif rem in CHILLY_REMEDIES:
                raw_score *= 0.55
                thermal_note = "Thermal Mismatch (Chilly Remedy vs Hot Patient)"

        covered_weight = sum(cat_weights.get(c, 0.0) for c in cats)
        coverage = covered_weight / total_cat_weight if total_cat_weight else 0.0
        score_100 = round(min(100.0, 100.0 * (0.75 * coverage + 0.25 * (1.0 if both else 0.5))), 1)

        candidates.append({
            "remedy": rem,
            "raw_score": round(raw_score, 2),
            "score_100": score_100,
            "is_nosode": rem in NOSODES,
            "categories_covered": sorted(cats),
            "thermal_note": thermal_note,
            "corroborated": both,
            "evidence": (repertory_evidence[rem][:4] + mm_evidence[rem][:4])[:8],
        })

    candidates.sort(key=lambda x: (-x["raw_score"], x["remedy"]))

    # --- Gate Slot #3 (nosode only when justified) ------------------------
    non_nosodes = [c for c in candidates if not c["is_nosode"]]
    nosodes = [c for c in candidates if c["is_nosode"]]
    chronic_suppression = bool(case_json.get("suppressions_and_root_triggers")) or bool(case_json.get("miasmatic_clues"))
    top_raw = candidates[0]["raw_score"] if candidates else 0.0

    locked_top_3 = []
    if len(non_nosodes) >= 1:
        c1 = dict(non_nosodes[0]); c1["slot"] = "#1 Primary Constitutional Match"
        locked_top_3.append(c1)
    if len(non_nosodes) >= 2:
        c2 = dict(non_nosodes[1]); c2["slot"] = "#2 Constitutional Differential"
        locked_top_3.append(c2)
    nosode_ok = bool(nosodes) and chronic_suppression and top_raw > 0 and nosodes[0]["raw_score"] >= 0.60 * top_raw
    if nosode_ok and len(non_nosodes) >= 2:
        c3 = dict(nosodes[0]); c3["slot"] = "#3 Deep Intercurrent / Block-Clearer Nosode"
        locked_top_3.append(c3)
    elif len(non_nosodes) >= 3:
        c3 = dict(non_nosodes[2]); c3["slot"] = "#3 Deep Intercurrent / Backup Constitutional"
        locked_top_3.append(c3)

    # --- Stage 2.5: deterministic clinical verification gate (temperature 0)
    top8 = candidates[:8]
    verify_prompt = """You are the classical homeopathy verification gate. You receive the patient's parsed case and the top 8 scored remedy candidates, each with repertory rubrics and chapter-locked Materia Medica quotes.
Apply these rules strictly:
1. Actively penalize or reject any candidate with a direct keynote contradiction against the patient's sheet. For example: Phosphorus craves cold drinks and company, so it contradicts a patient aggravated by cold water who prefers solitude; Zincum requires restless, fidgety feet; Arsenicum requires small sips and physical restlessness; Pyrogenium requires septic states, not merely an old historical fever.
2. Weight recent symptom shifts (last 3-6 months) higher than resolved historical symptoms.
3. Lock the FINAL 3 REMEDIES strictly from these 8 candidates. Keep any Gate B incompatibility blocks and keep the slot order given (slot #1 and #2 constitutional, slot #3 nosode only when a nosode candidate is present).
4. For every locked remedy give one concise "missing_or_watchout" clinical note (what evidence is missing or what to watch out for).
Return ONLY valid JSON:
{
  "final_remedies": [
    {"remedy": "Canonical remedy name", "slot": "slot label", "reason": "short reason", "missing_or_watchout": "short clinical note"}
  ],
  "rejected": [{"remedy": "name", "why": "short reason"}]
}
PARSED CASE JSON:
%s

TOP 8 CANDIDATES:
%s

GATE B INCOMPATIBILITY BLOCKS:
%s
""" % (json.dumps(case_json, indent=2), json.dumps(top8, indent=2), json.dumps(blocked_incompat, indent=2))

    in_15 = out_15 = 0
    verify_json = {}
    try:
        verify_json, in_15, out_15 = _call_llm_json(
            provider=provider, api_key=api_key, model_name=model_name, prompt_text=verify_prompt
        )
    except Exception:
        verify_json = {}

    final_three = []
    cand_by_name = {c["remedy"]: c for c in top8}
    cand_by_lower = {c["remedy"].lower(): c for c in top8}
    for item in (verify_json.get("final_remedies") or [])[:3]:
        name = (item.get("remedy") or "").strip()
        if name not in cand_by_name:
            mapped = REMEDY_LOOKUP.get(name.lower()) or name
            hit = cand_by_lower.get(str(mapped).lower())
            name = hit["remedy"] if hit else name
        if name in cand_by_name and name not in blocked_incompat:
            c = dict(cand_by_name[name])
            c["slot"] = item.get("slot") or c.get("slot", "")
            c["missing_or_watchout"] = (item.get("missing_or_watchout") or "").strip()
            c["verify_reason"] = (item.get("reason") or "").strip()
            final_three.append(c)
    if len(final_three) != 3:
        final_three = locked_top_3[:3]
        for c in final_three:
            c.setdefault("missing_or_watchout", "")
    # guarantee strictly 3 remedies in the locked list
    locked_top_3 = final_three[:3]

    # --- Stage 3: write Output 1 + Output 2 (temperature = 0) -------------
    writer_prompt = """You are the Homeopathy Software Expert classical clinical writer.
CRITICAL RULES:
1. NEVER use em dashes (the long dash character) anywhere in your output. Use commas, colons, parentheses, or hyphens instead.
2. Prescribe and analyze ONLY the 3 locked remedies below (strictly 3 remedies total, NEVER 4, 5, or 6).
3. Enforce the Single-Remedy Rule (never combine remedies).
4. Ground every remedy explanation in the verbatim classical book passages provided below, citing exact Book Title and Page/Line.
5. Include any Gate B Classical Incompatibility Alerts provided.
6. In Section 4 of Output 1 (Remedy Differentiation) show, for each locked remedy, BOTH the supporting proof and the "missing_or_watchout" clinical note provided in the locked remedies JSON.
7. Potency safety: when low_vitality_or_advanced_pathology is true in the parsed case JSON (for example severe underweight / BMI under 17, a history of severe anaemia, deep chronic suppression, or frail vitality), default to 30C liquid split-dose (Organon §§245-248) rather than starting directly at 200C.\n8. Return ONLY valid JSON with two keys: "output_1_doctor_markdown" and "output_2_patient_markdown".

FORMAT FOR "output_1_doctor_markdown":
- Section 1: Case Header, Edition & Ticks Verification
- Section 2: Ranked Totality of Symptoms
- Section 3: Top 3 Indicated Remedies ONLY (with Classical Grounding + Incompatibility Alert)
- Section 4: Remedy Differentiation, Missing / Watch-out Notes & 2 Quick Tie-Breaker Questions
- Section 5: Complete Classical Prescription Plan (Single Remedy Only, Organon §§245-248, Day-28 Follow-Up, Red-Flag Safety & Diagnostic Workup) and it MUST also carry the Universal Rules Box and the Exact Step-by-Step Protocol for ALL THREE Bottles given below.

FORMAT FOR "output_2_patient_markdown":
- Complete Medicine List (3 Bottles Total: Bottle 1 Main Constitutional Medicine, Bottle 2 Acute Rescue or Intercurrent Nosode, Bottle 3 Alternative Constitutional Backup; size 30 white pills)
- Universal Rules Box (Applies to ALL 3 Bottles)
- Before Starting (washout rules)
- Exact Step-by-Step Protocol for Bottle 1, Bottle 2 and Bottle 3 (never leave Bottle 2 or Bottle 3 vague)
- Month 1 (Days 1 to 28): Bottle 1 Only
- Day 28 Decision Guide: What to Take Next (4 IF-THEN branches)
- Basic Daily Rules & Essential Health Checks

MANDATORY UNIVERSAL CLINIC TIMING & PRECAUTIONS. Copy these into BOTH Output 1 (Section 5) and Output 2 exactly as written, for EVERY patient (Men's, Women's and Children's cases), naming the locked remedies in the bottle labels:

A. Universal Rules Box (Applies to ALL 3 Bottles):
- Universal 30-Minute Rule: Keep a strict 30-minute clean-mouth gap BEFORE and 30 minutes AFTER every dose (no food, breakfast, tea, coffee, milk, toothpaste, or mouthwash; plain water is fine up to 10-15 minutes before).
- Handling & Antidotes: Never touch pellets with bare hands (tip into bottle cap or directly into clean water). Avoid raw mint, menthol lozenges, camphor, eucalyptus, and strong coffee.
- Strict Single-Remedy Rule: Never take two different bottles on the same day.
- Essential Allopathic Medicines: Never stop or skip prescribed daily allopathic medicines (such as thyroid or blood pressure tablets); simply keep a 30-to-60-minute gap between them and the homeopathic dose.

B. Exact Step-by-Step Protocol for ALL THREE Bottles (Never leave Bottle 2 or Bottle 3 vague):
- Bottle 1 (Main Constitutional Medicine):
  * Washout: Complete a 48-hour gap from prior homeopathic remedies before starting.
  * Day 1 Active Dose: First thing in the morning on an empty stomach (30 minutes before breakfast/first meal), dissolve 2 pellets in 100 mL (half a cup) of clean filtered water, stir gently with a clean spoon, take 1 teaspoonful once, and discard the remaining water.
  * Days 2 to 28: Do NOT take active medicine every day. Take 2 unmedicated placebo pellets every morning 30 minutes before breakfast while observing symptoms.
- Bottle 2 (Acute Rescue OR Intercurrent Nosode, clearly labeled by role):
  * Preparation: Same gentle water method (2 pellets in 100 mL clean water, stir gently, take 1 teaspoonful, discard remainder) and same Universal 30-Minute Rule.
  * If Acute Rescue (for sudden flares such as throbbing migraine, fever, or intense cramping): Take ONLY after doctor authorization AT THE ONSET OF THE ACUTE FLARE (any time of day on a clean mouth; do NOT wait until the next morning). Pause Bottle 1 during the flare and stop Bottle 2 immediately once the acute flare settles (never take daily for 28 days).
  * If Intercurrent Nosode: Take ONLY after doctor authorization at Day 28 if Bottle 1 produced zero response. Leave a 48-hour washout gap, take one single morning empty-stomach dose (30 minutes before breakfast), then wait 14 days on morning placebo.
- Bottle 3 (Alternative Constitutional Backup):
  * Take ONLY after doctor authorization at Day 28 if switching from Bottle 1.
  * Leave a 48-hour washout gap, then follow the exact same Bottle 1 schedule: Day 1 morning empty stomach (30 minutes before breakfast), 2 pellets in 100 mL clean water, stir gently, take 1 teaspoonful once, discard remainder, followed by Days 2 to 28 daily morning placebo and observation.

PARSED CASE JSON:
%s

LOCKED TOP 3 REMEDIES & VERBATIM BOOK EVIDENCE:
%s

GATE B INCOMPATIBILITY BLOCKS:
%s
""" % (json.dumps(case_json, indent=2), json.dumps(locked_top_3, indent=2), json.dumps(blocked_incompat, indent=2))

    out_json, in_2, out_2 = _call_llm_json(
        provider=provider,
        api_key=api_key,
        model_name=model_name,
        prompt_text=writer_prompt,
    )

    out1_md = out_json["output_1_doctor_markdown"].replace("\u2014", " - ")
    out2_md = out_json["output_2_patient_markdown"].replace("\u2014", " - ")

    total_in = in_1 + in_15 + in_2
    total_out = out_1 + out_15 + out_2
    in_rate, out_rate = PRICING_USD_PER_1M.get(model_name, (0.75, 3.75))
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
