import sqlite3


def product_db_exists(products):
    conn = sqlite3.connect("local_db/data.db")
    cursor = conn.cursor()

    for product in products:
        table_name = f"{product}_data"
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,)
        )
        if cursor.fetchone() is None:
            conn.close()
            return False, None

    conn.close()
    return True, "local_db/data.db"
