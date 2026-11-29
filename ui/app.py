"""Tracebook dashboard (Streamlit).

Phase 1 placeholder: it only shows whether the API and database are up. The Overview,
Tickets, Ask and Insights pages arrive in later phases; all logic stays in the API.
"""

import os

import requests
import streamlit as st

API_URL = os.environ.get("API_URL", "http://localhost:8000").rstrip("/")

st.set_page_config(page_title="Tracebook", page_icon=":ledger:")
st.title("Tracebook")
st.caption("Error tracking and incident learning: one ticket per unique bug.")

try:
    response = requests.get(f"{API_URL}/api/v1/health", timeout=2)
    health = response.json()
except (requests.RequestException, ValueError) as exc:
    st.error(f"API unreachable at {API_URL}: {exc}")
else:
    if health.get("status") == "ok":
        st.success(f"API is up (version {health.get('version')}), database is connected.")
    else:
        st.warning(f"API is up but the database is {health.get('database')}.")

st.info("Dashboard pages (Overview, Tickets, Ask, Insights) are coming in later phases.")
