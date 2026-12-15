"""Manual market comparisons. Results and downloads exist only on the submit run."""
from __future__ import annotations

import csv
from datetime import timezone
import hashlib
from io import StringIO
import json

import streamlit as st

from .commercial_platform_tools import normalize_workspace_id

PREFIX = "aba_subscriber_odds_v1_"
LIMIT = 2_000_000
PREVIEW = 300
REASONS = {
    "unavailable": ("Unavailable price", "Momio no disponible"),
    "expired": ("Expired quote", "Momio vencido"),
    "future_time": ("Future quote time", "Hora de cotización futura"),
    "conflict": ("Conflicting quotes", "Momios contradictorios"),
    "incomplete": ("Incomplete market", "Mercado incompleto"),
    "undated_ignored": ("Dated quotes preferred", "Se prefirieron momios con fecha"),
    "unsupported": ("Unsupported market", "Mercado no admitido"),
    "no_market": ("No comparable market", "Sin mercado comparable"),
    "started": ("Event already started", "Evento ya iniciado"),
    "superseded": ("Replaced by newer quote", "Reemplazado por un momio posterior"),
}


def _entry(prefix, tr, header):
    """Serialize a single moneyline to the same CSV contract as an upload."""
    sports = {"soccer": tr("Soccer", "Fútbol"), "basketball": tr("Basketball", "Básquetbol"),
              "baseball": tr("Baseball", "Béisbol"), "tennis": tr("Tennis", "Tenis"),
              "americanfootball": tr("American football", "Fútbol americano"), "icehockey": tr("Ice hockey", "Hockey sobre hielo")}
    left, right = st.columns(2)
    sport = left.selectbox(tr("Sport", "Deporte"), list(sports), format_func=sports.get, key=prefix + "sport")
    prefix += sport + "_"
    competition = right.text_input(tr("Competition", "Competencia"), key=prefix + "competition").strip()
    left, right = st.columns(2)
    home = left.text_input(tr("Home team or player", "Equipo o jugador local"), key=prefix + "home").strip()
    away = right.text_input(tr("Away team or player", "Equipo o jugador visitante"), key=prefix + "away").strip()
    start = st.datetime_input(tr("Start · UTC", "Inicio · UTC"), value=None, step=60, key=prefix + "start")
    sides = [(home, tr("Home", "Local"))]
    if sport == "soccer":
        sides.append(("Draw", tr("Draw", "Empate")))
    sides.append((away, tr("Away", "Visitante")))
    st.caption(tr("Enter decimal prices for the same winner market. Use three outcomes for soccer, two for other sports. "
                  "Leave quote times blank if unknown.",
                  "Ingresa momios decimales del mismo mercado de ganador. Usa tres resultados en fútbol y dos en otros deportes. "
                  "Deja en blanco las horas de los momios si las desconoces."))
    quotes, names = [], set()
    for i in (1, 2):
        if i == 2 and not st.checkbox(tr("Compare a second book", "Comparar otra casa"), key=prefix + "two"):
            break
        key = prefix + str(i) + "_"
        left, right = st.columns(2)
        book = left.text_input(tr("Sportsbook", "Casa de apuestas") + f" {i}", key=key + "book").strip()
        stamp = right.datetime_input(tr(f"Quote {i} · UTC (optional)", f"Momio {i} · UTC (opcional)"),
                                     value=None, step=60, key=key + "observed")
        names.add(book.casefold())
        for j, (column, (side, label)) in enumerate(zip(st.columns(len(sides)), sides)):
            price = column.number_input(f"{label} · {i}", value=None, step=.01, format="%.4f", key=key + str(j))
            quotes.append((book, "h2h", side, "", price, stamp.replace(tzinfo=timezone.utc).isoformat() if stamp else ""))
    if (not all((competition, home, away, start)) or home.casefold() == away.casefold() or "" in names
            or len(names) * len(sides) != len(quotes) or any(row[4] is None or row[4] <= 1 for row in quotes)):
        return b""
    fields = (sport, competition, start.replace(tzinfo=timezone.utc).isoformat(), home, away)
    identity = "manual-" + hashlib.sha256(json.dumps(fields).encode()).hexdigest()[:24]
    stream = StringIO(newline="")
    stream.write(header)
    csv.writer(stream).writerows((identity, *fields, *quote) for quote in quotes)
    return stream.getvalue().encode()


def _inputs(source, prefix, tr):
    if source == "quotes_csv":
        from .odds_import import CSV_HEADER

        st.download_button(tr("Blank CSV template", "Plantilla CSV en blanco"), CSV_HEADER,
                           file_name="aba_quotes.csv", mime="text/csv", key=prefix + "template", on_click="ignore")
        methods = {"upload": tr("Upload", "Subir"), "paste": tr("Paste", "Pegar"),
                   "entry": tr("Enter prices", "Ingresar momios")}
        method = st.radio(tr("Input", "Entrada"), list(methods), horizontal=True, key=prefix + "method",
                          format_func=methods.get)
        if method == "entry":
            return _entry(prefix, tr, CSV_HEADER)
        st.caption(tr(
            "Use one row per outcome, all sides from the same book and time. Use team names or Draw for h2h, "
            "Over and Under with the same point for totals, or teams with opposite points for spreads. "
            "Use decimal odds and ISO 8601 times with a time zone. Leave last_update blank if unknown.",
            "Usa una fila por resultado, todos de la misma casa y hora. En h2h usa los equipos o Draw. "
            "En totals usa Over y Under con el mismo valor de point. En spreads usa los equipos con puntos opuestos. "
            "Usa momios decimales y horas ISO 8601 con zona horaria. Deja last_update vacío si desconoces la hora."))
        if method == "paste":
            st.code(CSV_HEADER.strip(), language=None)
            # One extra character makes a clipped oversized paste fail the byte check.
            return st.text_area(tr("CSV including header", "CSV con encabezado"), key=prefix + "text",
                                max_chars=LIMIT + 1, height=120)
    elif source == "odds_json":
        st.caption(tr(
            "Use a v4 JSON array of events with decimal prices. Each event contains bookmakers, markets and "
            "outcomes. Include commence_time and any known last_update with a time zone. Omit credentials.",
            "Usa una lista JSON de eventos v4 con momios decimales. Cada evento incluye bookmakers, markets y "
            "outcomes. Incluye commence_time y cualquier last_update conocido con zona horaria. Omite las credenciales."))
    else:
        st.caption(tr(
            "Original Football-Data.co.uk fixtures or season CSV for private research only. "
            "No redistribution. Exact quote times are unknown. Past games use historical prices.",
            "CSV original de partidos o de temporada de Football-Data.co.uk solo para investigación privada. "
            "No lo redistribuyas. Se desconoce la hora exacta del momio. Los partidos pasados usan momios históricos."))
    extension = "json" if source == "odds_json" else "csv"
    return st.file_uploader(tr("Select file", "Selecciona un archivo") + " · " + extension.upper(),
                            type=extension, max_upload_size=2, key=prefix + source)


def _tables(events, tr):
    markets = {"h2h": tr("Winner", "Resultado"), "spreads": tr("Spread", "Hándicap"),
               "totals": tr("Total", "Total")}
    timings = {"recent": tr("Recent", "Reciente"), "historical": tr("Historical", "Histórico"),
               "undated": tr("Undated", "Sin fecha")}
    labels = {"Draw": tr("Draw", "Empate"), "Over": tr("Over", "Más de"), "Under": tr("Under", "Menos de")}
    best, raw = [], []
    for event in events:
        home, away = event["home_team"], event["away_team"]
        for market in event["markets"]:
            for index, side in enumerate(market["outcomes"]):
                name = side["name"]
                if name not in (home, away):
                    name = labels.get(name, name)
                point = side["point"]
                if point is not None:
                    sign = "+" if market["key"] == "spreads" and point > 0 else ""
                    name += f" {sign}{point}"
                identity = {tr("Event", "Evento"): f"{home} – {away}", tr("Selection", "Selección"): name}
                details = {tr("Market", "Mercado"): markets[market["key"]],
                           tr("Timing", "Vigencia"): timings[market["timing"]],
                           tr("Start", "Inicio"): event["commence_time"],
                           tr("Competition", "Competencia"): event["sport_title"]}
                if len(best) < PREVIEW:
                    best.append({**identity, tr("Best decimal", "Mejor momio"): str(side["best_price"]),
                                 tr("Market ex-margin", "Mercado sin margen"): f'{side["market_probability"]:.2%}',
                                 tr("Book", "Casa"): side["best_book"], tr("Books", "Casas"): market["book_count"],
                                 **details, tr("Observed", "Observado"): side["observed_at"] or "—",
                                 tr("Expires", "Vence"): side["expires_at"] or "—"})
                for book in market["books"]:
                    if len(raw) == PREVIEW:
                        break
                    raw.append({**identity, tr("Decimal odds", "Momio decimal"): str(book["prices"][index]),
                                tr("Book", "Casa"): book["title"], **details,
                                tr("Observed", "Observado"): book["observed_at"] or "—",
                                tr("Expires", "Vence"): book["expires_at"] or "—"})
                if len(best) == len(raw) == PREVIEW:
                    return best, raw
    return best, raw


def _results(report, prefix, tr):
    from .aba_odds import export_csv

    events = report["events"]
    count = sum(len(event["markets"]) for event in events)
    st.markdown(f"**{tr('NO BET', 'NO APOSTAR')}** · {tr('Events', 'Eventos')} {len(events)} · "
                f"{tr('Markets', 'Mercados')} {count} · {tr('As of', 'Corte')} {report['as_of_utc']}")
    if report["exclusions"]:
        reasons = [f"{tr(*REASONS.get(code, ('Other', 'Otro')))} ({n})"
                   for code, n in sorted(report["exclusions"].items())]
        st.caption(tr("Excluded", "Exclusiones") + " · " + " · ".join(reasons))
    if not count:
        st.info(tr("No comparable prices.", "No hay momios comparables."))
        return
    st.caption(tr(
        "Market percentages remove the margin. They are not model forecasts. Recent means less than 15 minutes "
        "old at comparison time and before the start. Expiry is an ABA cutoff, not a price guarantee. "
        "Whole-number lines exclude pushes. A dash means unknown. Up to 300 rows per preview.",
        "Los porcentajes de mercado excluyen el margen. No son pronósticos del modelo. Reciente indica menos de "
        "15 minutos al comparar y antes del inicio. El vencimiento es un límite de ABA y el momio puede cambiar antes. "
        "Las líneas enteras excluyen los reembolsos por empate. Un guion indica un dato desconocido. Hasta 300 filas por vista."))
    tabs = st.tabs([tr("Best reported prices", "Mejores momios reportados"), tr("By book", "Por casa")])
    for tab, rows in zip(tabs, _tables(events, tr), strict=True):
        tab.dataframe(rows, hide_index=True, width="stretch")
    st.caption(tr("Save before changing inputs. The CSV is for research in Market Optimizer only.",
                  "Guarda antes de cambiar los datos. El CSV es solo para investigación en el Optimizador de mercados."))
    data = json.dumps(report, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    digest = hashlib.sha256(data).hexdigest()[:16]
    a, b = st.columns(2)
    for column, extension, payload, mime in [(a, "json", data, "application/json"), (b, "csv", export_csv(report), "text/csv")]:
        with column:
            st.download_button(tr("Download", "Descargar") + " " + extension.upper(), payload,
                               file_name=f"aba_odds_{digest}.{extension}", mime=mime, on_click="ignore",
                               key=prefix + extension + digest)


def render_odds_desk(language: str) -> None:
    es = language.lower().startswith("es")

    def tr(en, mx):
        return mx if es else en

    workspace = normalize_workspace_id(st.session_state.get("aba_test_window_id") or "test_01")
    prefix = PREFIX + workspace + "_"
    with st.expander(tr("ABA Odds · No paid API", "ABA Odds · Sin API de pago")):
        st.caption(tr(
            "Unverified research only. Reported prices, no live feed or recommendations. "
            "Use only data authorized for this purpose. Maximum 2,000,000 bytes.",
            "Solo investigación sin verificar. Momios reportados, sin datos en vivo ni recomendaciones. "
            "Usa solo datos autorizados para este fin. Máximo 2,000,000 bytes."))
        sources = {"quotes_csv": tr("Quotes CSV", "CSV de momios"), "odds_json": tr("Decimal JSON v4", "JSON decimal v4"),
                   "football_data": tr("Soccer fixtures CSV · private research", "CSV de fútbol · investigación privada")}
        source = st.radio(tr("Format", "Formato"), list(sources), format_func=sources.get,
                          horizontal=True, key=prefix + "format")
        supplied = _inputs(source, prefix, tr)
        if not st.button(tr("Compare prices", "Comparar momios"), key=prefix + "compare"):
            return
        if isinstance(supplied, bytes):
            if not supplied:
                st.error(tr("Complete the event and use distinct names for each team and book. Enter all decimal prices above 1.",
                            "Completa el evento y usa nombres distintos para cada equipo y casa. Ingresa todos los momios decimales mayores que 1."))
                return
            data = supplied
        elif isinstance(supplied, str):
            data = supplied.encode()
        else:
            data = supplied.getvalue() if supplied else b""
        if not data.strip() or len(data) > LIMIT:
            st.error(tr("Provide data within the size limit.", "Ingresa datos dentro del límite de tamaño."))
            return
        from .aba_odds import compare_odds

        try:
            report = compare_odds(data, source)
        except ValueError:
            st.error(tr("Check the selected format, required fields, dates and decimal prices.",
                        "Revisa el formato elegido, los campos obligatorios, las fechas y los momios decimales."))
            return
        _results(report, prefix, tr)
