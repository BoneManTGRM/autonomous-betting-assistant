"""Visible, read-only archive of the actual frozen research selections."""
import streamlit as st

from autonomous_betting_agent.sidebar_nav import render_app_sidebar
from autonomous_betting_agent.prediction_report_archive import (
    read_predictions, selected_team, price, observed_mx, render_predictions,
)

st.set_page_config(page_title="Prediction Reports", layout="wide")
LANG = render_app_sidebar("prediction_reports", language_key="prediction_reports_language")
es = LANG == "es"
def tr(en, sp):
    return sp if es else en

st.title(tr("Prediction Reports", "Reportes de pronósticos"))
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
@st.cache_data(max_entries=32,show_spinner=False)
def pdf(rows,language):
    return render_predictions(rows,language)
st.download_button(tr("Download all league prediction reports (PDF)","Descargar todos los reportes de la liga (PDF)"),pdf(games,LANG),
                   f"ABA-{league}-Prediction-Reports.pdf","application/pdf",key=f"pr_all_{league}",use_container_width=True,on_click="ignore")
st.download_button(tr("Download this date's predictions (PDF)","Descargar pronósticos de esta fecha (PDF)"),pdf(slate,LANG),
                   f"ABA-{league}-{day}-Prediction-Reports.pdf","application/pdf",key=f"pr_day_{league}",use_container_width=True,on_click="ignore")

def title(g):
    return f"{g['time']} · {g['away']['name']} @ {g['home']['name']}"
by_id = {g["id"]:g for g in slate}
choice=st.selectbox(tr("Open individual prediction report","Abrir un reporte individual"),list(by_id),format_func=lambda key:title(by_id[key]),key=f"pr_game_{league}_{day}")
g=by_id[choice]
with st.container(border=True):
    st.markdown("#### "+title(g))
    st.metric(tr("Predicted winner","Ganador pronosticado"),selected_team(g)["name"])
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
    st.download_button(tr("Download this prediction report (PDF)","Descargar este reporte de pronóstico (PDF)"),pdf((g,),LANG),
                       f"ABA-{league}-{g['id']}.pdf","application/pdf",key=f"pr_one_{g['id']}",use_container_width=True,on_click="ignore")

with st.expander(tr("All predictions for this date","Todos los pronósticos de esta fecha")):
    for g in slate:
        p=price(g)
        st.markdown(f"**{title(g)}**")
        st.caption(tr("Predicted winner","Ganador pronosticado")+f" · {selected_team(g)['name']} · "+(p if p else tr("Price pending","Cuota pendiente")))
