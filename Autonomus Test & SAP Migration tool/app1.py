import streamlit as st
import threading
import queue
import sqlite3
from src.products import get_products_from_db, build_product_database
from src.voice.local_sapi import speak
from src.voice.local_stt import listen_continuously
from graph.workflow import build_graph


def assistant_reply(text):
    # prevent duplicate consecutive messages
    if not st.session_state.messages or st.session_state.messages[-1]["content"] != text:
        st.session_state.messages.append({"role": "assistant", "content": text})
        speak(text)

# -------------------------
# Initialize session state
# -------------------------
if "qa_graph" not in st.session_state:
    st.session_state.qa_graph = build_graph()

if "last_selected_products" not in st.session_state:
    st.session_state.last_selected_products = []

if "product_upload_completed" not in st.session_state:
    st.session_state.product_upload_completed = False

if "messages" not in st.session_state:
    st.session_state.messages = []

if "selected_products" not in st.session_state:
    st.session_state.selected_products = []

if "listener_started" not in st.session_state:
    st.session_state.listener_started = False

#if "voice_queue" not in st.session_state:
 #   st.session_state.voice_queue = queue.Queue()
voice_queue = queue.Queue()
# -------------------------
# Helper: Match spoken product
# -------------------------
def match_product_name(text, available_products):
    text = text.lower()
    for prod in available_products:
        if prod.lower() in text:
            return prod
    return None

# -------------------------
# Conversational command processor
# -------------------------
def process_conversational_command(text):
    text = text.lower()
    available_products = get_products_from_db()

    # Phase 1: Product selection via voice
    selected_product = match_product_name(text, available_products)
    if selected_product:
        st.session_state.selected_products = [selected_product]
        return f"You selected *{selected_product}*. Please upload the product file."

    # Phase 2: After upload
    if "upload" in text or "done" in text:
        if not st.session_state.selected_products:
            return "Please select a product first."
        products = st.session_state.selected_products
        missing = [p for p in products if st.session_state.get(f"upload_{p}") is None]
        if missing:
            return f"Please upload the file(s) for: {', '.join(missing)}"
        else:
            return "Upload complete! Can we start the test case generation?"

    return "I am ready. You can select a product, upload files, or start automation."

# -------------------------
# Background listener thread
# -------------------------
def listener_thread(q):
    speak("QA Copilot ready. You can select a product to begin.")
    while True:
        text = listen_continuously()
        print("DEBUG STT OUTPUT:", text)  # 👈 ADD THIS
        if text:
            print("DEBUG STT OUTPUT:", text)  # 👈 ADD THIS
            q.put(text)
            #st.session_state.voice_queue.put(text)

if not st.session_state.listener_started:
    threading.Thread(target=listener_thread, args=(voice_queue,), daemon=True).start()
    st.session_state.listener_started = True

# -------------------------
# Streamlit UI
# -------------------------
st.set_page_config(layout="wide")
st.title("🤖 IANN Agentic Automation Engine")

# Sidebar: File uploads
with st.sidebar:
    st.header("System Controls")

    # Upload framework/master/json files
    with st.expander("📂 Upload / Rebuild Files", expanded=False):
        framework_file = st.file_uploader("Upload Framework File", type=["xlsx"], key="framework")
        master_file = st.file_uploader("Upload Master Data File", type=["xlsx", "csv"], key="master")
        json_zip = st.file_uploader("Upload JSON ZIP", type=["zip"], key="json")

        rebuild = st.button("🔄 Rebuild All")
        if rebuild:
            if framework_file:
                save_framework(framework_file)
            if master_file:
                build_master_database(master_file)
            if json_zip:
                build_json_index(json_zip)
            st.success("All files rebuilt successfully!")

    # Product selection
    # Product selection
available_products = get_products_from_db()
products = st.multiselect(
    "Select Products",
    available_products,
    default=st.session_state.selected_products
)

# Detect change (only for speaking)
if products != st.session_state.last_selected_products:
    st.session_state.generation_spoken = False
    st.session_state.selected_products = products
    st.session_state.last_selected_products = products
    st.session_state.product_message_shown = False
    st.session_state.generation_spoken = False

    if products:
        from src.query_builder.querybuilder import product_db_exists
        #exists, db_path = product_db_exists(products)
        exists, db_path = product_db_exists(products)
        st.session_state.exists = exists
        st.session_state.db_path = db_path
        
        if st.session_state.get("exists"):
            response = "Product database already exists. We can proceed to test case generation."            
        else:                
            response = "Great. Now we can upload the product file."
        assistant_reply(response)    
       # if not st.session_state.get("product_message_shown", False):
        #     st.session_state.messages.append({"role": "assistant", "content": response})             
         #    speak(response)
          #   st.session_state.product_message_shown = True    
       # st.session_state.messages.append({"role": "assistant", "content": response})
        #with st.chat_message("assistant"):
         #   st.write(response)
        #speak(response)
        #st.rerun()
        #if "voice_queue" not in st.session_state:
         #   st.session_state.voice_queue = queue.Queue()
        #voice_queue = st.session_state.voice_queue
        #voice_queue.put(response)

# Always render upload UI if products exist
if products:
    DB_PATH = "local_db/data.db"
    @st.cache_resource
    def get_connection():
        return sqlite3.connect(DB_PATH, check_same_thread=False)
    conn = get_connection()
    
    if st.session_state.get("exists") and not st.session_state.get("generation_spoken", False):
        #st.success(f"Product database already exists at {db_path}. You can proceed to test case generation.")
        from src.gen_testcase import generate_test_case
        response = "We got everything. Now I am initiating the first step: creating test cases."
        assistant_reply(response)
        #st.session_state.messages.append({"role": "assistant", "content": response})        
        #speak(response)
        #st.rerun()
        #if "voice_queue" not in st.session_state:
         #   st.session_state.voice_queue = queue.Queue()
        #voice_queue = st.session_state.voice_queue
        #voice_queue.put(response)
        st.session_state.generation_spoken = True
        testcase_df = generate_test_case({"product": products[0], "conn": conn})
        
        if testcase_df is None or testcase_df.empty:
            st.error("No test cases generated")
            st.stop()

        st.success(f"{len(testcase_df)} test cases generated")

        with st.expander("Preview Test Cases"):
            st.dataframe(testcase_df.head(20), use_container_width=True)
    else:    
        st.markdown(f"### Upload Product Files for: {', '.join(products)}")    
        for prod in products:
            uploaded_file = st.file_uploader(
                f"Upload file for {prod}",
                type=["xlsx", "csv"],
                key=f"upload_{prod}"
                )

            # Speak only once per product upload
            if uploaded_file and not st.session_state.get(f"db_built_{prod}", False):
                response = "Storing the product file locally in database for testing."
                assistant_reply(response)
                #st.rerun()
                if "voice_queue" not in st.session_state:
                    st.session_state.voice_queue = queue.Queue()
                voice_queue = st.session_state.voice_queue
                #voice_queue.put(response)
                #st.session_state[f"upload_spoken_{prod}"] = True
                #build_index = st.button("Build Index for Product File")
                build_product_database(uploaded_file, prod)
                st.session_state[f"db_built_{prod}"] = True
                st.success(f"{prod} stored successfully in local SQLite database.")            
                response = "We got everything. Now I am initiating the first step: creating test cases."
                assistant_reply(response)
                #st.rerun()
                #speak(response)
                #if "voice_queue" not in st.session_state:
                 #   st.session_state.voice_queue = queue.Queue()
                #voice_queue = st.session_state.voice_queue
                #voice_queue.put(response)

# -------------------------
# Poll voice queue safely
# -------------------------
def poll_voice_queue():
    q = voice_queue
    while not q.empty():
        user_text = q.get()
        st.session_state.messages.append({"role": "user", "content": user_text})
        response = process_conversational_command(user_text)
        st.session_state.messages.append({"role": "assistant", "content": response})
        speak(response)

# -------------------------
# Display messages
# -------------------------
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.write(msg["content"])

if not voice_queue.empty():
    text = voice_queue.get()
    speak(text)

# Poll voice queue on every render
poll_voice_queue()

# Chat input for manual text
user_input = st.chat_input("Send a message")
if user_input:
    st.session_state.messages.append({"role": "user", "content": user_input})
    response = process_conversational_command(user_input)
    st.session_state.messages.append({"role": "assistant", "content": response})
    speak(response)