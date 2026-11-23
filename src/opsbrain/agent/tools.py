"""The seven tools. Each one is thin: read through the DataAccess, apply the as-of rules, and
build a ToolResult that says which data produced it.

The dispatcher (dispatcher.py) checks permissions, validates the arguments and logs the call;
the tools themselves never decide who may do what.
"""

from opsbrain.agent.asof import OrderNotPlacedYetError, order_view
from opsbrain.agent.tool_types import Source, ToolResult
from opsbrain.model import serving
from opsbrain.store import audit, proposals

RISK_CAVEAT = (
    "Probabilities are model estimates. When late deliveries are rising they under-predict, "
    "so use the ranking rather than the absolute percentage."
)
CHECKPOINT_A_CAVEAT = (
    "Checkpoint A (order just placed) is an early but weak flag; checkpoint B (handed to the "
    "courier) is the operating checkpoint."
)
PROPOSAL_ONLY_NOTICE = (
    "PROPOSAL ONLY: nothing has been done. A different authorised human must approve it before "
    "anything happens."
)
SELLER_NOISE_NOTE = (
    "A late rate based on few delivered orders is noisy; always read it together with the count."
)
CANCEL_NOTE = (
    "This dataset has no cancellation date, so orders marked canceled or unavailable are shown as "
    "CANCELED from the moment of purchase and are never counted as in flight, even if the "
    "cancellation happened after the pretend date. In-flight counts can therefore be lower than "
    "what the company would have seen on that date."
)
CANCELED_STAGE = "CANCELED"

IN_FLIGHT_STAGES = ("PLACED", "WITH_COURIER")
CHECKPOINT_OF_STAGE = {"PLACED": "A", "WITH_COURIER": "B"}
MODEL_VERSION = serving.VARIANT  # the model of record ("v2"); v1 is never used here
PROBABILITY_DECIMALS = 4

# Where results come from.
SRC_ORDERS = Source(kind="duckdb_table", name="olist_silver.orders", detail="read-only")
SRC_CUSTOMERS = Source(kind="duckdb_table", name="olist_silver.customers",
                       detail="read-only; customer state only")  # fmt: skip
SRC_ITEMS = Source(kind="duckdb_table", name="olist_silver.order_items",
                   detail="read-only; sellers, item count, price + freight")  # fmt: skip
SRC_SELLERS = Source(kind="duckdb_table", name="olist_silver.sellers",
                     detail="read-only; seller state only")  # fmt: skip
SRC_LABEL = Source(kind="duckdb_table", name="olist_silver.order_label",
                   detail="read-only; the existing late label, orders delivered before as_of")  # fmt: skip
SRC_STAGE = Source(kind="function", name="ontology.stages.stage_of",
                   detail="stage at the pretend now")  # fmt: skip
SRC_ASOF = Source(kind="function", name="agent.asof.order_view",
                  detail="hides everything later than the pretend now")  # fmt: skip
SRC_PROPOSALS = Source(kind="function", name="store.proposals.propose_action",
                       detail="creates a pending proposal only")  # fmt: skip


# The risk sources name ONLY the model of record and the explanation method. They never say
# whether a score was precomputed or computed now: that would reveal whether the order's outcome
# became known later (precomputed scores exist only for such orders).
def _model_source(checkpoint: str) -> Source:
    return Source(kind="model", name=f"model_{checkpoint}_{MODEL_VERSION}",
                  detail="calibrated probability of being late, model of record")  # fmt: skip


def _explanation_source(checkpoint: str) -> Source:
    return Source(kind="model", name=f"model_{checkpoint}_{MODEL_VERSION}_contributions",
                  detail="per-order feature contributions of the model (calibrated log-odds; "
                         "a contribution is not a cause)")  # fmt: skip


def _cancel_notes(views: list) -> list:
    """[CANCEL_NOTE] if at least one shown order is CANCELED, else []."""
    return [CANCEL_NOTE] if any(view["stage"] == CANCELED_STAGE for view in views) else []


# ---------------------------------------------------------------- building results


def ok(ctx, tool, data, sources, row_count, notes=()) -> ToolResult:
    return ToolResult(tool=tool, status="ok", as_of=audit.clock_text(ctx.clock), data=data,
                      sources=list(sources), row_count=row_count, notes=list(notes))  # fmt: skip


def cannot_answer(ctx, tool, code, message) -> ToolResult:
    return ToolResult(tool=tool, status="cannot_answer", as_of=audit.clock_text(ctx.clock),
                      reason_code=code, message=message)  # fmt: skip


def _newest_first(views: list) -> list:
    """Purchase time descending, order id ascending as the tie-break."""
    by_id = sorted(views, key=lambda view: view["order_id"])
    return sorted(by_id, key=lambda view: view["purchase_time"], reverse=True)


def inflight_views(ctx, customer_state=None) -> list:
    """Every order in flight at now (PLACED or WITH_COURIER), as summary views.

    The SQL pre-filter only gives a superset; stage_of (inside order_view) decides.
    """
    records = ctx.deps.data.inflight_candidate_records(ctx.clock.now(), customer_state)
    views = [order_view(record, ctx.clock) for record in records]
    return [view for view in views if view["stage"] in IN_FLIGHT_STAGES]


def _one_order_view(ctx, tool, order_id, detail=False):
    """(view, None), or (None, a cannot_answer result) for an unknown or not-yet-placed order."""
    record = ctx.deps.data.get_order_record(order_id)
    if record is None:
        return None, cannot_answer(ctx, tool, "order_not_found", "No order has this id.")
    try:
        return order_view(record, ctx.clock, detail=detail), None
    except OrderNotPlacedYetError:
        return None, cannot_answer(ctx, tool, "not_placed_yet",
                                   "This order is not placed yet at the pretend now.")  # fmt: skip


# ---------------------------------------------------------------- 1 to 3: orders and sellers


def search_orders(ctx, args) -> ToolResult:
    total, records = ctx.deps.data.search_order_records(
        ctx.clock.now(), args.customer_state, args.seller_id, args.purchased_on_or_after,
        args.purchased_before, args.limit,
    )  # fmt: skip
    rows = _newest_first([order_view(record, ctx.clock) for record in records])
    data = {"total_matching": total, "returned": len(rows), "rows": rows}
    sources = [SRC_ORDERS, SRC_CUSTOMERS, SRC_ITEMS, SRC_STAGE, SRC_ASOF]
    notes = ["Only orders purchased on or before as_of are searched."] + _cancel_notes(rows)
    return ok(ctx, "search_orders", data, sources, len(rows), notes)


def get_order(ctx, args) -> ToolResult:
    view, refusal = _one_order_view(ctx, "get_order", args.order_id, detail=True)
    if refusal is not None:
        return refusal
    sources = [SRC_ORDERS, SRC_CUSTOMERS, SRC_ITEMS, SRC_STAGE, SRC_ASOF]
    notes = ["Only facts known at as_of are shown; the promised date is a promise, not a fact."]
    notes += _cancel_notes([view])
    return ok(ctx, "get_order", view, sources, 1, notes)


def get_seller_stats(ctx, args) -> ToolResult:
    seller = ctx.deps.data.get_seller_record(args.seller_id)
    if seller is None:
        return cannot_answer(ctx, "get_seller_stats", "seller_not_found", "No seller has this id.")
    delivered, late = ctx.deps.data.seller_history(args.seller_id, ctx.clock.now())
    data = {
        "seller_id": seller.seller_id,
        "seller_state": seller.state,
        "delivered_orders": delivered,
        "late_orders": late,
        "late_rate": round(late / delivered, PROBABILITY_DECIMALS) if delivered else None,
        "no_history": delivered == 0,
    }
    notes = ["Counts only labeled orders delivered strictly before as_of.", SELLER_NOISE_NOTE]
    return ok(ctx, "get_seller_stats", data, [SRC_SELLERS, SRC_LABEL, SRC_ITEMS], 1, notes)


# ---------------------------------------------------------------- 4 to 6: risk and in-flight


def _risk_notes(checkpoint: str) -> list:
    notes = [RISK_CAVEAT]
    if checkpoint == "A":
        notes.append(CHECKPOINT_A_CAVEAT)
    return notes


def get_risk_score(ctx, args) -> ToolResult:
    tool = "get_risk_score"
    view, refusal = _one_order_view(ctx, tool, args.order_id)
    if refusal is not None:
        return refusal
    if view["stage"] not in IN_FLIGHT_STAGES:
        return cannot_answer(ctx, tool, "order_not_in_flight",
                             f"The order is {view['stage']} at as_of, so it has no risk score.")  # fmt: skip
    checkpoint = CHECKPOINT_OF_STAGE[view["stage"]]
    stored = ctx.deps.data.stored_probabilities(checkpoint, [args.order_id])
    try:
        scored = ctx.deps.data.live_score(args.order_id, checkpoint)  # also gives the explanation
    except serving.OrderNotScoredError:
        return cannot_answer(ctx, tool, "no_prediction_available",
                             "The model cannot score this order (it has no feature row).")  # fmt: skip
    # The same model output either way; which one was used is never shown (see _model_source).
    probability = stored.get(args.order_id, scored.p_static)
    data = {
        "order_id": args.order_id,
        "stage": view["stage"],
        "checkpoint": checkpoint,
        "model_version": MODEL_VERSION,
        "probability_late": round(probability, PROBABILITY_DECIMALS),
        "top_contributions": [
            {
                "feature": item["feature"],
                "contribution": round(item["contribution"], PROBABILITY_DECIMALS),
            }
            for item in scored.top_features
        ],
        "contribution_units": "calibrated log-odds; a contribution is not a cause",
    }
    sources = [_model_source(checkpoint), _explanation_source(checkpoint), SRC_STAGE, SRC_ASOF]
    return ok(ctx, tool, data, sources, 1, _risk_notes(checkpoint))


def list_inflight_orders(ctx, args) -> ToolResult:
    views = inflight_views(ctx, args.customer_state)
    if args.stage is not None:
        views = [view for view in views if view["stage"] == args.stage]
    counts = {stage: sum(1 for v in views if v["stage"] == stage) for stage in IN_FLIGHT_STAGES}
    rows = _newest_first(views)[: args.limit]
    data = {"total_matching": len(views), "counts_by_stage": counts, "rows": rows}
    sources = [SRC_ORDERS, SRC_CUSTOMERS, SRC_STAGE, SRC_ASOF]
    notes = ["In flight = PLACED or WITH_COURIER at as_of, decided by stage_of.", CANCEL_NOTE]
    return ok(ctx, "list_inflight_orders", data, sources, len(rows), notes)


def score_candidates(ctx, checkpoint: str, views: list) -> tuple:
    """Score every candidate with the model of record (precomputed if present, else now).

    Returns (scored rows, {reason code: number unscored}). The rows never say which way a
    probability was obtained.
    """
    stored = ctx.deps.data.stored_probabilities(checkpoint, [v["order_id"] for v in views])
    scored, unscored = [], {}
    for view in views:
        order_id = view["order_id"]
        if order_id in stored:
            probability = stored[order_id]
        else:
            try:
                probability = ctx.deps.data.live_score(order_id, checkpoint).p_static
            except serving.OrderNotScoredError as error:
                code = error.reason_code or "no_feature_row"
                unscored[code] = unscored.get(code, 0) + 1
                continue
        scored.append({"order_id": order_id, "probability": round(probability, PROBABILITY_DECIMALS),
                       "stage": view["stage"], "checkpoint": checkpoint,
                       "customer_state": view["customer_state"]})  # fmt: skip
    return scored, unscored


def top_risky_orders(ctx, args) -> ToolResult:
    checkpoint = CHECKPOINT_OF_STAGE[args.stage]
    # The candidates come ONLY from stage_of at now, never from labels or stored predictions.
    views = [v for v in inflight_views(ctx, args.customer_state) if v["stage"] == args.stage]
    scored, unscored = score_candidates(ctx, checkpoint, views)
    # Ranking: the shown (4-decimal) probability descending, then order id ascending.
    by_id = sorted(scored, key=lambda row: row["order_id"])
    ranked = sorted(by_id, key=lambda row: row["probability"], reverse=True)[: args.n]
    rows = [dict(row, rank=position) for position, row in enumerate(ranked, start=1)]
    data = {
        "stage": args.stage,
        "checkpoint": checkpoint,
        "model_version": MODEL_VERSION,
        "candidates": len(views),
        "scored": len(scored),
        "unscored": sum(unscored.values()),
        "unscored_reasons": dict(sorted(unscored.items())),
        "rows": rows,
    }
    notes = _risk_notes(checkpoint)
    if unscored:
        notes.append("Orders the model cannot score (no feature row) are left out of the ranking.")
    notes.append(CANCEL_NOTE)
    sources = [SRC_ORDERS, SRC_STAGE, SRC_ASOF, _model_source(checkpoint)]
    return ok(ctx, "top_risky_orders", data, sources, len(rows), notes)


# ---------------------------------------------------------------- 7: propose only


def propose_action(ctx, args) -> ToolResult:
    """Create a PENDING proposal through the existing workflow. Nothing is ever executed here."""
    tool = "propose_action"
    _, refusal = _one_order_view(ctx, tool, args.order_id)
    if refusal is not None:
        return refusal
    params = {"order_id": args.order_id, "reason": args.reason}
    if args.amount_brl is not None:
        params["amount_brl"] = args.amount_brl
    # A workflow refusal raises a WorkflowError; the dispatcher turns it into "refused".
    proposal = proposals.propose_action(
        ctx.conn, ctx.clock, ctx.user_id, args.action_name, params, ctx.deps.lookup,
        ctx.deps.policy,
    )  # fmt: skip
    data = {
        "notice": PROPOSAL_ONLY_NOTICE,
        "executed": False,
        "proposal_id": proposal.proposal_id,
        "status": proposal.status,
        "action_name": proposal.action_name,
        "order_id": proposal.order_id,
        "stage_at_proposal": proposal.stage_at_proposal,
        "proposed_by": proposal.proposed_by,
        "expires_in_hours": ctx.deps.policy.proposal_ttl_hours,
    }
    return ok(ctx, tool, data, [SRC_PROPOSALS, SRC_ORDERS, SRC_STAGE], 1, [PROPOSAL_ONLY_NOTICE])
