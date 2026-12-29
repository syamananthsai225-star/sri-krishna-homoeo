import io
import os
import zipfile

import streamlit as st
from pypdf import PdfReader

from engine import analyze_patient_case, ensure_db_ready, get_db_stats

st.set_page_config(
    page_title="Sri Krishna Homoeo | Classical 28-Volume Analyzer",
    page_icon="🌿",
    layout="centered"
)

DB_PATH = os.environ.get("CLASSICAL_DB_PATH", "classical_28vols.db")

with st.spinner("Preparing 28-volume classical homeopathy database..."):
    ensure_db_ready(DB_PATH, parts_dir="db_parts")

_DB_STATS = get_db_stats(DB_PATH)
if not _DB_STATS:
    st.error(
        "The classical 28-volume database is missing. The file db_parts/classical_28vols.db.gz.part1 "
        "to part3 must sit next to app.py so the database can be rebuilt automatically on startup."
    )
    st.stop()


def _get_secret(key_name):
    try:
        if hasattr(st, "secrets") and key_name in st.secrets:
            return str(st.secrets[key_name]).strip()
    except Exception:
        pass
    return os.environ.get(key_name, "").strip()


APP_PASSWORD = _get_secret("APP_PASSWORD")
if APP_PASSWORD:
    if not st.session_state.get("authenticated"):
        st.title("Sri Krishna Homoeo")
        st.subheader("Classical 28-Volume Case Analyzer")
        pwd = st.text_input("Enter Clinic Password", type="password")
        if st.button("Sign In", type="primary"):
            if pwd == APP_PASSWORD:
                st.session_state["authenticated"] = True
                st.rerun()
            else:
                st.error("Incorrect password.")
        st.stop()

if "last_result" not in st.session_state:
    st.session_state["last_result"] = None


def _build_zip_bytes(result):
    """In-memory ZIP holding Output 1 and Output 2 PDFs."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Output_1_Doctor_Analysis_%s.pdf" % result["safe_name"], result["output_1_pdf"])
        zf.writestr("Output_2_Patient_Return_Sheet_%s.pdf" % result["safe_name"], result["output_2_pdf"])
    return buf.getvalue()


st.title("Sri Krishna Homoeo")
st.caption("Classical 28-Volume Case Analyzer | Upload any filled Men's, Women's, or Children's V4 Case-Taking Sheet to scan all 28 volumes and download Output 1 (Doctor's Analysis) & Output 2 (Patient Return Sheet).")

with st.sidebar:
    st.header("AI Provider & Settings")
    provider_label = st.radio(
        "Choose AI Provider",
        ["Sarvam AI (INR 100 Free Credits)", "Google Gemini API"],
        index=0
    )
    provider = "sarvam" if "Sarvam" in provider_label else "gemini"

    if provider == "sarvam":
        saved_key = _get_secret("SARVAM_API_KEY")
        if saved_key:
            st.success("Sarvam AI Key: Connected")
            override = st.text_input("Optional: Override Sarvam API Key", type="password")
            api_key = override.strip() if override.strip() else saved_key
        else:
            api_key = st.text_input("Sarvam AI API Key", type="password", help="Get INR 100 free credits at dashboard.sarvam.ai")
        model_name = st.selectbox("Sarvam Model", ["sarvam-105b", "sarvam-105b-conversations"], index=0)
    else:
        saved_key = _get_secret("GEMINI_API_KEY")
        if saved_key:
            st.success("Gemini API Key: Connected")
            override = st.text_input("Optional: Override Gemini API Key", type="password")
            api_key = override.strip() if override.strip() else saved_key
        else:
            api_key = st.text_input("Gemini API Key", type="password", help="Get a free key at aistudio.google.com/apikey")
        model_choice = st.selectbox(
            "Gemini Model",
            ["gemini-helium", "gemini-4-carbon", "gemini-4-neon", "gemini-3.8-flash", "gemini-3.5-flash-lite", "Custom model..."],
            index=0
        )
        model_name = st.text_input("Custom Model ID", value="gemini-helium").strip() if model_choice == "Custom model..." else model_choice

    st.divider()
    st.subheader("28-Volume Classical Library")
    st.success(f"Ready: {_DB_STATS['books']} volumes indexed")
    st.caption(f"{_DB_STATS['lines']:,} lines | {_DB_STATS['words']:,} words searchable at INR 0")

sheet_type = st.radio(
    "Patient Case-Taking Sheet Type",
    ["Men's V4 Sheet", "Women's V4 Sheet", "Children's V4 Sheet"],
    horizontal=True
)

uploaded = st.file_uploader(
    "Upload Filled Patient Case-Taking Sheet (PDF or TXT)",
    type=["pdf", "txt"],
    help="Works on both mobile and laptop."
)

extra_notes = st.text_area(
    "Additional Clinical Notes / Open Comments (optional)",
    height=110,
    placeholder="Add any extra symptoms, follow-up notes, or chief complaints here..."
)

if st.button("Generate Clinical Reports (Output 1 & Output 2)", type="primary", width="stretch"):
    if not api_key:
        st.error(f"Please enter your {'Sarvam AI' if provider == 'sarvam' else 'Gemini'} API key in the sidebar.")
        st.stop()
    if not uploaded and not extra_notes.strip():
        st.warning("Please upload a filled V4 Case-Taking Sheet or enter clinical notes first.")
        st.stop()

    file_bytes = None
    file_mime = None
    extracted_parts = [f"SHEET TYPE: {sheet_type}"]

    if uploaded:
        raw_bytes = uploaded.read()
        if uploaded.name.lower().endswith(".pdf"):
            file_bytes = raw_bytes
            file_mime = "application/pdf"
            reader = PdfReader(io.BytesIO(raw_bytes))
            for idx, page in enumerate(reader.pages, 1):
                txt = page.extract_text() or ""
                if txt.strip():
                    extracted_parts.append(f"--- PAGE {idx} ---\n{txt}")
        else:
            extracted_parts.append(raw_bytes.decode("utf-8", errors="ignore"))

    full_case_text = "\n\n".join(extracted_parts)

    with st.status("Scanning all 28 classical volumes and generating reports...", expanded=True) as status:
        st.write("1. Parsing V4 case sheet symptoms, thermal state, mentals, and modalities...")
        st.write("2. Running deterministic full-text repertory and Materia Medica search across all 28 volumes...")
        st.write(f"3. Verifying the top 8 candidates and finalizing strictly 3 remedies with {model_name} (temperature = 0)...")
        try:
            result = analyze_patient_case(
                api_key=api_key,
                model_name=model_name,
                db_path=DB_PATH,
                file_bytes=file_bytes,
                file_mime=file_mime,
                case_text=full_case_text,
                extra_comments=extra_notes,
                provider=provider,
            )
            status.update(label=f"Complete! Scanned {result['books_scanned']} volumes ({result['lines_scanned']:,} lines) | Est. cost: INR {result['cost_inr']}", state="complete", expanded=False)
        except Exception as e:
            status.update(label="Analysis failed", state="error")
            st.error(f"Error: {e}")
            st.stop()

    # Keep the finished reports in session state so a download click never loses them.
    st.session_state["last_result"] = result

result = st.session_state.get("last_result")
if result:
    st.success(f"Reports ready for {result['patient_name']} (Est. API cost: INR {result['cost_inr']})")
    zip_bytes = _build_zip_bytes(result)
    col1, col2, col3 = st.columns(3)
    with col1:
        st.download_button(
            "Download Output 1: Doctor's Analysis (PDF)",
            data=result["output_1_pdf"],
            file_name=f"Output_1_Doctor_Analysis_{result['safe_name']}.pdf",
            mime="application/pdf",
            type="secondary",
            width="stretch",
            key=f"dl_output_1_{result['safe_name']}",
        )
    with col2:
        st.download_button(
            "Download Output 2: Patient Return Sheet (PDF)",
            data=result["output_2_pdf"],
            file_name=f"Output_2_Patient_Return_Sheet_{result['safe_name']}.pdf",
            mime="application/pdf",
            type="secondary",
            width="stretch",
            key=f"dl_output_2_{result['safe_name']}",
        )
    with col3:
        st.download_button(
            "Download Both PDFs (ZIP)",
            data=zip_bytes,
            file_name=f"Sri_Krishna_Homoeo_Reports_{result['safe_name']}.zip",
            mime="application/zip",
            type="primary",
            width="stretch",
            key=f"dl_zip_{result['safe_name']}",
        )

    tab1, tab2 = st.tabs(["Output 1: Doctor's Clinical Analysis", "Output 2: Patient Return Sheet"])
    with tab1:
        st.markdown(result["output_1_md"])
    with tab2:
        st.markdown(result["output_2_md"])
