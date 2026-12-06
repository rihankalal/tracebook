import pandas as pd
import streamlit as st

import api
from common import call, duration, filters, ticket_table

project_id, days = filters()
data = call(api.overview, project_id, days)

st.header("Overview")
status = data["status"]
ttr = data["time_to_resolve"]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Open tickets", status["open"], help="New plus Investigating")
c2.metric("Investigating", status["investigating"])
c3.metric(
    "Mean time to resolve",
    duration(ttr["mean_seconds"]),
    help=f"Median {duration(ttr['median_seconds'])} over {ttr['resolved_tickets']} tickets "
    "that are resolved or closed now.",
)
c4.metric("Resolved or closed", status["resolved"] + status["closed"])

left, right = st.columns([3, 2])
with left:
    st.subheader(f"Errors per day, last {days} days")
    per_day = pd.DataFrame(data["errors_per_day"])
    if per_day["occurrences"].sum() == 0 and per_day["new_tickets"].sum() == 0:
        st.info("No errors in this period.")
    else:
        per_day["day"] = pd.to_datetime(per_day["day"])
        st.bar_chart(
            per_day.set_index("day")[["occurrences"]],
            y_label="stored occurrences",
            x_label="",
        )
        st.caption(
            "Stored occurrences per UTC day. Ingest keeps the newest 50 per ticket and skips "
            "repeats within a second, so very noisy bugs are undercounted here."
        )
with right:
    st.subheader("Open tickets by project")
    projects = pd.DataFrame(data["projects"])
    if projects.empty:
        st.info("No projects yet. Register one with POST /api/v1/projects.")
    else:
        projects["MTTR"] = projects["mean_time_to_resolve_seconds"].map(duration)
        st.dataframe(
            projects[["name", "open", "tickets", "regressed", "MTTR"]],
            hide_index=True,
            width="stretch",
        )
        st.caption("MTTR: mean time to resolve.")

st.subheader("Top 10 recurring errors")
if not data["top_recurring"]:
    st.info("No tickets yet.")
else:
    ticket_table(
        data["top_recurring"],
        {
            "id": "#",
            "title": "Error",
            "project_name": "Project",
            "occurrence_count": "Occurrences",
            "status": "Status",
            "last_seen": "Last seen",
        },
        key="top-recurring",
    )
    st.caption("Select a row to open the ticket.")
