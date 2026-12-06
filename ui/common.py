"""Helpers shared by the dashboard pages."""

from datetime import datetime

import pandas as pd
import streamlit as st

import api

STATUS_LABELS = {
    "new": "New",
    "investigating": "Investigating",
    "resolved": "Resolved",
    "closed": "Closed",
}


def duration(seconds: float | None) -> str:
    if seconds is None or seconds != seconds:  # None or NaN (pandas fills gaps with NaN)
        return "n/a"
    hours = seconds / 3600
    if hours < 1:
        return f"{seconds / 60:.0f} min"
    if hours < 48:
        return f"{hours:.1f} h"
    return f"{hours / 24:.1f} days"


def when(value: str | None) -> str:
    if not value:
        return ""
    return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M UTC")


def filters() -> tuple[int | None, int]:
    """The project and period chosen in the sidebar."""
    return st.session_state.get("project_id"), st.session_state.get("days", 30)


def open_ticket(ticket_id: int) -> None:
    """Go to the Tickets page with this ticket open."""
    st.session_state["ticket_id"] = ticket_id
    st.switch_page(st.session_state["pages"]["tickets"])


def ticket_table(rows: list[dict], columns: dict[str, str], key: str) -> None:
    """A table of tickets; selecting a row opens that ticket on the Tickets page."""
    frame = pd.DataFrame(rows)
    selection = st.dataframe(
        frame[list(columns)].rename(columns=columns),
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="single-row",
        key=key,
    )
    if selection.selection.rows:
        open_ticket(int(frame.iloc[selection.selection.rows[0]]["id"]))


def call(function, *args, **kwargs):
    """Call the API and show its error in the page instead of a traceback."""
    try:
        return function(*args, **kwargs)
    except api.ApiError as exc:
        st.error(str(exc))
        st.stop()
