"""Frozen, public-source research predictions. Read-only; no lock or grade writes."""
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

MX = ZoneInfo("America/Mexico_City")
FILE = Path(__file__).resolve().parent.parent / "assets/prediction_reports/frozen_20261229.json"


def timestamp(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Missing timezone")
    return result


def read_predictions(path=FILE):
    archive = json.loads(Path(path).read_text(encoding="utf-8"))
    if archive["schema"] != 1:
        raise ValueError("Unsupported prediction archive")
    seen = set()
    for g in archive["games"]:
        a, h = g["away"], g["home"]
        key = (g["league"], g["id"])
        if (key in seen or g["league"] not in ("NHL", "NBA")
                or not str(g["id"]).isdigit() or timestamp(g["observed"]) >= timestamp(g["start"])
                or timestamp(g["start"]).astimezone(MX).strftime("%Y-%m-%d %H:%M") != g["day"]+" "+g["time"]
                or a["code"] == h["code"] or not all(0 <= t["index"] <= 1 for t in (a,h))
                or a["index"] == h["index"] or g["leader"] != max((a,h),key=lambda t:t["index"])["code"]
                or abs(g["gap"]-abs(a["index"]-h["index"]))>1e-9):
            raise ValueError("Invalid frozen prediction")
        if g["market"] is not None:
            m = g["market"]
            if not m["book"] or not all(re.fullmatch(r"[+-][0-9]{3,5}", m[side]) and abs(int(m[side]))>=100
                                        for side in ("away","home")):
                raise ValueError("Invalid snapshot price")
        seen.add(key)
    return tuple(archive["games"])


def selected_team(g):
    return g["away"] if g["leader"] == g["away"]["code"] else g["home"]


def price(g):
    m = g["market"]
    return m["away" if g["leader"] == g["away"]["code"] else "home"] if m else None


def observed_mx(g):
    return timestamp(g["observed"]).astimezone(MX).strftime("%Y-%m-%d %H:%M")


def render_predictions(games, language="en"):
    """Render each frozen prediction as an individual, mobile-size PDF page."""
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.colors import HexColor
    es = language == "es"
    tr = lambda en, sp: sp if es else en
    data = tuple(games)
    if not data:
        raise ValueError("No predictions to export")
    buf = BytesIO()
    c = Canvas(buf, pagesize=(480,720))
    c.setTitle("ABA Signal Pro | Prediction reports")
    ink, teal, white, muted, pale = "#14352e", "#075a48", "#ffffff", "#536861", "#eef4f1"
    def rect(y, height, color):
        c.setFillColor(HexColor(color))
        c.rect(0,720-y-height,480,height,stroke=0,fill=1)
    def txt(y, content, x=24, size=12, bold=False, color=ink, right=False):
        c.setFillColor(HexColor(color))
        c.setFont("Helvetica-Bold" if bold else "Helvetica",size)
        (c.drawRightString if right else c.drawString)(x,720-y,str(content))
    for i,g in enumerate(data,1):
        a,h=g["away"],g["home"]
        winner=selected_team(g)
        rect(0,101,ink)
        txt(26,"ABA SIGNAL PRO  /  "+g["league"],size=12,bold=True,color="#b9efd9")
        txt(26,f"{i}/{len(data)}",456,11,color=white,right=True)
        txt(59,tr("Prediction report","Reporte de pronóstico"),size=22,bold=True,color=white)
        txt(84,g["day"]+"  ·  "+g["time"]+" CDMX",size=12,color=white)
        txt(133,a["name"]+"  @  "+h["name"],size=14,bold=True)
        txt(155,g["venue"],color=muted)
        rect(173,111,pale)
        txt(198,tr("PREDICTED WINNER","GANADOR PRONOSTICADO"),size=11,bold=True,color=teal)
        txt(229,winner["name"],size=24,bold=True)
        txt(254,tr("Form gap","Brecha de forma")+f"  {g['gap']*100:.1f} "+tr("points","puntos"),size=12)
        txt(273,tr("Research selection · no official lock","Selección de investigación · sin bloqueo oficial"),size=10,color=muted)
        for irow,(label,k) in enumerate([(tr("Team","Equipo"),"code"),(tr("Season","Temporada"),"season"),
            (tr("Road / home","Visita / local"),"venue"),(tr("Recent games","Juegos recientes"),"recent"),
            (tr("Form index / 100","Índice de forma / 100"),"index")]):
            y=313+irow*29
            if irow%2==0:rect(y-18,27,pale)
            txt(y,label,bold=irow==0)
            for x,t in [(330,a),(456,h)]:
                value=f"{t[k]*100:.1f}" if k=="index" else t[k]
                txt(y,value,x,13,True,teal if k=="index" else ink,True)
        txt(471,tr("Original market snapshot","Cuota de mercado original"),size=14,bold=True)
        if g["market"]:
            m=g["market"]
            txt(494,f"{m['book']}  ·  {a['code']} {m['away']}  /  {h['code']} {m['home']}",size=12)
        else:
            txt(494,tr("No pregame price at capture","Sin cuota al capturar el pronóstico"),color=muted)
        txt(516,tr("Prices unverified. No executable quote or stake.","Cuotas sin verificar. Sin precio ejecutable ni monto."),size=10,color=muted)
        txt(549,tr("Why the model chose this team","Por qué el modelo eligió este equipo"),size=14,bold=True)
        txt(573,tr("Season 50% · venue 30% · recent games 20%","Temporada 50% · sede 30% · últimos juegos 20%"),size=11)
        txt(593,tr("Form is not a calibrated probability.","El índice no es una probabilidad calibrada."),size=11,color=muted)
        txt(616,tr("Open game source","Abrir fuente del juego"),bold=True,color=teal)
        c.linkURL(g["source"],(24,95,210,119))
        rect(639,81,pale)
        txt(659,tr("Frozen","Congelado")+" "+observed_mx(g)+" CDMX",size=10)
        txt(677,tr("NBA experimental adaptation" if g["league"]=="NBA" else "NHL deployed form engine",
                   "Adaptación experimental NBA" if g["league"]=="NBA" else "Motor de forma NHL"),size=10)
        txt(697,tr("Research only · no guaranteed returns or verified stake","Solo investigación · sin ganancias garantizadas"),size=10,color=muted)
        c.showPage()
    c.save()
    return buf.getvalue()
