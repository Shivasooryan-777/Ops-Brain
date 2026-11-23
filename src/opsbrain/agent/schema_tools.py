"""Turn the tool catalog into conservative function schemas for the language model.

Providers accept different subsets of JSON Schema, so we send only a small, safe subset:
type, description, properties, required, enum, items, minimum, maximum, minLength, maxLength.
- $ref / $defs are inlined; title, default, additionalProperties, format and pattern are dropped.
- "anyOf: [X, null]" (an optional field) becomes X; the field stays optional (not required).
- A dropped format or pattern is written into the description in plain words, so the model still
  knows what to send.
This schema is only a hint for the model: the Pydantic models in the dispatcher check every
argument again, whatever the provider accepts.
"""

from opsbrain.agent.dispatcher import tool_catalog

KEPT_KEYWORDS = ("type", "description", "properties", "required", "enum", "items", "minimum",
                 "maximum", "minLength", "maxLength")  # fmt: skip
MAX_DEPTH = 20  # a safety stop for deeply nested or circular references


def _resolve_ref(node: dict, defs: dict) -> dict:
    """The definition that "$ref": "#/$defs/Name" points to (merged with the node's other keys)."""
    name = node["$ref"].split("/")[-1]
    if name not in defs:
        raise ValueError(f"Unknown schema reference: {node['$ref']}")
    merged = dict(defs[name])
    merged.update({key: value for key, value in node.items() if key != "$ref"})
    return merged


def _without_null_branch(node: dict) -> dict:
    """For anyOf/oneOf of exactly [X, null]: X (merged with the node's other keys)."""
    for keyword in ("anyOf", "oneOf"):
        if keyword in node:
            branches = [b for b in node[keyword] if b.get("type") != "null"]
            if len(branches) != 1:
                raise ValueError(f"{keyword} with several non-null branches is not supported.")
            merged = dict(branches[0])
            merged.update({key: value for key, value in node.items() if key != keyword})
            return merged
    return node


def _hint(node: dict) -> str:
    """Plain words for a dropped format or pattern ('' if there is none)."""
    hints = []
    if node.get("format") == "date":
        hints.append("A date written as YYYY-MM-DD.")
    elif "format" in node:
        hints.append(f"Format: {node['format']}.")
    if "pattern" in node:
        hints.append(f"Must match the pattern {node['pattern']}.")
    return " ".join(hints)


def _clean(node: dict, defs: dict, depth: int = 0) -> dict:
    """One schema node with only the kept keywords (recursive)."""
    if depth > MAX_DEPTH:
        raise ValueError("The tool schema is nested too deeply.")
    while "$ref" in node or "anyOf" in node or "oneOf" in node:
        node = _resolve_ref(node, defs) if "$ref" in node else _without_null_branch(node)
    cleaned = {}
    for key in KEPT_KEYWORDS:
        if key not in node:
            continue
        if key == "properties":
            cleaned[key] = {name: _clean(sub, defs, depth + 1) for name, sub in node[key].items()}
        elif key == "items":
            cleaned[key] = _clean(node[key], defs, depth + 1)
        else:
            cleaned[key] = node[key]
    hint = _hint(node)
    if hint:
        cleaned["description"] = (cleaned.get("description", "") + " " + hint).strip()
    return cleaned


def sanitize_tool_schema(spec) -> dict:
    """One ToolSpec -> {"type": "function", "function": {name, description, parameters}}."""
    schema = spec.input_schema
    parameters = _clean(schema, schema.get("$defs", {}))
    parameters["type"] = "object"
    parameters.setdefault("properties", {})
    if not parameters.get("required"):
        parameters.pop("required", None)  # an empty required list is left out
    return {
        "type": "function",
        "function": {"name": spec.name, "description": spec.description, "parameters": parameters},
    }


def sanitized_tools() -> list:
    """All seven tools of the catalog in the form sent to the model (same order every time)."""
    return [sanitize_tool_schema(spec) for spec in tool_catalog()]
