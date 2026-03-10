import streamlit as st
import openpyxl
import os
import sqlite3
import pandas as pd

def get_products_from_db():

    conn = sqlite3.connect("local_db/data.db")

    # Get column names from table
    cursor = conn.execute("PRAGMA table_info(framework_data)")

    columns = [row[1] for row in cursor.fetchall()]

    print("Columns in framework_data:", columns)

    conn.close()

    # Clean column names
    cleaned_columns = [col.strip() for col in columns]

    if "Text" not in cleaned_columns:
        return []

    text_index = cleaned_columns.index("Text")

    products = cleaned_columns[:text_index]

    return products



def build_product_database(uploaded_file, product_name):
    db_folder = "local_db"
    
    os.makedirs(db_folder, exist_ok=True)
    
    db_path = os.path.join(db_folder, "data.db")
    table_name = f"{product_name}_data"
    #db_path = f"data/{product_name}_data.db"

    if uploaded_file.name.endswith(".csv"):
        df = pd.read_csv(uploaded_file)
    else:
        df = pd.read_excel(uploaded_file)

    conn = sqlite3.connect(db_path)

    df.to_sql(
        f"{product_name}_data",
        conn,
        if_exists="replace",
        index=False
    )

    conn.close()

    return db_path