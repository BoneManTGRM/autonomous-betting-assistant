"""Two-page Report Studio layout for the research archive only."""
from PIL import ImageDraw
from .report_evidence import archive, reference, mx, status_label, decimal
from .prediction_report_archive import price


def enrich_pages(book, pages, game, e, language):
    if not e or len(pages)!=2:
        return pages
    es=language=="es"
    def tr(a,b):
        return b if es else a
    red,blue,black,paper,cream=book.RED,book.BLUE,book.BLACK,book.PAPER,book.CREAM
    gold=(250,192,48)
    ink=(24,28,35)
    draw=ImageDraw.Draw(pages[0])
    def line(x,y,w,s,size=19,color=ink,bold=False):
        font=book._fit(s,w,size,11,bold)
        if draw.textlength(s,font=font)>w+2:
            raise ValueError("Magazine line exceeds width: "+s)
        draw.text((x,y),s,fill=color,font=font)
    def panel(x,y,w,h,title,accent):
        draw.rounded_rectangle((x,y,x+w,y+h),radius=12,fill=cream,outline=black,width=3)
        draw.rounded_rectangle((x,y,x+w,y+45),radius=10,fill=accent)
        line(x+15,y+7,w-30,title,24,cream,True)
    model=archive()["models"][game["league"]]
    p=e["estimate"]
    m=reference(game,e)
    a,h=game["away"],game["home"]
    pick=game["leader"]
    saved=price(game)
    fmt=lambda v:f"{v:+.1%}"
    # Precisely bounded replacements for archive-only fields in the legacy template.
    draw.rectangle((1062,99,1079,454),fill=paper)
    draw.rectangle((620,104,1061,454),fill=blue)
    line(646,122,386,tr("FORM COMPARISON","COMPARATIVA DE FORMA"),25,cream,True)
    for j,t in enumerate((a,h)):
        y=183+95*j
        line(646,y,135,t["code"],25,cream,True)
        line(929,y,100,f"{100*t['index']:.1f}",25,cream,True)
        draw.rounded_rectangle((646,y+40,1031,y+58),8,fill=(9,41,72))
        draw.rounded_rectangle((646,y+40,646+round(t['index']*385),y+58),8,fill=gold if pick==t["code"] else cream)
    line(646,379,385,tr("Index out of 100 · not a probability","Índice sobre 100 · no es probabilidad"),18,cream)
    line(646,412,385,f"{game['day']}   {game['time']}   CDMX",21,cream,True)
    draw.rectangle((30,382,612,454),fill=paper)
    line(36,390,558,tr("Original pick with a later research update","Pronóstico original con actualización posterior"),19,ink,True)
    line(36,420,558,tr("Unverified prices · no stake","Momios sin verificar · sin apuesta"),18,ink)
    draw.rectangle((344,462,1056,555),fill=black)
    stats=[(tr("ORIGINAL","ORIGINAL"),saved or "—"),(tr("EST. WIN","PROB. EST."),f"{p:.1%}"),
           (tr("EDGE","VENTAJA"),f"{100*m['edge']:+.1f} pp" if m else "—"),
           (tr("EST. EV","VE EST."),fmt(m["ev"]) if m else "—"),
           (tr("STRESS EV","VE ESTRÉS"),fmt(m["stressed"]) if m else "—"),
           (tr("STAKE","APUESTA"),tr("NONE","NINGUNA"))]
    for j,(label,value) in enumerate(stats):
        x=346+118*j
        draw.line((x,465,x,551),fill=(130,130,130),width=1)
        line(x+7,474,105,label,16,cream,True)
        line(x+7,509,105,value,24,gold,True)
    panel(20,585,320,300,tr("WHY THIS PICK","MOTIVO DEL PRONÓSTICO"),red)
    for j,s in enumerate([tr("Season record","Temporada")+"   50%",tr("Home / away","Local / visita")+"   30%",
                          tr("Last 10 games","Últimos 10 partidos")+"   20%",
                          tr("Form lead","Ventaja en forma")+f"   {100*game['gap']:.1f} pts",
                          tr("Original model ranked form.","El modelo ordenó por forma."),
                          tr("Win estimate added later.","La probabilidad se añadió después.")]):
        line(37,649+j*37,286,s,19,blue if j<4 else ink,j<4)
    panel(20,905,320,226,tr("SOURCE RECORD","REGISTRO DE FUENTES"),blue)
    for j,s in enumerate([tr("Original pick · CDMX","Pronóstico · CDMX")+"  "+mx(game["observed"]),
                          tr("ESPN check · CDMX","Consulta ESPN · CDMX")+"  "+mx(e["at"]),
                          "ESPN ID   "+str(e["event"]),
                          tr("Original odds","Momio original")+"   "+(game["market"]["book"]+" "+saved if saved else tr("Unavailable","Sin dato")),
                          tr("Execution unverified","Ejecución sin verificar")]):
        line(35,961+31*j,290,s,17,ink,j==3)
    panel(352,954,708,206,tr("PLAYER STATUS  /  ESPN","ESTADO DE JUGADORES  /  ESPN"),blue)
    for j,s in enumerate(("away","home")):
        x=366+351*j
        statuses=e["players"].get(s,[])
        line(x,1009,322,game[s]["code"]+f"   ·   {len(statuses)} "+tr("listed","en lista"),19,blue,True)
        for i,r in enumerate(statuses[:3]):
            line(x,1040+27*i,325,r[0]+" · "+status_label(r[1],es),17)
        if not statuses:
            line(x,1041,322,tr("No record returned","Sin registro de la fuente"),17)
        if len(statuses)>3:
            line(x,1121,321,tr("More on page 2","Más en la página 2"),16,red,True)
    panel(20,1178,320,176,tr("RISK REVIEW","RIESGO"),red)
    for j,s in enumerate([tr("Experimental estimate","Estimación experimental"),
                          tr("No verified execution","Sin ejecución verificada"),
                          tr("No confirmed lineups","Alineaciones sin confirmar")]):
        line(37,1239+33*j,284,s,18)
    panel(352,1178,708,176,tr("GAME NOTES","NOTAS DEL PARTIDO"),blue)
    for j,s in enumerate([game["venue"]+"   ·   "+game["day"]+"   "+game["time"]+" CDMX",
            tr("Season scoring differential","Diferencial de temporada")+f"    {a['code']} {a['gd']:+.0f}    /    {h['code']} {h['gd']:+.0f}",
            tr("Dashes indicate insufficient price data.","Los guiones indican que faltan momios.")]):
        line(370,1239+33*j,670,s,19)
    draw=ImageDraw.Draw(pages[1])
    draw.rectangle((32,91,1050,1535),fill=paper)
    line(46,103,980,f"{a['name']}  /  {h['name']}".upper(),34,red,True)
    line(46,161,980,tr("ORIGINAL FORECAST","PRONÓSTICO ORIGINAL")+f"   ·   {pick}      /      "+tr("RESEARCH ONLY","SOLO INVESTIGACIÓN"),28,blue,True)
    draw.rounded_rectangle((42,220,1040,280),10,fill=gold)
    line(59,236,960,tr("Later evidence is separate from the frozen selection. Times shown in Mexico City.",
                        "Evidencia posterior al pronóstico original. Horarios de la Ciudad de México."),21,black,True)
    panel(42,299,998,362,tr("PLAYER AVAILABILITY  /  TEAM REPORTS","DISPONIBILIDAD  /  REPORTES DE EQUIPO"),blue)
    for j,s in enumerate(("away","home")):
        x=60+498*j
        line(x,356,465,game[s]["name"],22,red,True)
        rows=e["players"].get(s,[])
        if not rows:
            line(x,392,460,tr("No report returned. Availability unknown.","Sin reporte. Disponibilidad desconocida."),17)
        for i,r in enumerate(rows[:9]):
            line(x,392+i*25,458,mx(r[2])[:5]+"   "+r[0]+"   ·   "+status_label(r[1],es),18)
    if any(len(v)>9 for v in e["players"].values()):
        line(60,623,962,"ESPN   "+mx(e["injury_at"])+" CDMX   ·   "+tr("Latest nine per team. See the app for all records.","Últimos nueve por equipo. Consulta la lista completa en la app."),17,blue,True)
    else:
        line(60,623,962,"ESPN   "+mx(e["injury_at"])+" CDMX   ·   "+tr("Team listings do not confirm starters.","Las listas de equipos no confirman titulares."),17,blue,True)
    panel(42,679,998,265,tr("MONEYLINE  /  ORIGINAL AND FOLLOW-UP","MOMIOS  /  REGISTRO ORIGINAL Y CONSULTA"),red)
    def pair(q):
        return (q["book"]+"    "+a["code"]+" "+q["away"]+"    /    "+h["code"]+" "+q["home"]) if q else tr("No two-sided quote","Sin momios para ambos equipos")
    lines=[tr("Original","Original")+"   "+mx(game["observed"])+"    ·    "+pair(game["market"]),
           "ESPN    "+mx(e["at"])+"    ·    "+pair(e["market"])]
    if m:
        lines.extend([tr("Original implied probability","Probabilidad implícita original")+f"   {m['implied']:.1%}    /    "+tr("Margin removed","Sin margen")+f"   {m['fair']:.1%}",
                      tr("Win rate required for 10% stressed EV","Acierto necesario para un VE de 10% con estrés")+f"    {m['required']:.1%}"])
    else:
        lines.extend([tr("No original quote. Edge and expected value are withheld.","Sin momio original. No se calculan la ventaja ni el valor esperado."),
                      tr("A later quote cannot fill the original record.","Un momio posterior no sustituye al registro original.")])
    lines.append(tr("No verified sportsbook timestamp or five-minute execution.","Sin hora verificada de la casa ni ejecución a cinco minutos."))
    for i,s in enumerate(lines):
        line(60,739+38*i,952,s,21,ink,i==0)
    panel(42,962,998,280,tr("EXPERIMENTAL WIN MODEL","MODELO EXPERIMENTAL DE VICTORIA"),blue)
    lines=[f"{pick}   {p:.1%}    ·    "+tr("Logistic model based on form gap and home advantage.","Modelo logístico según la diferencia de forma y la localía."),
           tr("2025–26 training games","Partidos de entrenamiento 2025–26")+f"   {model['train']}    /    "+tr("2026–27 validation","Validación 2026–27")+f"   {model['validation']}",
           tr("Historical accuracy","Acierto histórico")+f"   {model['accuracy']:.1%}    ·    Brier   {model['brier']:.3f}    /    "+tr("Home baseline","Referencia local")+f"   {model['baseline']:.3f}",
           tr("Lower Brier is better. Injuries are context only.","Un Brier menor es mejor. Las lesiones solo aportan contexto."),
           tr("Stress reduces win profits by 20%. Losses count in full. No fees included.","El estrés reduce la ganancia 20%. Las pérdidas cuentan completas. Sin comisiones.")]
    for i,s in enumerate(lines):
        line(60,1023+40*i,950,s,20,ink,i==0)
    draw.rounded_rectangle((42,1262,1040,1518),12,fill=black,outline=gold,width=3)
    line(65,1281,945,tr("RESEARCH ONLY  /  NO VERIFIED TICKET","SOLO INVESTIGACIÓN  /  SIN BOLETO VERIFICADO"),30,gold,True)
    for i,s in enumerate([tr("Estimates use a later model applied to archived pregame form.","Las estimaciones aplican un modelo posterior a la forma previa al partido."),
                         tr("Expected value is hypothetical. No realized return is claimed.","El valor esperado es hipotético. No representa un rendimiento obtenido."),
                         tr("No combined quote or validated joint probability. No parlay or chain.","Sin momio combinado ni probabilidad conjunta validada. Sin parlay ni cadena."),
                         tr("No stake or wager. Check the source again before game time.","Sin monto ni apuesta. Vuelve a consultar la fuente antes del partido.")]):
        line(65,1345+i*38,948,s,19,cream)
    return pages
