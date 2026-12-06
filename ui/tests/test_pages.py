from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "app.py")


def run(page: str | None = None, **state) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=30)
    for key, value in state.items():
        at.session_state[key] = value
    at.run()
    if page:
        at.switch_page(page)
        at.run()
    assert not at.exception, at.exception
    return at


def test_overview(fake_api):
    at = run()
    assert at.header[0].value == "Overview"
    assert [m.value for m in at.metric][:3] == ["1", "0", "2.0 h"]


def test_insights(fake_api):
    at = run("views/insights.py")
    assert at.header[0].value == "Insights"
    assert at.metric[2].value == "50%"


def test_tickets_list_and_detail(fake_api):
    at = run("views/tickets.py")
    assert at.header[0].value == "Tickets"
    assert fake_api.calls[0][0] == "tickets"
    at = run("views/tickets.py", ticket_id=7)
    assert at.subheader[0].value == "#7 KeyError: 'region'"
    investigate = next(b for b in at.button if b.label == "Start investigating")
    investigate.click().run()
    assert ("update", 7, {"status": "investigating"}) in fake_api.calls


def test_ask(fake_api):
    at = run("views/ask.py")
    at.chat_input[0].set_value("How did I fix the region error?").run()
    assert not at.exception, at.exception
    assert ("chat", "How did I fix the region error?") in fake_api.calls
    assert any("From your ticket history" in s.value for s in at.success)
    assert any(b.label.startswith("#7 KeyError") for b in at.button)
