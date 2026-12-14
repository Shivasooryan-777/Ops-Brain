"""The Ops Brain screen (Session 5.2): a thin Streamlit page over the UI service layer.

It ONLY calls functions of opsbrain.ui.service (passed in as `svc`). It never opens a database,
never imports store, agent or tool code and never builds a role: the user list (with the STORED
roles) and the database connection come from scripts/run_app.py, which opens a fresh connection
on every rerun (a database connection cannot move between Streamlit's threads).

Safety rules kept here:
- The risk table runs ONLY when "Run" is pressed; its result is kept in st.session_state under
  (user, stage, n, state, pretend time) and "Refresh" removes that entry. No caching decorators.
- Free text (proposal reasons, model answers, tool notes) is shown with st.text (plain text,
  never markdown), so a link or image written by a model is never rendered. No raw HTML.
- Tables show only the named fields the service returns.
- The model client is built only when a question is sent, then kept for the screen session. Its
  secrets are passed to the assistant to block; they are never shown.
"""

import streamlit as st

from opsbrain import config
from opsbrain.ui import service

TAB_NAMES = ("Risk table", "Approval queue", "Audit", "Chat")
STAGES = ("WITH_COURIER", "PLACED")
RISK_N_CHOICES = (5, 10, 25, 50)  # never above config.TOOL_MAX_ROWS (checked by a test)
AUDIT_N_CHOICES = (10, 20, 50)
SPINNER_TEXT = "Scoring live orders, about 30 seconds"
NOT_CONFIGURED_TEXT = ("Model not configured. Start the screen with --model offline (fake model) "
                       "or --model real (your own key) to use the chat.")  # fmt: skip
CHAT_BUDGET = config.LLM_SESSION_CALL_BUDGET_DEFAULT  # model calls per screen session


# ---------------------------------------------------------------- shared helpers


def pretend_time_text(clock) -> str:
    """The pretend time for display, for example 2017-11-27 00:00."""
    return clock.now().strftime("%Y-%m-%d %H:%M")


def show_problem(view: dict) -> None:
    """A denied, refused or failed result, shown plainly with its code."""
    status = view.get("status")
    if status == "denied":
        st.warning(f"Denied ({view.get('reason')}). Your stored role does not allow this.")
    elif status == "refused":
        st.warning(f"Refused ({view.get('code') or view.get('reason_code')}).")
        st.text(view.get("message") or "")
    else:
        st.error(f"Not answered: status {status} ({view.get('reason_code')}).")
        st.text(view.get("message") or "")


def user_label(user: dict) -> str:
    inactive = "" if user["is_active"] else ", inactive"
    return f"{user['display_name']} ({user['role']}{inactive})"


# ---------------------------------------------------------------- sidebar


def pick_user(users, clock, model_label):
    """The sidebar: the user picker (stored users and roles) and the pretend time."""
    st.sidebar.header("Ops Brain")
    if not users:
        st.sidebar.error("No users in the app store.")
        return None
    by_id = {user["user_id"]: user for user in users}
    user_id = st.sidebar.selectbox("User", list(by_id), key="user_pick",
                                   format_func=lambda uid: user_label(by_id[uid]))  # fmt: skip
    st.sidebar.text(f"Stored role: {by_id[user_id]['role']}")
    st.sidebar.text(f"Pretend time: {pretend_time_text(clock)}")
    st.sidebar.text(f"Model: {model_label}")
    return user_id


# ---------------------------------------------------------------- risk table tab


def risk_tab(svc, conn, clock, deps, user_id) -> None:
    stage = st.selectbox("Stage", STAGES, key="risk_stage")
    n = st.selectbox("Rows", RISK_N_CHOICES, index=1, key="risk_n")
    state = st.text_input("Customer state (optional, two letters)", key="risk_state")
    state = state.strip().upper() or None
    key = (user_id, stage, n, state, clock.now().isoformat())
    cache = st.session_state.setdefault("risk_cache", {})
    run_column, refresh_column = st.columns(2)
    if run_column.button("Run", key="risk_run"):
        with st.spinner(SPINNER_TEXT):
            cache[key] = svc.risk_table(conn, clock, user_id, deps, n=n, stage=stage,
                                        customer_state=state)  # fmt: skip
    if refresh_column.button("Refresh", key="risk_refresh"):
        cache.pop(key, None)
    view = cache.get(key)
    if view is None:
        st.info("Press Run to score the in-flight orders (about 30 seconds on the real data).")
        return
    if view["status"] != "ok":
        show_problem(view)
        return
    summary = view["summary"]
    st.caption(f"{summary['candidates']} candidates, {summary['scored']} scored, "
               f"{summary['unscored']} not scorable; checkpoint {summary['checkpoint']}, "
               f"as of pretend time {view['as_of']}.")  # fmt: skip
    st.dataframe(view["rows"], hide_index=True)
    for note in view["notes"]:
        st.text(note)


# ---------------------------------------------------------------- approval queue tab


def show_action_result(result: dict) -> None:
    if result["status"] != "ok":
        show_problem(result)
    elif result["view"] == "approve":
        again = " (already executed: the first result was replayed)" if result["replayed"] else ""
        st.success(f"Approved proposal {result['proposal_id']}: action {result['action_id']}"
                   f"{again}.")  # fmt: skip
    else:
        st.success(f"Proposal {result['proposal_id']}: {result['decision_code']}.")


def queue_tab(svc, conn, clock, deps, user_id) -> None:
    view = svc.approval_queue(conn, clock, user_id)
    if view["status"] != "ok":
        show_problem(view)
        return
    if view["rows"]:
        ids = [row["proposal_id"] for row in view["rows"]]
        proposal_id = st.selectbox("Proposal", ids, key="queue_pick")
        note = st.text_input("Note (used by Reject)", key="queue_note")
        approve_column, reject_column = st.columns(2)
        result = None
        if approve_column.button("Approve", key="queue_approve"):
            result = svc.approve(conn, clock, user_id, proposal_id, deps)
        if reject_column.button("Reject", key="queue_reject"):
            result = svc.reject(conn, clock, user_id, proposal_id, note)
        if result is not None:
            st.session_state["queue_result"] = (user_id, result)
            view = svc.approval_queue(conn, clock, user_id)  # the list after the action
    last = st.session_state.get("queue_result")
    if last is not None and last[0] == user_id:
        show_action_result(last[1])
    if not view["rows"]:
        st.info("No pending proposals.")
        return
    st.caption(f"Pending proposals (expiry in pretend hours, pretend time {view['as_of']}).")
    st.dataframe(view["rows"], hide_index=True)


# ---------------------------------------------------------------- audit tab


def audit_tab(svc, conn, clock, user_id) -> None:
    n = st.selectbox("Entries", AUDIT_N_CHOICES, index=1, key="audit_n")
    shown = st.session_state.setdefault("audit_views", {})
    if st.button("Check audit log", key="audit_check"):
        shown[user_id] = svc.audit_view(conn, clock, user_id, limit=n)
    view = shown.get(user_id)
    if view is None:
        st.info("Press 'Check audit log' to verify the chain and list the newest entries.")
        return
    if view["status"] != "ok":
        show_problem(view)
        return
    chain = view["chain"]
    if chain["ok"]:
        st.success(f"Audit chain OK: {chain['entries_checked']} entries checked, "
                   f"head seq {chain['head_seq']}.")  # fmt: skip
    else:
        st.error(f"Audit chain BROKEN: first broken entry seq {chain['first_bad_seq']} "
                 f"({chain['reason']}); triggers ok: {chain['triggers_ok']}.")  # fmt: skip
    st.dataframe(view["rows"], hide_index=True)


# ---------------------------------------------------------------- chat tab


def chat_model(llm_factory):
    """(llm, secrets): built on the first question only, then kept for the screen session."""
    if "chat_model" not in st.session_state:
        st.session_state["chat_model"] = llm_factory()
    return st.session_state["chat_model"]


def show_turn(turn: dict) -> None:
    with st.chat_message("user"):
        st.text(turn["question"])
    with st.chat_message("assistant"):
        st.text(turn["text"])
        calls = ", ".join(f"{c['tool']} {c['status']}" for c in turn["tool_calls"]) or "none"
        st.caption(f"Status: {turn['status']}. Tools used: "
                   f"{', '.join(turn['tools_used']) or 'none'}. Tool calls: {calls}.")  # fmt: skip


def ask(svc, conn, clock, deps, user_id, llm_factory, question, history) -> dict:
    """One question: a new chat session on this rerun's connection, with the budget left."""
    try:
        llm, secrets = chat_model(llm_factory)
    except Exception as error:  # noqa: BLE001 - only the error type is shown, never details
        return {"question": question, "status": "model_not_configured", "tools_used": [],
                "tool_calls": [], "model_calls": 0,
                "text": f"The model could not be set up ({type(error).__name__})."}  # fmt: skip
    used = st.session_state.get("chat_calls_used", 0)
    session = svc.new_chat_session(conn, clock, llm, deps,
                                   session_call_budget=max(CHAT_BUDGET - used, 0),
                                   secrets_to_block=secrets)  # fmt: skip
    pairs = [(turn["question"], turn["text"]) for turn in history]
    view = svc.chat_turn(session, user_id, question, pairs)
    st.session_state["chat_calls_used"] = used + view["model_calls"]
    return {"question": question, "status": view["status"], "text": view["text"],
            "tools_used": view["tools_used"], "tool_calls": view["tool_calls"],
            "model_calls": view["model_calls"]}  # fmt: skip


def chat_tab(svc, conn, clock, deps, user_id, llm_factory) -> None:
    history = st.session_state.setdefault("chat_history", {}).setdefault(user_id, [])
    if llm_factory is None:
        st.info(NOT_CONFIGURED_TEXT)
        return
    question = st.chat_input("Ask a question about the orders", key="chat_input")
    if question:
        history.append(ask(svc, conn, clock, deps, user_id, llm_factory, question, history))
    for turn in history:
        show_turn(turn)


# ---------------------------------------------------------------- the page


def render(conn, clock, deps, users, llm_factory=None, model_label="none", svc=service) -> None:
    """Draw the whole page for this rerun. Every argument comes from scripts/run_app.py."""
    st.title("Ops Brain")
    user_id = pick_user(users, clock, model_label)
    if user_id is None:
        return
    risk, queue, audit_log, chat = st.tabs(list(TAB_NAMES))
    with risk:
        risk_tab(svc, conn, clock, deps, user_id)
    with queue:
        queue_tab(svc, conn, clock, deps, user_id)
    with audit_log:
        audit_tab(svc, conn, clock, user_id)
    with chat:
        chat_tab(svc, conn, clock, deps, user_id, llm_factory)
