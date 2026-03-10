import json
import re
import os
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage       # ✅ fixed import
from langchain_community.chat_models import ChatOllama

llm = ChatOllama(model="qwen2.5:7b")

OPERATOR_MAP = {
    "≠":  "!=",
    "=":  "==",
    ">":  ">",
    "<":  "<",
    "≥":  ">=",
    "≤":  "<=",
}

REQUIRED_KEYS = [
    "condition_table",
    "condition_field",
    "condition_operator",
    "condition_value",
    "target_field",
    "validation_operator",
    "validation_value",
]


def _force_structure(data: dict, target_field: str) -> dict:
    """Guarantee all required keys exist and types are correct."""
    for key in REQUIRED_KEYS:
        data.setdefault(key, "")

    # Always override target_field with the authoritative value
    data["target_field"] = target_field

    # Force validation_value to a clean list of stripped strings
    val = data.get("validation_value")
    if not val:
        data["validation_value"] = []
    elif isinstance(val, str):
        data["validation_value"] = [val.strip()]
    elif isinstance(val, list):
        data["validation_value"] = [str(v).strip() for v in val]  # ✅ strip each
    else:
        data["validation_value"] = [str(val).strip()]

    return data


def normalize_validation_rule(rule_text: str, target_field: str) -> dict | None:
    """
    Convert a human-readable validation rule into a structured dict
    suitable for SQL query building.

    Returns None if the rule is empty or cannot be parsed.
    """
    print(f"Normalizing rule for '{target_field}': {rule_text!r}")

    if not rule_text or not isinstance(rule_text, str):
        return None

    rule_text = rule_text.strip()

    # ── AUTO-FIX: bare value token with no operator e.g. "<415>" ──────────────
    # Only trigger for tokens that look like value placeholders, not expressions
    if re.match(r'^<[^<>=≠≤≥\s]+>$', rule_text):               # ✅ tighter pattern
        rule_text = f"= {rule_text}"

    # ── FAST PATH: simple symbolic rule e.g. "= <340>" or "≠ <340> <540>" ────
    # Match the operator first (supports multi-byte unicode chars like ≠ ≤ ≥)
    op_match = re.match(r'^([=≠<>≤≥]+)', rule_text)            # ✅ fixed extraction
    if op_match and re.search(r'<.*?>', rule_text):
        op_symbol = op_match.group(1)
        values = [v.strip() for v in re.findall(r"<(.*?)>", rule_text)]  # ✅ strip
        result = {
            "condition_table":      "",
            "condition_field":      "",
            "condition_operator":   "",
            "condition_value":      "",
            "target_field":         target_field,
            "validation_operator":  OPERATOR_MAP.get(op_symbol, op_symbol),
            "validation_value":     values,
        }
        print(f"Fast path result for '{target_field}': {result}")
        return result

    # ── COMPLEX RULES → LLM ───────────────────────────────────────────────────
    prompt = f"""Convert this insurance validation rule into JSON.
Return ONLY valid JSON with no extra text, no markdown, no explanation.

Schema:
{{
  "condition_table":     "",
  "condition_field":     "",
  "condition_operator":  "",
  "condition_value":     "",
  "target_field":        "{target_field}",
  "validation_operator": "",
  "validation_value":    []
}}

Rule:
{rule_text}
"""

    try:
        response = llm.invoke([HumanMessage(content=prompt)])   # ✅ fixed call
        content = response.content.strip()
    except Exception as e:
        print(f"LLM call failed for rule '{rule_text}': {e}")
        return None

    # ── SAFE JSON EXTRACTION ──────────────────────────────────────────────────
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        print(f"LLM returned no JSON for rule '{rule_text}': {content!r}")
        return None

    try:
        data = json.loads(match.group())                        # ✅ wrapped in try
    except json.JSONDecodeError as e:
        print(f"JSON parse failed for rule '{rule_text}': {e}\nRaw: {content!r}")
        return None

    result = _force_structure(data, target_field)
    print(f"LLM path result for '{target_field}': {result}")
    return result