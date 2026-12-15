"""Pesquisa de satisfação (28/11/2026).

CSAT: o e-mail de "Solução registrada" leva três carinhas clicáveis (😞 1 · 😐 3 · 🙂 5). Um clique grava a nota no chamado,
sem login, e abre uma página para deixar um comentário (opcional). O link é assinado (HMAC com a SECRET_KEY) por chamado.

NPS: no 1º dia útil a partir do dia 5 de janeiro, abril, julho e outubro, quem do cliente teve chamado fechado no trimestre
anterior recebe "De 0 a 10, quanto você recomendaria a OneWay IT?" com as notas clicáveis. Um envio por pessoa e trimestre.

Leitores de link dos e-mails (Safe Links do Microsoft 365, antivírus) abrem os links sozinhos: por isso abrir o link não grava
nada. A página grava a nota por JavaScript ao carregar, o que só acontece no navegador de quem clicou."""
import hashlib
import hmac
import logging
import time
from datetime import date, datetime, timedelta
from html import escape

log = logging.getLogger("central")

PADRAO = {"csat": True, "nps": True, "nps_meses": [1, 4, 7, 10], "nps_dia": 5, "nps_hora": 10}
CARAS = [(1, "😞", "Insatisfeito"), (3, "😐", "Regular"), (5, "🙂", "Satisfeito")]
FONTE = "Poppins,'Segoe UI',Helvetica,Arial,sans-serif"


def conf(db=None) -> dict:
    import services as S
    return {**PADRAO, **{k: v for k, v in (S.cfg("pesquisa", db) or {}).items() if k in PADRAO}}


def token(tipo: str, i: int) -> str:
    import services as S
    return hmac.new(S.SECRET.encode(), f"{tipo}:{i}".encode(), hashlib.sha256).hexdigest()[:24]


def confere(tipo: str, i: int, tok: str) -> bool:
    return hmac.compare_digest(token(tipo, i), tok or "")


# ---------------- CSAT no e-mail de solução ----------------
def bloco_csat(ch) -> str:
    """HTML (tabela, estilos inline para o Outlook) com as três carinhas."""
    import services as S
    if not conf()["csat"] or ch.recorrencia_id:
        return ""
    tok = token("csat", ch.id)
    tds = "".join(f'''<td align="center" style="padding:0 6px"><a href="{S.APP_URL}/avaliar/{ch.id}/{tok}/{n}" title="{r}"
style="display:inline-block;text-decoration:none;border:1px solid #dfe3e8;border-radius:12px;padding:10px 14px;min-width:84px">
<span style="font-size:30px;line-height:1">{e}</span><br><span style="font:600 12px {FONTE};color:#4a5560">{r}</span></a></td>'''
                  for n, e, r in CARAS)
    return (f'''<div style="margin-top:18px;padding:14px 0 4px;border-top:1px solid #eef0f3">
<div style="font:600 14px {FONTE};color:#1d2a35;margin-bottom:10px">Como foi o atendimento?</div>
<table role="presentation" cellpadding="0" cellspacing="0"><tr>{tds}</tr></table>
<div style="font:12px {FONTE};color:#8a949e;margin-top:8px">Um clique basta, sem senha. Sua opinião vai direto para a gestão da OneWay IT.</div></div>''')


def gravar_csat(db, ch, nota: int, comentario: str = "") -> bool:
    """Grava a nota (1 a 5) e o comentário. Devolve True se mudou algo."""
    import services as S
    from models import Mensagem
    nota = max(1, min(5, int(nota)))
    comentario = (comentario or "").strip()[:500]
    mudou = False
    if ch.avaliacao != nota or not ch.avaliado_em:
        antes = ch.avaliacao
        ch.avaliacao, ch.avaliado_em = nota, datetime.utcnow()
        rot = dict((n, r) for n, _, r in CARAS).get(nota, f"nota {nota}")
        S.registrar_evento(db, ch, "avaliacao", f"cliente avaliou o atendimento: {rot} ({nota}/5)" + (f", antes {antes}/5" if antes else ""), None)
        mudou = True
    if comentario and comentario != (ch.avaliacao_comentario or ""):
        ch.avaliacao_comentario = comentario
        db.add(Mensagem(chamado_id=ch.id, autor_id=ch.solicitante_id, publica=False, canal="avaliacao",
                        corpo=f"Avaliação do atendimento ({nota}/5): {comentario}"))
        mudou = True
    return mudou


# ---------------- NPS trimestral ----------------
def trimestre_de(d: date) -> str:
    return f"{d.year}-T{(d.month - 1) // 3 + 1}"


def _trimestre_anterior(d: date) -> tuple[datetime, datetime]:
    ini_atual = date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)
    fim = ini_atual
    ini = date(fim.year - 1, 10, 1) if fim.month == 1 else date(fim.year, fim.month - 3, 1)
    return datetime.combine(ini, datetime.min.time()), datetime.combine(fim, datetime.min.time())


def dia_de_envio(c: dict, d: date) -> bool:
    """1º dia útil (sem fim de semana e feriado) a partir de nps_dia nos meses do NPS."""
    from fechamento import FERIADOS
    if d.month not in c["nps_meses"]:
        return False
    x = date(d.year, d.month, int(c["nps_dia"]))
    while x.weekday() >= 5 or x in FERIADOS:
        x += timedelta(days=1)
    return x == d


def destinatarios_nps(db, ini: datetime, fim: datetime) -> list:
    """Pessoas do cliente (ativas, com e-mail real) que abriram chamado fechado no período (fora recorrência e importados)."""
    import services as S
    from models import Chamado, Usuario
    FUSO = timedelta(hours=3)
    ids = {i for (i,) in db.query(Chamado.solicitante_id).filter(
        Chamado.fechado_em >= ini + FUSO, Chamado.fechado_em < fim + FUSO, Chamado.recorrencia_id == None,
        Chamado.glpi_id == None, Chamado.excluido_em == None).distinct()}
    return [u for u in db.query(Usuario).filter(Usuario.id.in_(ids or [0]), Usuario.ativo == True).order_by(Usuario.id).all()
            if not u.interno and u.email and not S.email_falso(u.email)]


def email_nps(r) -> str:
    import services as S
    tok = token("nps", r.id)
    cor = lambda n: "#d9534f" if n <= 6 else "#e0a400" if n <= 8 else "#1f8f57"
    tds = "".join(f'''<td style="padding:0 2px"><a href="{S.APP_URL}/nps/{r.id}/{tok}/{n}" style="display:inline-block;width:34px;line-height:34px;
text-align:center;border-radius:8px;border:1px solid {cor(n)};color:{cor(n)};font:700 14px {FONTE};text-decoration:none">{n}</a></td>''' for n in range(11))
    nome = escape((r.usuario.nome_pessoa or r.usuario.nome).split()[0]) if r.usuario else ""
    intro = (f"Olá, {nome}. Queremos saber como a OneWay IT tem atendido a <b>{escape(r.empresa.nome if r.empresa else 'sua empresa')}</b> nos últimos meses."
             f'''<div style="margin:18px 0 6px;font:600 14px {FONTE};color:#1d2a35">De 0 a 10, quanto você recomendaria a OneWay IT a um colega ou outra empresa?</div>
<table role="presentation" cellpadding="0" cellspacing="0"><tr>{tds}</tr></table>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:440px"><tr>
<td style="font:11px {FONTE};color:#8a949e;padding-top:4px">0 = de jeito nenhum</td><td align="right" style="font:11px {FONTE};color:#8a949e;padding-top:4px">10 = com certeza</td></tr></table>
<div style="font:12px {FONTE};color:#8a949e;margin-top:14px">Um clique basta, sem senha. Leva menos de um minuto e nos ajuda a melhorar.</div>''')
    return S.modelo_email("Sua opinião sobre a OneWay IT", intro, rotulo="Pesquisa trimestral", aviso_whatsapp=False)


def enviar_nps(forcar: bool = False, so_para: str | None = None) -> int:
    """Rodada diária: no dia de envio, cria e manda a pesquisa do trimestre. forcar = manda hoje mesmo (teste).
    so_para = manda só para este e-mail (teste), sem gravar a campanha."""
    import services as S
    from models import NpsResposta, SessionLocal, Usuario
    db = SessionLocal()
    n = 0
    try:
        c = conf(db)
        hoje = (datetime.utcnow() - timedelta(hours=3)).date()
        if so_para:
            u = db.query(Usuario).filter(Usuario.email == so_para.lower()).first()
            r = NpsResposta(id=0, usuario=u, empresa=u.empresa if u else None)
            S.enviar_html(so_para, "Sua opinião sobre a OneWay IT (teste)", email_nps(r), texto="Pesquisa trimestral da OneWay IT.", esperar=True, forcar=True)
            return 1
        if not c["nps"] or not (forcar or dia_de_envio(c, hoje)):
            return 0
        tri = trimestre_de(hoje)
        ja = {i for (i,) in db.query(NpsResposta.usuario_id).filter(NpsResposta.trimestre == tri)}
        ini, fim = _trimestre_anterior(hoje)
        for u in destinatarios_nps(db, ini, fim):
            if u.id in ja:
                continue
            r = NpsResposta(usuario_id=u.id, empresa_id=u.empresa_id, trimestre=tri)
            db.add(r); db.flush(); db.refresh(r)
            db.commit()
            S.enviar_html(u.email, "Sua opinião sobre a OneWay IT", email_nps(r), texto="Pesquisa trimestral da OneWay IT: de 0 a 10, quanto você nos recomendaria?",
                          esperar=True)
            n += 1
            time.sleep(2)   # devagar: não parecer disparo em massa para os provedores
        log.info("NPS %s: %s pesquisas enviadas", tri, n)
    except Exception:
        db.rollback(); log.exception("NPS: falha no envio")
    finally:
        db.close()
    return n


# ---------------- números para a tela Satisfação ----------------
def resumo_csat(chamados) -> dict:
    notas = [c.avaliacao for c in chamados if c.avaliacao]
    sat = sum(1 for n in notas if n >= 4); ins = sum(1 for n in notas if n <= 2)
    return {"total": len(notas), "satisfeitos": sat, "neutros": len(notas) - sat - ins, "insatisfeitos": ins,
            "csat": round(100 * sat / len(notas)) if notas else None}


def resumo_nps(respostas) -> dict:
    notas = [r.nota for r in respostas if r.nota is not None]
    p = sum(1 for n in notas if n >= 9); d = sum(1 for n in notas if n <= 6)
    return {"enviados": len(respostas), "respostas": len(notas), "promotores": p, "neutros": len(notas) - p - d, "detratores": d,
            "nps": round(100 * (p - d) / len(notas)) if notas else None,
            "taxa": round(100 * len(notas) / len(respostas)) if respostas else None}
