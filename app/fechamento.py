"""Fechamento de horas. 15/12/2026: só o fechamento do mês, todo dia 30 às 18h (fevereiro: último dia); o período vai das 18h do
fechamento anterior até as 18h do dia 30, e o que for lançado depois entra no mês seguinte. O fechamento separado das horas extras
(dia 28) ficou desligado ("extras_ativo"); o modo antigo do mês (dia 2 do mês seguinte) volta com "mensal_no_mes": False.
O técnico confirma pelo botão; o sistema avisa por pop-up nos dias que antecedem o prazo."""
import calendar
from datetime import date, datetime, timedelta

from sqlalchemy import func

from models import FechamentoHoras, Tarefa, TipoAtividade

FUSO = timedelta(hours=3)
PADRAO = {"extras_ativo": False, "mensal_no_mes": True,
          "extras_dia": 28, "extras_dia_fev": 26, "extras_hora": 12, "extras_corte": 18, "mensal_dia": 30, "hora": 18,
          "alerta_extras": 2, "alerta_mensal": 2, "intervalo_h": 3,
          "whatsapp_ids": [],   # quem recebe o resumo no WhatsApp ao fechar (ids de usuário; Configuração › Fechamento)
          "fecham": [],     # quem fecha horas (ids de usuário); vazio = todos os técnicos das equipes, fora os isentos
          "isentos": [],    # gestores que não fecham horas (ids de usuário)
          "isentos_visiveis": [],   # gestores que aparecem no painel Equipe (com as horas, sem confirmar)
          "expediente_ini": 8, "expediente_fim": 18,
          "reembolso_emails": ""}
# feriados nacionais 2026-2027 (inclui Carnaval e Corpus Christi) + 08/12 (Imaculada Conceição) e 15/08 (Assunção), municipais de BH: prazo de fechamento que cai num deles passa para o dia seguinte
FERIADOS = {date(2026, 1, 1), date(2026, 2, 16), date(2026, 2, 17), date(2026, 4, 3), date(2026, 4, 21), date(2026, 5, 1), date(2026, 6, 4),
            date(2026, 8, 15), date(2026, 9, 7), date(2026, 10, 12), date(2026, 11, 2), date(2026, 11, 15), date(2026, 11, 20), date(2026, 12, 8), date(2026, 12, 25),
            date(2027, 1, 1), date(2027, 2, 8), date(2027, 2, 9), date(2027, 3, 26), date(2027, 4, 21), date(2027, 5, 1), date(2027, 5, 27),
            date(2027, 8, 15), date(2027, 9, 7), date(2027, 10, 12), date(2027, 11, 2), date(2027, 11, 15), date(2027, 11, 20), date(2027, 12, 8), date(2027, 12, 25),
            # sem expediente na OneWay IT (16/12/2026): vésperas de Natal e de Ano Novo
            date(2026, 12, 24), date(2026, 12, 31), date(2027, 12, 24), date(2027, 12, 31)}
# nome de cada feriado (Comunicados): nacionais + municipais de Belo Horizonte (15/08 e 08/12). Revisado em 16/12/2026.
NOMES_FERIADO = {(1, 1): "Confraternização Universal (Ano Novo)", (4, 21): "Tiradentes", (5, 1): "Dia do Trabalho",
                 (8, 15): "Assunção de Nossa Senhora", (9, 7): "Independência do Brasil", (10, 12): "Nossa Senhora Aparecida",
                 (11, 2): "Finados", (11, 15): "Proclamação da República", (11, 20): "Dia da Consciência Negra",
                 (12, 8): "Imaculada Conceição", (12, 24): "Véspera de Natal", (12, 25): "Natal",
                 (12, 31): "Véspera de Ano Novo"}
MOVEIS = {date(2026, 2, 16): "Carnaval", date(2026, 2, 17): "Carnaval", date(2026, 4, 3): "Sexta-feira Santa", date(2026, 6, 4): "Corpus Christi",
          date(2027, 2, 8): "Carnaval", date(2027, 2, 9): "Carnaval", date(2027, 3, 26): "Sexta-feira Santa", date(2027, 5, 27): "Corpus Christi"}


def nome_feriado(d) -> str:
    return MOVEIS.get(d) or NOMES_FERIADO.get((d.month, d.day), "Feriado")


# cliente que trabalha num feriado: data -> ids de empresa. Nesse dia o SLA dele corre e os alertas do WhatsApp dos chamados dele saem
TRABALHA_NO_FERIADO: dict = {}   # ex.: {date(2027, 12, 8): {id_da_empresa}}


def feriado(d, empresa_id=None) -> bool:
    """d é feriado para a empresa? (FERIADOS, menos as datas em que ela trabalha)"""
    return d in FERIADOS and (empresa_id is None or empresa_id not in TRABALHA_NO_FERIADO.get(d, ()))


NOMES = {"extras": "horas extras", "mensal": "horas do mês"}
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]


def conf(db):
    import services as S
    c = S.cfg("fechamento", db)
    return {**PADRAO, **{k: v for k, v in (c or {}).items() if k in PADRAO}}


def _dia(y, m, d):
    return date(y, m, min(d, calendar.monthrange(y, m)[1]))


def _soma_mes(y, m, n):
    m += n
    while m > 12: y, m = y + 1, m - 12
    while m < 1: y, m = y - 1, m + 12
    return y, m


def _sem_feriado(d):
    while d in FERIADOS:
        d += timedelta(days=1)
    return d


def _dia_extras(c, y, m):
    return _sem_feriado(_dia(y, m, c["extras_dia_fev"] if m == 2 else c["extras_dia"]))


def prazo_mensal(c, y, m):
    """Prazo do fechamento da competência y-m: dia 30 do próprio mês (fevereiro: último dia) ou, no modo antigo, dia 2 do seguinte."""
    if not c["mensal_no_mes"]:
        y, m = _soma_mes(y, m, 1)
    return datetime.combine(_sem_feriado(_dia(y, m, c["mensal_dia"])), datetime.min.time()) + timedelta(hours=c["hora"])


def agora_local():
    return datetime.utcnow() - FUSO


def ciclos(c, agora=None):
    """Os dois fechamentos em andamento: competência, prazo, período de horas e janela de alerta."""
    agora = agora or agora_local()
    y, m = agora.year, agora.month
    # horas extras: competência do mês em que vence o dia 28 (fev: 26), prazo ao meio-dia;
    # período = das 18h do fechamento anterior até as 18h do dia do fechamento (depois disso, mês seguinte)
    prazo = datetime.combine(_dia_extras(c, y, m), datetime.min.time()) + timedelta(hours=c["extras_hora"])
    if agora > prazo:
        y2, m2 = _soma_mes(y, m, 1)
        prazo = datetime.combine(_dia_extras(c, y2, m2), datetime.min.time()) + timedelta(hours=c["extras_hora"])
    py, pm = _soma_mes(prazo.year, prazo.month, -1)
    anterior = _dia_extras(c, py, pm)
    extras = {"tipo": "extras", "competencia": f"{prazo.year}-{prazo.month:02d}", "prazo": prazo,
              "de": anterior, "ate": prazo.date(),
              "inicio": datetime.combine(anterior, datetime.min.time()) + timedelta(hours=c["extras_corte"]),
              "fim": datetime.combine(prazo.date(), datetime.min.time()) + timedelta(hours=c["extras_corte"]),
              "rotulo": f"Horas extras de {MESES[prazo.month - 1]}", "alerta_dias": c["alerta_extras"]}
    if c["mensal_no_mes"]:   # horas do mês: competência = mês do dia 30; período das 18h do fechamento anterior até as 18h do dia 30
        prazo = prazo_mensal(c, y, m)
        if agora > prazo:
            y, m = _soma_mes(y, m, 1)
            prazo = prazo_mensal(c, y, m)
        ant = prazo_mensal(c, *_soma_mes(y, m, -1))
        mensal = {"tipo": "mensal", "competencia": f"{y}-{m:02d}", "prazo": prazo, "de": ant.date(), "ate": prazo.date(),
                  "inicio": ant, "fim": prazo, "rotulo": f"Horas de {MESES[m - 1]}", "alerta_dias": c["alerta_mensal"]}
        mensal["libera_em"] = prazo.date() - timedelta(days=c["alerta_mensal"])   # confirma nos dias do aviso, até o prazo
        return _fechar_ciclos(c, extras, mensal, agora)
    # modo antigo: competência = mês anterior ao prazo do dia 2
    prazo = datetime.combine(_sem_feriado(_dia(y, m, c["mensal_dia"])), datetime.min.time()) + timedelta(hours=c["hora"])
    if agora > prazo:
        y2, m2 = _soma_mes(y, m, 1)
        prazo = datetime.combine(_sem_feriado(_dia(y2, m2, c["mensal_dia"])), datetime.min.time()) + timedelta(hours=c["hora"])
    cy, cm = _soma_mes(prazo.year, prazo.month, -1)
    mensal = {"tipo": "mensal", "competencia": f"{cy}-{cm:02d}", "prazo": prazo, "de": date(cy, cm, 1),
              "ate": _dia(cy, cm, 31), "rotulo": f"Horas de {MESES[cm - 1]}", "alerta_dias": c["alerta_mensal"]}
    mensal["libera_em"] = mensal["ate"] + timedelta(days=1)     # mês: só depois que o mês acabou (dia 1 até o prazo do dia 2)
    return _fechar_ciclos(c, extras, mensal, agora)


def _fechar_ciclos(c, extras, mensal, agora):
    extras["libera_em"] = None                                  # horas extras: o OK vale a qualquer momento até o prazo
    for x in (extras, mensal):
        x["faltam_dias"] = (x["prazo"].date() - agora.date()).days
        x["liberado"] = x["libera_em"] is None or agora.date() >= x["libera_em"]
        x["em_alerta"] = 0 <= x["faltam_dias"] <= x["alerta_dias"] and agora <= x["prazo"]
        x["aberto"] = agora <= x["prazo"]
    return [extras, mensal] if c["extras_ativo"] else [mensal]


def fechado_ate(c, agora=None):
    """Até onde as horas já fecharam (horário local): (início do primeiro mês ainda aberto, corte das horas extras já fechadas).
    Mês: fecha no prazo do dia 2 ao meio-dia. Horas extras: fecham no dia 28 ao meio-dia, com o período indo até as 18h desse dia."""
    agora = agora or agora_local()
    y, m = agora.year, agora.month
    if c["mensal_no_mes"]:   # fechado até o último prazo do dia 30 que já passou (18h)
        p = prazo_mensal(c, y, m)
        aberto_dt = p if agora > p else prazo_mensal(c, *_soma_mes(y, m, -1))
    prazo_mes = datetime.combine(_sem_feriado(_dia(y, m, c["mensal_dia"])), datetime.min.time()) + timedelta(hours=c["hora"])
    aberto = date(y, m, 1) if agora > prazo_mes else date(*_soma_mes(y, m, -1), 1)
    prazo_ext = datetime.combine(_dia_extras(c, y, m), datetime.min.time()) + timedelta(hours=c["extras_hora"])
    ey, em = (y, m) if agora > prazo_ext else _soma_mes(y, m, -1)
    corte = datetime.combine(_dia_extras(c, ey, em), datetime.min.time()) + timedelta(hours=c["extras_corte"])
    if c["mensal_no_mes"]:
        return aberto_dt, corte
    return datetime.combine(aberto, datetime.min.time()), corte


def liberacao_extras(db):
    """Liberação das horas extras pela gestão (Config "fechamento_extras_liberado": {"competencia": "AAAA-MM", "ate": "AAAA-MM-DDTHH:MM"}):
    até essa data e hora, as horas extras dessa competência continuam abertas para todos lançarem, editarem e confirmarem.
    Devolve o ciclo dessa competência (com o prazo estendido) ou None."""
    import services as S
    p = S.cfg("fechamento_extras_liberado", db) or {}
    if not conf(db)["extras_ativo"] or not (p.get("ate") and p.get("competencia")):
        return None
    ate, agora = datetime.fromisoformat(p["ate"]), agora_local()
    if agora > ate:
        return None
    c = conf(db); y, m = map(int, p["competencia"].split("-"))
    prazo_orig = datetime.combine(_dia_extras(c, y, m), datetime.min.time()) + timedelta(hours=c["extras_hora"])
    velho = next(x for x in ciclos(c, prazo_orig - timedelta(minutes=1)) if x["tipo"] == "extras")
    velho.update(prazo=ate, liberado_ate=ate, aberto=True, liberado=True, faltam_dias=(ate.date() - agora.date()).days, em_alerta=True)
    return velho


def _prorrogado_lancar(db, u, loc):
    """Prorrogação com "lancar": true (Config "fechamento_prorrogacao"): quem está nela também lança e edita tarefas
    do mês prorrogado (loc em horário local) até o novo prazo, além de confirmar."""
    import services as S
    p = S.cfg("fechamento_prorrogacao", db) or {}
    if not (p.get("lancar") and p.get("ate") and p.get("competencia") and u.id in p.get("ids", [])):
        return False
    if agora_local() > datetime.fromisoformat(p["ate"]):
        return False
    return loc.strftime("%Y-%m") == p["competencia"]


def bloqueio(db, u, inicio, tipo_nome=""):
    """Motivo para recusar lançar, editar, concluir ou apagar uma tarefa com data já fechada (inicio em UTC); None = pode.
    Quem não fecha horas (gestão) lança retroativo à vontade."""
    c = conf(db)
    if not inicio or (u and not fecha_horas(c, u)):
        return None
    mes, corte = fechado_ate(c)
    lib = liberacao_extras(db)
    if lib and lib["inicio"] < corte:   # horas extras liberadas: o corte volta para o início do período liberado
        corte = lib["inicio"]
    loc = inicio - FUSO
    if loc < mes and u and _prorrogado_lancar(db, u, loc):   # gestão reabriu o mês para esta pessoa lançar
        return None
    if loc < mes:
        if c["mensal_no_mes"]:
            return f"As horas até {mes:%d/%m/%Y às %Hh} já foram fechadas."
        ant = mes - timedelta(days=1)
        return f"As horas de {MESES[ant.month - 1]} de {ant.year} já foram fechadas."
    if c["extras_ativo"] and "extra" in (tipo_nome or "").lower() and loc < corte:
        return f"As horas extras até {corte:%d/%m/%Y às %Hh} já foram fechadas."
    return None


# ---- modo de teste: simula a data do fechamento só para quem ligou (Limites do fechamento), sem gravar nada
CENARIOS = {"me28": ("Horas do mês · 2 dias antes (28/12)", "2026-12-28T09:00"), "me29": ("Horas do mês · 1 dia antes (29/12)", "2026-12-29T09:00"),
            "me30": ("Horas do mês · dia do prazo (30/12, 10h)", "2026-12-30T10:00")}


def teste(u):
    """Cenário de teste ativo para este usuário (vale até o fim do dia em que foi ligado) ou None."""
    t = (u.prefs.get("fech_teste") or {}) if u else {}
    if t.get("cenario") in CENARIOS and t.get("ate", "") >= agora_local().strftime("%Y-%m-%d"):
        return t
    return None


def agora_de(u):
    t = teste(u)
    return datetime.fromisoformat(CENARIOS[t["cenario"]][1]) if t else agora_local()


def ciclos_de(db, u):
    """Os ciclos que valem para esta pessoa: os normais e, se a gestão prorrogou o mês para ela (Config "fechamento_prorrogacao":
    competência, até quando e quem), o mês vencido volta aberto até o novo prazo para confirmar; com "lancar": true, também para lançar (bloqueio)."""
    import services as S
    c = conf(db); cs = ciclos(c, agora_de(u))
    lib = None if teste(u) else liberacao_extras(db)
    if lib:   # horas extras liberadas pela gestão: o ciclo liberado continua aberto no lugar do seguinte
        cs = [lib if x["tipo"] == "extras" else x for x in cs]
    p = S.cfg("fechamento_prorrogacao", db) or {}
    if not (p.get("ate") and u and u.id in p.get("ids", [])) or teste(u):
        return cs
    ate, agora = datetime.fromisoformat(p["ate"]), agora_local()
    if agora > ate:
        return cs
    y, m = map(int, p["competencia"].split("-"))
    prazo_orig = prazo_mensal(c, y, m)
    velho = next(x for x in ciclos(c, prazo_orig - timedelta(minutes=1)) if x["tipo"] == "mensal")
    velho.update(prazo=ate, prorrogado=True, aberto=True, liberado=True, faltam_dias=(ate.date() - agora.date()).days, em_alerta=True)
    return [velho if x["tipo"] == "mensal" else x for x in cs]


def tarefas(db, uid, ciclo):
    """Tarefas do técnico no período do fechamento (horas extras: só os tipos de hora extra)."""
    if ciclo.get("inicio"):   # horas extras: corte às 18h do dia do fechamento
        t0, t1 = ciclo["inicio"] + FUSO, ciclo["fim"] + FUSO
    else:
        t0 = datetime.combine(ciclo["de"], datetime.min.time()) + FUSO
        t1 = datetime.combine(ciclo["ate"] + timedelta(days=1), datetime.min.time()) + FUSO
    from models import Chamado
    q = db.query(Tarefa).join(Chamado, Chamado.id == Tarefa.chamado_id).filter(   # chamado na lixeira não conta
        Tarefa.tecnico_id == uid, Tarefa.inicio >= t0, Tarefa.inicio < t1, Tarefa.minutos > 0)
    if ciclo["tipo"] == "extras":
        ids = [t.id for t in db.query(TipoAtividade).all() if "extra" in (t.nome or "").lower()]
        q = q.filter(Tarefa.tipo_id.in_(ids or [0]))
    return q.order_by(Tarefa.inicio).all()


def fecha_horas(c, u) -> bool:
    """O fechamento vale para esta pessoa? Pela lista "fecham"; sem lista, todos menos os isentos."""
    return u.id in c["fecham"] if c["fecham"] else u.id not in c["isentos"]


def equipe(db):
    """Quem fecha horas: a lista "fecham" (Configuração › Fechamento) ou, sem ela, os técnicos das equipes."""
    from models import Usuario
    ids = conf(db)["fecham"]
    if not ids:
        return tecnicos_equipes(db)
    return [x for x in db.query(Usuario).filter(Usuario.ativo == True, Usuario.id.in_(ids)).order_by(Usuario.nome).all() if x.interno]


def tecnicos_equipes(db):
    """Técnicos ativos que estão em alguma equipe (fora contas de sistema como Painel TV e admin e os gestores isentos)."""
    from models import Grupo, GrupoMembro, Usuario
    ids = {m.usuario_id for m in db.query(GrupoMembro).join(Grupo).filter(Grupo.ativo == True)} - set(conf(db)["isentos"])
    return [x for x in db.query(Usuario).filter(Usuario.ativo == True, Usuario.id.in_(ids or [0])).order_by(Usuario.nome).all()
            if x.interno and x.pode("atender")]


def confirmacoes(db, uid, cs):
    return {(f.tipo, f.competencia): f for f in db.query(FechamentoHoras).filter(
        FechamentoHoras.usuario_id == uid, FechamentoHoras.competencia.in_([c["competencia"] for c in cs])).all()}


def alertas(db, u):
    """Pop-up ao entrar: fechamentos na janela de alerta ainda sem confirmação deste técnico."""
    if not (u and u.interno and u.pode("atender")) or not fecha_horas(conf(db), u):
        return []
    t = teste(u)
    cs = ciclos_de(db, u)
    feitos = set(confirmacoes(db, u.id, cs)) if not t else {(x, c["competencia"]) for c in cs for x in t.get("ok", []) if x == c["tipo"]}
    out = [c for c in cs if c["em_alerta"] and (c["tipo"], c["competencia"]) not in feitos]
    for c in out: c["teste"] = bool(t)
    return out


def emails_reembolso(c):
    return [e.strip() for e in (c.get("reembolso_emails") or "").replace(";", ",").split(",") if "@" in e]
