"""Uso do WhatsApp (Notificações › Uso do WhatsApp): volume de mensagens do número da Central, horários de pico,
avisos da T.R.I.A. e projeção de custo na API Oficial (Meta).

As mensagens vêm do histórico da Evolution API (/chat/findMessages, guardado por 2 min); os avisos, da fila AvisoWhatsapp.
Horários em Brasília (UTC-3, sem horário de verão).
"""
import logging, time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import whatsapp as WA
from models import AvisoWhatsapp

log = logging.getLogger("central")
FUSO = timedelta(hours=3)
DIAS_SEMANA = ["Segunda-feira", "Terça-feira", "Quarta-feira", "Quinta-feira", "Sexta-feira", "Sábado", "Domingo"]
PERIODOS = [("Madrugada", "00h–06h", 0, 6), ("Manhã", "06h–12h", 6, 12), ("Tarde", "12h–18h", 12, 18), ("Noite", "18h–00h", 18, 24)]
MIDIA = {"conversation": "textos", "extendedTextMessage": "textos", "imageMessage": "fotos", "audioMessage": "áudios",
         "videoMessage": "vídeos", "documentMessage": "documentos", "documentWithCaptionMessage": "documentos",
         "stickerMessage": "figurinhas", "reactionMessage": "reações"}
JANELA = 24 * 3600   # janela de atendimento da API Oficial: 24 h desde a última mensagem recebida da conversa

_cache = [0.0, []]


def _historico() -> list[dict]:
    """Todas as mensagens da instância (página de 1.000). Guardado por 2 min."""
    if _cache[1] and time.time() - _cache[0] < 120:
        return _cache[1]
    todos, pag = [], 1
    while True:
        r = WA._api("POST", f"/chat/findMessages/{WA.INSTANCIA}", json={"where": {}, "page": pag, "offset": 1000}).get("messages", {})
        todos += r.get("records") or []
        if pag >= (r.get("pages") or 1) or pag >= 50:
            break
        pag += 1
    _cache[:] = [time.time(), todos]
    return todos


def _conversa(m: dict) -> str:
    """Grupo ou contato da mensagem (o contato pode vir como @lid; o número real fica em remoteJidAlt)."""
    k = m.get("key") or {}
    jid = k.get("remoteJid") or ""
    return k.get("remoteJidAlt") or jid if jid.endswith("@lid") else jid


def _tipo_aviso(t: str) -> str:
    t = t or ""
    if t == "novo": return "Chamado novo"
    if t.startswith("atrib"): return "Atribuição"
    if t.startswith("resp50"): return "Resposta em 50% do prazo"
    if t.startswith("sla75"): return "SLA em 75%"
    if t.startswith("estour"): return "SLA estourado"
    if t.startswith("resumo"): return "Resumo diário"
    if t.startswith("pend"): return "Cobrança de pendentes"
    if t.startswith("lembhe"): return "Lembrete de horas extras"
    if t.startswith(("lemb", "fech")): return "Fechamento de horas"
    return "Outros"


def periodo(dias: int = 30, de: str = "", ate: str = "") -> tuple[date, date, str]:
    """Período escolhido na tela: 7, 30 ou 90 dias até hoje, ou de/até (personalizado, até 366 dias)."""
    hoje = (datetime.utcnow() - FUSO).date()
    try:
        d0, d1 = date.fromisoformat(de), date.fromisoformat(ate or hoje.isoformat())
        if d0 > d1: d0, d1 = d1, d0
        d1 = min(d1, hoje)
        d0 = max(d0, d1 - timedelta(days=365))
        return d0, d1, "personalizado"
    except ValueError:
        dias = dias if dias in (7, 30, 90) else 30
        return hoje - timedelta(days=dias - 1), hoje, str(dias)


def dados(db, d0: date, d1: date) -> dict:
    try:
        msgs, erro = _historico(), ""
    except Exception as e:
        log.warning("Uso do WhatsApp: histórico indisponível: %s", e)
        msgs, erro = [], "Não foi possível ler o histórico de mensagens da Evolution API agora. Os avisos da T.R.I.A. abaixo vêm da Central."
    ini = datetime.combine(d0, datetime.min.time()) + FUSO          # UTC
    fim = datetime.combine(d1 + timedelta(days=1), datetime.min.time()) + FUSO
    t_ini =(ini - datetime(1970, 1, 1)).total_seconds(); t_fim = (fim - datetime(1970, 1, 1)).total_seconds()

    # última mensagem recebida de cada conversa, para saber se o envio caiu dentro da janela de 24 h
    recebidas_por_conv = defaultdict(list)
    for m in msgs:
        if not (m.get("key") or {}).get("fromMe"):
            recebidas_por_conv[_conversa(m)].append(int(m.get("messageTimestamp") or 0))
    for v in recebidas_por_conv.values():
        v.sort()

    ndias = (d1 - d0).days + 1
    por_dia = {(d0 + timedelta(days=i)).isoformat(): [0, 0] for i in range(ndias)}
    por_hora = [[0, 0] for _ in range(24)]
    mapa = [[0] * 24 for _ in range(7)]
    midia, convs, grupos, contatos = Counter(), Counter(), set(), set()
    rec = env = fora = dentro = abertas = 0
    for m in msgs:
        ts = int(m.get("messageTimestamp") or 0)
        if not (t_ini <= ts < t_fim):
            continue
        loc = datetime(1970, 1, 1) + timedelta(seconds=ts) - FUSO
        enviada = bool((m.get("key") or {}).get("fromMe"))
        conv = _conversa(m)
        i = 1 if enviada else 0
        por_dia.setdefault(loc.date().isoformat(), [0, 0])[i] += 1
        por_hora[loc.hour][i] += 1
        mapa[loc.weekday()][loc.hour] += 1
        midia[MIDIA.get(m.get("messageType"), "outros")] += 1
        convs[conv] += 1
        (grupos if conv.endswith("@g.us") else contatos).add(conv)
        anteriores = [t for t in recebidas_por_conv.get(conv, []) if t < ts and ts - t <= JANELA]
        if enviada:
            env += 1
            if anteriores: dentro += 1
            else: fora += 1
        else:
            rec += 1
            if not anteriores: abertas += 1

    total = rec + env
    hora_pico = max(range(24), key=lambda h: sum(por_hora[h])) if total else None
    dia_pico = max(range(7), key=lambda d: sum(mapa[d])) if total else None
    periodos = []
    for nome, faixa, a, b in PERIODOS:
        n = sum(sum(por_hora[h]) for h in range(a, b))
        periodos.append({"nome": nome, "faixa": faixa, "n": n, "pct": round(100 * n / total) if total else 0})
    per_pico = max(periodos, key=lambda p: p["n"]) if total else None

    nomes = {g["id"]: g["nome"] for g in WA.grupos_whatsapp()}
    destinos = [{"nome": nomes.get(j) or ("Grupo " + j.split("@")[0][-6:] if j.endswith("@g.us") else "+" + j.split("@")[0]),
                 "grupo": j.endswith("@g.us"), "n": n} for j, n in convs.most_common(8)]

    # avisos da T.R.I.A. (fila da Central)
    av = db.query(AvisoWhatsapp).filter(AvisoWhatsapp.criado_em >= ini, AvisoWhatsapp.criado_em < fim).all()
    tipos, falhas, fila, esperas = Counter(), 0, 0, []
    for a in av:
        tipos[_tipo_aviso(a.tipo)] += 1
        if a.enviado_em:
            base = max(a.criado_em, a.enviar_apos) if a.enviar_apos else a.criado_em
            esperas.append(max(0, (a.enviado_em - base).total_seconds()))
        elif a.erro:
            falhas += 1
        else:
            fila += 1
    esperas.sort()
    mediana = esperas[len(esperas) // 2] if esperas else None

    meses = ndias / 30
    return {"erro": erro, "de": d0.isoformat(), "ate": d1.isoformat(), "de_br": f"{d0:%d/%m/%Y}", "ate_br": f"{d1:%d/%m/%Y}", "ndias": ndias,
            "recebidas": rec, "enviadas": env, "total": total, "por_dia_media": round(total / ndias, 1) if ndias else 0,
            "conversas": len(convs), "grupos": len(grupos), "contatos": len(contatos),
            "hora_pico": hora_pico, "dia_pico": DIAS_SEMANA[dia_pico] if dia_pico is not None else "",
            "periodo_pico": per_pico, "periodos": periodos,
            "por_hora": por_hora, "mapa": mapa, "por_dia": [[k, v[0], v[1]] for k, v in sorted(por_dia.items())],
            "midia": dict(midia), "destinos": destinos,
            "avisos": {"total": len(av), "enviados": len(esperas), "falhas": falhas, "fila": fila,
                       "mediana_s": round(mediana) if mediana is not None else None,
                       "tipos": tipos.most_common()},
            "projecao": {"fora": fora, "dentro": dentro, "abertas": abertas,
                         "fora_mes": round(fora / meses) if meses else 0, "dentro_mes": round(dentro / meses) if meses else 0,
                         "env_mes": round(env / meses) if meses else 0}}


def csv_linhas(d: dict) -> list[list]:
    linhas = [["Data", "Recebidas", "Enviadas", "Total"]]
    for dia, r, e in d["por_dia"]:
        linhas.append([date.fromisoformat(dia).strftime("%d/%m/%Y"), r, e, r + e])
    linhas.append([])
    linhas.append(["Aviso da T.R.I.A.", "Quantidade"])
    linhas += [[t, n] for t, n in d["avisos"]["tipos"]]
    return linhas
