"""
Momentum slicing page (feature 1 in the README).
Owner: Neel Gupta, branch feature/momentum

Streamlit lists every file in pages/ in the sidebar automatically, so this page plugs
into the app without changing app.py. The section itself is drawn by momentum_tab.py.
"""
import streamlit as st

from momentum_tab import render_momentum

try:
    st.set_page_config(page_title="Momentum slicing", page_icon="📈", layout="wide")
except Exception:  # the main app already set the page config
    pass

render_momentum()
