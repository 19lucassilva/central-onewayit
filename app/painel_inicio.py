"""Painel (início) no estilo do modelo "Dashboard OneWay IT em Vidro e Gradientes": saudação, indicadores com
variação em relação a ontem, chamados por status no período e atividades recentes (também usadas pelo sino)."""
import re
from datetime import datetime, timedelta

from sqlalchemy import func

from models import Chamado, Evento, Maquina, Mensagem, Status, Tarefa

FUSO = timedelta(hours=3)
DIAS = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]


def saudacao(agora_local: datetime) -> str:
    h = agora_local.hour
    return "Bom dia" if 5 <= h < 12 else "Boa tarde" if 12 <= h < 18 else "Boa noite"


def data_extenso(d: datetime) -> str:
    return f"{DIAS[d.weekday()]}, {d.day} de {MESES[d.month - 1]} de {d.year}"


def _dia_utc(d):
    """Meia-noite local (−03) do dia d, em UTC, que é como o banco guarda."""
    return datetime.combine(d, datetime.min.time()) + FUSO


def _variacao(hoje, ontem):
    if not ontem:
        return None if not hoje else "+100%"
    v = round((hoje - ontem) / ontem * 100)
    return f"{'+' if v > 0 else ''}{v}%"


def kpis(db, empresa_id=0):
    hoje = (datetime.utcnow() - FUSO).date()
    h0, o0, amanha = _dia_utc(hoje), _dia_utc(hoje - timedelta(days=1)), _dia_utc(hoje + timedelta(days=1))
    base = db.query(Chamado)
    if empresa_id: base = base.filter(Chamado.empresa_id == empresa_id)
    conta = lambda *f: base.filter(*f).count()
    ab_h, ab_o = conta(Chamado.aberto_em >= h0, Chamado.aberto_em < amanha), conta(Chamado.aberto_em >= o0, Chamado.aberto_em < h0)
    re_h, re_o = conta(Chamado.resolvido_em >= h0, Chamado.resolvido_em < amanha), conta(Chamado.resolvido_em >= o0, Chamado.resolvido_em < h0)
    return [
        {"rot": "Chamados abertos", "val": conta(Chamado.status == Status.novo), "cor": "laranja", "icone": "fila",
         "var": _variacao(ab_h, ab_o), "sub": f"{ab_h} aberto{'s' if ab_h != 1 else ''} hoje", "href": "/painel?filtro=sem_dono"},
        {"rot": "Em andamento", "val": conta(Chamado.status.in_([Status.em_atendimento, Status.planejado])), "cor": "azul", "icone": "acomp",
         "var": None, "sub": "com técnico atendendo", "href": "/chamados?l=and&c=status&o=eq&v=em_atendimento"},
        {"rot": "Aguardando cliente", "val": conta(Chamado.status == Status.aguardando_cliente), "cor": "ambar", "icone": "espera",
         "var": None, "sub": "pendentes de retorno", "href": "/chamados?l=and&c=status&o=eq&v=aguardando_cliente"},
        {"rot": "Concluídos hoje", "val": re_h, "cor": "verde", "icone": "ok",
         "var": _variacao(re_h, re_o), "sub": f"ontem: {re_o}", "href": "/chamados?l=and&c=status&o=eq&v=resolvido"},
    ]


BLOCOS = {"indicadores": "Indicadores (abertos, em andamento, aguardando, concluídos hoje)",
          "status": "Chamados por status", "sla": "Próximos do fim do SLA",
          "chamados": "Chamados recentes", "atividades": "Atividades recentes"}
BLOCOS_PADRAO = ["indicadores", "status", "sla", "chamados", "atividades"]


def por_status(db, dias=7, empresa_id=0):
    """Chamados abertos no período, pela situação atual — as 5 barras do modelo (cancelado = solução "cancelado")."""
    desde = _dia_utc((datetime.utcnow() - FUSO).date() - timedelta(days=dias - 1))
    q = db.query(Chamado.status, Chamado.solucao_tipo, func.count(Chamado.id)).filter(Chamado.aberto_em >= desde)
    if empresa_id: q = q.filter(Chamado.empresa_id == empresa_id)
    c = {"novo": 0, "em_atendimento": 0, "aguardando_cliente": 0, "resolvido": 0, "cancelado": 0}
    for st, sol, n in q.group_by(Chamado.status, Chamado.solucao_tipo).all():
        if st in (Status.resolvido, Status.fechado):
            c["cancelado" if sol == "cancelado" else "resolvido"] += n
        else:
            c["em_atendimento" if st == Status.planejado else st.value] += n
    barras = [("Abertos", c["novo"], "laranja", "novo"), ("Em andamento", c["em_atendimento"], "azul", "em_atendimento"),
              ("Aguardando", c["aguardando_cliente"], "ambar", "aguardando_cliente"), ("Resolvidos", c["resolvido"], "verde", "solucionado"),
              ("Cancelados", c["cancelado"], "vermelho", "solucionado")]
    maior = max([b[1] for b in barras] + [1])
    return [{"rot": r, "n": n, "cor": cor, "pct": round(n / maior * 100), "st": st} for r, n, cor, st in barras]


def _sla_item(c, agora):
    s = int((c.sla_solucao_em - agora).total_seconds()); a = abs(s)
    tempo = f"{a // 60} min" if a < 3600 else f"{a // 3600}h{(a % 3600) // 60:02d}" if a < 86400 else f"{a // 86400} d"
    return {"c": c, "vencido": s < 0, "urgente": s < 4 * 3600, "rot": ("vencido há " if s < 0 else "vence em ") + tempo}


def sla_proximos(db, empresa_id=0, limite=5, horas=24):
    """Os mais próximos de vencer (cartão do Painel) e as listas completas para o "Ver todos":
    vencendo nas próximas horas e já vencidos (dos mais recentes aos mais antigos)."""
    agora = datetime.utcnow()
    base = db.query(Chamado).filter(Chamado.status.in_([Status.novo, Status.em_atendimento, Status.planejado]),
                                    Chamado.sla_pausado_em == None, Chamado.sla_solucao_em != None)   # Pendente: SLA parado
    if empresa_id: base = base.filter(Chamado.empresa_id == empresa_id)
    prox = [_sla_item(c, agora) for c in base.filter(Chamado.sla_solucao_em > agora, Chamado.sla_solucao_em <= agora + timedelta(hours=horas))
            .order_by(Chamado.sla_solucao_em).all()]
    venc = [_sla_item(c, agora) for c in base.filter(Chamado.sla_solucao_em <= agora).order_by(Chamado.sla_solucao_em.desc()).all()]
    return {"cartao": prox[:limite], "proximos": prox, "vencidos": venc}


COR_STATUS = {Status.novo: ("laranja", "novo"), Status.em_atendimento: ("azul", "acomp"), Status.planejado: ("roxo", "relogio"), Status.aguardando_cliente: ("ambar", "espera"),
              Status.resolvido: ("verde", "ok"), Status.fechado: ("verde", "ok")}


def chamados_recentes(db, empresa_id=0, limite=6):
    agora = datetime.utcnow()
    q = db.query(Chamado).filter(Chamado.aberto_em != None)
    if empresa_id: q = q.filter(Chamado.empresa_id == empresa_id)
    out = []
    for c in q.order_by(Chamado.aberto_em.desc()).limit(limite):
        cor, ic = COR_STATUS.get(c.status, ("azul", "lista"))
        s = max(0, int((agora - c.aberto_em).total_seconds()))
        out.append({"c": c, "cor": cor, "icone": ic,
                    "ha": "agora" if s < 60 else f"{s // 60} min" if s < 3600 else f"{s // 3600} h" if s < 86400 else f"{s // 86400} d"})
    return out


def _txt(s, n=70):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()[:n]


def atividades(db, limite=8, empresa_id=0, chamados_ids=None):
    """Feed misturando aberturas, mudanças de status, acompanhamentos, tarefas, soluções e inventário."""
    def filtro(q, col_ch):
        q = q.join(Chamado, Chamado.id == col_ch)   # passa pelo chamado: o que está na lixeira some
        if empresa_id: q = q.filter(Chamado.empresa_id == empresa_id)
        if chamados_ids is not None: q = q.filter(col_ch.in_(chamados_ids or [0]))
        return q
    itens = []
    cada = max(2, limite // 3)   # poucos de cada tipo: o inventário sozinho atualiza dezenas de máquinas por hora
    q = db.query(Chamado).filter(Chamado.aberto_em != None).order_by(Chamado.aberto_em.desc())
    if empresa_id: q = q.filter(Chamado.empresa_id == empresa_id)
    if chamados_ids is not None: q = q.filter(Chamado.id.in_(chamados_ids or [0]))
    for c in q.limit(cada):
        itens.append({"em": c.aberto_em, "tit": "Novo chamado aberto", "sub": c.titulo, "cor": "laranja", "icone": "novo", "href": f"/chamados/{c.id}"})
    q = db.query(Chamado).filter(Chamado.resolvido_em != None).order_by(Chamado.resolvido_em.desc())
    if empresa_id: q = q.filter(Chamado.empresa_id == empresa_id)
    if chamados_ids is not None: q = q.filter(Chamado.id.in_(chamados_ids or [0]))
    for c in q.limit(cada):
        itens.append({"em": c.resolvido_em, "tit": "Chamado resolvido", "sub": c.titulo, "cor": "verde", "icone": "ok", "href": f"/chamados/{c.id}"})
    for e in filtro(db.query(Evento).filter(Evento.tipo == "status"), Evento.chamado_id).filter(Evento.criado_em != None).order_by(Evento.criado_em.desc()).limit(cada):
        itens.append({"em": e.criado_em, "tit": "Status alterado", "sub": f"#{e.chamado_id} · {e.descricao}", "cor": "ambar", "icone": "atualizar",
                      "href": f"/chamados/{e.chamado_id}"})
    for m in filtro(db.query(Mensagem).filter(Mensagem.publica == True), Mensagem.chamado_id).filter(Mensagem.criado_em != None).order_by(Mensagem.criado_em.desc()).limit(cada):
        itens.append({"em": m.criado_em, "tit": "Novo acompanhamento", "sub": f"#{m.chamado_id} · {_txt(m.corpo)}", "cor": "azul", "icone": "acomp",
                      "href": f"/chamados/{m.chamado_id}"})
    for t in filtro(db.query(Tarefa).filter(Tarefa.privada == False), Tarefa.chamado_id).filter(Tarefa.criado_em != None, Tarefa.criado_em <= datetime.utcnow()).order_by(Tarefa.criado_em.desc()).limit(cada):
        itens.append({"em": t.criado_em, "tit": "Tarefa registrada", "sub": f"#{t.chamado_id} · {_txt(t.descricao) or (t.tipo.nome if t.tipo else '')}",
                      "cor": "roxo", "icone": "tarefa", "href": f"/chamados/{t.chamado_id}"})
    if chamados_ids is None:
        q = db.query(Maquina).filter(Maquina.ultimo_inventario != None, Maquina.ultimo_inventario <= datetime.utcnow() + timedelta(hours=3)).order_by(Maquina.ultimo_inventario.desc())
        if empresa_id: q = q.filter(Maquina.empresa_id == empresa_id)
        for mq in q.limit(2):
            itens.append({"em": mq.ultimo_inventario, "tit": "Equipamento atualizado", "sub": mq.nome, "cor": "azul", "icone": "maquina",
                          "href": f"/inventario/{mq.id}"})
    agora = datetime.utcnow()
    itens = sorted([i for i in itens if i["em"] and i["em"] <= agora + timedelta(minutes=5)], key=lambda i: i["em"], reverse=True)[:limite]
    for i in itens:
        s = max(0, int((agora - i["em"]).total_seconds()))
        i["ha"] = "agora" if s < 60 else f"{s // 60} min" if s < 3600 else f"{s // 3600} h" if s < 86400 else f"{s // 86400} d"
    return itens
