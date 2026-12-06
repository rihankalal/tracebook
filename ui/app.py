"""Tracebook dashboard (Streamlit).

Four pages from the spec: Overview, Tickets, Ask and Insights. Every number and action comes
from the API (``API_URL``); the dashboard only draws it. Set ``ADMIN_TOKEN`` if the API
requires one.

    streamlit run app.py
"""

import streamlit as st

import api
from common import call

st.set_page_config(page_title="Tracebook", page_icon=":ledger:", layout="wide")

pages = {
    "overview": st.Page("views/overview.py", title="Overview", icon=":material/dashboard:"),
    "tickets": st.Page("views/tickets.py", title="Tickets", icon=":material/bug_report:"),
    "ask": st.Page("views/ask.py", title="Ask", icon=":material/forum:"),
    "insights": st.Page("views/insights.py", title="Insights", icon=":material/insights:"),
}
st.session_state["pages"] = pages
navigation = st.navigation(list(pages.values()))

with st.sidebar:
    st.title("Tracebook")
    st.caption("Error tracking with memory: one ticket per unique bug.")
    try:
        health = api.health()
    except api.ApiError as exc:
        st.error(str(exc))
        st.stop()
    if health.get("database") != "ok":
        st.warning("The API is up but its database is not.")
    projects = call(api.projects)
    names = {p["id"]: p["name"] for p in projects}
    st.selectbox(
        "Project",
        options=[None, *names],
        format_func=lambda pid: "All projects" if pid is None else names[pid],
        key="project_id",
    )
    st.select_slider("Period (days)", options=[7, 14, 30, 90, 180, 365], value=30, key="days")
    st.caption(f"API {api.API_URL} · version {health.get('version')}")

navigation.run()
