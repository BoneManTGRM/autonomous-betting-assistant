"""Visible, read-only archive of the actual frozen research selections."""
from pathlib import Path
import streamlit as st

from autonomous_betting_agent.sidebar_nav import render_app_sidebar
from autonomous_betting_agent.prediction_report_archive import (
    read_predictions, selected_team, price, observed_mx,
)

st.set_page_config(page_title="Prediction Reports", layout="wide")
LANG = render_app_sidebar("prediction_reports", language_key="prediction_reports_language")
es = LANG == "es"
def tr(en, sp):
    return sp if es else en

st.title(tr("Prediction Reports", "Reportes de pronósticos"))
st.subheader(tr("Original Report Studio magazine", "Revista original de Report Studio"))
st.caption(tr("Two pages per game. Original picks are preserved. Updated analysis is labeled separately.",
              "Dos páginas por partido. Conservamos los pronósticos originales y señalamos el análisis posterior."))
STATIC = Path(__file__).resolve().parents[1] / "static" / "prediction-magazines"
LOCALE_DIR = STATIC / "es" if es else STATIC
LOCALE_URL = "/app/static/prediction-magazines/es/" if es else "/app/static/prediction-magazines/"
def pdf_link(filename, label):
    if (LOCALE_DIR / filename).is_file():
        from html import escape
        st.markdown(f'<a href="{escape(LOCALE_URL+filename)}" target="_blank" rel="noopener" style="display:block;text-decoration:none;text-align:center;background:#275e45;color:white;padding:12px;border-radius:8px;font-weight:600">{escape(label)}</a>',unsafe_allow_html=True)
    else:
        st.caption(tr("Magazine PDF is not yet available on this build.", "El PDF de revista aún no está disponible en esta versión."))
st.caption(tr("Original pregame selections • December 30 – January 3 • Mexico City time",
              "Selecciones originales previas al juego • 30 dic. – 3 ene. • hora CDMX"))
st.info(tr("Research only. Original selections are frozen. No official locks, verified execution prices or wagers.",
           "Solo investigación. Selecciones congeladas. Sin bloqueos oficiales, cuotas ejecutables verificadas ni apuestas."))
try:
    data = read_predictions()
except (ValueError, KeyError, TypeError, OSError):
    st.error(tr("The frozen prediction archive could not be verified.",
                "No se pudo verificar el archivo de pronósticos."))
    st.stop()

league = st.radio(tr("League", "Liga"), ["NHL","NBA","MLB"], horizontal=True, key="prediction_reports_league")
if league == "MLB":
    st.subheader(tr("MLB predictions", "Pronósticos MLB"))
    st.warning(tr("No upcoming MLB games in this frozen study. MLB is in its offseason.",
                  "No hay juegos MLB próximos en este estudio. La MLB está fuera de temporada."))
    st.write(tr("Spring Training begins February 19, 2027. Regular season begins March 24, 2027.",
                "Los entrenamientos comienzan el 19 de febrero de 2027. La temporada regular comienza el 24 de marzo."))
    st.link_button(tr("Official MLB schedule", "Calendario oficial MLB"),"https://www.mlb.com/schedule")
    st.subheader(tr("Five historical MLB reports", "Cinco reportes históricos MLB"))
    st.caption(tr("Historical audit only. These reports do not establish pregame predictions or executable odds.",
                  "Solo auditoría histórica. Estos reportes no prueban pronósticos previos ni cuotas ejecutables."))
    pdf_link("ABA-MLB-Historical-Audit.pdf", tr("Open historical MLB magazine PDF (10 pages)", "Abrir revista histórica MLB (10 páginas)"))
    from autonomous_betting_agent.frozen_prediction_magazine import MLB_HISTORICAL_AUDIT
    i = st.selectbox(tr("Open individual historical report", "Abrir reporte histórico individual"),
                     range(1, 6), format_func=lambda x: f"{MLB_HISTORICAL_AUDIT[x-1][0]} @ {MLB_HISTORICAL_AUDIT[x-1][1]}")
    historic_stem = f"ABA-MLB-Historical-{i}"
    pdf_link(historic_stem + ".pdf", tr("Open historical game PDF", "Abrir PDF del partido histórico"))
    for idx, jpg in enumerate(sorted(LOCALE_DIR.glob(historic_stem + "-*.jpg")), 1):
        st.image(str(jpg), caption=tr(f"Magazine page {idx}", f"Página {idx} de la revista"), width="stretch")
    st.page_link("pages/report_studio.py",label=tr("Open Report Studio for saved historical rows","Abrir Report Studio para registros históricos"))
    st.page_link("pages/ticket_lab.py",label=tr("Open MLB research and ticket lab","Abrir investigación MLB y laboratorio"))
    st.stop()

games = tuple(g for g in data if g["league"] == league)
st.subheader(f"{league} · {len(games)} "+tr("frozen predictions","pronósticos congelados"))
st.caption(tr("NBA experimental form adaptation; evaluated separately." if league=="NBA" else "NHL deployed form engine.",
              "Adaptación experimental NBA; evaluación por separado." if league=="NBA" else "Motor de forma NHL."))
days = sorted({g["day"] for g in games})
day = st.selectbox(tr("Game date","Fecha de juego"),days,key=f"prediction_reports_day_{league}")
slate = tuple(g for g in games if g["day"] == day)
pdf_link(f"ABA-{league}-Magazine.pdf", tr("Open all league magazine reports (PDF)", "Abrir todas las revistas de la liga (PDF)"))
pdf_link(f"ABA-{league}-{day}-Magazine.pdf", tr("Open this date's magazine reports (PDF)", "Abrir revistas de esta fecha (PDF)"))

def title(g):
    return f"{g['time']} · {g['away']['name']} @ {g['home']['name']}"
by_id = {g["id"]:g for g in slate}
choice=st.selectbox(tr("Open individual prediction report","Abrir un reporte individual"),list(by_id),format_func=lambda key:title(by_id[key]),key=f"pr_game_{league}_{day}")
g=by_id[choice]
stem = f"ABA-{league}-{g['id']}"
pdf_link(stem + ".pdf", tr("Open this game's original magazine PDF", "Abrir la revista original del partido (PDF)"))
from autonomous_betting_agent.report_evidence import lookup, refresh, mx, reference, endpoints, status_label, archive
evidence = lookup(g)
if evidence:
    st.subheader(tr("Pregame evidence", "Datos previos al partido"))
    st.metric(tr("Predicted winner","Ganador pronosticado"),selected_team(g)["name"])
    st.caption(tr("Original selection", "Pronóstico original") + f" · {mx(g['observed'])} CDMX")
    later_key = "updated_evidence_"+stem
    if st.button(tr("Refresh ESPN odds and player status", "Actualizar momios y jugadores de ESPN"), key="check_"+stem):
        with st.spinner(tr("Checking both public feeds…","Consultando ambas fuentes públicas…")):
            latest = refresh(g)
        if latest and latest.get("event") == evidence["event"]:
            st.session_state[later_key] = latest
        else:
            st.warning(tr("No matching pregame data returned. Keeping the previous snapshot.",
                          "No hay datos previos que coincidan. Se conserva la consulta anterior."))
    updated = st.session_state.get(later_key)
    obs = updated or evidence
    st.caption(tr("ESPN follow-up", "Consulta posterior de ESPN")+f" · {mx(obs['at'])} CDMX · ID {obs['event']}")
    if obs["market"]:
        q=obs["market"]
        st.write(f"{q['book']} · {g['away']['code']} {q['away']} / {g['home']['code']} {q['home']} · "+tr("unverified snapshot","momios sin verificar"))
    else:
        st.caption(tr("No matching two-sided moneyline. No price was inferred.","No hay momios coincidentes para ambos equipos. No se estimó el precio."))
    stats = reference(g,evidence)
    st.metric(tr("Experimental win estimate","Probabilidad experimental de victoria"),f"{evidence['estimate']:.1%}")
    if stats:
        st.write(tr("Original snapshot · hypothetical EV", "Momio original · VE hipotético")+f" {stats['ev']:+.1%}   /   "+tr("stressed EV","VE con estrés")+f" {stats['stressed']:+.1%}")
    details=archive()["models"][league]
    st.caption(tr("Added after the pick. Form and home advantage only. Historical validation", "Estimación posterior basada en forma y localía. Validación histórica")+f" · {details['validation']} · {details['accuracy']:.1%} · Brier {details['brier']:.3f}")
    with st.expander(tr("Player availability and sources","Disponibilidad de jugadores y fuentes")):
        st.caption(tr("ESPN team reports. Starters unconfirmed.","Reportes de equipos de ESPN. Titulares sin confirmar.")+f" · {mx(obs['injury_at'])} CDMX")
        for side in ("away","home"):
            st.write(g[side]["name"])
            records=obs["players"].get(side,[])
            if not records:
                st.caption(tr("No status returned. Availability unknown.","Sin reporte. Disponibilidad desconocida."))
            for name,status,stamp in records:
                st.text(f"{mx(stamp)} · {name} · {status_label(status,es)}")
        board_url,inj_url=endpoints(g)
        st.link_button(tr("ESPN event feed","Partidos de ESPN"),board_url)
        st.link_button(tr("ESPN injury feed","Lesiones de ESPN"),inj_url)
    if updated:
        from autonomous_betting_agent.frozen_prediction_magazine import render_magazine_predictions
        st.download_button(tr("Download updated two-page PDF", "Descargar PDF actualizado de dos páginas"),
                          render_magazine_predictions((g,),LANG,observation=updated),
                          file_name=stem+"-"+LANG+"-update.pdf",mime="application/pdf")
        st.caption(tr("This download includes the new check. The original book below stays unchanged.",
                      "Esta descarga incluye la nueva consulta. La revista original se conserva abajo."))
else:
    st.metric(tr("Predicted winner","Ganador pronosticado"),selected_team(g)["name"])
page_paths = sorted(LOCALE_DIR.glob(stem + "-*.jpg"))
if page_paths:
    st.caption(tr("Read the original Report Studio pages here. Tap an image to enlarge it.",
                  "Lee aquí las páginas originales. Pulsa una imagen para ampliarla."))
    for i, jpg in enumerate(page_paths, 1):
        st.image(str(jpg), caption=tr(f"Magazine page {i}", f"Página {i} de la revista"), width="stretch")
else:
    from autonomous_betting_agent.frozen_prediction_magazine import magazine_pages
    from io import BytesIO
    @st.cache_data(max_entries=16, show_spinner=False)
    def fallback_images(game, language):
        result = []
        for page in magazine_pages(game, language):
            out = BytesIO()
            page.save(out, format="PNG")
            result.append(out.getvalue())
            page.close()
        return result
    for img in fallback_images(g, LANG):
        st.image(img, width="stretch")

with st.container(border=True):
    st.markdown("#### "+title(g))
    st.caption(tr("Frozen","Congelado")+f" {observed_mx(g)} CDMX")
    st.metric(tr("Form gap (points)","Brecha de forma (puntos)"),f"{g['gap']*100:.1f}")
    a,h=g["away"],g["home"]
    st.table([{tr("Team","Equipo"):t["name"], tr("Season","Temporada"):t["season"],
        tr("Road / home","Visita / local"):t["venue"],tr("Recent","Reciente"):t["recent"],
        tr("Form / 100","Forma / 100"):round(t["index"]*100,1)} for t in (a,h)])
    st.write(tr("Season 50%, venue 30%, recent games 20%. The score is not a calibrated win probability.",
                 "Temporada 50%, sede 30%, últimos juegos 20%. No es una probabilidad calibrada."))
    if g["market"]:
        m=g["market"]
        st.caption(f"{m['book']} • {a['code']} {m['away']} / {h['code']} {m['home']} • "+tr("unverified snapshot","cuota sin verificar"))
    else:
        st.caption(tr("Price pending at the original pregame capture.","Cuota pendiente al capturar el pronóstico."))
    st.link_button(tr("Game source","Fuente del juego"),g["source"])


with st.expander(tr("API evidence and live source recheck", "Evidencia de API y nueva consulta")):
    st.caption(tr("The table describes the original capture. The source recheck is separate from the later ESPN update.",
                  "La tabla describe el registro original. Esta consulta es independiente de la actualización de ESPN."))
    st.table([
        {tr("Evidence", "Evidencia"): tr("Provider event identity", "Identidad del evento"), tr("At capture", "Al registro"): tr("Source link saved; live match not attested", "Enlace guardado; coincidencia no acreditada")},
        {tr("Evidence", "Evidencia"): tr("Bookmaker price", "Momio de la casa"), tr("At capture", "Al registro"): tr("Unverified snapshot", "Momio sin verificar") if price(g) else tr("Unavailable", "Sin dato")},
        {tr("Evidence", "Evidencia"): tr("Player injuries / lineups", "Lesiones / alineaciones"), tr("At capture", "Al registro"): tr("No source record", "Sin registro de fuente")},
        {tr("Evidence", "Evidencia"): tr("Calibrated probability / model EV", "Probabilidad calibrada / VE"), tr("At capture", "Al registro"): tr("Not established by the form model", "No establecido por el modelo de forma")},
        {tr("Evidence", "Evidencia"): tr("Five-minute execution / joint quote", "Ejecución a cinco minutos / momio combinado"), tr("At capture", "Al registro"): tr("Not verified", "Sin verificar")},
    ])
    from autonomous_betting_agent.prediction_source_check import recheck_selected_game, public_endpoint
    st.link_button(tr("Open source API", "Abrir API de origen"), public_endpoint(g))
    result_key = f"prediction_source_recheck_{league}_{g['id']}"
    if st.button(tr("Check this game now (free public source)", "Consultar partido ahora (fuente pública gratuita)"), key="recheck_"+result_key):
        with st.spinner(tr("Checking the game identity…", "Consultando identidad del partido…")):
            st.session_state[result_key] = recheck_selected_game(g)
    result = st.session_state.get(result_key)
    if result:
        labels = {
            "MATCHED": tr("Event identity and schedule matched", "Identidad y horario coinciden"),
            "SCHEDULE_CHANGED_OR_UNKNOWN": tr("Identity matched; schedule changed or unavailable", "Identidad coincide; horario cambiado o sin dato"),
            "IDENTITY_MISMATCH": tr("Source identity mismatch — rejected", "Identidad no coincide — rechazada"),
            "UNAVAILABLE": tr("Source unavailable — no verification", "Fuente no disponible — sin verificación"),
        }
        st.write(labels[result["status"]])
        st.caption(tr("Checked (UTC)", "Consultado (UTC)") + ": " + result["checked_at"])
        if result["injuries"]:
            st.caption(tr("Player statuses returned by ESPN now; not evidence at original capture.", "Estados de jugadores devueltos por ESPN ahora; no acreditan el registro original."))
            for injury in result["injuries"]:
                status = injury["status"]
                if es:
                    status = {"Out":"Baja", "Day-To-Day":"Día a día", "Questionable":"En duda", "Doubtful":"Poco probable", "Probable":"Probable", "Suspension":"Suspensión"}.get(status, status)
                st.write(f"{injury['team']} · {injury['player']} · {status} {injury['reported_date']}")
        else:
            st.caption(tr("No injury evidence returned; this does not establish a healthy lineup.", "No se devolvió evidencia de lesiones; no confirma una alineación sana."))
        st.warning(tr("This check does not verify sportsbook odds, calibrated probabilities, or execution.", "Esta consulta no verifica momios de la casa, probabilidades calibradas ni ejecución."))



with st.expander(tr("All predictions for this date","Todos los pronósticos de esta fecha")):
    for g in slate:
        p=price(g)
        st.markdown(f"**{title(g)}**")
        st.caption(tr("Predicted winner","Ganador pronosticado")+f" · {selected_team(g)['name']} · "+(p if p else tr("Price pending","Cuota pendiente")))
