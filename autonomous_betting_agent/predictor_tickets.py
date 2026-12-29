"""Read-only second ranking pass on the active Pro Predictor scan."""
from datetime import datetime, timezone
from hashlib import sha256
from itertools import combinations
import json
import math

from .ticket_research import number


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _leg(row, now):
    if _text(row.get("sport_key")).lower() != "baseball_mlb":
        return None
    book, game, home, away, market, side = (
        _text(row.get(k)) for k in ("bookmaker", "event_id", "home_team", "away_team",
                                    "market_type", "prediction"))
    p, price = row.get("market_probability"), row.get("decimal_price")
    if not (all((book, game, home, away, market, side)) and number(p) and 0 < p < 1
            and number(price) and 1 < price <= 10000):
        return None
    try:
        start = datetime.fromisoformat(_text(row.get("event_start_utc")).replace("Z", "+00:00"))
        if start.tzinfo is None or start <= now:
            return None
    except ValueError:
        return None
    line = row.get("line_point")
    line = float(line) if number(line) else None
    identity = json.dumps([game, market, side, line], ensure_ascii=False)
    leg = dict(game=game, teams=[away, home], market=market, side=side, line=line,
               start=start.astimezone(timezone.utc).isoformat(),
               selection_id=sha256(identity.encode()).hexdigest())
    return book, leg, p, price


def shortlist(rows, size=2, now=None):
    """Limit combinations to the first 16 distinct games per book in scan order."""
    if size not in (2, 3, 4):
        raise ValueError("Invalid ticket size")
    now = now or datetime.now(timezone.utc)
    books = {}
    for row in rows:
        item = _leg(row, now)
        if item:
            book, leg, p, price = item
            pool = books.setdefault(book, {})
            if len(pool) < 16:
                pool.setdefault(leg["game"], (leg, p, price))
    results = []
    for book, pool in books.items():
        for group in combinations(pool.values(), size):
            legs, probabilities, prices = zip(*group)
            if len({t.casefold() for leg in legs for t in leg["teams"]}) != 2 * size:
                continue
            legs = sorted(legs, key=lambda leg: leg["selection_id"])
            identity = json.dumps([book, legs], sort_keys=True)
            # Frechet lower bound conditional on the supplied marginals.
            floor = max(0., math.fsum(probabilities) - size + 1)
            results.append(dict(ticket_id=sha256(identity.encode()).hexdigest(),
                                book=book, legs=legs, market_floor=floor,
                                market_product=math.prod(probabilities),
                                required_price=1 + (1.105 / floor - 1) / .8 if floor else None,
                                research_only=True, actionable=False, status="HOLD"))
    return sorted(results, key=lambda x: (-x["market_floor"], -x["market_product"],
                                          x["ticket_id"]))[:12]


def match_evidence(ticket, data):
    """Check structure only. An upload cannot establish an independent issuer."""
    from research.aba765.evidence import qualify
    lock = data["lock"]
    if any(lock[k] != ticket[k] for k in ("ticket_id", "book", "legs")):
        raise ValueError("Different ticket")
    if not all(number(lock[k]) and 0 <= lock[k] <= 1 for k in ("lower", "direct", "offset")):
        raise ValueError("Invalid probability")
    if not number(lock["stake"]) or not 0 < lock["stake"]:
        raise ValueError("Invalid stake")
    result = qualify(lock, data["quotes"], data["origins"], data["receipts"])
    result["roi"] = result["p"] * (1 + .8 * (result["delayed"] - 1)) - 1.005
    return dict(result, status="HOLD", research_only=True, actionable=False)


def render_board(rows, tr, pct):
    import streamlit as st
    size = st.selectbox(tr("Games per ticket", "Juegos por boleto"), [2, 3, 4], key="pp_size")
    tickets = shortlist(rows, size)
    if not tickets:
        st.caption(tr("Run Pro Predictor with upcoming MLB games. Each ticket needs distinct teams and one shared book.",
                      "Busca juegos futuros de MLB en Predictor Pro. Cada boleto requiere equipos distintos y una sola casa."))
        return
    st.caption(tr("Top 12 by worst-case overlap of market probabilities. First pick per game, up to 16 games per book. No independent forecast or verified combined price.",
                  "Hasta 12 por límite inferior de probabilidades del mercado. Primera selección por juego, máximo 16 por casa. Sin pronóstico independiente ni cuota combinada verificada."))

    def label(t):
        return t["book"] + " · " + " / ".join(l["teams"][1] + " " + l["side"] for l in t["legs"]) + " · " + pct(t["market_floor"])

    chosen = st.selectbox(tr("Ranked MLB tickets", "Boletos MLB ordenados"),
                          range(len(tickets)), format_func=lambda i: label(tickets[i]),
                          key="pp_choice_" + tickets[0]["ticket_id"])
    ticket = tickets[chosen]
    for leg in ticket["legs"]:
        st.text(" @ ".join(leg["teams"]) + " · " + leg["market"] + " · " + leg["side"]
                + (f" ({leg['line']})" if leg["line"] is not None else ""))
    st.metric(tr("Market estimate assuming independence", "Estimación del mercado con independencia"),
              pct(ticket["market_product"]))
    st.metric(tr("Lower bound if market inputs are correct", "Límite inferior si el mercado acierta"),
              pct(ticket["market_floor"]))
    required = ticket["required_price"]
    st.metric(tr("Delayed odds needed for 10% modeled ROI at this bound",
                 "Cuota necesaria para ROI estimado del 10% con este límite"),
              f"{required:.5f}" if required else "—")
    st.download_button(tr("Export ticket for matching", "Exportar boleto para cotejo"),
                       json.dumps(ticket), "research-ticket.json", "application/json")
    st.caption(tr("Optional structural check for half-point markets. Upload lock, quotes, origins and receipts as JSON. Manual files cannot verify provenance.",
                  "Control opcional para líneas de medio punto. Sube lock, quotes, origins y receipts en JSON. El archivo no verifica la procedencia."))
    upload = st.file_uploader(tr("Matched ticket evidence", "Evidencia del boleto"), type=["json"],
                              key="pp_match_" + ticket["ticket_id"], max_upload_size=1)
    if upload:
        try:
            result = match_evidence(ticket, json.loads(upload.getvalue()))
        except (ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError, AttributeError):
            st.error(tr("Incomplete or mismatched ticket evidence.", "Evidencia incompleta o incompatible."))
        else:
            st.caption(tr("Structural check only · HOLD", "Solo control estructural · EN PAUSA"))
            st.json(result)
