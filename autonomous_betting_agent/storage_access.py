"""Keep personal shell and automation credentials separate from app storage."""
import os


def proof_token() -> str:
    # Retain legacy Community Cloud secret names. Local CLI/CI environments
    # often export a user-wide GH_TOKEN without opting in to app storage.
    dedicated = ("GITHUB_PROOF_TOKEN", "PROOF_GITHUB_TOKEN")
    aliases = ("GH_TOKEN", "GITHUB_TOKEN", "GITHUB_PAT", "PERSONAL_ACCESS_TOKEN")
    try:
        import streamlit as st
        for name in (*dedicated, *aliases):
            token = str(st.secrets.get(name) or "").strip()
            if token:
                return token
    except (ImportError, FileNotFoundError):
        pass
    for name in dedicated:
        token = os.getenv(name, "").strip()
        if token:
            return token
    return ""
