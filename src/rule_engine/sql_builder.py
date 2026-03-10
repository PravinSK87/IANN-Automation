def build_sql_query(rule_json, table_name):
    """
    Build safe SQL query from normalized rule.
    """

    if not rule_json:
        raise ValueError("Invalid rule_json")

    column = rule_json["column"]
    operator = rule_json["operator"]
    value = rule_json.get("value")

    base_query = f"SELECT * FROM {table_name} WHERE "

    # ------------------------------
    # IS NULL / IS NOT NULL
    # ------------------------------
    if operator in ["IS NULL", "IS NOT NULL"]:
        return f"{base_query}{column} {operator}"

    # ------------------------------
    # BETWEEN
    # ------------------------------
    if operator == "BETWEEN":
        val1, val2 = value
        return f"{base_query}{column} BETWEEN '{val1}' AND '{val2}'"

    # ------------------------------
    # IN
    # ------------------------------
    if operator == "IN":
        formatted_values = ",".join(
            [f"'{v}'" for v in value]
        )
        return f"{base_query}{column} IN ({formatted_values})"

    # ------------------------------
    # NORMAL OPERATORS (=, >, <)
    # ------------------------------
    return f"{base_query}{column} {operator} '{value}'"


"""
llm_query_builder.py
────────────────────
Generates SQLite SELECT queries from a normalized rule_json using Ollama.

Strategy:
  - Simple rules  (single operator + value list, no conditions)
    → fast-path: build SQL directly, no LLM call needed
  - Complex rules (condition_field / condition_table populated)
    → LLM generates the SQL, validated before returning
  - LLM fails or returns invalid SQL
    → falls back to fast-path builder, logs the failure
"""

import re
import json
import sqlite3
import logging
from langchain_core.messages import HumanMessage
from langchain_community.chat_models import ChatOllama

log = logging.getLogger(__name__)

llm = ChatOllama(model="qwen2.5:7b", temperature=0)   # deterministic for SQL


# ─────────────────────────────────────────────────────────────────────────────
# Schema helpers
# ─────────────────────────────────────────────────────────────────────────────

def get_table_schema(conn: sqlite3.Connection, table_name: str) -> str:
    """
    Return a compact schema string for the LLM prompt.
    e.g.  master_data(Polisbeeldid, pakketnr, dekking, ...)
    """
    try:
        cur = conn.execute(f"PRAGMA table_info({table_name})")
        cols = [row[1] for row in cur.fetchall()]
        if not cols:
            return f"{table_name}(unknown — table may not exist)"
        return f"{table_name}({', '.join(cols)})"
    except Exception as e:
        return f"{table_name}(error: {e})"


def get_relevant_schemas(conn: sqlite3.Connection, rule_json: dict, bestand: str) -> str:
    """
    Build a schema block covering every table the query might touch.
    Always includes master_data; adds the product item table when bestand
    is a real product name (not 'Polis', '-', or empty).
    """
    tables = ["master_data"]

    bestand_clean = str(bestand or "").strip()
    if bestand_clean and bestand_clean not in ("", "-", "None", "Polis"):
        tables.append(f"{bestand_clean}_data")

    # Also include a condition table if the rule references one
    cond_table = rule_json.get("condition_table", "").strip()
    if cond_table and cond_table not in tables:
        tables.append(cond_table)

    return "\n".join(get_table_schema(conn, t) for t in tables)


# ─────────────────────────────────────────────────────────────────────────────
# Fast-path builder (no LLM) — handles simple operator + value list rules
# ─────────────────────────────────────────────────────────────────────────────

OPERATOR_SQL_MAP = {
    "==": "=",
    "!=": "!=",
    ">":  ">",
    "<":  "<",
    ">=": ">=",
    "<=": "<=",
}

def _fast_path_query(rule_json: dict, table_name: str) -> str | None:
    """
    Build a simple WHERE clause directly from rule_json.
    Returns None if the rule is too complex for fast-path.
    """
    target_field      = rule_json.get("target_field", "").strip()
    validation_op     = rule_json.get("validation_operator", "").strip()
    validation_values = rule_json.get("validation_value", [])
    condition_field   = rule_json.get("condition_field", "").strip()

    # Fast-path only handles: no condition + known operator + at least one value
    if condition_field:
        return None   # complex — hand off to LLM
    if not target_field or not validation_op or not validation_values:
        return None

    sql_op = OPERATOR_SQL_MAP.get(validation_op, validation_op)

    if len(validation_values) == 1:
        val = validation_values[0]
        # Numeric check — no quotes needed
        clause = (
            f"{target_field} {sql_op} {val}"
            if val.replace(".", "", 1).isdigit()
            else f"{target_field} {sql_op} '{val}'"
        )
    else:
        # Multiple values → IN / NOT IN
        quoted = ", ".join(
            v if v.replace(".", "", 1).isdigit() else f"'{v}'"
            for v in validation_values
        )
        if sql_op == "!=":
            clause = f"{target_field} NOT IN ({quoted})"
        else:
            clause = f"{target_field} IN ({quoted})"

    return (
        f"SELECT * FROM {table_name}\n"
        f"WHERE {clause}"
    )


# ─────────────────────────────────────────────────────────────────────────────
# SQL validation — catch obvious LLM mistakes before hitting the DB
# ─────────────────────────────────────────────────────────────────────────────

def _validate_sql(sql: str) -> tuple[bool, str]:
    """
    Basic sanity checks on generated SQL.
    Returns (is_valid, reason).
    """
    sql_upper = sql.strip().upper()

    if not sql_upper.startswith("SELECT"):
        return False, "Query must start with SELECT"

    if any(kw in sql_upper for kw in ("DROP", "DELETE", "INSERT", "UPDATE", "ALTER", "TRUNCATE")):
        return False, "Destructive SQL keyword detected"

    if "FROM" not in sql_upper:
        return False, "Missing FROM clause"

    return True, "ok"


# ─────────────────────────────────────────────────────────────────────────────
# Main entry point
# ─────────────────────────────────────────────────────────────────────────────

def build_query_with_llm(
    rule_json:  dict,
    bestand:    str = "Polis",
    table_name: str = "master_data",
) -> str:
    """
    Generate a SQLite SELECT query from a normalized rule_json.

    Args:
        rule_json:   Output of normalize_validation_rule()
        conn:        SQLite connection (used to read schema)
        bestand:     The 'Bestand' value from the test case row
        table_name:  Primary table to query (default: master_data)

    Returns:
        A valid SQLite SELECT query string.

    Raises:
        ValueError if neither fast-path nor LLM produces a usable query.
    """
    conn = sqlite3.connect("local_db/data.db") 
    if not rule_json:
        raise ValueError("rule_json is None or empty")

    # ── 1. Try fast-path first (no LLM cost) ──────────────────────────────────
    fast_sql = _fast_path_query(rule_json, table_name)
    if fast_sql:
        log.debug("Fast-path query used for field '%s'", rule_json.get("target_field"))
        print(f"[QueryBuilder] Fast-path SQL:\n{fast_sql}")
        return fast_sql

    # ── 2. Complex rule — ask Ollama ───────────────────────────────────────────
    schema_block = get_relevant_schemas(conn, rule_json, bestand)

    prompt = f"""You are a SQLite expert. Generate a single valid SQLite SELECT query.

RULES:
- Output ONLY the SQL query. No explanation, no markdown, no code fences.
- Use only the tables and columns shown in the schema below.
- For joins between item table and master_data, join ON Polisbeeldid.
- Do not use subqueries unless necessary.
- Use standard SQLite syntax.

AVAILABLE TABLES AND COLUMNS:
{schema_block}

VALIDATION RULE (JSON):
{json.dumps(rule_json, indent=2)}

Fields in the rule:
- condition_table / condition_field / condition_operator / condition_value:
  filter rows WHERE condition_field condition_operator condition_value
- target_field / validation_operator / validation_value:
  the field being validated and its expected value(s)

If both condition and validation are present, apply both as WHERE clauses.
If only validation is present, apply it as the sole WHERE clause.

SQL:"""

    try:
        response = llm.invoke([HumanMessage(content=prompt)])
        raw_sql  = response.content.strip()
    except Exception as e:
        log.warning("Ollama call failed: %s — falling back to fast-path", e)
        # Last resort: try fast-path ignoring condition fields
        fallback = _fast_path_query(
            {**rule_json, "condition_field": ""},   # strip condition for fallback
            table_name
        )
        if fallback:
            return fallback
        raise ValueError(f"LLM failed and fast-path fallback also failed: {e}") from e

    # Strip markdown fences if Ollama wraps output anyway
    raw_sql = re.sub(r"```(?:sql)?", "", raw_sql, flags=re.IGNORECASE).strip()

    # ── 3. Validate LLM output ─────────────────────────────────────────────────
    is_valid, reason = _validate_sql(raw_sql)
    if not is_valid:
        log.warning("LLM produced invalid SQL (%s):\n%s\nFalling back.", reason, raw_sql)
        # Fallback to fast-path (ignoring condition)
        fallback = _fast_path_query(
            {**rule_json, "condition_field": ""},
            table_name
        )
        if fallback:
            print(f"[QueryBuilder] Fallback SQL used due to: {reason}")
            return fallback
        raise ValueError(f"LLM SQL invalid ({reason}) and no fallback available")

    print(f"[QueryBuilder] LLM SQL:\n{raw_sql}")
    return raw_sql