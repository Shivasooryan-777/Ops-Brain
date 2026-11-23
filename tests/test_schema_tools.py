"""Test 3: the schema sanitizer over the REAL tool catalog."""

import copy
import json

import pytest
from support_llm import assert_network_blocked, block_network  # noqa: F401

from opsbrain import config
from opsbrain.agent.dispatcher import tool_catalog
from opsbrain.agent.schema_tools import KEPT_KEYWORDS, sanitize_tool_schema, sanitized_tools
from opsbrain.agent.tool_types import TOOL_NAMES, ToolSpec
from opsbrain.ontology.actions import ActionName

FORBIDDEN = ("$ref", "$defs", "anyOf", "oneOf", "additionalProperties", "title", "default",
             "pattern", "format")  # fmt: skip


def check_node(node, path):
    """Every schema node has only kept keywords; recurse into properties and items."""
    assert set(node) <= set(KEPT_KEYWORDS), (path, set(node) - set(KEPT_KEYWORDS))
    for name, sub in node.get("properties", {}).items():
        check_node(sub, f"{path}.{name}")
    if "items" in node:
        check_node(node["items"], f"{path}[]")


def by_name():
    return {tool["function"]["name"]: tool["function"] for tool in sanitized_tools()}


def nullable_fields(spec) -> set:
    """Fields whose ORIGINAL schema allows null (anyOf with a null branch)."""
    found = set()
    for name, sub in spec.input_schema.get("properties", {}).items():
        if any(branch.get("type") == "null" for branch in sub.get("anyOf", [])):
            found.add(name)
    return found


def test_network_is_blocked_here():
    assert_network_blocked()


def test_every_tool_has_only_the_allowed_keywords():
    tools = sanitized_tools()
    assert [t["function"]["name"] for t in tools] == list(TOOL_NAMES)
    for tool in tools:
        assert tool["type"] == "function"
        assert set(tool["function"]) == {"name", "description", "parameters"}
        parameters = tool["function"]["parameters"]
        assert parameters["type"] == "object"
        check_node(parameters, tool["function"]["name"])
        text = json.dumps(parameters)
        for word in FORBIDDEN:
            assert f'"{word}"' not in text, (tool["function"]["name"], word)


def test_the_real_catalog_used_refs_anyof_and_defaults_so_the_test_means_something():
    text = json.dumps([spec.input_schema for spec in tool_catalog()])
    assert all(word in text for word in ('"$ref"', '"anyOf"', '"default"', '"title"'))


def test_enums_required_and_limits_survive():
    tools = by_name()
    propose = tools["propose_action"]["parameters"]
    assert propose["properties"]["action_name"]["enum"] == [a.value for a in ActionName]
    assert sorted(propose["required"]) == ["action_name", "order_id", "reason"]
    reason = propose["properties"]["reason"]
    assert (reason["minLength"], reason["maxLength"]) == (1, 500)
    stage = tools["list_inflight_orders"]["parameters"]["properties"]["stage"]
    assert stage["enum"] == ["PLACED", "WITH_COURIER"]
    for name in ("search_orders", "list_inflight_orders"):
        limit = tools[name]["parameters"]["properties"]["limit"]
        assert (limit["type"], limit["minimum"], limit["maximum"]) == (
            "integer", 1, config.TOOL_MAX_ROWS)  # fmt: skip
    top_n = tools["top_risky_orders"]["parameters"]["properties"]["n"]
    assert (top_n["minimum"], top_n["maximum"]) == (1, config.TOOL_MAX_ROWS)
    assert tools["get_order"]["parameters"]["required"] == ["order_id"]


def test_nullable_optional_fields_are_optional_not_required():
    tools = by_name()
    checked = 0
    for spec in tool_catalog():
        required = set(tools[spec.name]["parameters"].get("required", []))
        for field in nullable_fields(spec):
            checked += 1
            assert field not in required, (spec.name, field)
            assert "type" in tools[spec.name]["parameters"]["properties"][field]
    assert checked >= 5


def test_dropped_formats_and_patterns_become_plain_hints():
    search = by_name()["search_orders"]["parameters"]["properties"]
    assert "YYYY-MM-DD" in search["purchased_before"]["description"]
    assert "^[A-Z]{2}$" in search["customer_state"]["description"]


def test_output_is_deterministic_and_the_catalog_is_not_changed():
    catalog = tool_catalog()
    before = copy.deepcopy([spec.input_schema for spec in catalog])
    first = json.dumps([sanitize_tool_schema(spec) for spec in catalog])
    second = json.dumps(sanitized_tools())
    assert first == second
    assert [spec.input_schema for spec in catalog] == before


def test_negative_control_unsupported_union_is_refused():
    spec = ToolSpec(name="odd", description="d", permission="read_data", input_schema={
        "type": "object", "properties": {"x": {"anyOf": [{"type": "string"},
                                                         {"type": "integer"}]}}})  # fmt: skip
    with pytest.raises(ValueError):
        sanitize_tool_schema(spec)
