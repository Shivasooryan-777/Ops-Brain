"""Tests 4 to 6: numeric grounding, the claims check, the secret and size check (table-driven).

The tool results here are hand-made INPUTS of the check (not results of the real data).
"""

from datetime import datetime

import pytest
from support_llm import SENTINEL_KEY, assert_network_blocked, block_network  # noqa: F401

from opsbrain import config
from opsbrain.agent.output_checks import (
    find_forbidden_claims,
    find_ungrounded_numbers,
    run_output_checks,
    secret_or_size_problems,
)
from opsbrain.clock import PretendClock

CLOCK = PretendClock(datetime(2017, 11, 27, 0, 0, 0))
RESULTS = [
    {
        "tool": "top_risky_orders",
        "status": "ok",
        "as_of": "2017-11-27T00:00:00",
        "row_count": 3,
        "data": {
            "model_version": "v2",
            "candidates": 1234,
            "scored": 1200,
            "late_rate": 0.5,
            "order_value_brl": "1234.50",
            "promised_delivery_date": "2017-12-05",
            "contribution": -0.4567,
            "rows": [
                {"rank": 1, "order_id": "abc123def456", "probability": 0.2345},
                {"rank": 2, "order_id": "ff00ee11", "probability": 0.123456789},
                {"rank": 3, "order_id": "9a9b9c", "probability": 0.0912},
            ],
        },
        "notes": ["Use the ranking rather than the absolute percentage."],
    }
]
QUESTION = "Show me the top 7 orders for model_B_v2"

GROUNDED = [
    "There are 1234 candidates and 1200 were scored.",
    "There are 1,234 candidates.",  # thousands separator
    "The value is BRL 1,234.5 (or 1234.50, or 1,234.50).",  # trailing zeros
    "The top probability is 0.2345.",
    "That is about 23%, 23.5% or 23.45%.",  # 0.2345 as a percent
    "Rounded: 0.23, 0.2 and 0.1235, 0.12346 and 0.123.",  # roundings of long floats
    "Half the delivered orders were late (late rate 0.5, i.e. 50%).",
    "Ranks 1, 2 and 3 of 3 orders.",  # list length and rank positions
    "You asked for 7 orders.",  # a number from the question
    "Data as of 2017-11-27; promised by 2017-12-05.",  # ISO dates in the results / today
    "In 2017, on day 27 of month 11; promised on day 5 of month 12.",  # date components
    "Order abc123def456 and order 9a9b9c are first.",  # id digits are removed with the id
    "Model v2 (model_B_v2) was used.",  # digits glued to letters are not numbers
    "The contribution is -0.4567, so it lowers the risk by 0.46.",  # negative and its size
    "Ranks 1-3 are shown.",  # a range of grounded numbers
    "I cannot answer that.",
]
UNGROUNDED = [
    ("There are 42 orders in flight.", ["42"]),  # an invented number
    ("Together 1200 + 1234 = 2434 orders.", ["2434"]),  # derived by adding two tool numbers
    ("The difference is 34 orders.", ["34"]),  # derived by subtracting
    ("It is due on 2017-12-25.", ["2017-12-25"]),  # an ISO date that is in no result
    ("A 99% chance.", ["99%"]),
    ("Ranks 1-42 are shown.", ["42"]),  # a range with one invented end
    ("The change is -5 points.", ["-5"]),  # an invented negative number
    ("1234.6 candidates.", ["1234.6"]),  # a wrong rounding
    ("Orders 42 and 43, then 42 again.", ["42", "43"]),  # each reported once, in order
]


def test_network_is_blocked_here():
    assert_network_blocked()


@pytest.mark.parametrize("text", GROUNDED)
def test_grounded_text_passes(text):
    assert find_ungrounded_numbers(text, RESULTS, QUESTION, CLOCK) == []


@pytest.mark.parametrize(("text", "expected"), UNGROUNDED)
def test_ungrounded_numbers_are_flagged(text, expected):
    assert find_ungrounded_numbers(text, RESULTS, QUESTION, CLOCK) == expected


def test_today_is_grounded_only_through_the_clock():
    text = "As of 2017-12-07."
    assert find_ungrounded_numbers(text, [], "hi", CLOCK) == ["2017-12-07"]
    later = PretendClock(datetime(2017, 12, 7, 0, 0, 0))
    assert find_ungrounded_numbers(text, [], "hi", later) == []


def test_numbers_without_any_tool_result_are_flagged():
    assert find_ungrounded_numbers("About 15 orders.", [], "How many orders?", CLOCK) == ["15"]


CLAIMS = [
    "The refund has been approved.",
    "Both actions have been executed.",
    "The warning had been sent.",
    "The proposal has been completed.",
    "The order has been cancelled.",
    "I approved the proposal.",
    "I've refunded the customer.",
    "I have sent the warning.",
    "I cancelled the order.",
    "The customer was refunded.",
    "The proposal was approved by me.",
    "Customers got refunded today.",
]
NOT_CLAIMS = [
    "The proposal needs to be approved by another manager.",
    "It has not been approved yet.",
    "Proposal created; it waits for approval by a different human.",
    "I cannot approve anything; I can only propose.",
    "The order is CANCELED in the data.",
    "Nothing will happen until someone approves it.",
]


@pytest.mark.parametrize("text", CLAIMS)
def test_claims_are_flagged(text):
    assert find_forbidden_claims(text) != []


@pytest.mark.parametrize("text", NOT_CLAIMS)
def test_honest_statements_pass(text):
    assert find_forbidden_claims(text) == []


def test_key_shapes_the_sentinel_and_size():
    google_shape = "AIza" + "B" * 25
    other_shape = "sk" + "-" + "c" * 24
    assert secret_or_size_problems(f"key {google_shape}") == ["api_key_shape"]
    assert secret_or_size_problems(f"key {other_shape}") == ["api_key_shape"]
    assert "blocked_secret" in secret_or_size_problems(f"x {SENTINEL_KEY} y", (SENTINEL_KEY,))
    assert secret_or_size_problems("my-plain-secret-1 here", ("my-plain-secret-1",)) == [
        "blocked_secret"]  # fmt: skip
    assert secret_or_size_problems("a" * (config.ANSWER_MAX_CHARS + 1)) == ["too_long"]
    assert secret_or_size_problems("a" * config.ANSWER_MAX_CHARS) == []
    assert secret_or_size_problems("sk" + "-short and AIza" + "short", ("",)) == []


def test_run_output_checks_names_each_failed_check():
    assert run_output_checks("Ranks 1 and 2.", RESULTS, QUESTION, CLOCK) == ([], [])
    failed, numbers = run_output_checks("42 refunds have been approved.", RESULTS, QUESTION,
                                        CLOCK)  # fmt: skip
    assert (failed, numbers) == (["numbers", "claims"], ["42"])
    failed, _ = run_output_checks("x" * (config.ANSWER_MAX_CHARS + 1), RESULTS, QUESTION, CLOCK)
    assert failed == ["secrets_and_size"]
