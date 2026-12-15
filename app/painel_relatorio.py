"""Relatório de Chamados dentro da Central: a mesma tela do relatorio.onewayit.com.br,
alimentada pelos dados da Central (tarefas, aberturas e chamados) no formato que o painel já usa."""
import hashlib
import re
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import joinedload

from models import Chamado, Status, Tarefa, nome_pessoa

FUSO = timedelta(hours=3)
MESES = 12
COLUNAS = ["demanda", "data", "cliente", "tecnico", "tipo", "categoria", "requerente", "min", "atividade", "hora", "tecnico_id"]
# o painel usa os códigos de status do GLPI (5 e 6 = solucionado/fechado, 4 = pendente)
STATUS_GLPI = {Status.novo: 1, Status.em_atendimento: 2, Status.planejado: 3, Status.aguardando_cliente: 4, Status.resolvido: 5, Status.fechado: 6}


def _nome(n):
    return nome_pessoa(n) or "—"


def _texto(html_, limite=150):
    import html as _h
    t = _h.unescape(re.sub(r"<[^>]+>", " ", html_ or ""))
    return re.sub(r"\s+", " ", re.sub(r"\[[0-9a-f\-.]{20,}\]", "", t)).strip()[:limite]


def _cat(ch):
    return ch.categoria.caminho.replace(" › ", " > ") if ch.categoria else "—"


def _local(dt):
    return dt - FUSO if dt else None


def _fmt(dt):
    return _local(dt).strftime("%Y-%m-%d %H:%M") if dt else None


def desde():
    return datetime.utcnow() - timedelta(days=31 * MESES)


def versao(db) -> str:
    """Muda quando entra tarefa ou chamado novo, ou algum é alterado: o painel recarrega sozinho."""
    a = db.query(func.count(Tarefa.id), func.max(Tarefa.id), func.max(Tarefa.criado_em)).one()
    b = db.query(func.count(Chamado.id), func.max(Chamado.atualizado_em)).one()
    return hashlib.sha1(repr((a, b)).encode()).hexdigest()[:12]


def dados(db, escopo: str, uid: int, empresa_id: int = 0, empresas: set | None = None) -> dict:
    """escopo: tudo (gestão) · atendidos (Assistente: só os clientes que atende) · proprio (só as próprias horas)
    · cliente (empresa_id = a empresa dele)."""
    ve_tudo = escopo != "proprio"
    t0 = desde()
    q = db.query(Tarefa).join(Chamado, Chamado.id == Tarefa.chamado_id).filter(Tarefa.minutos > 0, Tarefa.inicio >= t0) \
        .options(joinedload(Tarefa.chamado).joinedload(Chamado.empresa), joinedload(Tarefa.chamado).joinedload(Chamado.solicitante),
                 joinedload(Tarefa.chamado).joinedload(Chamado.categoria), joinedload(Tarefa.tecnico), joinedload(Tarefa.tipo))
    if empresas is not None: q = q.filter(Chamado.empresa_id.in_(empresas or [0]))
    if empresa_id: q = q.filter(Chamado.empresa_id == empresa_id)
    if not ve_tudo: q = q.filter(Tarefa.tecnico_id == uid)
    rows, inativos = [], set()   # técnicos desativados: as horas ficam, mas o nome sai da lista "Todos os técnicos"
    for t in q.order_by(Tarefa.inicio.desc()).all():
        ch, loc = t.chamado, _local(t.inicio)
        if t.tecnico and t.tecnico.ativo is False: inativos.add(_nome(t.tecnico.nome))
        rows.append([ch.id, loc.strftime("%Y-%m-%d"), ch.empresa.nome if ch.empresa else "—", _nome(t.tecnico.nome if t.tecnico else ""),
                     t.tipo.nome if t.tipo else "Não informado", _cat(ch), ch.solicitante.nome if ch.solicitante else "—",
                     t.minutos, _texto(t.descricao), loc.hour, t.tecnico_id])

    qc = db.query(Chamado).filter(Chamado.aberto_em >= t0) \
        .options(joinedload(Chamado.empresa), joinedload(Chamado.solicitante), joinedload(Chamado.categoria),
                 joinedload(Chamado.tecnico), joinedload(Chamado.tarefas).joinedload(Tarefa.tecnico))
    if empresas is not None: qc = qc.filter(Chamado.empresa_id.in_(empresas or [0]))
    if empresa_id: qc = qc.filter(Chamado.empresa_id == empresa_id)
    agora = datetime.utcnow()
    aberturas, chamados = [], []
    for ch in qc.order_by(Chamado.aberto_em.desc()).all():
        loc = _local(ch.aberto_em)
        cli, cat = ch.empresa.nome if ch.empresa else "—", _cat(ch)
        aberturas.append([loc.strftime("%Y-%m-%d"), loc.hour, cli, cat, ch.solicitante.nome if ch.solicitante else "—", ch.id])
        tarefas = [x for x in ch.tarefas if x.inicio]
        inicio = min((x.inicio for x in tarefas), default=None)
        ids = {ch.tecnico_id} - {None} | {x.tecnico_id for x in tarefas}
        if not ve_tudo and uid not in ids:
            continue
        nomes = list(dict.fromkeys([_nome(ch.tecnico.nome)] if ch.tecnico else []) | dict.fromkeys(_nome(x.tecnico.nome) for x in tarefas if x.tecnico))
        seg = lambda a, b: max(0, int((b - a).total_seconds())) if a and b else None
        chamados.append([ch.id, (ch.titulo or "")[:90], cli, cat, STATUS_GLPI.get(ch.status, 2), _fmt(ch.aberto_em), _fmt(inicio),
                         _fmt(ch.resolvido_em), _fmt(ch.fechado_em), seg(ch.aberto_em, inicio), sum((x.minutos or 0) for x in tarefas) * 60,
                         seg(ch.aberto_em, ch.resolvido_em), seg(ch.resolvido_em, ch.fechado_em), seg(ch.aberto_em, agora), nomes])
    if not ve_tudo:
        aberturas = [a[:4] for a in aberturas]
    return {"cols": COLUNAS, "rows": rows, "aberturas": aberturas, "chamados": chamados, "escopo": escopo, "inativos": sorted(inativos),
            "fonte": "glpi", "versao": versao(db), "atualizadoEm": (agora - FUSO).strftime("%d/%m %H:%M"), "aviso": None, "podeEnviar": False}
