"""
build_json_index.py
───────────────────
Rebuilds json_index.db from the ZIP file.

Key insight from JSON structure:
- There is no PRODUCT field in POLICY{}
- Product is derived from CONTRACTTYPE inside CONTRACT[]
- One policy can have multiple contract types (WOONHUIS, INBOEDEL, DRP etc.)
- So we store ONE ROW PER CONTRACT TYPE PER POLICY
  → allows filtering by product (e.g. "WOONHUIS") to find matching policies

Run once:
    python build_json_index.py
"""

import zipfile
import json
import sqlite3

ZIP_PATH = "data/payloads.zip"
INDEX_DB = "local_db/json_index.db"
KEY_NAME = "OLDPOLICYNR"


def rebuild_index(zip_path: str, db_path: str):
    print(f"Building index from {zip_path} ...")

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA cache_size=-128000")

    conn.execute("DROP TABLE IF EXISTS json_index")
    conn.execute("""
        CREATE TABLE json_index (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            product       TEXT,        -- CONTRACTTYPE e.g. WOONHUIS, INBOEDEL
            file_name     TEXT,
            oldpolicynr   TEXT,
            byte_offset   INTEGER,     -- byte start of this policy item in the file
            byte_length   INTEGER      -- byte length of this policy item
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_product_policy
        ON json_index (product, oldpolicynr)
    """)
    conn.commit()

    rows  = []
    BATCH = 5000
    total_policies = 0

    with zipfile.ZipFile(zip_path, "r") as z:
        files = [f for f in z.namelist() if f.endswith(".json")]
        print(f"Found {len(files)} JSON file(s) in ZIP\n")

        for file_idx, file_name in enumerate(files):
            print(f"  [{file_idx+1}/{len(files)}] {file_name}")

            try:
                with z.open(file_name) as f:
                    raw = f.read()
            except Exception as e:
                print(f"    ERROR reading: {e}")
                continue

            try:
                items = json.loads(raw)
            except Exception as e:
                print(f"    ERROR parsing JSON: {e}")
                continue

            if not isinstance(items, list):
                items = [items]

            # Track byte offset per item by re-encoding each one.
            # offset starts at 1 to skip the opening "[" of the array.
            offset = 1

            for item in items:
                policy        = item.get("POLICY", {})
                old_policy_nr = str(policy.get(KEY_NAME, "")).lstrip("0") or "0"
                contracts     = policy.get("CONTRACT", [])

                # Collect unique contract types for this policy
                contract_types = list({
                    c.get("CONTRACTTYPE", "").upper()
                    for c in contracts
                    if c.get("CONTRACTTYPE", "").strip()
                })

                # Re-encode to get exact byte size of this item
                item_bytes  = json.dumps(item, separators=(',', ':')).encode()
                byte_length = len(item_bytes)

                # One index row per contract type
                for contract_type in contract_types:
                    rows.append((
                        contract_type,
                        file_name,
                        old_policy_nr,
                        offset,
                        byte_length,
                    ))

                offset += byte_length + 1   # +1 for comma between items
                total_policies += 1

                if len(rows) >= BATCH:
                    conn.executemany("""
                        INSERT INTO json_index
                            (product, file_name, oldpolicynr, byte_offset, byte_length)
                        VALUES (?, ?, ?, ?, ?)
                    """, rows)
                    conn.commit()
                    rows.clear()
                    print(f"    ... indexed {total_policies} policies so far")

        if rows:
            conn.executemany("""
                INSERT INTO json_index
                    (product, file_name, oldpolicynr, byte_offset, byte_length)
                VALUES (?, ?, ?, ?, ?)
            """, rows)
            conn.commit()

    total_rows = conn.execute("SELECT COUNT(*) FROM json_index").fetchone()[0]
    products   = conn.execute(
        "SELECT product, COUNT(*) FROM json_index GROUP BY product ORDER BY product"
    ).fetchall()

    print(f"\n✅ Done. {total_policies:,} policies → {total_rows:,} index rows in {db_path}")
    print("\nProducts indexed:")
    for prod, count in products:
        print(f"  {prod:<20} {count:>6} rows")

    conn.close()


if __name__ == "__main__":
    rebuild_index(ZIP_PATH, INDEX_DB)
