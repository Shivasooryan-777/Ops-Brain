"""Brazilian states and regions, built from the one map in config.py."""

from opsbrain import config

# state code -> region name
REGION_BY_STATE = {
    state: region for region, states in config.BRAZIL_REGIONS.items() for state in states
}
STATES = sorted(REGION_BY_STATE)


def states_sql_list() -> str:
    """The 27 state codes as a SQL list, for example 'AC', 'AL', ..."""
    return ", ".join(f"'{s}'" for s in STATES)


def region_case_sql(state_column: str) -> str:
    """A SQL CASE that turns a state code column into its region name."""
    whens = " ".join(f"WHEN '{s}' THEN '{r}'" for s, r in sorted(REGION_BY_STATE.items()))
    return f"CASE {state_column} {whens} END"
