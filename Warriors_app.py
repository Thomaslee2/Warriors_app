"""Puts the Warriors tracker on a public web page with Streamlit."""

import os
import random
import time

# Streamlit's computers use a different time zone, so set ours before anything else
os.environ["TZ"] = "America/Los_Angeles"
if hasattr(time, "tzset"):
    time.tzset()

import streamlit as st

import warriors_live as tracker

st.set_page_config(page_title="Warriors Live", page_icon="🏀", layout="wide")
# Fill the whole window: hide Streamlit's top strip and stretch the dashboard
st.markdown("""<style>
.stApp { background: #0b1f4b; }
header[data-testid="stHeader"] { display: none; }
.block-container, [data-testid="stMainBlockContainer"] { padding: 0; max-width: none; }
[data-testid="stVerticalBlock"] { gap: 0; }
[data-testid="stMain"] { overflow: hidden; }
iframe { position: fixed; top: 0; left: 0; width: 100vw !important;
  height: 100vh !important; height: 100dvh !important; }
</style>""", unsafe_allow_html=True)


# Everyone who visits shares one copy of the data, so ESPN is not asked too often
@st.cache_data(ttl=tracker.REFRESH_SECONDS - 2, show_spinner="Getting the score...")
def get_page():
    game_id = tracker.find_game()
    game = tracker.get_game(game_id)
    random.seed(game_id)   # keeps the same skyline all game
    return tracker.build_page(game), game["state"] == "post"


@st.fragment(run_every=tracker.REFRESH_SECONDS)
def dashboard():
    # After the final buzzer, look only every 10 minutes so the confetti isn't restarted
    if time.time() < st.session_state.get("wait_until", 0):
        st.iframe(st.session_state["last_page"], height=760)
        return
    try:
        page, finished = get_page()
        st.session_state["last_page"] = page
        if finished:
            st.session_state["wait_until"] = time.time() + 600
    except Exception as error:
        print("Could not update:", error)   # shows up in Streamlit's logs
        page = st.session_state.get("last_page")
        if page is None:
            st.error("The score isn't available right now. This page will try again by itself.")
            return
    st.iframe(page, height=760)


dashboard()
