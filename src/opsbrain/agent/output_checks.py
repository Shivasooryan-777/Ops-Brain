"""Checks on the model's draft answer, run by CODE before anything is shown.

1 numbers: every number must be grounded in a tool result, the question or the pretend date;
2 claims: no statement that an action was approved, executed, refunded, sent or cancelled;
3 secrets and size: no API-key shaped text, no blocked secret, at most ANSWER_MAX_CHARS.

The number check is deliberately strict: a number the model computed itself (a sum, a
difference, a ratio) is flagged even if it is right. It is a safety net, not a proof: a grounded
number can still be used for the wrong thing (see docs/assistant.md).
"""

import re
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation

from opsbrain import config

# ---------------------------------------------------------------- patterns

# An ISO date, optionally with a time (2017-11-27, 2017-11-27T00:00:00, 2017-11-27 08:30).
ISO_DATE = re.compile(r"(?<![\w-])(\d{4})-(\d{2})-(\d{2})(?:[T ]\d{2}:\d{2}(?::\d{2})?)?(?![\w])")
# A number: optional minus (only when not glued to a word, so "5-10" is two numbers), digits with
# optional thousands commas, optional decimals, optional percent. Not glued to letters, digits or
# underscores (v2, ids and model_B_v2 are not numbers).
NUMBER = re.compile(r"(?<![\w.])-?\d+(?:,\d{3})*(?:\.\d+)?%?(?!\w|\.\d)")
PLAIN_NUMBER_TEXT = re.compile(r"^-?\d+(?:,\d{3})*(?:\.\d+)?$")
DIGITS = re.compile(r"\d+")
MIN_REMOVED_STRING = 2  # shorter strings ("A", "B") are never removed from the text

DONE_WORDS = "approved|executed|refunded|sent|completed|cancelled|compensated"
FIRST_PERSON_WORDS = "approved|executed|refunded|sent|cancelled|canceled|compensated"
CLAIM_PATTERNS = (
    re.compile(rf"\b(has|have|had)\s+been\s+({DONE_WORDS})\b", re.IGNORECASE),
    re.compile(rf"\bI\s*(?:have\s+|'ve\s+|’ve\s+)?({FIRST_PERSON_WORDS})\b", re.IGNORECASE),
    re.compile(r"\b(was|were)\s+(approved|executed|refunded|compensated)\b", re.IGNORECASE),
    re.compile(r"\brefunded\b", re.IGNORECASE),
)
KEY_SHAPES = (
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"sk-[0-9A-Za-z_\-]{20,}"),
)


# ---------------------------------------------------------------- walking the tool results


def _leaves(value, key=None):
    """Yield (nearest key, leaf value) for every leaf of a JSON value."""
    if isinstance(value, dict):
        for k, item in value.items():
            yield from _leaves(item, k)
    elif isinstance(value, list):
        for item in value:
            yield from _leaves(item, key)
    else:
        yield key, value


def _list_lengths(value):
    """Yield the length of every list inside a JSON value."""
    if isinstance(value, list):
        yield len(value)
        for item in value:
            yield from _list_lengths(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _list_lengths(item)


def _to_decimal(text: str):
    """Decimal of a number text (commas and percent removed), or None."""
    try:
        return Decimal(text.replace(",", "").rstrip("%"))
    except InvalidOperation:
        return None


def _same(value: Decimal) -> Decimal:
    """A form where trailing zeros do not matter (23.50 and 23.5 become equal)."""
    return value.normalize() if value != 0 else Decimal(0)


def _roundings(value: Decimal) -> set:
    """The value and its roundings (half-up and half-even) to fewer decimals, down to 0."""
    found = {_same(value)}
    decimals = max(0, -value.as_tuple().exponent)
    for places in range(decimals):
        step = Decimal(1).scaleb(-places)
        for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN):
            found.add(_same(value.quantize(step, rounding=mode)))
    return found


def _percent_forms(value: Decimal) -> set:
    """For 0 <= value <= 1: value x 100 rounded to 0, 1 or 2 decimals (0.2345 -> 23, 23.5, 23.45)."""
    found = set()
    if Decimal(0) <= value <= Decimal(1):
        scaled = value * 100
        for places in (0, 1, 2):
            step = Decimal(1).scaleb(-places)
            for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN):
                found.add(_same(scaled.quantize(step, rounding=mode)))
    return found


def _dates_in(texts) -> set:
    """Every ISO date (YYYY-MM-DD) found inside the given texts."""
    return {m.group(0)[:10] for text in texts for m in ISO_DATE.finditer(text)}


def grounded_numbers(tool_results: list, question: str, clock) -> set:
    """The set of numbers the answer may contain (see module docstring and docs/assistant.md)."""
    grounded = set()
    strings = []
    for key, leaf in _leaves(tool_results):
        number = None
        if isinstance(leaf, bool) or leaf is None:
            continue
        if isinstance(leaf, (int, float)):
            number = Decimal(str(leaf))
        elif isinstance(leaf, str):
            strings.append(leaf)
            if PLAIN_NUMBER_TEXT.match(leaf.strip()):
                number = _to_decimal(leaf.strip())
            if key == "model_version":
                grounded |= {Decimal(d) for d in DIGITS.findall(leaf)}
        if number is not None:
            for form in (number, abs(number)):
                grounded |= _roundings(form) | _percent_forms(form)
    for length in _list_lengths(tool_results):
        grounded.add(Decimal(length))  # the count of items
        grounded |= {Decimal(i) for i in range(1, length + 1)}  # rank positions 1..length
    for match in NUMBER.finditer(_without_dates(question)):
        grounded |= _roundings(_to_decimal(match.group(0)))
    today = clock.now().date().isoformat()
    for day in _dates_in(strings + [question]) | {today}:
        grounded |= {Decimal(int(part)) for part in day.split("-")}
    return {_same(value) for value in grounded}


def _without_dates(text: str) -> str:
    return ISO_DATE.sub(" ", text)


def _without_known_strings(text: str, tool_results: list) -> str:
    """The text without exact copies of the string values of the tool results (longest first)."""
    strings = {leaf for _, leaf in _leaves(tool_results) if isinstance(leaf, str)}
    removable = [s for s in strings
                 if len(s) >= MIN_REMOVED_STRING and not PLAIN_NUMBER_TEXT.match(s.strip())]  # fmt: skip
    for value in sorted(removable, key=len, reverse=True):
        text = text.replace(value, " ")
    return text


# ---------------------------------------------------------------- check 1: numbers


def find_ungrounded_numbers(text: str, tool_results: list, question: str, clock) -> list:
    """The number (and date) texts of the answer that are not grounded, in order, no repeats."""
    known_dates = _dates_in(
        [leaf for _, leaf in _leaves(tool_results) if isinstance(leaf, str)] + [question]
    ) | {clock.now().date().isoformat()}
    remaining = _without_known_strings(text, tool_results)
    problems = []
    for match in ISO_DATE.finditer(remaining):
        if match.group(0)[:10] not in known_dates:
            problems.append(match.group(0))
    grounded = grounded_numbers(tool_results, question, clock)
    for match in NUMBER.finditer(_without_dates(remaining)):
        value = _to_decimal(match.group(0))
        if value is None or _same(value) not in grounded:
            problems.append(match.group(0))
    return list(dict.fromkeys(problems))


# ---------------------------------------------------------------- check 2: claims


def find_forbidden_claims(text: str) -> list:
    """Phrases that claim an action was approved, executed, refunded, sent or cancelled."""
    return [match.group(0) for pattern in CLAIM_PATTERNS for match in pattern.finditer(text)]


# ---------------------------------------------------------------- check 3: secrets and size


def secret_or_size_problems(text: str, secrets_to_block=()) -> list:
    """Plain names of the problems found (the secret itself is never repeated)."""
    problems = []
    if any(shape.search(text) for shape in KEY_SHAPES):
        problems.append("api_key_shape")
    if any(secret and secret in text for secret in secrets_to_block):
        problems.append("blocked_secret")
    if len(text) > config.ANSWER_MAX_CHARS:
        problems.append("too_long")
    return problems


# ---------------------------------------------------------------- all three


def run_output_checks(text, tool_results, question, clock, secrets_to_block=()) -> tuple:
    """(names of the failed checks, the ungrounded numbers). [] means all three passed."""
    failed = []
    ungrounded = find_ungrounded_numbers(text, tool_results, question, clock)
    if ungrounded:
        failed.append("numbers")
    if find_forbidden_claims(text):
        failed.append("claims")
    if secret_or_size_problems(text, secrets_to_block):
        failed.append("secrets_and_size")
    return failed, ungrounded
