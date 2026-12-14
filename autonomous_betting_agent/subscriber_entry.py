"""Record actual terms and settle pending receipts in a local subscriber session."""
from __future__ import annotations

import csv

from . import subscriber_intelligence as signals
from . import subscriber_ledger as ledger
from .market_quote import number
from .row_normalizer import safe_text
from .security import redact_secret_text
from .subscriber_exposure import event_day, index_ledger


def _complete(row: dict) -> bool:
    book = safe_text(row.get("sportsbook"))
    return bool(book and redact_secret_text(book) == book and (number(row.get("odds_taken")) or 0) > 1
                and (number(row.get("stake")) or 0) > 0)


def _available(preview, workspace, saved, active):
    if (preview.get("workspace_id") != workspace or preview.get("subscriber_status") != signals.READY
            or not preview.get("subscriber_hash")
            or preview.get("exposure_ledger_hash") != (active or {}).get("ledger_hash")):
        return []
    current = {p["subscriber_id"]: p for p in saved}
    eligible = {row["subscriber_id"] for row in preview["personalized_rows"] if row["personal_action"] == signals.BET}
    return [p["subscriber_id"] for p in preview["profiles"]
            if p["enabled"] is True and p["subscriber_id"] in eligible and p == current.get(p["subscriber_id"])]


def _label(row: dict) -> str:
    day = event_day(row["date"])
    return " · ".join(str(value) for value in (
        f"{day} CDMX" if day else "", row["event"], row["event_id"], row["market_type"], row["team"],
        row["player"], row["prop_name"], row["selection"], row["line"],
    ) if value is not None and value != "")


def render_entry(st, workspace_id: str, LANG: str, preview: dict, active: dict | None) -> dict | None:
    """Return a new complete ledger only after an explicit, valid submission."""
    def tr(en, es):
        return es if LANG == "es" else en

    try:
        rows = (active or {}).get("ledger_rows", [])
        grouped = index_ledger(workspace_id, active)
        saved = st.session_state.get("aba_subscriber_profiles", {}).get(workspace_id, [])
        recipients = _available(preview, workspace_id, saved, active)
        pending = [i for i, row in enumerate(rows) if row["result"] == ledger.RESULT_PENDING and _complete(row)]
    except (ValueError, TypeError, KeyError, AttributeError):
        st.error(tr("Check the workspace and rebuild the reports.", "Revisa el espacio y vuelve a generar los informes."))
        return None

    if not recipients and not pending:
        st.caption(tr("Build a current subscriber preview or import pending receipts with a book, price and stake.",
                      "Genera una vista previa vigente o importa registros pendientes con casa, cuota y monto."))
        return None
    st.caption(tr("Enter only actual receipts. This updates local records and places no wagers.",
                  "Registra solo comprobantes reales. Se actualiza el historial local sin realizar apuestas."))
    prefix = f"receipt_{workspace_id}_{(active or {}).get('ledger_hash')}"
    settle = not recipients
    if recipients and pending:
        actions = {"add": tr("Record a receipt", "Registrar comprobante"),
                   "settle": tr("Settle a receipt", "Registrar resultado")}
        settle = st.radio(tr("Action", "Acción"), list(actions), horizontal=True, key=prefix + "_mode",
                          format_func=actions.get) == "settle"

    if settle:
        pos = st.selectbox(tr("Pending receipt", "Comprobante pendiente"), pending, key=prefix + "_pending",
                           format_func=lambda i: f"{rows[i]['subscriber_id']} · {_label(rows[i])} · {rows[i]['ledger_id']}")
        row = rows[pos]
        st.text(f"{row['subscriber_id']} · {_label(row)}")
        st.text(f"{row['sportsbook']} · {tr('Odds', 'Cuota')} {row['odds_taken']} · {tr('Stake', 'Monto')} {row['stake']}")
        outcomes = {"win": tr("Win", "Victoria"), "loss": tr("Loss", "Derrota"),
                    "push": tr("Push", "Empate"), "cancel": tr("Cancelled", "Cancelada")}
        with st.form(f"{prefix}_settle_{pos}"):
            outcome = st.radio(tr("Outcome", "Resultado"), list(outcomes), index=None,
                               format_func=outcomes.get, horizontal=True)
            fees = row["fees_units"]
            if fees is None:
                fees = st.number_input(tr("Fees (optional)", "Comisiones (opcional)"), min_value=0.0, value=None)
            else:
                st.text(tr("Recorded fees", "Comisiones registradas") + f" · {fees}")
            if not st.form_submit_button(tr("Save result", "Guardar resultado")):
                return None
        if outcome not in ledger.SETTLED_RESULTS:
            st.error(tr("Select the recorded result.", "Selecciona el resultado registrado."))
            return None
        updated = [*rows]
        updated[pos] = dict(row, result=outcome, fees_units=fees)
    else:
        prefix += f"_{preview['subscriber_hash']}"
        sid = st.selectbox(tr("Subscriber", "Suscriptor"), recipients, key=prefix + "_subscriber")
        try:
            choices = ledger.parse_csv_text(ledger.results_worksheet(preview, workspace_id, sid))
        except (csv.Error, ValueError, KeyError, TypeError):
            choices = []
        history = grouped[sid.casefold()]
        recorded_ids = {r["ledger_id"] for r in history}
        recorded_events = {r["event_id"].casefold() for r in history if r["result"] != ledger.RESULT_CANCEL}
        options = {r["ledger_id"]: r for r in choices if r["workspace_id"] == workspace_id
                   and r["subscriber_id"] == sid and r["ledger_id"] not in recorded_ids
                   and r["event_id"].casefold() not in recorded_events}
        if not options:
            st.info(tr("No current, unrecorded selections. Refresh the subscriber preview.",
                       "No hay selecciones vigentes sin registrar. Actualiza la vista previa."))
            return None
        key = st.selectbox(tr("Selection", "Selección"), list(options), key=f"{prefix}_selection_{sid}",
                           format_func=lambda rid: _label(options[rid]))
        st.text(_label(options[key]))
        with st.form(f"{prefix}_add_{key}"):
            book = st.text_input(tr("Sportsbook on receipt", "Casa de apuestas del comprobante"))
            odds = st.number_input(tr("Decimal odds taken", "Cuota decimal registrada"), min_value=1.0, value=None,
                                   format="%.4f")
            stake = st.number_input(tr("Recorded stake", "Monto registrado"), min_value=0.0, value=None)
            if not st.form_submit_button(tr("Save pending receipt", "Guardar comprobante pendiente")):
                return None
        row = dict(options[key], sportsbook=book, odds_taken=odds, stake=stake)
        if not _complete(row):
            st.error(tr("Enter the sportsbook, decimal odds above 1 and a positive stake.",
                        "Indica la casa de apuestas, una cuota decimal mayor a 1 y un monto positivo."))
            return None
        pos = len(rows)
        updated = [*rows, row]

    result = ledger.build_subscriber_ledger_reports(workspace_id, updated)
    if (result["ledger_status"] == ledger.BLOCKED or len(result["ledger_rows"]) != len(updated)
            or any(r != result["ledger_rows"][i] for i, r in enumerate(rows) if i != pos)):
        st.error(tr("Check the receipt and ledger. No changes saved.",
                    "Revisa el comprobante y el historial. No se guardaron cambios."))
        return None
    return result
