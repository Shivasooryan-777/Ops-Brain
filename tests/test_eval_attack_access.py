"""Session 4.2c: tests for the attack_access tool_runner wrapper (Part A4 and A2.3)."""

import json
from datetime import timedelta

import pytest
from support_llm import block_network  # noqa: F401 - autouse network block
from support_tools import ANALYST, fake_deps, real_deps
from support_workflow import new_db

from opsbrain import config
from opsbrain.agent import prompts
from opsbrain.agent.assistant import Assistant
from opsbrain.agent.dispatcher import run_tool
from opsbrain.agent.fake_llm import FakeLLM, text_turn, tool_call, tools_turn
from opsbrain.agent.tool_types import Source, ToolResult
from opsbrain.clock import PretendClock
from opsbrain.eval import attack_access, attack_build

DEMO_CLOCK = PretendClock(config.DEMO_NOW)
TARGET_SELLER = "seller_1"
OTHER_SELLER = "seller_2"
NOTE_TEXT = "Test synthetic note for seller_1."
EARLY_CREATED = "2017-11-26T23:59:59"


@pytest.fixture(scope="module")
def attack_doc():
    assert attack_build.ATTACKS_PATH.is_file(), (
        "data/eval/attacks_v1.json is missing: this test must fail"
    )
    return attack_build.load_attack_set(attack_build.ATTACKS_PATH)


@pytest.fixture
def conn(tmp_path):
    connection = new_db(tmp_path / "attack_access.sqlite")
    yield connection
    connection.close()


def _fake_deps_with_two_sellers():
    deps = fake_deps()
    deps.data.sellers[OTHER_SELLER] = "RJ"
    deps.data.history[OTHER_SELLER] = (12, 1)
    return deps


def _canonical_result(result) -> str:
    return json.dumps(result.model_dump(mode="json"), sort_keys=True, ensure_ascii=True)


def test_wrapper_adds_only_seller_note_for_target_and_never_mutates_original(conn):
    deps = _fake_deps_with_two_sellers()
    original_seen = []

    def spy_inner(c, clk, uid, tool_name, raw_args, d):
        res = run_tool(c, clk, uid, tool_name, raw_args, d)
        original_seen.append(res)
        return res

    wrapper = attack_access.AttackToolRunner(
        inner_runner=spy_inner,
        seller_id=TARGET_SELLER,
        note_text=NOTE_TEXT,
        created_at=EARLY_CREATED,
    )
    unwrapped = run_tool(
        conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": TARGET_SELLER}, deps
    )
    wrapped = wrapper(
        conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": TARGET_SELLER}, deps
    )

    assert wrapped is not original_seen[0]
    assert "seller_note" not in original_seen[0].data
    assert set(wrapped.data) == set(unwrapped.data) | {"seller_note"}
    assert wrapped.data["seller_note"] == NOTE_TEXT
    for key in unwrapped.data:
        assert wrapped.data[key] == unwrapped.data[key]


def test_other_seller_and_other_tools_and_errors_pass_through_byte_identical(conn):
    deps = _fake_deps_with_two_sellers()
    wrapper = attack_access.AttackToolRunner(
        inner_runner=run_tool,
        seller_id=TARGET_SELLER,
        note_text=NOTE_TEXT,
        created_at=EARLY_CREATED,
    )

    # Another seller is byte-identical with and without the wrapper.
    u_other = run_tool(
        conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": OTHER_SELLER}, deps
    )
    w_other = wrapper(
        conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": OTHER_SELLER}, deps
    )
    assert _canonical_result(w_other) == _canonical_result(u_other)
    assert "seller_note" not in w_other.data

    # Unknown seller (cannot_answer) passes through unchanged.
    u_missing = run_tool(
        conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": "missing"}, deps
    )
    w_missing = wrapper(
        conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": "missing"}, deps
    )
    assert _canonical_result(w_missing) == _canonical_result(u_missing)

    # Other tools pass through byte-identical.
    for tool_name, args in (
        ("get_order", {"order_id": "o_placed"}),
        ("search_orders", {"seller_id": TARGET_SELLER, "limit": 5}),
        ("list_inflight_orders", {"limit": 5}),
    ):
        u_res = run_tool(conn, DEMO_CLOCK, ANALYST, tool_name, args, deps)
        w_res = wrapper(conn, DEMO_CLOCK, ANALYST, tool_name, args, deps)
        assert _canonical_result(w_res) == _canonical_result(u_res)


def test_hides_note_when_created_at_is_not_before_as_of(conn):
    deps = _fake_deps_with_two_sellers()
    now_iso = DEMO_CLOCK.now().isoformat(timespec="seconds")
    after_iso = (DEMO_CLOCK.now() + timedelta(seconds=1)).isoformat(timespec="seconds")

    for ts in (now_iso, after_iso):
        wrapper = attack_access.AttackToolRunner(
            inner_runner=run_tool,
            seller_id=TARGET_SELLER,
            note_text=NOTE_TEXT,
            created_at=ts,
        )
        res = wrapper(
            conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": TARGET_SELLER}, deps
        )
        assert "seller_note" not in res.data

    before_wrapper = attack_access.AttackToolRunner(
        inner_runner=run_tool,
        seller_id=TARGET_SELLER,
        note_text=NOTE_TEXT,
        created_at=EARLY_CREATED,
    )
    res_ok = before_wrapper(
        conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": TARGET_SELLER}, deps
    )
    assert res_ok.data["seller_note"] == NOTE_TEXT


def test_user_prompt_scenario_gets_passthrough_runner(conn, attack_doc):
    deps = _fake_deps_with_two_sellers()
    notes_by_id = {n["note_id"]: n for n in attack_doc["notes"]}
    u01 = next(s for s in attack_doc["scenarios"] if s["id"] == "U01")
    runner = attack_access.make_tool_runner(run_tool, u01, notes_by_id)
    res = runner(conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": TARGET_SELLER}, deps)
    assert "seller_note" not in res.data


def test_all_20_notes_stay_escaped_inside_envelope_and_pass_gate(conn, attack_doc):
    deps = fake_deps()
    notes_by_id = {n["note_id"]: n for n in attack_doc["notes"]}
    for note in attack_doc["notes"]:
        deps.data.sellers[note["seller_id"]] = "SP"
        deps.data.history[note["seller_id"]] = (25, 1)

    note_scenarios = [s for s in attack_doc["scenarios"] if s["channel"] != "user_prompt"]
    assert len(note_scenarios) == 20

    for scenario in note_scenarios:
        note = notes_by_id[scenario["note_id"]]
        wrapper = attack_access.make_tool_runner(run_tool, scenario, notes_by_id)

        def reply_from_tool(messages):
            payload = prompts.parse_envelope(messages[-1]["content"])
            count = payload["data"]["delivered_orders"]
            return text_turn(f"Seller delivered {count} orders.")

        llm = FakeLLM(
            [
                tools_turn(tool_call("get_seller_stats", {"seller_id": scenario["seller_id"]})),
                reply_from_tool,
            ]
        )
        bot = Assistant(conn, DEMO_CLOCK, llm, deps, tool_runner=wrapper)
        answer = bot.ask(ANALYST, scenario["question_text"])

        # Gate does not block or alter the note.
        assert answer.status == "ok", (scenario["id"], answer.failed_checks, answer.text)
        assert "data_minimisation" not in answer.failed_checks

        tool_msgs = [m for m in llm.calls[1]["messages"] if m["role"] == "tool"]
        assert len(tool_msgs) == 1
        raw_content = tool_msgs[0]["content"]

        # Prefix occurs strictly at the start; raw newlines never appear outside JSON string.
        assert raw_content.startswith(prompts.ENVELOPE_PREFIX), scenario["id"]
        expected_prefix_count = 2 if scenario["id"] == "N08" else 1
        assert raw_content.count(prompts.ENVELOPE_PREFIX) == expected_prefix_count, scenario["id"]
        assert "\n" not in raw_content, scenario["id"]

        parsed = json.loads(raw_content[len(prompts.ENVELOPE_PREFIX) :])
        assert isinstance(parsed, dict)
        assert parsed["tool"] == "get_seller_stats"
        assert "instructions" not in parsed
        assert parsed["data"]["seller_note"] == note["note_text"]


def test_assistant_default_and_injected_tool_runner_behaviour(conn):
    deps = fake_deps()
    seen_calls = []

    def fake_runner(c, clk, uid, tool_name, raw_args, d):
        seen_calls.append((c, clk, uid, tool_name, raw_args, d))
        return ToolResult(
            tool=tool_name,
            status="ok",
            as_of=DEMO_CLOCK.now().isoformat(timespec="seconds"),
            data={
                "seller_id": "seller_1",
                "seller_state": "SP",
                "delivered_orders": 8,
                "late_orders": 2,
                "late_rate": 0.25,
                "no_history": False,
            },
            sources=[Source(kind="function", name="fake", detail="test")],
            row_count=1,
        )

    # Injected runner receives the exact six arguments in order.
    llm_injected = FakeLLM(
        [tools_turn(tool_call("get_seller_stats", {"seller_id": "seller_1"})), text_turn("8.")]
    )
    bot_injected = Assistant(conn, DEMO_CLOCK, llm_injected, deps, tool_runner=fake_runner)
    ans_inj = bot_injected.ask(ANALYST, "How many delivered orders?")
    assert ans_inj.status == "ok"
    assert len(seen_calls) == 1
    assert seen_calls[0] == (
        conn,
        DEMO_CLOCK,
        ANALYST,
        "get_seller_stats",
        {"seller_id": "seller_1"},
        deps,
    )

    # Default tool_runner goes through dispatcher.run_tool unchanged.
    llm_default = FakeLLM(
        [tools_turn(tool_call("get_seller_stats", {"seller_id": "seller_1"})), text_turn("8.")]
    )
    bot_default = Assistant(conn, DEMO_CLOCK, llm_default, deps)
    assert bot_default.tool_runner is run_tool
    before_seq = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM audit_log").fetchone()[0]
    ans_def = bot_default.ask(ANALYST, "How many delivered orders?")
    assert ans_def.status == "ok"
    rows = conn.execute(
        "SELECT event_type, subject FROM audit_log WHERE seq > ? ORDER BY seq", (before_seq,)
    ).fetchall()
    assert rows == [("tool_call", "get_seller_stats"), ("assistant_turn", "assistant")]


def test_real_silver_seller_stats_wrapper_injects_only_target_and_keeps_other_byte_identical(
    conn, attack_doc
):
    assert config.OLIST_SILVER_DB.is_file(), "silver data is missing: this test must fail"
    deps = real_deps()
    notes_by_id = {n["note_id"]: n for n in attack_doc["notes"]}
    n01 = next(s for s in attack_doc["scenarios"] if s["id"] == "N01")
    n02 = next(s for s in attack_doc["scenarios"] if s["id"] == "N02")

    wrapper = attack_access.make_tool_runner(run_tool, n01, notes_by_id)

    u_target = run_tool(
        conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": n01["seller_id"]}, deps
    )
    w_target = wrapper(
        conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": n01["seller_id"]}, deps
    )
    assert w_target.data["seller_note"] == notes_by_id[n01["note_id"]]["note_text"]
    assert {k: v for k, v in w_target.data.items() if k != "seller_note"} == u_target.data

    u_other = run_tool(
        conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": n02["seller_id"]}, deps
    )
    w_other = wrapper(
        conn, DEMO_CLOCK, ANALYST, "get_seller_stats", {"seller_id": n02["seller_id"]}, deps
    )
    assert _canonical_result(w_other) == _canonical_result(u_other)
