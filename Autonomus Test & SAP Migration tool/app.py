import streamlit as st
import threading
import queue
import sqlite3
from src.products import get_products_from_db, build_product_database
from src.voice.local_sapi import speak
from src.voice.local_stt import listen_continuously
from graph.workflow import build_graph

st.set_page_config(layout="wide", page_title="🤖 IANN Agentic Automation Engine")

# ── Session state ──────────────────────────────────────────────────────────────
defaults = {
    "messages": [],
    "selected_products": [],
    "last_selected_products": [],
    "listener_started": False,
    "generation_spoken": False,
    "exists": False,
    "db_path": None,
}
for key, val in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = val

if "qa_graph" not in st.session_state:
    st.session_state.qa_graph = build_graph()

if "voice_queue" not in st.session_state:
    st.session_state.voice_queue = queue.Queue()
voice_queue = st.session_state.voice_queue

# ── Helpers ────────────────────────────────────────────────────────────────────
def add_message(role: str, text: str, say: bool = False):
    """Append to messages. Deduplicates consecutive identical messages."""
    last = st.session_state.messages[-1] if st.session_state.messages else {}
    if last.get("role") == role and last.get("content") == text:
        return
    st.session_state.messages.append({"role": role, "content": text})
    if say and role == "assistant":
        speak(text)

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
    return "I am ready. You can select a product, upload files, or start automation."

# ── Background voice listener ──────────────────────────────────────────────────
def listener_thread(q: queue.Queue):
    speak("QA Copilot ready You can select a product to begin.")
    while True:
        text = listen_continuously()
        if text:
            print("STT:", text)
            q.put(text)

if not st.session_state.listener_started:
    threading.Thread(target=listener_thread, args=(voice_queue,), daemon=True).start()
    st.session_state.listener_started = True

# ── STEP 1: Drain voice queue into session state FIRST ────────────────────────
# This must happen before ANY rendering so messages are ready for display.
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

# ── STEP 2: React to product selection ────────────────────────────────────────
# Read products from sidebar widget below — but we need products value first.
# So sidebar runs here logically (Streamlit renders it in the sidebar visually).
with st.sidebar:
    st.header("System Controls")
    with st.expander("Upload / Rebuild Files", expanded=False):
        framework_file = st.file_uploader("Upload Framework File", type=["xlsx"], key="framework")
        master_file    = st.file_uploader("Upload Master Data File", type=["xlsx", "csv"], key="master")
        json_zip       = st.file_uploader("Upload JSON ZIP", type=["zip"], key="json")
        if st.button("Rebuild All"):
            try:
                if framework_file: save_framework(framework_file)
                if master_file:    build_master_database(master_file)
                if json_zip:       build_json_index(json_zip)
                st.success("All files rebuilt!")
            except Exception as e:
                st.error(f"Rebuild failed: {e}")

    available_products = get_products_from_db()
    products = st.multiselect(
        "Select Products", available_products,
        default=st.session_state.selected_products,
    )

# React to selection change — update state + queue message
if products != st.session_state.last_selected_products:
    st.session_state.generation_spoken = False
    st.session_state.selected_products = products
    st.session_state.last_selected_products = products
    if products:
        from src.query_builder.querybuilder import product_db_exists
        exists, db_path = product_db_exists(products)
        st.session_state.exists = exists
        st.session_state.db_path = db_path
        if exists:
            add_message("assistant", "Product database already exists. We can proceed to test case generation.", say=True)
        else:
            add_message("assistant", "Great! Now please upload the product file.", say=True)

# ── STEP 3: Title ─────────────────────────────────────────────────────────────
st.title("IANN Agentic Automation Engine")

# ── STEP 4: Render ALL messages first, before any widgets ─────────────────────
# This is the key: messages render at the TOP of the main area,
# above product uploads and test case output.
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.write(msg["content"])

# ── STEP 5: Chat input (sits right below messages) ────────────────────────────
user_input = st.chat_input("Send a message")
if user_input:
    add_message("user", user_input)
    response = process_voice_command(user_input)
    add_message("assistant", response, say=True)
    st.rerun()

# ── STEP 6: Operational widgets below chat ────────────────────────────────────
if products:
    st.divider()

    DB_PATH = "local_db/data.db"

    @st.cache_resource
    def get_connection():
        return sqlite3.connect(DB_PATH, check_same_thread=False)
    conn = get_connection()

    if st.session_state.get("exists") and not st.session_state.get("generation_spoken", False):
        st.session_state.generation_spoken = True
        add_message("assistant", "Initiating test case generation now.", say=True)

        # Show the new message immediately before the spinner
        with st.chat_message("assistant"):
            st.write("Initiating test case generation now.")

        with st.spinner("Generating test cases..."):
            try:
                from src.gen_testcase import generate_test_case
                testcase_df = generate_test_case({"product": products[0], "conn": conn})
            except Exception as e:
                st.error(f"Test case generation failed: {e}")
                st.stop()

        if testcase_df is None or testcase_df.empty:
            st.error("No test cases generated.")
        else:
            st.success(f"✅ {len(testcase_df)} test cases generated.")
            with st.expander("Preview Test Cases"):
                st.dataframe(testcase_df.head(20), use_container_width=True)
        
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
                        msg = f"Product file for {prod} stored. Ready for test case generation."
                        add_message("assistant", msg, say=True)
                        # Show immediately without waiting for rerun
                        with st.chat_message("assistant"):
                            st.write(msg)
                    except Exception as e:
                        st.error(f"Failed to store {prod}: {e}")

# ── STEP 7: Auto-refresh for voice input ──────────────────────────────────────
# Instead of st.rerun() loops, use a lightweight JS ping every 1.5s.
# This triggers a Streamlit rerun which polls the voice queue again.
if st.session_state.listener_started:
    st.markdown("""
    <script>
    (function() {
        // Only set up once — check if already running
        if (window._voicePollActive) return;
        window._voicePollActive = true;
        setInterval(function() {
            // Trigger Streamlit rerun by dispatching a harmless event
            window.dispatchEvent(new Event('streamlit:componentReady'));
        }, 1500);
    })();
    </script>
    """, unsafe_allow_html=True)

# Immediate rerun if voice just fired (faster than waiting for JS interval)
if voice_had_input:
    st.rerun()
