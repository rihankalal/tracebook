import streamlit as st

import api
from common import call, filters, open_ticket

EXAMPLES = [
    "How did I fix CUDA out of memory last time?",
    "What are my most frequent errors this month?",
    "Explain ticket 1 and suggest next steps",
]

project_id, _ = filters()
history: list[dict] = st.session_state.setdefault("chat", [])

st.header("Ask")
st.caption(
    "Answers come from your resolved tickets when there is a good match, and cite them. "
    "Otherwise they are labelled as a general suggestion. Nothing is ever applied for you."
)


def show_answer(index: int, turn: dict) -> None:
    reply = turn["reply"]
    if reply["mode"] == "history":
        st.success(reply["label"], icon=":material/history:")
    else:
        st.warning(reply["label"], icon=":material/lightbulb:")
    st.markdown(reply["answer"])
    if reply["sources"]:
        st.caption("Sources")
        for source in reply["sources"]:
            cited = " (cited)" if source["cited"] else ""
            label = f"#{source['id']} {source['title']}{cited}"
            if st.button(label, key=f"src-{index}-{source['id']}"):
                open_ticket(source["id"])
    rated = turn.get("rated")
    choice = st.feedback("thumbs", key=f"feedback-{index}", disabled=rated is not None)
    if choice is not None and rated is None:
        rating = "up" if choice == 1 else "down"
        call(api.feedback, reply["id"], rating)
        turn["rated"] = rating
        st.toast("Thanks, feedback saved.")


for index, turn in enumerate(history):
    with st.chat_message("user"):
        st.markdown(turn["question"])
    with st.chat_message("assistant"):
        show_answer(index, turn)

if not history:
    st.write("Try one of these:")
    for example in EXAMPLES:
        if st.button(example):
            st.session_state["pending_question"] = example
            st.rerun()

question = st.chat_input("Ask about an error, a ticket, or your trends")
question = question or st.session_state.pop("pending_question", None)
if question:
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"), st.spinner("Searching your history..."):
        reply = call(api.chat, question, project_id)
    history.append({"question": question, "reply": reply, "rated": None})
    st.rerun()
