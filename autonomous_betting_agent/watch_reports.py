"""Mobile watch reports shared by the PDF and the Pro Predictor panel."""
from datetime import datetime, timezone, timedelta
from io import BytesIO

import requests
import streamlit as st

from .watch_feed import NY, MX, NHL, ESPN, fetch, stamp


def favorite(g):
    m = g["market"]
    if not m or m["away_share"] == .5:
        return None
    return g["away" if m["away_share"] > .5 else "home"]["code"]


def note(g):
    fav = favorite(g)
    if not fav:
        return "No clear market favorite"
    if not g["gap"]:
        return "Form tied"
    return ("Split" if fav != g["leader"] else "Aligned") + " / market " + fav


def portable(slate):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.colors import HexColor
    buf = BytesIO()
    c = Canvas(buf, pagesize=(480,720))
    c.setTitle("ABA Signal Pro | NHL watch reports")
    ink, teal, gray, white, rust = "#112F41", "#006656", "#435867", "#ffffff", "#a3401b"
    games = slate["games"]
    observed = stamp(slate["observed"]).astimezone(MX).strftime("%b %d, %Y at %H:%M")
    def box(y,h,color):
        c.setFillColor(HexColor(color))
        c.rect(0,720-y-h,480,h,fill=1,stroke=0)
    def text(y,msg,x=24,size=12,color=ink,bold=False,right=False):
        c.setFillColor(HexColor(color))
        c.setFont("Helvetica-Bold" if bold else "Helvetica",size)
        (c.drawRightString if right else c.drawString)(x,720-y,str(msg))
    def heading(n,title):
        box(0,106,ink)
        text(28,"ABA SIGNAL PRO   /   NHL",size=12,color="#a0ead1",bold=True)
        text(28,slate["day"],456,12,white,True,True)
        text(66,title,size=22,color=white,bold=True)
        text(91,"Mexico City time   /   Watch only   /   No wagers",size=11,color=white)
        box(639,81,"#eaf2f3")
        text(659,f"Snapshot {observed} MX   |   Records through {games[0]['cutoff']}",size=10)
        text(679,"NHL schedule    /    NHL standings    /    ESPN scoreboard",size=11,color=teal,bold=True)
        for x,w,url in [(24,85,NHL+"schedule/"+slate["day"]),(109,100,NHL+"standings/"+games[0]["cutoff"]),
                        (209,145,ESPN+slate["day"].replace("-",""))]:
            c.linkURL(url,(x,36,x+w,54),relative=0)
        text(702,"No verified price, goalie confirmation or calibrated win probability.",size=10,color=gray)
        text(702,str(n),456,10,gray,True,True)
    for offset in range(0,len(games),13):
        heading(c.getPageNumber(), "Games to watch")
        for x,name in [(24,"RANK"),(69,"TIME"),(122,"AWAY @ HOME"),(240,"FORM"),(299,"MARKET VIEW")]:
            text(132,name,x,10,gray,True)
        for i,g in enumerate(games[offset:offset+13],offset+1):
            y=158+(i-offset-1)*29
            if i%2: box(y-17,27,"#f2f6f6")
            text(y,str(i).zfill(2),size=11,bold=True)
            text(y,g["mexico"][-5:],69)
            text(y,g["away"]["code"]+" @ "+g["home"]["code"],122,bold=True)
            text(y,g["leader"],240,12,teal,True)
            text(y,note(g),299,11,rust if note(g).startswith("Split") else gray)
            c.linkRect("",str(g["id"]),(20,715-y,459,739-y),thickness=0)
        text(545,"How to read this list",size=15,bold=True)
        for j,line in enumerate(["Tap a game for its report. Rank uses the absolute gap in form scores.",
             "Form weights points earned as a share of possible points across the season",
             "(50%), road or home games (30%) and recent games (20%). A split means",
             "the market favors the other team. Neither signal guarantees a result."]):
            text(568+17*j,line,size=11)
        c.showPage()
    for g in games:
        a,h=g["away"],g["home"]
        c.bookmarkPage(str(g["id"]))
        heading(c.getPageNumber(),f"{a['code']} at {h['code']}   /   {g['mexico'][-5:]}")
        text(137,a["name"]+" at "+h["name"],size=15,bold=True)
        text(158,g["venue"],color=gray)
        for j,(name,k) in enumerate([("Team","code"),("Season W-L-OTL","season"),
                 ("Road / home W-L-OTL","venue"),("Recent W-L-OTL","recent"),
                 ("Season goal differential","gd"),("Form index / 100","index")]):
            y=195+j*30
            if j%2==0: box(y-18,28,"#f1f5f6")
            text(y,name,bold=j==0)
            for x,t in [(329,a),(456,h)]:
                value=f"{100*t[k]:.1f}" if k=="index" else str(t[k])
                text(y,value,x,13,teal if k=="index" else ink,True,True)
        text(383,f"Form leader   {g['leader']}   /   {abs(g['gap'])*100:.1f} points",size=16,bold=True)
        text(408,note(g),size=14,color=rust if note(g).startswith("Split") else teal,bold=True)
        m=g["market"]
        if m:
            text(436,f"{m['book']} via ESPN   /   Unverified moneyline snapshot",size=12)
            text(460,f"{a['code']} {m['away']}      {h['code']} {m['home']}      Total {m['total'] or 'N/A'}",size=14,bold=True)
        else:
            text(436,"No matching market snapshot. Check the league schedule.",size=12)
        text(504,"What to watch",size=16,bold=True)
        diff=a["form"]-h["form"]
        recent=a if diff>0 else h
        text(530,(f"{recent['code']} leads recent points share by {abs(diff)*100:.1f} percentage points."
                  if diff else "Recent points shares are even."))
        text(552,f"{a['code']} took {a['local']:.1%} of possible road points. {h['code']} took {h['local']:.1%} at home.")
        text(576,"Check the starting goalies and any late scratches before puck drop.",size=11,color=gray)
        text(611,"Open NHL Gamecenter",color=teal,bold=True)
        c.linkURL("https://www.nhl.com"+(g.get("path") or "/gamecenter/"+str(g["id"])),(24,103,200,127))
        c.showPage()
    c.save()
    return buf.getvalue()


@st.cache_data(ttl=180, max_entries=10, show_spinner=False)
def snapshot(day):
    return fetch(day)


@st.fragment
def watch_panel(lang):
    es=lang=="es"
    tr=lambda en,mx: mx if es else en
    today=datetime.now(NY).date()
    with st.expander(tr("NHL watch reports","Informes de seguimiento NHL")):
        st.caption(tr("Public NHL and ESPN feeds. No API key needed. Watch only.",
                      "Datos públicos de NHL y ESPN. Sin clave. Solo seguimiento."))
        day=st.selectbox(tr("Game date (Eastern)","Fecha del juego (Este)"),
                         [today+timedelta(days=i) for i in range(7)],index=1,key="aba_watch_day")
        if st.button(tr("Load watch reports","Cargar informes"),key="aba_watch_run"):
            st.session_state.pop("aba_watch_snapshot",None)
            try:
                st.session_state.aba_watch_snapshot=snapshot(day)
            except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
                st.warning(tr("Schedule unavailable. Retry later.","Calendario no disponible. Intenta después."))
                return
        data=st.session_state.get("aba_watch_snapshot")
        if not data or data["day"]!=str(day):
            return
        now=datetime.now(timezone.utc)
        if now-stamp(data["observed"])>timedelta(minutes=5):
            st.info(tr("Reload to refresh expired results.","Recarga los resultados vencidos."))
            return
        games=[g for g in data["games"] if stamp(g["start"])>now]
        if not games:
            st.info(tr("No upcoming games with complete records.","Sin juegos futuros con datos completos."))
            return
        st.caption(tr("Mexico City time. Form index uses season, venue and recent points share (50/30/20). Unverified odds.",
                      "Hora de CDMX. Índice de forma por puntos de temporada, sede y juegos recientes (50/30/20). Cuotas sin verificar."))
        st.download_button(tr("Download English reports","Descargar informes en inglés"),
                           portable(dict(data,games=games)),f"ABA-NHL-{day}.pdf","application/pdf",
                           key="aba_watch_pdf",on_click="ignore")
        for g in games:
            a,h=g["away"],g["home"]
            st.markdown(f"**{g['mexico'][-5:]} · {a['name']} @ {h['name']}**")
            st.text(f"{a['code']} {a['index']*100:.1f}   /   {h['code']} {h['index']*100:.1f}")
            m=g["market"]
            if m:
                st.caption(f"{m['book']} · {a['code']} {m['away']} / {h['code']} {m['home']}")
            else:
                st.caption(tr("Market unavailable","Mercado no disponible"))

