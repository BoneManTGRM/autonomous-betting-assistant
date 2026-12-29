"""Read-only Report Studio replay diagnostics. Never use outcomes in decisions."""
import io
import pandas as pd

from .ticket_research import scenario

COLUMNS = {"start", "model", "id", "book", "apk", "bpk", "aprob", "bprob",
           "apitch", "bpitch", "aprice", "bprice", "joint", "guard", "lower"}


def replay_table(frame):
    if not COLUMNS.issubset(frame.columns):
        raise ValueError("Missing replay inputs")
    rows = frame.loc[frame["id"].notna(), sorted(COLUMNS)].copy()
    if rows.empty:
        return pd.DataFrame()
    if rows.duplicated(["start", "model"]).any():
        raise ValueError("Duplicate ticket decision")
    for key in ("aprob", "bprob", "apitch", "bpitch", "joint", "guard", "lower"):
        p = pd.to_numeric(rows[key], errors="raise")
        if not p.dropna().between(0, 1).all():
            raise ValueError("Invalid probability")
        rows[key] = p
    for key in ("aprice", "bprice"):
        price = pd.to_numeric(rows[key], errors="raise")
        if not (price.gt(1) & price.le(10000)).all():
            raise ValueError("Invalid price")
        rows[key] = price
    rows["product_unverified"] = rows.aprice * rows.bprice
    rows["reference_floor"] = rows[["lower", "guard"]].min(axis=1, skipna=False)
    rows["required_delayed"] = [scenario(float(p), 2, 2, 300)["required"] if p > 0 else None
                                for p in rows.reference_floor]
    rows["status"] = "HOLD"
    return rows[["start", "model", "id", "book", "apk", "aprob", "apitch", "bpk", "bprob",
                 "bpitch", "joint", "reference_floor", "product_unverified", "required_delayed", "status"]]


def show_audit(lang, frame=None):
    import streamlit as st
    es = lang == "es"
    with st.expander("Cómo se evalúan los boletos" if es else "How Report Studio checks tickets",
                     expanded=frame is not None):
        st.write("La probabilidad de mercado no es un pronóstico independiente. El resultado final no cambia la decisión previa."
                 if es else "Market probability is a baseline. A separate sports forecast is required. Final scores never change a pregame decision.")
        if frame is None:
            state = st.session_state.get("tl_data")
            data = state[1].get("results764.csv") if state else None
            if not data:
                st.caption("Carga results764.csv para comparar las probabilidades históricas."
                           if es else "Upload results764.csv to compare historical leg and ticket probabilities.")
                return
            frame = pd.read_csv(io.BytesIO(data))
        try:
            rows = replay_table(frame)
        except (ValueError, TypeError, OverflowError):
            st.error("Datos de simulación inválidos." if es else "Invalid or duplicate replay data.")
            return
        if rows.empty:
            st.info("Sin boletos." if es else "No ticket decisions.")
            return
        st.caption("Solo simulación. aprob/bprob son referencias de mercado, apitch/bpitch son simulaciones y joint corresponde al boleto. El límite y la cuota mínima usan el modelo de referencia. Falta la cuota combinada verificada a los cinco minutos."
                   if es else "Historical only. aprob/bprob are market baselines, apitch/bpitch are pitch simulations and joint is a ticket forecast. The floor and price hurdle use the reference model. The price product cannot verify a five-minute combined quote.")
        st.dataframe(rows, hide_index=True)

