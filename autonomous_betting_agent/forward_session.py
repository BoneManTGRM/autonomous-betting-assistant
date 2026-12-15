"""Session-owned paper plans. No lookup by pasted ID, report upload or workspace name."""
from __future__ import annotations

from contextlib import closing
import json
import sqlite3

from . import forward_ledger as ledger
from .prospective_evidence import _canonical, _hash, _now, _time

SCAN = "aba_private_scan"
PLANS = "aba_private_plans"
PAGE_BYTES = 4 * 1024 * 1024
ERRORS = (ValueError, KeyError, TypeError, OSError, sqlite3.Error, OverflowError)


def _scope(state, route):
    return route, state.get("aba_test_window_id", "test_01"), state.get("local_user_id", "")


def remember_scan(state, journal):
    """Store one immutable copy, never a reference into mutable ranking frames."""
    scope = _scope(state, journal[0]["route"])
    # A large market can contain thousands of paired book prices. Retain
    # only batch ranges and digests when the download would exceed 4 MiB.
    spans = []
    start, used = 0, 2
    entries = sorted(journal, key=lambda r: r["row_index"])
    for index, row in enumerate(entries):
        cost = len(_canonical(row).encode("utf-8")) + 1
        if used + cost > PAGE_BYTES and index > start:
            spans.append((start, index, _hash([r["sha256"] for r in entries[start:index]])))
            start, used = index, 2
        used += cost
    if spans:
        spans.append((start, len(entries), _hash([r["sha256"] for r in entries[start:]])))
        state[SCAN] = (scope, None, journal[0]["batch"], tuple(spans))
    else:
        state[SCAN] = (scope, _canonical(journal))
    if state.get(PLANS, (None,))[0] != scope:
        state.pop(PLANS, None)


def _isolate(state, route):
    for name in (SCAN, PLANS):
        if name in state and state[name][0] != _scope(state, route):
            state.pop(name)


def current_scan(state, route, page=0):
    _isolate(state, route)
    if SCAN not in state:
        return []
    saved = state[SCAN]
    if saved[1] is not None:
        return json.loads(saved[1])
    _, _, batch, spans = saved
    if not 0 <= page < len(spans):
        raise ValueError("Invalid journal part")
    start, end, expected = spans[page]
    uri = ledger.default_path().resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("BEGIN")
        result = [ledger._forecast(db, _hash([batch, i])) for i in range(start, end)]
    if expected != _hash([r["sha256"] for r in result]):
        raise ValueError("Changed journal part")
    return result


def save_plan(state, route, kind, positions, *, now=None, page=0):
    clock = _now(now)
    journal = current_scan(state, route, page)
    if (kind not in ("parlay", "chain") or not 2 <= len(positions) <= 8
            or not all(type(i) is int and 0 <= i < len(journal) for i in positions)):
        raise ValueError("Invalid plan")
    legs = [journal[i] for i in positions]
    if (len({r["event_id"] for r in legs}) != len(legs)
            or len({r["batch"] for r in legs}) != 1
            or kind == "parlay" and len({r["bookmaker"].casefold() for r in legs}) != 1):
        raise ValueError("Incompatible contracts")
    for leg in legs:
        if (not ledger.paper_leg_current(leg, clock) or leg["route"] != route
                or _hash({k: v for k, v in leg.items() if k != "sha256"}) != leg["sha256"]):
            raise ValueError("Invalid or expired observation")
    legs.sort(key=lambda r: (_time(r["event_start_utc"], "start"), r["prediction_id"]))
    # Market-derived numbers are neither independent forecasts nor combined quotes.
    # Preserve the proposed group of events without inventing a joint probability.
    ticket = ledger.record_ticket(kind, [leg["prediction_id"] for leg in legs],
                                  model_version=ledger.PAPER_PLAN, now=now)
    plans = state.setdefault(PLANS, (_scope(state, route), {}))[1]
    plans[ticket["prediction_id"]] = (ticket["sha256"], _canonical(legs))
    return ticket


def _label(row, es=False):
    types = {"h2h": "Ganador" if es else "Moneyline", "totals": "Total",
             "spreads": "Hándicap" if es else "Spread"}
    line = "" if row["line_point"] is None else f" {row['line_point']:+g}"
    return (f"{row['away_team']} @ {row['home_team']} · {row['event_start_utc']} · "
            f"{types[row['market_type']]} {row['prediction']}{line} · {row['bookmaker']} @ {row['decimal_price']}")


def render_session(route, language):
    import streamlit as st

    state = st.session_state
    _isolate(state, route)
    es = language == "es"

    def tr(en, mx):
        return mx if es else en

    page, suffix = 0, ""
    if SCAN in state and state[SCAN][1] is None:
        _, _, batch, spans = state[SCAN]
        st.caption(tr("Large scan. Download each part separately. Plans use the displayed part.",
                      "Escaneo grande. Descarga cada parte por separado. Los planes usan la parte seleccionada."))
        page = st.number_input(tr("Journal part", "Parte del registro"), min_value=1,
                               max_value=len(spans), key=f"journal_part_{batch}") - 1
        suffix = f"_{page + 1}_of_{len(spans)}"
    try:
        journal = current_scan(state, route, page)
    except ERRORS:
        st.warning(tr("Private snapshot unavailable. No rows were substituted.",
                      "El registro privado no está disponible. No se sustituyeron filas."))
        journal = []
    eligible = {}
    if journal:
        st.caption(tr("Local research journal. The server may discard these files. Keep a private copy.",
                      "Registro local de investigación. El servidor puede borrar los archivos. Conserva una copia privada."))
        st.download_button(tr("Download decisions and exclusions", "Descargar decisiones y exclusiones"),
                           state[SCAN][1] or _canonical(journal), file_name=f"aba_private_{journal[0]['batch']}{suffix}.json",
                           mime="application/json", key="aba_scan_journal" + suffix, on_click="ignore")
        clock = _now(None)
        eligible = {i: row for i, row in enumerate(journal) if ledger.paper_leg_current(row, clock)}
    if not eligible and PLANS not in state:
        return

    with st.expander(tr("Forward tracking · paper plans", "Seguimiento prospectivo · planes simulados")):
        st.caption(tr("Research only. No stake, combined price or independent forecast. Use distinct events and one book per parlay. A chain stops at the first non-win and requires a fresh observation after each settlement.",
                      "Solo investigación. Sin apuesta, cuota combinada ni pronóstico independiente. Usa eventos distintos y una casa por parlay. La cadena se detiene si un paso no gana y requiere una nueva observación tras cada liquidación."))
        if len(eligible) >= 2:
            prefix = f"paper_{journal[0]['batch']}{suffix}"
            kind = st.radio(tr("Plan type", "Tipo de plan"), ["parlay", "chain"],
                            format_func=lambda k: "Parlay" if k == "parlay" else tr("Sequential chain", "Cadena secuencial"),
                            key=prefix + "_kind", horizontal=True)
            positions = st.multiselect(tr("Select two to eight observations", "Elige de dos a ocho observaciones"),
                                       list(eligible), format_func=lambda i: _label(eligible[i], es),
                                       max_selections=8, key=prefix + "_" + kind)
            if st.button(tr("Record paper plan", "Registrar plan simulado"), key=prefix + "_save",
                         disabled=len(positions) < 2):
                try:
                    save_plan(state, route, kind, positions, page=page)
                except ERRORS:
                    st.warning(tr("Plan unavailable. Check the markets, event times, book and quote age.",
                                  "Plan no disponible. Revisa los mercados, horarios, casa y vigencia de las cuotas."))
        for pid, (digest, encoded) in state.get(PLANS, (None, {}))[1].items():
            try:
                record = ledger.history(pid)
                ticket = record["forecast"]
                legs = json.loads(encoded)
                if ticket["sha256"] != digest or ticket["leg_digests"] != [r["sha256"] for r in legs]:
                    raise ValueError("Receipt mismatch")
                chain = ticket["kind"] == "chain"
                st.write((tr("Chain", "Cadena") if chain else "Parlay") + " · " + ticket["captured_at"])
                for number, leg in enumerate(legs, 1):
                    st.text(f"{number}. {_label(leg, es)}")
                latest = record["provider"][-1] if record["provider"] else {}
                status = latest.get("grade", "pending")
                translated = {"unresolved": "Sin resolver", "abstained": "Sin participación",
                              "pending": "Pendiente", "win": "Ganado", "loss": "Perdido", "void": "Anulado",
                              "cancelled": "Cancelado", "postponed": "Aplazado", "push": "Reembolso",
                              "half_win": "Media ganancia", "half_loss": "Media pérdida"}
                st.caption(tr("Unverified result · " + status, "Resultado sin verificar · " + translated.get(status, status)))
                if chain and latest.get("reason") == "fresh_reassessment_required":
                    next_index = len(latest["leg_receipts"])
                    st.caption(tr("Previous step won. Scan again to check the next step before it starts.",
                                  "El paso anterior ganó. Escanea de nuevo para revisar el siguiente antes de su inicio."))
                    if next_index < len(legs):
                        target = legs[next_index]
                        for candidate in eligible.values():
                            if (candidate["batch"] != target["batch"] and all(
                                    candidate[k] == target[k] for k in ("event_id", "market_id", "selection_id", "bookmaker"))):
                                if st.button(tr("Check fresh observation", "Verificar observación reciente"),
                                             key=f"paper_recheck_{pid}_{candidate['prediction_id']}"):
                                    ledger.confirm_chain_step(pid, candidate["prediction_id"])
                                    st.rerun()
                                break
                st.download_button(tr("Download plan and result history", "Descargar plan e historial de resultados"),
                                   _canonical(dict(record, original_legs=legs)), file_name=f"aba_private_{pid}.json",
                                   mime="application/json", key=f"paper_download_{pid}", on_click="ignore")
            except ERRORS:
                st.warning(tr("Receipt unavailable or the previous step has no qualifying settlement.",
                              "Comprobante no disponible o el paso anterior no cuenta con una liquidación válida."))
