import streamlit as st
import threading
import queue
import sqlite3
import json
import random
import pandas as pd
from src.products import get_products_from_db, build_product_database
from src.voice.local_sapi import speak
from src.voice.local_stt import listen_continuously
from src.rule_engine.rule_normalizer import normalize_validation_rule
#from src.query_builder.querybuilder import build_sql_query, product_db_exists
from src.json_engine.json_lookup import fetch_json_by_pakket_list
from src.gen_testcase import generate_test_case
from graph.workflow import build_graph

st.set_page_config(layout="wide", page_title="IANN QA Copilot")

# ── Constants ──────────────────────────────────────────────────────────────────
DB_PATH  = "local_db/data.db"
ZIP_PATH = "data/payloads.zip"   # ← adjust if your path differs

# ── Session state ──────────────────────────────────────────────────────────────
defaults = {
    "messages":               [],
    "selected_products":      [],
    "last_selected_products": [],
    "listener_started":       False,
    "generation_spoken":      False,
    "tests_run":              False,
    "testcase_df":            None,
    "test_results_df":        None,
    "exists":                 False,
    "db_path":                None,
}
for key, val in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = val

if "qa_graph" not in st.session_state:
    st.session_state.qa_graph = build_graph()

if "voice_queue" not in st.session_state:
    st.session_state.voice_queue = queue.Queue()
voice_queue = st.session_state.voice_queue

# ── DB connection (cached) ─────────────────────────────────────────────────────
@st.cache_resource
def get_connection():
    return sqlite3.connect(DB_PATH, check_same_thread=False)

# ── Message helpers ────────────────────────────────────────────────────────────
def add_message(role: str, text: str, say: bool = False):
    last = st.session_state.messages[-1] if st.session_state.messages else {}
    if last.get("role") == role and last.get("content") == text:
        return
    st.session_state.messages.append({"role": role, "content": text})
    if say and role == "assistant":
        speak(text)

# ── Voice helpers ──────────────────────────────────────────────────────────────
def match_product_name(text, available_products):
    for prod in available_products:
        if prod.lower() in text.lower():
            return prod
    return None

def process_voice_command(text: str) -> str:
    text_lower = text.lower()
    available_products = get_products_from_db()

    selected_product = match_product_name(text_lower, available_products)
    if selected_product:
        st.session_state.selected_products = [selected_product]
        return f"You selected {selected_product}. Please upload the product file."

    if "upload" in text_lower or "done" in text_lower:
        if not st.session_state.selected_products:
            return "Please select a product first."
        missing = [p for p in st.session_state.selected_products
                   if not st.session_state.get(f"db_built_{p}", False)]
        if missing:
            return f"Please upload the file(s) for: {', '.join(missing)}"
        return "Upload complete! Ready to start test case generation."

    return "I am ready. You can select a product, upload files, or say 'run' to start automation."

# ── Background voice listener ──────────────────────────────────────────────────
def listener_thread(q: queue.Queue):
    speak("QA Copilot ready.")
    while True:
        text = listen_continuously()
        if text:
            print("STT:", text)
            q.put(text)

if not st.session_state.listener_started:
    threading.Thread(target=listener_thread, args=(voice_queue,), daemon=True).start()
    st.session_state.listener_started = True

# ══════════════════════════════════════════════════════════════════════════════
# TEST EXECUTION FUNCTION
# All dependencies (conn, ZIP_PATH, product) passed explicitly — no globals.
# ══════════════════════════════════════════════════════════════════════════════
def execute_all_tests(testcase_df: pd.DataFrame, conn, zip_path: str, product: str) -> pd.DataFrame:
    results   = []
    total     = len(testcase_df)
    progress  = st.progress(0)
    status    = st.empty()

    for idx, tc in testcase_df.iterrows():
        tc_id = tc["TestCase_ID"]
        progress.progress((idx + 1) / total)
        status.info(f"Running Test {idx + 1} / {total}  —  {tc_id}")

        # ── STEP 1: Normalise rule ─────────────────────────────────────────────
        rule_json = normalize_validation_rule(tc["Validatie"], tc["Naam_kolom"])
        print(f"Rule JSON [{tc_id}]:\n{json.dumps(rule_json, indent=2)}")

        if rule_json is None:
            results.append({"TestCase_ID": tc_id, "Status": "RULE_ERROR"})
            continue

        # ── STEP 2: Fetch matching DB records ──────────────────────────────────
        bestand = tc["Bestand"]

        # Normalise bestand — treat None / NaN / blank / "-" as master query
        bestand_is_empty = (
            bestand is None
            or (isinstance(bestand, float) and pd.isna(bestand))   # NaN check FIRST
            or str(bestand).strip() in ("", "-", "None")
        )

        try:
            if bestand == "Polis" or bestand_is_empty:
                #query      = build_sql_query(rule_json, table_name="master_data")
                query      = build_query_with_llm(rule_json,bestand = bestand,table_name="master_data")
                df_matches = pd.read_sql_query(query, conn)
                print(f"SQL [{tc_id}]:\n{query}")
            else:
                item_table = f"{bestand}_data"
                query = f"""
                    SELECT i.*, m.pakketnr
                    FROM   {item_table} i
                    LEFT JOIN master_data m
                           ON i.Polisbeeldid = m.Polisbeeldid
                """
                df_matches = pd.read_sql_query(query, conn)
                print(f"SQL [{tc_id}] (item join):\n{query}")
        except Exception as e:
            st.error(f"DB query failed for {tc_id}: {e}")
            results.append({"TestCase_ID": tc_id, "Status": "DB_ERROR"})
            continue

        # Normalise column names
        df_matches.columns = df_matches.columns.str.lower()

        if df_matches.empty or "pakketnr" not in df_matches.columns:
            results.append({"TestCase_ID": tc_id, "Status": "NO_DB_MATCH"})
            continue

        # ── STEP 3: Fetch JSON payload by pakketnr ─────────────────────────────
        pakket_list = (
            df_matches["pakketnr"]
            .astype(str)
            #.str.lstrip("0")
            .replace("nan", "0") 
            .replace("", "0")
            .unique()
            .tolist()
        )

        try:
            json_matches = fetch_json_by_pakket_list(
                zip_path=zip_path,
                pakket_list=pakket_list,
                product=product
            )
        except Exception as e:
            st.error(f"JSON fetch failed for {tc_id}: {e}")
            results.append({"TestCase_ID": tc_id, "Status": "JSON_FETCH_ERROR"})
            continue

        print(f"JSON matches [{tc_id}]: {len(json_matches)}")

        if not json_matches:
            results.append({"TestCase_ID": tc_id, "Status": "NO_JSON_FOUND"})
            continue

        # ── STEP 4: Pick one match and display in sidebar ──────────────────────
        match      = random.choice(json_matches)
        pakketnr   = match["OLDPOLICYNR"]
        payload    = match["FULL_POLICY"]
        file_name  = match["FILE"]

        with st.sidebar:
            with st.container():
                st.divider()
                st.subheader(f"🧪 {tc_id}")
                col1, col2, col3 = st.columns(3)
                col1.metric("Pakketnr", pakketnr)
                col2.success("JSON Found")
                col3.write(file_name)
                with st.expander("View Payload"):
                    st.json(payload)

        results.append({
            "TestCase_ID": tc_id,
            "Pakketnr":    pakketnr,
            "File":        file_name,
            "Status":      "PASS",
        })

    progress.empty()
    status.empty()
    return pd.DataFrame(results)


# ══════════════════════════════════════════════════════════════════════════════
# STREAMLIT RENDER PIPELINE
# ══════════════════════════════════════════════════════════════════════════════

# ── Poll voice queue (before any rendering) ────────────────────────────────────
voice_had_input = False
while not voice_queue.empty():
    try:
        user_text = voice_queue.get_nowait()
    except queue.Empty:
        break
    add_message("user", user_text)
    response = process_voice_command(user_text)
    add_message("assistant", response, say=True)
    voice_had_input = True

# ── Sidebar ────────────────────────────────────────────────────────────────────
with st.sidebar:
    st.header("System Controls")
    with st.expander("Upload / Rebuild Files", expanded=False):
        framework_file = st.file_uploader("Upload Framework File", type=["xlsx"], key="framework")
        master_file    = st.file_uploader("Upload Master Data File", type=["xlsx", "csv"], key="master")
        json_zip_file  = st.file_uploader("Upload JSON ZIP", type=["zip"], key="json")
        if st.button("Rebuild All"):
            try:
                if framework_file: save_framework(framework_file)
                if master_file:    build_master_database(master_file)
                if json_zip_file:  build_json_index(json_zip_file)
                st.success("All files rebuilt!")
            except Exception as e:
                st.error(f"Rebuild failed: {e}")

    available_products = get_products_from_db()
    products = st.multiselect(
        "Select Products", available_products,
        default=st.session_state.selected_products,
    )

# ── React to product selection change ─────────────────────────────────────────
if products != st.session_state.last_selected_products:
    st.session_state.generation_spoken  = False
    st.session_state.tests_run          = False
    st.session_state.testcase_df        = None
    st.session_state.test_results_df    = None
    st.session_state.selected_products = products
    st.session_state.last_selected_products = products

    if products:
        from src.query_builder.querybuilder import product_db_exists
        from src.rule_engine.sql_builder import build_sql_query,build_query_with_llm
        exists, db_path = product_db_exists(products)
        st.session_state.exists  = exists
        st.session_state.db_path = db_path
        if exists:
            add_message("assistant", "Product database already exists. Proceeding to test case generation.", say=True)
        else:
            add_message("assistant", "Great! Now please upload the product file.", say=True)

# ── Title ──────────────────────────────────────────────────────────────────────
st.title("🤖 IANN Agentic Automation Engine")

# ── Render chat messages (always at top of main area) ─────────────────────────
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.write(msg["content"])

# ── Chat text input ────────────────────────────────────────────────────────────
user_input = st.chat_input("Send a message...")
if user_input:
    add_message("user", user_input)
    response = process_voice_command(user_input)
    add_message("assistant", response, say=True)
    st.rerun()

st.divider()

# ── Operational area (below chat) ─────────────────────────────────────────────
if products:
    conn    = get_connection()
    product = products[0]   # primary product for JSON lookup

    # ── Phase A: Test case generation ─────────────────────────────────────────
    if st.session_state.get("exists") and not st.session_state.get("generation_spoken"):
        st.session_state.generation_spoken = True

        msg = "Generating test cases now. Please wait."
        add_message("assistant", msg, say=True)
        with st.chat_message("assistant"):
            st.write(msg)

        with st.spinner("Generating test cases..."):
            try:
                testcase_df = generate_test_case({"product": product, "conn": conn})
                st.session_state.testcase_df = testcase_df
            except Exception as e:
                st.error(f"Test case generation failed: {e}")
                st.stop()

        if st.session_state.testcase_df is None or st.session_state.testcase_df.empty:
            st.error("No test cases generated.")
        else:
            n = len(st.session_state.testcase_df)
            done_msg = f"{n} test cases generated."
            add_message("assistant", done_msg, say=True)
            with st.chat_message("assistant"):
                st.write(done_msg)
            st.success(f"✅ {n} test cases ready.")
            with st.expander("Preview Test Cases"):
                st.dataframe(st.session_state.testcase_df.head(20), use_container_width=True)

    # ── Phase B: Upload product file ───────────────────────────────────────────
    elif not st.session_state.get("exists"):
        st.markdown(f"### Upload Product Files for: {', '.join(products)}")
        for prod in products:
            uploaded_file = st.file_uploader(
                f"Upload file for {prod}", type=["xlsx", "csv"],
                key=f"upload_{prod}"
            )
            if uploaded_file and not st.session_state.get(f"db_built_{prod}", False):
                with st.spinner(f"Storing {prod}..."):
                    try:
                        build_product_database(uploaded_file, prod)
                        st.session_state[f"db_built_{prod}"] = True
                        st.success(f"✅ {prod} stored successfully.")
                        upload_msg = f"Product file for {prod} stored. Ready for test case generation."
                        add_message("assistant", upload_msg, say=True)
                        with st.chat_message("assistant"):
                            st.write(upload_msg)
                    except Exception as e:
                        st.error(f"Failed to store {prod}: {e}")

    # ── Phase C: Auto-run tests immediately after generation ──────────────────
    # Triggers automatically when testcase_df is ready and tests haven't run yet.
    # No button needed — execution is part of the automated pipeline.
    if (
        st.session_state.testcase_df is not None
        and not st.session_state.testcase_df.empty
        and not st.session_state.tests_run
        and st.session_state.test_results_df is None
    ):
        st.session_state.tests_run = True

        run_msg = f"Test cases ready. Automatically executing {len(st.session_state.testcase_df)} tests now."
        add_message("assistant", run_msg, say=True)
        with st.chat_message("assistant"):
            st.write(run_msg)

        results_df = execute_all_tests(
            testcase_df = st.session_state.testcase_df,
            conn        = conn,
            zip_path    = ZIP_PATH,
            product     = product,
        )
        st.session_state.test_results_df = results_df

        passed  = len(results_df[results_df["Status"] == "PASS"])
        failed  = len(results_df[results_df["Status"] != "PASS"])
        summary = f"Test run complete. {passed} passed, {failed} failed."
        add_message("assistant", summary, say=True)
        with st.chat_message("assistant"):
            st.write(summary)

    # ── Phase D: Show results ──────────────────────────────────────────────────
    if st.session_state.test_results_df is not None:
        results_df = st.session_state.test_results_df
        passed = len(results_df[results_df["Status"] == "PASS"])
        failed = len(results_df[results_df["Status"] != "PASS"])

        r1, r2, r3 = st.columns(3)
        r1.metric("Total",  len(results_df))
        r2.metric("Passed", passed, delta=f"+{passed}")
        r3.metric("Failed", failed, delta=f"-{failed}", delta_color="inverse")

        with st.expander("Full Test Results"):
            st.dataframe(results_df, use_container_width=True)

        if st.button("🔄 Reset & Re-run"):
            st.session_state.tests_run       = False
            st.session_state.test_results_df = None
            st.session_state.testcase_df     = None
            st.session_state.generation_spoken = False
            st.rerun()

# ── Auto-refresh for voice polling ────────────────────────────────────────────
if st.session_state.listener_started:
    st.markdown("""
    <script>
    (function() {
        if (window._voicePollActive) return;
        window._voicePollActive = true;
        setInterval(function() {
            window.dispatchEvent(new Event('streamlit:componentReady'));
        }, 1500);
    })();
    </script>
    """, unsafe_allow_html=True)

if voice_had_input:
    st.rerun()
