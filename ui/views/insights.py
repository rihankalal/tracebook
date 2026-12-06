import altair as alt
import pandas as pd
import streamlit as st

import api
from common import call, filters, ticket_table

project_id, days = filters()
data = call(api.insights, project_id, days)

st.header("Insights")
regressions = data["regressions"]
chat = data["chat"]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Regressed tickets", regressions["tickets"], help="Came back after being resolved")
c2.metric("Reopens", regressions["reopens"])
c3.metric(
    "Chat feedback rate",
    "n/a" if chat["feedback_rate"] is None else f"{chat['feedback_rate']:.0%}",
    help=f"{chat['with_feedback']} of {chat['questions']} answers in the last {days} days "
    "got a thumbs up or down (all projects).",
)
c4.metric(
    "Thumbs up",
    "n/a" if chat["positive_rate"] is None else f"{chat['positive_rate']:.0%}",
    help=f"{chat['thumbs_up']} up, {chat['thumbs_down']} down",
)

left, right = st.columns(2)
with left:
    st.subheader(f"Busiest hours (UTC), last {days} days")
    hours = pd.DataFrame(data["busiest_hours"]).set_index("hour")
    if hours["occurrences"].sum() == 0:
        st.info("No errors in this period.")
    else:
        st.bar_chart(hours, y_label="stored occurrences", x_label="hour of day")
with right:
    st.subheader("Error categories")
    categories = pd.DataFrame(data["categories"])
    if categories.empty:
        st.info("No tickets yet.")
    else:
        chart = (
            alt.Chart(categories)
            .mark_bar()
            .encode(
                x=alt.X("tickets:Q", title="tickets"),
                y=alt.Y("category:N", sort="-x", title=None),
                tooltip=["category", "tickets", "occurrences"],
            )
        )
        st.altair_chart(chart, width="stretch")
        st.caption("Grouped by exception class, ignoring its module.")

left, right = st.columns(2)
with left:
    st.subheader("Most regressed")
    if not regressions["top"]:
        st.info("No ticket has regressed.")
    else:
        ticket_table(
            regressions["top"],
            {"id": "#", "title": "Error", "regression_count": "Reopens", "status": "Status"},
            key="regressed",
        )
with right:
    st.subheader("Tickets by severity")
    severity = data["severity"]
    order = ["critical", "high", "medium", "low"]
    st.dataframe(
        pd.DataFrame({"severity": order, "tickets": [severity.get(s, 0) for s in order]}),
        hide_index=True,
        width="stretch",
    )
    st.caption(
        f"Chat answered {chat['questions']} questions in the last {days} days, "
        f"{chat['history_answers']} from your history."
    )
