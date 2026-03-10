import sqlite3
import pandas as pd

def generate_test_case(state):

    product = state["product"]
    conn = state["conn"]

    query = """
        SELECT
            ROW_NUMBER() OVER (ORDER BY rowid) AS TestCase_ID,
            "Text \n" AS Text,
            Bestand,
            "Naam kolom" AS Naam_kolom,
            Validatie
        FROM framework_data
        WHERE {} = 'x'
    """.format(product)

    df = pd.read_sql(query, conn)
    return df  