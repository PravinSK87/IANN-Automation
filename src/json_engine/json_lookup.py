import sqlite3
import zipfile
import json

def fetch_json_by_pakket_list(zip_path, pakket_list, product, key_name="OLDPOLICYNR"):
    """
    Scan ZIP once and return payloads matching ANY pakketnr in list,
    filtered by CONTRACTTYPE = 'WOONHUIS'.
    """

    # -----------------------------
    # normalize pakket numbers
    # -----------------------------
    pakket_set = set(str(p).lstrip("0") or "0" for p in pakket_list)
    #pakket_list_norm = list(pakket_set)

    matches = []
    # -----------------------------
    # STEP 1 — GET MATCHING FILES FROM INDEX DB
    # -----------------------------
    conn = sqlite3.connect("local_db/json_index.db")
    cursor = conn.cursor()

    batch_size = 900   # avoid SQLite variable limit (999)

    file_rows = []
    print(product)
    query = f"""
            SELECT file_name, oldpolicynr
            FROM json_index
            WHERE UPPER(product) = UPPER(?)
        """

    cursor.execute(query, (product,))
    file_rows.extend(cursor.fetchall())
    #print(file_rows)
    file_name = None
    for db_file, db_policy in file_rows:
        if str(db_policy).lstrip("0") in pakket_set:
            file_name = db_file
            break    
    print(file_name)
    if not file_name:
        print("No matching file found in index")
        return []
    conn.close()

    if not file_rows:
        return []

    with zipfile.ZipFile(zip_path, "r") as z:
        #for file_name in z.namelist():
        #for file_name, db_policy in file_rows:
         #   if not file_name.endswith(".json"):
          #      continue

        try:
            with z.open(file_name) as f:
                data = json.load(f)
                
                # handle list or dict JSON
            if isinstance(data, list):
                items = data
            else:
                items = [data]

            for item in items:
                policy = item.get("POLICY", {})
                    # normalize JSON policy number
                old_policy_nr = str(policy.get(key_name, "")).lstrip("0") or "0"
                                    
                if old_policy_nr in pakket_set:
                    contracts = policy.get("CONTRACT", [])
                        # filter WOONHUIS contracts
                    woonhuis_contracts = [
                            c for c in contracts if c.get("CONTRACTTYPE", "").upper() == "WOONHUIS"
                        ]

                    if woonhuis_contracts:
                            matches.append({
                                "OLDPOLICYNR": old_policy_nr,
                                "CONTRACT": woonhuis_contracts,
                                "FULL_POLICY": policy,
                                "FILE": file_name
                            })
                            #return matches

        except Exception as e:
            print(f"Error reading {file_name}: {e}")

    return matches
