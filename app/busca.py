"""Busca de chamados no estilo do GLPI: lista de critérios (campo, operador, valor) ligados por E / OU / E NÃO / OU NÃO,
avaliados da esquerda para a direita."""
from datetime import date, datetime, timedelta

from sqlalchemy import and_, exists, false, not_, or_, select

from models import (ORIGENS, PRIORIDADE_LABEL, STATUS_LABEL, TIPO_LABEL, Categoria, Chamado, Empresa, Grupo, Mensagem,
                    Status, Usuario)

FUSO = timedelta(hours=3)
ABERTOS = [Status.novo, Status.em_atendimento, Status.planejado, Status.aguardando_cliente]

# campo: (rótulo, tipo, operadores)
CAMPOS = {
    "id": ("ID", "numero", ["eq", "lt", "gt"]),
    "titulo": ("Assunto", "texto", ["contem", "nao_contem", "eq"]),
    "conteudo": ("Descrição e acompanhamentos", "texto", ["contem"]),
    "empresa": ("Empresa", "empresa", ["eq", "neq"]),   # aceita várias (é uma de / não é nenhuma de)
    "status": ("Status", "status", ["eq", "neq"]),
    "tipo": ("Tipo", "tipo", ["eq"]),
    "prioridade": ("Prioridade", "prioridade", ["eq", "neq"]),
    "servico": ("Serviço (categoria nível 1)", "servico", ["eq", "neq"]),
    "categoria": ("Categoria", "categoria", ["eq", "neq", "vazio"]),
    "requerente": ("Requerente", "texto", ["contem", "eq_id"]),
    "tecnico": ("Técnico atribuído", "tecnico", ["eq", "neq", "vazio"]),
    "grupo": ("Grupo atribuído", "grupo", ["eq", "neq", "vazio"]),
    "origem": ("Origem", "origem", ["eq", "neq"]),
    "aberto_em": ("Data de abertura", "data", ["depois", "antes", "dia"]),
    "atualizado_em": ("Última atualização", "data", ["depois", "antes", "dia"]),
    "resolvido_em": ("Data de solução", "data", ["depois", "antes", "dia"]),
}
OPERADORES = {"eq": "é", "neq": "não é", "contem": "contém", "nao_contem": "não contém", "lt": "menor que", "gt": "maior que",
              "antes": "antes de", "depois": "a partir de", "dia": "no dia", "vazio": "está vazio", "eq_id": "é"}
LIGACOES = {"and": "E", "or": "OU", "and_not": "E NÃO", "or_not": "OU NÃO"}
STATUS_ESPECIAIS = {"nao_solucionado": "Não solucionado (novo, em atendimento, pendente)", "solucionado": "Solucionado ou fechado"}
PADRAO = [{"l": "and", "c": "status", "o": "eq", "v": "nao_solucionado"}]


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _dia(v):
    try:
        d = date.fromisoformat(v)
        return datetime.combine(d, datetime.min.time()) + FUSO
    except (TypeError, ValueError):
        return None


def condicao(c, o, v):
    col_data = {"aberto_em": Chamado.aberto_em, "atualizado_em": Chamado.atualizado_em, "resolvido_em": Chamado.resolvido_em}
    if c == "id":
        n = _int(str(v).lstrip("#"))
        if n is None: return None
        return {"eq": Chamado.id == n, "lt": Chamado.id < n, "gt": Chamado.id > n}.get(o)
    if c == "titulo":
        if o == "eq": return Chamado.titulo == v
        e = Chamado.titulo.ilike(f"%{v}%")
        return not_(e) if o == "nao_contem" else e
    if c == "conteudo":
        return or_(Chamado.titulo.ilike(f"%{v}%"), exists().where(and_(Mensagem.chamado_id == Chamado.id, Mensagem.corpo.ilike(f"%{v}%"))))
    if c == "empresa" and o in ("eq", "neq"):
        ids = [n for n in (_int(x) for x in str(v).split(",")) if n is not None]   # várias empresas: "3,7,12"
        if not ids: return None
        return Chamado.empresa_id.in_(ids) if o == "eq" else or_(Chamado.empresa_id.notin_(ids), Chamado.empresa_id == None)
    if c in ("empresa", "tecnico", "grupo", "categoria"):
        col = {"empresa": Chamado.empresa_id, "tecnico": Chamado.tecnico_id, "grupo": Chamado.grupo_id, "categoria": Chamado.categoria_id}[c]
        if o == "vazio": return col == None
        n = _int(v)
        if n is None: return None
        return col == n if o == "eq" else or_(col != n, col == None)
    if c == "servico":
        n = _int(v)
        if n is None: return None
        ids = select(Categoria.id).where(or_(Categoria.id == n, Categoria.pai_id == n,
                                             Categoria.pai_id.in_(select(Categoria.id).where(Categoria.pai_id == n))))
        e = Chamado.categoria_id.in_(ids)
        return e if o == "eq" else not_(e)
    if c == "status":
        if v == "nao_solucionado": e = Chamado.status.in_(ABERTOS)
        elif v == "solucionado": e = Chamado.status.in_([Status.resolvido, Status.fechado])
        elif v in STATUS_LABEL: e = Chamado.status == Status(v)
        else: return None
        return e if o == "eq" else not_(e)
    if c == "tipo":
        return Chamado.tipo == v
    if c == "prioridade":
        return Chamado.prioridade == v if o == "eq" else Chamado.prioridade != v
    if c == "origem":
        return Chamado.origem == v if o == "eq" else Chamado.origem != v
    if c == "requerente":
        if o == "eq_id" and _int(v): return Chamado.solicitante_id == _int(v)
        return Chamado.solicitante_id.in_(select(Usuario.id).where(or_(Usuario.nome.ilike(f"%{v}%"), Usuario.email.ilike(f"%{v}%"))))
    if c in col_data:
        d = _dia(v)
        if not d: return None
        col = col_data[c]
        return {"depois": col >= d, "antes": col < d, "dia": and_(col >= d, col < d + timedelta(days=1))}.get(o)
    return None


def ler_criterios(params) -> list[dict]:
    cs, os_, vs, ls = (params.getlist(k) for k in ("c", "o", "v", "l"))
    if not cs:
        return [dict(x) for x in PADRAO]
    saida = []
    for i, c in enumerate(cs):
        if c not in CAMPOS:
            continue
        saida.append({"c": c, "o": os_[i] if i < len(os_) else "eq", "v": vs[i] if i < len(vs) else "",
                      "l": ls[i] if i < len(ls) else "and"})
    return saida


def aplicar(qs, criterios):
    expr = None
    for i, k in enumerate(criterios):
        e = condicao(k["c"], k["o"], k["v"])
        if e is None:
            continue
        lig = k.get("l", "and") if expr is not None else ("and_not" if k.get("l", "").endswith("not") else "and")
        if lig.endswith("not"):
            e = not_(e)
        if expr is None:
            expr = e
        else:
            expr = or_(expr, e) if lig.startswith("or") else and_(expr, e)
    return qs.filter(expr) if expr is not None else qs


ORDENS = {"id": Chamado.id, "titulo": Chamado.titulo, "empresa": Empresa.nome, "status": Chamado.status, "aberto_em": Chamado.aberto_em,
          "requerente": Usuario.nome, "categoria": Chamado.categoria_id, "atualizado_em": Chamado.atualizado_em,
          "prioridade": Chamado.prioridade}


def ordenar(qs, campo, direcao):
    col = ORDENS.get(campo, Chamado.atualizado_em)
    if campo == "empresa": qs = qs.join(Empresa, Empresa.id == Chamado.empresa_id)
    if campo == "requerente": qs = qs.join(Usuario, Usuario.id == Chamado.solicitante_id)
    return qs.order_by(col.asc().nullslast() if direcao == "asc" else col.desc().nullslast(), Chamado.id.desc())


def valores_para_rotulo(db):
    """Opções dos seletores e rótulos dos filtros ativos."""
    return {
        "empresa": [(e.id, e.nome) for e in db.query(Empresa).filter(Empresa.ativo == True).order_by(Empresa.nome)],
        "tecnico": [(u.id, u.nome) for u in db.query(Usuario).filter(Usuario.perfil.in_(["gestor", "coordenador", "tecnico"])).order_by(Usuario.nome)],
        "grupo": [(g.id, g.nome) for g in db.query(Grupo).filter(Grupo.ativo == True).order_by(Grupo.nome)],
        "servico": [(c.id, c.nome) for c in db.query(Categoria).filter(Categoria.pai_id == None, Categoria.ativo == True).order_by(Categoria.ordem)],
        "categoria": sorted([(c.id, c.caminho) for c in db.query(Categoria).filter(Categoria.ativo == True).all() if c.folha], key=lambda x: x[1]),
        "status": list(STATUS_ESPECIAIS.items()) + list(STATUS_LABEL.items()),
        "prioridade": list(PRIORIDADE_LABEL.items()),
        "tipo": list(TIPO_LABEL.items()),
        "origem": list(ORIGENS.items()),
    }
