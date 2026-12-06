import pandas as pd
import streamlit as st

import api
from common import STATUS_LABELS, call, duration, filters, when

PAGE_SIZE = 50
SEVERITIES = ["critical", "high", "medium", "low"]


def ticket_list(project_id: int | None) -> None:
    c1, c2, c3, c4 = st.columns([4, 3, 3, 2])
    q = c1.text_input("Search", placeholder="title, message or fix")
    statuses = c2.multiselect(
        "Status", list(STATUS_LABELS), format_func=STATUS_LABELS.get, default=[]
    )
    severities = c3.multiselect("Severity", SEVERITIES)
    regressed = c4.checkbox("Regressed only")
    page = call(
        api.tickets,
        project_id=project_id,
        status=statuses,
        severity=severities,
        q=q.strip() or None,
        regression=True if regressed else None,
        limit=PAGE_SIZE,
    )
    items = page["items"]
    st.caption(f"{page['total']} tickets" + (f", showing {len(items)}" if page["total"] else ""))
    if not items:
        return
    frame = pd.DataFrame(items)
    frame["status"] = frame["status"].map(STATUS_LABELS)
    frame["last_seen"] = pd.to_datetime(frame["last_seen"])
    selection = st.dataframe(
        frame[
            [
                "id",
                "title",
                "status",
                "severity",
                "occurrence_count",
                "regression_count",
                "last_seen",
            ]
        ],
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="single-row",
        column_config={
            "id": st.column_config.NumberColumn("#", format="%d"),
            "title": "Title",
            "status": "Status",
            "severity": "Severity",
            "occurrence_count": st.column_config.NumberColumn("Occurrences"),
            "regression_count": st.column_config.NumberColumn("Regressions"),
            "last_seen": st.column_config.DatetimeColumn("Last seen", format="YYYY-MM-DD HH:mm"),
        },
    )
    rows = selection.selection.rows
    if rows:
        st.session_state["ticket_id"] = int(frame.iloc[rows[0]]["id"])
        st.rerun()


def status_buttons(ticket: dict) -> None:
    current = ticket["status"]
    targets = {
        "investigating": "Start investigating",
        "new": "Reopen as New",
        "closed": "Close",
    }
    cols = st.columns(len(targets))
    for col, (target, label) in zip(cols, targets.items(), strict=True):
        if col.button(label, disabled=current == target, width="stretch"):
            call(api.update_ticket, ticket["id"], status=target)
            st.toast(f"Ticket #{ticket['id']} is now {STATUS_LABELS[target]}")
            st.rerun()


def edit_forms(ticket: dict) -> None:
    left, right = st.columns(2)
    with left, st.form("severity-note", clear_on_submit=True):
        st.markdown("**Severity and notes**")
        severity = st.selectbox("Severity", SEVERITIES, index=SEVERITIES.index(ticket["severity"]))
        note = st.text_area("Add a note", placeholder="What you tried, who is on it...")
        if st.form_submit_button("Save"):
            changes = {}
            if severity != ticket["severity"]:
                changes["severity"] = severity
            if note.strip():
                changes["note"] = note.strip()
            if changes:
                call(api.update_ticket, ticket["id"], **changes)
                st.rerun()
    with right, st.form("resolution"):
        st.markdown("**Resolution**")
        st.caption("Saving marks the ticket Resolved and makes the fix searchable.")
        previous = ticket["resolution"] or {}
        root_cause = st.text_area("Root cause", value=previous.get("root_cause", ""))
        fix = st.text_area("Fix", value=previous.get("fix_description", ""))
        commit = st.text_input("Commit or PR (optional)", value=previous.get("commit_ref") or "")
        if st.form_submit_button("Save resolution", type="primary"):
            if not root_cause.strip() or not fix.strip():
                st.error("Write both the root cause and the fix.")
            else:
                call(api.resolve, ticket["id"], root_cause.strip(), fix.strip(), commit.strip())
                st.toast("Resolution saved")
                st.rerun()


def similar_section(ticket_id: int) -> None:
    show_weak = st.toggle("Include weak matches", value=False)
    result = call(api.similar, ticket_id, include_weak=show_weak)
    if not result["items"]:
        st.info(result.get("message") or "No similar past tickets.")
        return
    if not result["match"]:
        st.caption(f"Nothing reached the confidence threshold ({result['threshold']:.2f}).")
    for item in result["items"]:
        with st.container(border=True):
            cols = st.columns([1, 7, 2])
            if cols[0].button(f"#{item['id']}", key=f"sim-{item['id']}"):
                st.session_state["ticket_id"] = item["id"]
                st.rerun()
            cols[1].markdown(f"**{item['title']}**")
            cols[2].caption(f"confidence {item['confidence']:.2f}")
            resolution = item.get("resolution")
            if resolution:
                st.markdown(f"**Fix:** {resolution['fix_description']}")
                st.caption(f"Root cause: {resolution['root_cause']}")
            else:
                st.caption("No resolution written yet.")


def ticket_detail(ticket_id: int) -> None:
    if st.button("← All tickets"):
        st.session_state.pop("ticket_id", None)
        st.rerun()
    ticket = call(api.ticket, ticket_id)
    st.subheader(f"#{ticket['id']} {ticket['title']}")
    st.caption(
        f"{ticket['project_name']} · {ticket['exception_type']} · fingerprint "
        f"`{ticket['fingerprint']}`"
    )
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Status", STATUS_LABELS[ticket["status"]])
    c2.metric("Severity", ticket["severity"].capitalize())
    c3.metric("Occurrences", ticket["occurrence_count"])
    c4.metric("Regressions", ticket["regression_count"])
    c5.metric("Time to resolve", duration(ticket["time_to_resolve_seconds"]))
    st.caption(f"First seen {when(ticket['first_seen'])} · last seen {when(ticket['last_seen'])}")
    status_buttons(ticket)

    if ticket["resolution"]:
        resolution = ticket["resolution"]
        with st.container(border=True):
            st.markdown(f"**Root cause:** {resolution['root_cause']}")
            st.markdown(f"**Fix:** {resolution['fix_description']}")
            if resolution["commit_ref"]:
                st.caption(f"Commit {resolution['commit_ref']}")

    tab_similar, tab_occurrences, tab_history, tab_edit = st.tabs(
        ["Similar past tickets", "Occurrences", "History", "Edit and resolve"]
    )
    with tab_similar:
        similar_section(ticket["id"])
    with tab_occurrences:
        for occurrence in ticket["occurrences"][:10]:
            label = f"{when(occurrence['occurred_at'])} · {occurrence['environment'] or ''}"
            with st.expander(label):
                st.code(occurrence["stack_trace"] or occurrence["message"], language="python")
        if len(ticket["occurrences"]) > 10:
            st.caption(f"Showing 10 of the {len(ticket['occurrences'])} stored occurrences.")
    with tab_history:
        for event in reversed(ticket["events"]):
            change = ""
            if event["old_value"] or event["new_value"]:
                change = f": {event['old_value'] or '-'} → {event['new_value'] or '-'}"
            st.markdown(f"`{when(event['created_at'])}` **{event['event_type']}**{change}")
            if event["note"]:
                st.caption(event["note"])
    with tab_edit:
        edit_forms(ticket)


st.header("Tickets")
project_id, _ = filters()
selected = st.session_state.get("ticket_id")
if selected is None and "ticket" in st.query_params:
    try:
        selected = int(st.query_params["ticket"])
    except ValueError:
        selected = None
if selected is None:
    ticket_list(project_id)
else:
    ticket_detail(int(selected))
