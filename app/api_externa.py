"""API REST da Central (/api/v1) e a tela Configuração › API e integrações.

Autenticação: chave no cabeçalho "Authorization: Bearer <chave>" (ou "X-API-Key: <chave>"). A chave age em nome de um usuário
(conta de serviço criada para ela ou uma pessoa da equipe) e só faz o que os escopos da chave E o perfil desse usuário permitirem.
As gravações reaproveitam as mesmas funções das telas (main.py): SLA, regras, histórico, e-mail e WhatsApp seguem iguais.
Datas: horário de Brasília (-03:00). Erros: {"detail": "mensagem"} com o código HTTP.
Importado no fim do main.py (depois de tudo definido), por isso o "import main" aqui não dá ciclo."""
import csv
import hashlib
import io
import ipaddress
import logging
import re
import secrets
import time
import unicodedata
from collections import defaultdict, deque
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

import main as M
import services as S
from models import (ESCOPOS_API, IMPACTO_LABEL, NIVEIS, ORIGENS, ORIGENS_CANAIS, PRIORIDADE_LABEL, SOLUCAO_ATIVOS, STATUS_LABEL,
                    TIPO_LABEL, URGENCIA_CLIENTE, Categoria, ChaveApi, Chamado, Empresa, Evento, Grupo, GrupoMembro, Licenca, Maquina, Mensagem,
                    Participante, Perfil, PerfilAcesso, Status, Tarefa, TipoAtividade, Usuario)

log = logging.getLogger("central.api")
FUSO = M.FUSO
PREFIXO_CHAVE = "ow_"
LOGIN_SERVICO = "api."            # login das contas de serviço (ficam fora das listas de usuários)
EMAIL_SERVICO = "@conta-servico.central"
LIMITE_MINUTO = 300               # pedidos por minuto por chave
VALIDADES = {"30": "30 dias", "90": "90 dias", "365": "1 ano", "0": "Sem validade"}
AREAS = list(dict.fromkeys(a for a, _, _ in ESCOPOS_API.values()))   # ordem da matriz na tela
SITUACAO_ALIAS = {"pendente": "aguardando_cliente", "atribuido": "em_atendimento", "solucionado": "resolvido"}


# =====================================================================================================================
# utilidades
# =====================================================================================================================
def hash_chave(chave: str) -> str:
    return hashlib.sha256(chave.encode()).hexdigest()


def br(dt):
    """UTC do banco → ISO no horário de Brasília."""
    if not dt:
        return None
    if isinstance(dt, date) and not isinstance(dt, datetime):
        return dt.isoformat()
    return (dt - FUSO).strftime("%Y-%m-%dT%H:%M:%S-03:00")


def para_utc(texto: str, campo: str) -> datetime:
    """'2026-12-01', '2026-12-01T09:30' (Brasília) ou ISO com fuso → UTC sem fuso, como o banco guarda."""
    t = (texto or "").strip()
    try:
        d = datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, f"{campo}: data inválida ({texto}). Use AAAA-MM-DD ou AAAA-MM-DDTHH:MM.")
    if d.tzinfo:
        return (d - d.utcoffset()).replace(tzinfo=None)
    return d + FUSO


def para_local(texto: str, campo: str) -> datetime:
    """Mesma entrada de para_utc, devolvida no horário de Brasília (sem fuso)."""
    return para_utc(texto, campo) - FUSO


def dia(texto: str, campo: str) -> date:
    try:
        return date.fromisoformat((texto or "").strip()[:10])
    except ValueError:
        raise HTTPException(422, f"{campo}: data inválida ({texto}). Use AAAA-MM-DD.")


def horas_txt(minutos: int) -> str:
    m = int(minutos or 0)
    return f"{m // 60}:{m % 60:02d}"


def pessoa(x: Usuario | None):
    return {"id": x.id, "nome": x.nome, "email": None if (x.login or "").startswith(LOGIN_SERVICO) else x.email} if x else None


def empresa_curta(e: Empresa | None):
    return {"id": e.id, "nome": e.nome} if e else None


def eh_servico(x: Usuario) -> bool:
    return (x.login or "").startswith(LOGIN_SERVICO)


def sem_servico(q):
    return q.filter(or_(Usuario.login == None, ~Usuario.login.like(f"{LOGIN_SERVICO}%")))


def situacao_chave(valor: str) -> Status:
    v = SITUACAO_ALIAS.get((valor or "").strip().lower(), (valor or "").strip().lower())
    try:
        return Status(v)
    except ValueError:
        raise HTTPException(422, f"Situação desconhecida: {valor}. Use: {', '.join(STATUS_LABEL)} (ou pendente, solucionado).")


def tecnico_valido(db, tecnico_id: int | None = None, email: str | None = None) -> Usuario | None:
    if not tecnico_id and not (email or "").strip():
        return None
    t = db.get(Usuario, tecnico_id) if tecnico_id else db.query(Usuario).filter(Usuario.email == email.strip().lower()).first()
    if not t or not t.ativo or t.excluido_em or not t.interno or eh_servico(t):
        raise HTTPException(422, f"Técnico não encontrado ou inativo: {tecnico_id or email}")
    return t


def categoria_valida(db, categoria_id: int | None) -> Categoria | None:
    if not categoria_id:
        return None
    c = db.get(Categoria, categoria_id)
    if not c or not c.ativo:
        raise HTTPException(422, f"Categoria não encontrada ou inativa: {categoria_id}")
    return c


# =====================================================================================================================
# serialização
# =====================================================================================================================
def anexos_json(lista):
    return [{"id": a.id, "nome": a.nome, "tipo": a.mime, "tamanho": a.tamanho, "url": f"{S.APP_URL}/anexos/{a.id}"} for a in lista or []]


def mensagem_json(m: Mensagem):
    return {"id": m.id, "texto": S.limpar_texto_email(m.corpo or ""), "privado": not m.publica, "canal": m.canal,
            "autor": pessoa(m.autor), "criado_em": br(m.criado_em), "anexos": anexos_json(m.anexos)}


def tarefa_json(t: Tarefa):
    return {"id": t.id, "chamado_id": t.chamado_id, "descricao": t.descricao or "", "minutos": t.minutos or 0, "horas": horas_txt(t.minutos),
            "inicio": br(t.inicio), "estado": t.estado, "privada": bool(t.privada), "tecnico": pessoa(t.tecnico),
            "tipo": {"id": t.tipo.id, "nome": t.tipo.nome} if t.tipo else None, "criado_em": br(t.criado_em)}


def chamado_resumo(ch: Chamado):
    return {
        "id": ch.id, "titulo": ch.titulo, "situacao": ch.status.value, "situacao_nome": ch.status_label,
        "tipo": ch.tipo, "urgencia": ch.urgencia, "impacto": ch.impacto, "prioridade": ch.prioridade, "origem": ch.origem,
        "empresa": empresa_curta(ch.empresa), "solicitante": pessoa(ch.solicitante), "tecnico": pessoa(ch.tecnico),
        "grupo": {"id": ch.grupo.id, "nome": ch.grupo.nome} if ch.grupo else None,
        "categoria": {"id": ch.categoria.id, "caminho": ch.categoria.caminho} if ch.categoria else None,
        "aberto_em": br(ch.aberto_em), "atualizado_em": br(ch.atualizado_em), "resolvido_em": br(ch.resolvido_em), "fechado_em": br(ch.fechado_em),
        "sla": {"resposta_ate": br(ch.sla_resposta_em), "solucao_ate": br(ch.sla_solucao_em), "primeira_resposta_em": br(ch.primeira_resposta_em),
                "pausado": bool(ch.sla_pausado_em), "estourado": ch.sla_estourado},
        "minutos_apontados": ch.minutos_apontados, "link": f"{S.APP_URL}/chamados/{ch.id}",
    }


def chamado_completo(ch: Chamado, u: Usuario):
    msgs = [m for m in ch.mensagens if m.publica or u.interno]
    primeira = msgs[0] if msgs and ch.mensagens and msgs[0].id == ch.mensagens[0].id else None
    tarefas = [t for t in ch.tarefas if not t.privada or u.interno]
    return {
        **chamado_resumo(ch),
        "descricao": S.limpar_texto_email(primeira.corpo or "") if primeira else "",
        "observadores": [pessoa(x) for x in ch.observadores],
        "tecnicos_adicionais": [pessoa(x) for x in ch.tecnicos_extras],
        "acompanhamentos": [mensagem_json(m) for m in msgs if m is not primeira],
        "tarefas": [tarefa_json(t) for t in tarefas],
        "solucao": {"tipo": ch.solucao_tipo, "texto": ch.solucao_texto, "autor": pessoa(ch.solucao_autor), "em": br(ch.resolvido_em)}
                   if ch.solucao_texto else None,
        "avaliacao": {"nota": ch.avaliacao, "comentario": ch.avaliacao_comentario, "em": br(ch.avaliado_em)} if ch.avaliacao else None,
    }


def empresa_json(e: Empresa):
    return {"id": e.id, "nome": e.nome, "cnpj": e.cnpj, "dominios": [d.strip() for d in (e.dominios or "").split(",") if d.strip()],
            "ativo": bool(e.ativo), "telefone": e.telefone, "site": e.site, "email_contato": e.email_contato, "cep": e.cep,
            "logradouro": e.logradouro, "numero": e.numero, "complemento": e.complemento, "bairro": e.bairro, "cidade": e.cidade,
            "uf": e.uf, "observacoes": e.observacoes, "expediente_inicio": e.expediente_inicio, "expediente_fim": e.expediente_fim}


def usuario_json(x: Usuario):
    return {"id": x.id, "nome": x.nome, "email": x.email, "login": x.login, "telefone": x.telefone, "ativo": bool(x.ativo),
            "equipe": x.interno, "responsavel": bool(x.ve_empresa_toda) and not x.interno, "empresa": empresa_curta(x.empresa),
            "perfis": [p.nome for p in x.perfis], "criado_em": br(x.criado_em)}


def licenca_json(l: Licenca):
    return {"id": l.id, "empresa": {"id": l.empresa_id}, "produto": l.produto,
            "edicao": l.edicao, "chave": l.chave, "quantidade": l.quantidade, "em_uso": l.em_uso, "inicio": br(l.inicio),
            "vencimento": br(l.vencimento), "fornecedor": l.fornecedor, "responsavel_email": l.responsavel_email,
            "alerta_dias": l.alerta_dias, "observacao": l.observacao, "ativo": bool(l.ativo)}


# =====================================================================================================================
# autenticação
# =====================================================================================================================
_bearer = HTTPBearer(auto_error=False, description="Authorization: Bearer <chave>")
_xkey = APIKeyHeader(name="X-API-Key", auto_error=False, description="Alternativa ao Bearer")
_pedidos = defaultdict(deque)


class Ctx:
    def __init__(self, chave: ChaveApi, u: Usuario, db: Session):
        self.chave, self.u, self.db = chave, u, db

    def pode(self, escopo: str) -> bool:
        return escopo in self.chave.lista


def _ip(request: Request) -> str:
    return (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else ""))


def _ip_permitido(ip: str, regras: str) -> bool:
    lista = [r.strip() for r in (regras or "").split(",") if r.strip()]
    if not lista:
        return True
    try:
        end = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for r in lista:
        try:
            if end in ipaddress.ip_network(r, strict=False):
                return True
        except ValueError:
            continue
    return False


def autenticar(request: Request, cred: HTTPAuthorizationCredentials | None = Depends(_bearer), xkey: str | None = Depends(_xkey),
               db: Session = Depends(M.get_db)) -> Ctx:
    bruta = (cred.credentials if cred else "") or (xkey or "")
    if not bruta:
        raise HTTPException(401, "Envie a chave no cabeçalho Authorization: Bearer <chave> (ou X-API-Key).", headers={"WWW-Authenticate": "Bearer"})
    chave = db.query(ChaveApi).filter(ChaveApi.hash == hash_chave(bruta.strip())).first()
    if not chave:
        raise HTTPException(401, "Chave inválida.", headers={"WWW-Authenticate": "Bearer"})
    if chave.situacao != "ativa":
        raise HTTPException(401, f"Chave {chave.situacao}.", headers={"WWW-Authenticate": "Bearer"})
    ip = _ip(request)
    if not _ip_permitido(ip, chave.ips):
        raise HTTPException(403, f"IP {ip} não está liberado para esta chave.")
    fila, agora = _pedidos[chave.id], time.monotonic()
    while fila and agora - fila[0] > 60:
        fila.popleft()
    if len(fila) >= LIMITE_MINUTO:
        raise HTTPException(429, f"Limite de {LIMITE_MINUTO} pedidos por minuto atingido. Aguarde alguns segundos.", headers={"Retry-After": "10"})
    fila.append(agora)
    u = chave.usuario
    if not u or u.excluido_em or (not chave.conta_servico and not u.ativo):
        raise HTTPException(401, "O usuário desta chave está inativo.")
    u.perfil_ativo_id = None   # vale a soma dos perfis do usuário
    chave.ultimo_uso_em, chave.ultimo_ip, chave.usos = datetime.utcnow(), ip[:64], (chave.usos or 0) + 1
    db.commit()
    request.state.api_uid, request.state.api_chave = u.id, chave.nome   # Auditoria › Acessos e alterações
    return Ctx(chave, u, db)


def escopo(*necessarios: str):
    def dep(ctx: Ctx = Depends(autenticar)) -> Ctx:
        falta = [e for e in necessarios if not ctx.pode(e)]
        if falta:
            raise HTTPException(403, f"A chave não tem a permissão {', '.join(falta)}.")
        return ctx
    return dep


def perfil_permite(u: Usuario, direito: str, nome: str):
    if not u.pode(direito):
        raise HTTPException(403, f"O perfil da conta da chave não permite {nome}.")


def exige_equipe(u: Usuario):
    if not u.interno:
        raise HTTPException(403, "O perfil da conta da chave não é da equipe técnica (precisa do perfil Assistente, Analista ou Gestor).")


# =====================================================================================================================
# a aplicação /api/v1
# =====================================================================================================================
DESCRICAO = """API REST da Central de Atendimento.

**Autenticação:** `Authorization: Bearer <chave>` (ou `X-API-Key: <chave>`). As chaves são criadas pelo gestor em
Configuração › API e integrações; cada uma tem escopos (leitura/alteração por área) e age em nome de uma conta, cujo perfil também limita.

**Formato:** corpo e respostas em JSON; datas no horário de Brasília (`-03:00`). Datas de entrada aceitam `AAAA-MM-DD`,
`AAAA-MM-DDTHH:MM` (Brasília) ou ISO com fuso.

**Erros:** `{"detail": "mensagem"}` com o código HTTP: 401 chave inválida, 403 sem permissão, 404 não encontrado,
409 conflito com a situação do chamado, 422 dado inválido, 429 limite de pedidos."""

api = FastAPI(title=f"{S.APP_NOME} · API", version="1.0", description=DESCRICAO, docs_url="/docs", redoc_url=None,
              openapi_url="/openapi.json", servers=[{"url": f"{S.APP_URL}/api/v1"}])


@api.exception_handler(HTTPException)
async def _erro_http(request: Request, exc: HTTPException):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


@api.exception_handler(RequestValidationError)
async def _erro_validacao(request: Request, exc: RequestValidationError):
    erros = []
    for e in exc.errors():
        campo = ".".join(str(x) for x in e.get("loc", []) if x not in ("body", "query", "path"))
        erros.append(f"{campo}: {e.get('msg')}" if campo else e.get("msg"))
    return JSONResponse({"detail": "; ".join(erros) or "Dado inválido", "erros": exc.errors()}, status_code=422)


@api.exception_handler(Exception)
async def _erro_interno(request: Request, exc: Exception):
    log.exception("API: erro em %s %s", request.method, request.url.path)
    return JSONResponse({"detail": "Erro interno. O caso ficou registrado no log da Central."}, status_code=500)


def rota(metodo: str, caminho: str, escopo_: str | None, resumo: str, tag: str, **kw):
    """Decorador com o escopo no OpenAPI (x-escopo): a tela monta a tabela de rotas a partir daqui."""
    return getattr(api, metodo)(caminho, summary=resumo, tags=[tag], openapi_extra={"x-escopo": escopo_ or "—"}, **kw)


# ------------------------------------------------------------------- quem sou eu
@rota("get", "/eu", None, "Quem é a chave: conta, permissões e validade", "Geral")
def eu(ctx: Ctx = Depends(autenticar)):
    c, u = ctx.chave, ctx.u
    return {"chave": {"id": c.id, "nome": c.nome, "prefixo": c.prefixo, "escopos": c.lista, "criada_em": br(c.criado_em),
                      "expira_em": br(c.expira_em), "ips": [x.strip() for x in (c.ips or "").split(",") if x.strip()]},
            "conta": {"id": u.id, "nome": u.nome, "conta_servico": bool(c.conta_servico), "perfis": [p.nome for p in u.perfis],
                      "equipe": u.interno, "atribui_outros": u.coordena}}


# ------------------------------------------------------------------- chamados: leitura
def _visiveis(q, u: Usuario):
    if u.interno:
        return q
    cond = [Chamado.solicitante_id == u.id,
            Chamado.id.in_(q.session.query(Participante.chamado_id).filter(Participante.usuario_id == u.id))]
    if u.ve_empresa_toda and u.empresa_id:
        cond.append(Chamado.empresa_id == u.empresa_id)
    return q.filter(or_(*cond))


@rota("get", "/chamados", "chamados:ler", "Lista chamados com filtros", "Chamados")
def chamados_listar(situacao: str = "abertos", empresa_id: int = 0, tecnico_id: int = 0, grupo_id: int = 0, solicitante_email: str = "",
                    categoria_id: int = 0, atualizados_desde: str = "", abertos_desde: str = "", busca: str = "",
                    ordem: Literal["recentes", "atualizacao"] = "recentes", limite: int = 50, pagina: int = 1,
                    ctx: Ctx = Depends(escopo("chamados:ler"))):
    """situacao: `abertos` (padrão), `todos` ou lista separada por vírgula (novo, em_atendimento, planejado, pendente, solucionado, fechado).
    `ordem=atualizacao` devolve do mais antigo para o mais novo por atualização, bom para sincronizar com `atualizados_desde`."""
    db, u = ctx.db, ctx.u
    q = _visiveis(db.query(Chamado), u)
    s = situacao.strip().lower()
    if s == "abertos":
        q = q.filter(Chamado.status.in_(M.ABERTOS))
    elif s and s != "todos":
        q = q.filter(Chamado.status.in_([situacao_chave(x) for x in s.split(",") if x.strip()]))
    if empresa_id: q = q.filter(Chamado.empresa_id == empresa_id)
    if tecnico_id: q = q.filter(Chamado.tecnico_id == tecnico_id)
    if grupo_id: q = q.filter(Chamado.grupo_id == grupo_id)
    if categoria_id: q = q.filter(Chamado.categoria_id == categoria_id)
    if solicitante_email.strip():
        q = q.join(Usuario, Usuario.id == Chamado.solicitante_id).filter(Usuario.email == solicitante_email.strip().lower())
    if atualizados_desde: q = q.filter(Chamado.atualizado_em >= para_utc(atualizados_desde, "atualizados_desde"))
    if abertos_desde: q = q.filter(Chamado.aberto_em >= para_utc(abertos_desde, "abertos_desde"))
    if busca.strip():
        b = busca.strip().lstrip("#")
        q = q.filter(or_(Chamado.titulo.ilike(f"%{b}%"), Chamado.id == int(b)) if b.isdigit() else Chamado.titulo.ilike(f"%{b}%"))
    limite, pagina = max(1, min(limite, 200)), max(1, pagina)
    total = q.count()
    q = q.order_by(Chamado.atualizado_em.asc(), Chamado.id) if ordem == "atualizacao" else q.order_by(Chamado.aberto_em.desc(), Chamado.id.desc())
    itens = q.offset((pagina - 1) * limite).limit(limite).all()
    return {"total": total, "pagina": pagina, "limite": limite, "paginas": (total + limite - 1) // limite,
            "itens": [chamado_resumo(c) for c in itens]}


@rota("get", "/chamados/{id}", "chamados:ler", "Um chamado com acompanhamentos, tarefas, SLA e solução", "Chamados")
def chamado_ler(id: int, ctx: Ctx = Depends(escopo("chamados:ler"))):
    return chamado_completo(M.pega(ctx.db, id, ctx.u), ctx.u)


def _recarrega(ctx: Ctx, cid: int):
    ctx.db.expire_all()
    return chamado_completo(M.pega(ctx.db, cid, ctx.u), ctx.u)


def _redirecionou_com_aviso(resp, cid: int):
    """As funções das telas devolvem redirecionamento; quando é aviso (falta categoria, verificação...), vira 422."""
    loc = resp.headers.get("location", "") if resp is not None else ""
    avisos = {"falta-categoria": M.FALTA_CATEGORIA, "falta-verificacao": M.FALTA_VERIFICACAO,
              "falta-justificativa": "Reabrir exige justificativa."}
    for k, msg in avisos.items():
        if f"ok={k}" in loc:
            raise HTTPException(422, msg)


# ------------------------------------------------------------------- chamados: gravação
class ChamadoNovo(BaseModel):
    titulo: str = Field(..., min_length=1, max_length=200)
    descricao: str = ""
    empresa_id: int | None = Field(None, description="Obrigatório se não vier o solicitante")
    solicitante_email: str | None = Field(None, description="Usuário já cadastrado; a empresa vem dele")
    solicitante_id: int | None = None
    categoria_id: int | None = Field(None, description="Folha do catálogo ITIL (GET /categorias)")
    tipo: Literal["incidente", "requisicao", "projeto"] | None = Field(None, description="Ignorado se vier a categoria (vale o tipo dela)")
    urgencia: Literal["baixa", "media", "alta", "critica"] = "media"
    impacto: Literal["baixa", "media", "alta", "critica"] = "baixa"
    tecnico_id: int | None = None
    grupo_id: int | None = None
    origem: str = Field("api", description="api, email, portal, whatsapp, telefone, formulario, presencial ou monitoramento")
    local_texto: str = ""
    observadores: list[str] = Field(default_factory=list, description="E-mails de usuários cadastrados")


@rota("post", "/chamados", "chamados:criar", "Abre chamado", "Chamados", status_code=201)
async def chamado_criar(dados: ChamadoNovo, request: Request, ctx: Ctx = Depends(escopo("chamados:criar"))):
    db, u = ctx.db, ctx.u
    email = (dados.solicitante_email or "").strip().lower()
    if dados.solicitante_id and not email:
        s = db.get(Usuario, dados.solicitante_id)
        if not s or eh_servico(s):
            raise HTTPException(422, f"Solicitante não encontrado: {dados.solicitante_id}")
        email = s.email
    if u.interno:
        if email and not db.query(Usuario).filter(Usuario.email == email).first():
            raise HTTPException(422, f"Não há usuário com o e-mail {email}. Cadastre antes (POST /usuarios).")
        if not email and not dados.empresa_id:
            raise HTTPException(422, "Informe solicitante_email (ou solicitante_id) ou empresa_id.")
        if dados.empresa_id and not db.get(Empresa, dados.empresa_id):
            raise HTTPException(422, f"Empresa não encontrada: {dados.empresa_id}")
    elif not u.empresa_id:
        raise HTTPException(422, "A conta da chave não é da equipe nem de um cliente: não tem empresa para abrir o chamado.")
    cat = categoria_valida(db, dados.categoria_id)
    tec = tecnico_valido(db, dados.tecnico_id)
    if tec and tec.id != u.id and not u.coordena:
        raise HTTPException(403, "O perfil da conta da chave não atribui chamados a outra pessoa (precisa do perfil Analista ou Gestor).")
    grupo = db.get(Grupo, dados.grupo_id) if dados.grupo_id else None
    if dados.grupo_id and (not grupo or not grupo.ativo):
        raise HTTPException(422, f"Grupo não encontrado ou inativo: {dados.grupo_id}")
    origem = dados.origem if dados.origem in ORIGENS else "api"
    resp = await M.novo_salvar(request, titulo=dados.titulo, descricao=dados.descricao, categoria_id=cat.id if cat else 0,
                               tipo=dados.tipo or "incidente", urgencia=dados.urgencia, impacto=dados.impacto, empresa_id=dados.empresa_id or 0,
                               solicitante_email=email, origem=origem if origem in ORIGENS_CANAIS else "portal",
                               tecnico_id=tec.id if tec else 0, local_id=0, local_texto=dados.local_texto, maquina="",
                               observadores=",".join(dados.observadores), geo_lat="", geo_lon="", geo_prec="", arquivos=None, u=u, db=db)
    cid = int(re.search(r"/chamados/(\d+)", resp.headers["location"]).group(1))
    ch = db.get(Chamado, cid)
    if origem not in ORIGENS_CANAIS and u.interno:   # api, monitoramento, presencial: a tela só oferece os canais
        ch.origem = origem
        ev = db.query(Evento).filter(Evento.chamado_id == cid, Evento.tipo == "abertura").first()
        if ev: ev.descricao = (ev.descricao or "").replace(f"via {ORIGENS['portal']}", f"via {ORIGENS[origem]}", 1)
        db.commit()
    if grupo and grupo.id != ch.grupo_id and u.interno:
        M.grupo_chamado(cid, grupo_id=grupo.id, u=u, db=db)
    return _recarrega(ctx, cid)


class ChamadoClassificar(BaseModel):
    titulo: str | None = Field(None, max_length=200)
    categoria_id: int | None = None
    tipo: Literal["incidente", "requisicao", "projeto"] | None = None
    urgencia: Literal["baixa", "media", "alta", "critica"] | None = None
    impacto: Literal["baixa", "media", "alta", "critica"] | None = None
    prioridade: Literal["baixa", "media", "alta", "critica"] | None = Field(None, description="Vazio = calculada pela matriz urgência × impacto")


@rota("patch", "/chamados/{id}", "chamados:atualizar", "Classifica (título, categoria, tipo, urgência, impacto, prioridade)", "Chamados")
def chamado_classificar(id: int, dados: ChamadoClassificar, ctx: Ctx = Depends(escopo("chamados:atualizar"))):
    exige_equipe(ctx.u)
    M.pega(ctx.db, id, ctx.u)
    cat = categoria_valida(ctx.db, dados.categoria_id)
    M.classificar(id, categoria_id=cat.id if cat else 0, urgencia=dados.urgencia or "", impacto=dados.impacto or "",
                  prioridade=dados.prioridade or "", local_id=0, maquina_id=0, titulo=dados.titulo or "", tipo=dados.tipo or "",
                  fixo_planejado="", tem_fixo="", u=ctx.u, db=ctx.db)
    return _recarrega(ctx, id)


class Situacao(BaseModel):
    situacao: str = Field(..., description="novo, em_atendimento, planejado, pendente (aguardando_cliente) ou fechado. Para solucionar use /solucao")
    justificativa: str = Field("", description="Obrigatória para reabrir chamado solucionado ou fechado")
    categoria_id: int | None = Field(None, description="Classifica ao fechar, se o chamado ainda não tiver categoria")


@rota("post", "/chamados/{id}/situacao", "chamados:atualizar", "Muda a situação", "Chamados")
def chamado_situacao(id: int, dados: Situacao, ctx: Ctx = Depends(escopo("chamados:atualizar"))):
    exige_equipe(ctx.u)
    ch = M.pega(ctx.db, id, ctx.u)
    novo = situacao_chave(dados.situacao)
    if novo == Status.resolvido:
        raise HTTPException(422, "Para solucionar use POST /chamados/{id}/solucao (precisa do texto da solução).")
    if not S.status_ativo(novo.value):
        raise HTTPException(422, f"A situação {STATUS_LABEL[novo.value]} está desativada em Configuração › Status.")
    if ch.status in (Status.resolvido, Status.fechado) and novo in M.ABERTOS and not dados.justificativa.strip():
        raise HTTPException(422, "Reabrir exige justificativa.")
    if novo != ch.status:
        resp = M.mudar_status(id, status=novo.value, u=ctx.u, db=ctx.db, massa=True, categoria_id=dados.categoria_id or 0,
                              justificativa=dados.justificativa)
        _redirecionou_com_aviso(resp, id)
    return _recarrega(ctx, id)


class Atribuir(BaseModel):
    tecnico_id: int | None = None
    tecnico_email: str | None = None
    grupo_id: int | None = Field(None, description="Grupo de atendimento; 0 tira o grupo")


@rota("post", "/chamados/{id}/atribuir", "chamados:atualizar", "Define o técnico responsável e/ou o grupo", "Chamados")
def chamado_atribuir(id: int, dados: Atribuir, ctx: Ctx = Depends(escopo("chamados:atualizar"))):
    exige_equipe(ctx.u)
    ch = M.pega(ctx.db, id, ctx.u)
    tec = tecnico_valido(ctx.db, dados.tecnico_id, dados.tecnico_email)
    if dados.grupo_id is None and not tec:
        raise HTTPException(422, "Informe tecnico_id, tecnico_email ou grupo_id.")
    if tec and tec.id != ctx.u.id and not ctx.u.coordena:
        raise HTTPException(403, "O perfil da conta da chave não atribui chamados a outra pessoa (precisa do perfil Analista ou Gestor).")
    if dados.grupo_id is not None:
        g = ctx.db.get(Grupo, dados.grupo_id) if dados.grupo_id else None
        if dados.grupo_id and (not g or not g.ativo):
            raise HTTPException(422, f"Grupo não encontrado ou inativo: {dados.grupo_id}")
        M.grupo_chamado(id, grupo_id=dados.grupo_id, u=ctx.u, db=ctx.db)
    if tec and tec.id != ch.tecnico_id:
        M.atribuir(id, tecnico_id=tec.id, u=ctx.u, db=ctx.db)
    return _recarrega(ctx, id)


class Solucao(BaseModel):
    texto: str = Field(..., min_length=1)
    tipo: str = Field("resolvido", description="Chave de GET /tipos-solucao")
    categoria_id: int | None = Field(None, description="Obrigatória se o chamado ainda não tiver categoria")


@rota("post", "/chamados/{id}/solucao", "chamados:atualizar", "Soluciona (texto, tipo, categoria)", "Chamados")
def chamado_solucao(id: int, dados: Solucao, ctx: Ctx = Depends(escopo("chamados:atualizar"))):
    exige_equipe(ctx.u)
    ch = M.pega(ctx.db, id, ctx.u)
    if not ch.aberto:
        raise HTTPException(409, f"O chamado já está {ch.status_label.lower()}.")
    tipos = {k for k, _, _ in SOLUCAO_ATIVOS}
    if dados.tipo not in tipos:
        raise HTTPException(422, f"Tipo de solução desconhecido: {dados.tipo}. Use: {', '.join(sorted(tipos))}.")
    if dados.categoria_id: categoria_valida(ctx.db, dados.categoria_id)
    resp = M.solucao(id, solucao_tipo=dados.tipo, texto=dados.texto, u=ctx.u, db=ctx.db, massa=True, categoria_id=dados.categoria_id or 0)
    _redirecionou_com_aviso(resp, id)
    return _recarrega(ctx, id)


class Acompanhamento(BaseModel):
    texto: str = Field(..., min_length=1)
    privado: bool = Field(False, description="Nota privada: só a equipe vê (só vale para conta da equipe)")
    pendente: bool = Field(False, description="Coloca o chamado em Pendente, aguardando o cliente")


@rota("post", "/chamados/{id}/acompanhamentos", "acompanhamentos:criar", "Acompanhamento ou nota privada", "Chamados", status_code=201)
async def chamado_acompanhamento(id: int, dados: Acompanhamento, ctx: Ctx = Depends(escopo("acompanhamentos:criar"))):
    ch = M.pega(ctx.db, id, ctx.u)
    if ch.status == Status.fechado:
        raise HTTPException(409, "Chamado fechado não recebe acompanhamento: reabra antes (POST /situacao).")
    antes = ctx.db.query(func.max(Mensagem.id)).filter(Mensagem.chamado_id == id).scalar() or 0
    await M.acompanhamento(id, corpo=dados.texto, privado="1" if dados.privado else "", pendente="1" if dados.pendente else "",
                           arquivos=None, u=ctx.u, db=ctx.db)
    ctx.db.expire_all()
    m = ctx.db.query(Mensagem).filter(Mensagem.chamado_id == id, Mensagem.id > antes, Mensagem.autor_id == ctx.u.id).order_by(Mensagem.id.desc()).first()
    return {"acompanhamento": mensagem_json(m) if m else None, "chamado": chamado_resumo(M.pega(ctx.db, id, ctx.u))}


class TarefaNova(BaseModel):
    descricao: str = ""
    minutos: int = Field(0, ge=0, le=1440, description="Duração; 0 = tarefa só de registro")
    tipo_id: int | None = Field(None, description="GET /tipos-atividade")
    inicio: str | None = Field(None, description="Quando começou (Brasília). Vazio = agora menos a duração")
    estado: Literal["feita", "a_fazer"] = "feita"
    privada: bool = False
    tecnico_id: int | None = Field(None, description="Lança no nome de outro técnico (perfil Analista ou Gestor)")
    tecnico_email: str | None = None


@rota("post", "/chamados/{id}/tarefas", "tarefas:criar", "Lança tarefa (descrição, minutos, tipo, início, estado, privada)", "Chamados", status_code=201)
async def chamado_tarefa(id: int, dados: TarefaNova, ctx: Ctx = Depends(escopo("tarefas:criar"))):
    exige_equipe(ctx.u)
    ch = M.pega(ctx.db, id, ctx.u)
    if ch.status == Status.fechado:
        raise HTTPException(409, "Chamado fechado não recebe tarefa: reabra antes (POST /situacao).")
    tec = tecnico_valido(ctx.db, dados.tecnico_id, dados.tecnico_email)
    if tec and tec.id != ctx.u.id and not ctx.u.coordena:
        raise HTTPException(403, "O perfil da conta da chave não lança tarefa no nome de outra pessoa (precisa do perfil Analista ou Gestor).")
    if dados.tipo_id and not ctx.db.get(TipoAtividade, dados.tipo_id):
        raise HTTPException(422, f"Tipo de atividade não encontrado: {dados.tipo_id}")
    data = hora = ""
    if dados.inicio:
        loc = para_local(dados.inicio, "inicio")
        data, hora = loc.strftime("%Y-%m-%d"), loc.strftime("%H:%M")
    antes = ctx.db.query(func.max(Tarefa.id)).filter(Tarefa.chamado_id == id).scalar() or 0
    await M.tarefa(id, arquivos=None, descricao=dados.descricao, tipo_id=dados.tipo_id or 0, data=data, hora=hora, duracao_h=0, duracao_m=0,
                   minutos=dados.minutos, estado=dados.estado, privada="1" if dados.privada else "", tecnico_id=tec.id if tec else 0,
                   u=ctx.u, db=ctx.db)
    ctx.db.expire_all()
    t = ctx.db.query(Tarefa).filter(Tarefa.chamado_id == id, Tarefa.id > antes).order_by(Tarefa.id.desc()).first()
    return {"tarefa": tarefa_json(t) if t else None, "chamado": chamado_resumo(M.pega(ctx.db, id, ctx.u))}


# ------------------------------------------------------------------- relatório de horas
@rota("get", "/relatorios/horas", "relatorios:ler", "Relatório de horas: totais por técnico, cliente, tipo e dia, e as tarefas", "Relatórios",
      response_model=None)
def relatorio_horas(inicio: str = "", fim: str = "", tecnico_id: int = 0, empresa_id: int = 0, formato: Literal["json", "csv"] = "json",
                    linhas: bool = True, ctx: Ctx = Depends(escopo("relatorios:ler"))):
    """Período em datas locais (padrão: mês atual). `linhas=false` devolve só os totais; `formato=csv` baixa as tarefas (separador ;)."""
    u = ctx.u
    alcance = u.relatorio_escopo
    if not alcance:
        raise HTTPException(403, "O perfil da conta da chave não tem acesso ao relatório.")
    hoje = (datetime.utcnow() - FUSO).date()
    d0 = dia(inicio, "inicio") if inicio else hoje.replace(day=1)
    d1 = dia(fim, "fim") if fim else hoje
    if d1 < d0:
        raise HTTPException(422, "fim antes do inicio.")
    if (d1 - d0).days > 400:
        raise HTTPException(422, "Período maior que 400 dias: divida em partes.")
    if alcance == "atendidos": tecnico_id = u.id
    if alcance == "cliente": empresa_id = u.empresa_id
    tarefas = [t for t in M._tarefas_periodo(ctx.db, d0, d1, tecnico_id, empresa_id) if u.interno or not t.privada]
    if formato == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["data", "hora", "chamado", "titulo", "cliente", "tecnico", "tipo", "minutos", "horas", "estado", "privada", "descricao"])
        for t in tarefas:
            loc = t.inicio - FUSO
            w.writerow([loc.strftime("%d/%m/%Y"), loc.strftime("%H:%M"), t.chamado_id, t.chamado.titulo, t.chamado.empresa.nome if t.chamado.empresa else "",
                        t.tecnico.nome if t.tecnico else "", t.tipo.nome if t.tipo else "", t.minutos or 0, horas_txt(t.minutos), t.estado,
                        "sim" if t.privada else "não", (t.descricao or "").replace("\r", " ").replace("\n", " ")])
        return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="horas-{d0}-a-{d1}.csv"'})
    soma = lambda chave: sorted(
        ({"id": k[0], "nome": k[1], "minutos": v, "horas": horas_txt(v)} for k, v in _agrupa(tarefas, chave).items()), key=lambda x: -x["minutos"])
    por_dia = defaultdict(int)
    for t in tarefas:
        por_dia[(t.inicio - FUSO).date().isoformat()] += t.minutos or 0
    total = sum(t.minutos or 0 for t in tarefas)
    out = {"inicio": d0.isoformat(), "fim": d1.isoformat(), "total_minutos": total, "total_horas": horas_txt(total), "tarefas_qtd": len(tarefas),
           "por_tecnico": soma(lambda t: (t.tecnico_id, t.tecnico.nome if t.tecnico else "")),
           "por_cliente": soma(lambda t: (t.chamado.empresa_id, t.chamado.empresa.nome if t.chamado.empresa else "")),
           "por_tipo": soma(lambda t: (t.tipo_id, t.tipo.nome if t.tipo else "Sem tipo")),
           "por_dia": [{"dia": k, "minutos": v, "horas": horas_txt(v)} for k, v in sorted(por_dia.items())]}
    if linhas:
        out["tarefas"] = [{**tarefa_json(t), "chamado_titulo": t.chamado.titulo, "cliente": empresa_curta(t.chamado.empresa)} for t in tarefas]
    return out


def _agrupa(tarefas, chave):
    d = defaultdict(int)
    for t in tarefas:
        d[chave(t)] += t.minutos or 0
    return d


# ------------------------------------------------------------------- entidades (clientes)
class EmpresaDados(BaseModel):
    nome: str | None = Field(None, max_length=120)
    cnpj: str | None = None
    dominios: list[str] | None = Field(None, description="Domínios de e-mail: remetentes desses domínios viram usuários da empresa")
    telefone: str | None = None
    site: str | None = None
    email_contato: str | None = None
    cep: str | None = None
    logradouro: str | None = None
    numero: str | None = None
    complemento: str | None = None
    bairro: str | None = None
    cidade: str | None = None
    uf: str | None = None
    observacoes: str | None = None
    ativo: bool | None = None


def _grava_empresa(db, e: Empresa, d: EmpresaDados, u: Usuario):
    v = d.model_dump(exclude_unset=True)
    if "ativo" in v and v["ativo"] != e.ativo:
        perfil_permite(u, "entidades.excluir", "ativar ou desativar clientes")
        e.ativo = bool(v.pop("ativo"))
    v.pop("ativo", None)
    if "nome" in v:
        if not (v["nome"] or "").strip():
            raise HTTPException(422, "nome não pode ficar vazio.")
        e.nome = v.pop("nome").strip()
    if "dominios" in v:
        e.dominios = ",".join(x.strip().lower() for x in (v.pop("dominios") or []) if x.strip())
    for campo, valor in v.items():
        valor = (str(valor).strip() if valor is not None else "") or None
        if valor and campo == "uf": valor = valor.upper()[:2]
        if valor and campo == "cep":
            n = re.sub(r"\D", "", valor)[:8]; valor = f"{n[:5]}-{n[5:]}" if len(n) == 8 else n
        if valor and campo == "site" and not re.match(r"https?://", valor): valor = "https://" + valor
        setattr(e, campo, valor)


@rota("get", "/empresas", "empresas:ler", "Lista clientes (busca=, ativos=)", "Cadastros")
def empresas_listar(busca: str = "", ativos: bool | None = None, ctx: Ctx = Depends(escopo("empresas:ler"))):
    perfil_permite(ctx.u, "entidades.ler", "ler Entidades")
    q = ctx.db.query(Empresa)
    if busca.strip():
        b = f"%{busca.strip()}%"
        q = q.filter(or_(Empresa.nome.ilike(b), Empresa.cnpj.ilike(b), Empresa.dominios.ilike(b)))
    if ativos is not None: q = q.filter(Empresa.ativo == ativos)
    return [empresa_json(e) for e in q.order_by(Empresa.nome)]


@rota("get", "/empresas/{id}", "empresas:ler", "Um cliente", "Cadastros")
def empresa_ler(id: int, ctx: Ctx = Depends(escopo("empresas:ler"))):
    perfil_permite(ctx.u, "entidades.ler", "ler Entidades")
    e = ctx.db.get(Empresa, id)
    if not e: raise HTTPException(404, "Empresa não encontrada")
    return empresa_json(e)


@rota("post", "/empresas", "empresas:criar", "Cadastra cliente", "Cadastros", status_code=201)
def empresa_criar(dados: EmpresaDados, ctx: Ctx = Depends(escopo("empresas:criar"))):
    perfil_permite(ctx.u, "entidades.criar", "cadastrar Entidades")
    if not (dados.nome or "").strip():
        raise HTTPException(422, "nome é obrigatório.")
    e = Empresa(token_agente=secrets.token_urlsafe(18), ativo=True)
    _grava_empresa(ctx.db, e, dados, ctx.u)
    ctx.db.add(e); ctx.db.commit()
    return empresa_json(e)


@rota("patch", "/empresas/{id}", "empresas:atualizar", "Edita cliente (só os campos enviados)", "Cadastros")
def empresa_editar(id: int, dados: EmpresaDados, ctx: Ctx = Depends(escopo("empresas:atualizar"))):
    perfil_permite(ctx.u, "entidades.atualizar", "editar Entidades")
    e = ctx.db.get(Empresa, id)
    if not e: raise HTTPException(404, "Empresa não encontrada")
    _grava_empresa(ctx.db, e, dados, ctx.u)
    ctx.db.commit()
    return empresa_json(e)


# ------------------------------------------------------------------- usuários
class UsuarioNovo(BaseModel):
    nome: str = Field(..., min_length=1, max_length=120)
    email: str = Field(..., min_length=3, max_length=160)
    empresa_id: int
    telefone: str | None = None
    responsavel: bool = Field(False, description="Cliente responsável: vê os chamados da empresa toda")
    boas_vindas: bool = Field(False, description="Manda o e-mail de boas-vindas com o link para definir a senha")


class UsuarioEdita(BaseModel):
    nome: str | None = Field(None, max_length=120)
    email: str | None = Field(None, max_length=160)
    empresa_id: int | None = None
    telefone: str | None = None
    responsavel: bool | None = None
    ativo: bool | None = None


def _perfil_cliente(db, responsavel: bool):
    return db.query(PerfilAcesso).filter(PerfilAcesso.nome == ("Cliente responsável" if responsavel else "Cliente")).all()


def _email_ok(db, email: str, id_atual: int = 0) -> str:
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(422, f"E-mail inválido: {email}")
    outro = db.query(Usuario).filter(Usuario.email == email).first()
    if outro and outro.id != id_atual:
        raise HTTPException(409, f"E-mail já cadastrado (usuário {outro.id}).")
    return email


@rota("get", "/usuarios", "usuarios:ler", "Lista usuários (email=, empresa_id=, busca=, tipo=clientes|equipe|todos)", "Cadastros")
def usuarios_listar(email: str = "", empresa_id: int = 0, busca: str = "", tipo: Literal["clientes", "equipe", "todos"] = "todos",
                    ativos: bool | None = None, limite: int = 200, pagina: int = 1, ctx: Ctx = Depends(escopo("usuarios:ler"))):
    perfil_permite(ctx.u, "usuarios.ler", "ler Usuários")
    q = sem_servico(ctx.db.query(Usuario)).filter(Usuario.excluido_em == None)
    if email.strip(): q = q.filter(Usuario.email == email.strip().lower())
    if empresa_id: q = q.filter(Usuario.empresa_id == empresa_id)
    if busca.strip():
        b = f"%{busca.strip()}%"
        q = q.filter(or_(Usuario.nome.ilike(b), Usuario.email.ilike(b), Usuario.login.ilike(b), Usuario.telefone.ilike(b)))
    equipe = [Perfil.gestor, Perfil.coordenador, Perfil.tecnico]
    if tipo == "clientes": q = q.filter(Usuario.perfil == Perfil.cliente)
    if tipo == "equipe": q = q.filter(Usuario.perfil.in_(equipe))
    if ativos is not None: q = q.filter(Usuario.ativo == ativos)
    limite, pagina = max(1, min(limite, 500)), max(1, pagina)
    total = q.count()
    itens = q.order_by(Usuario.nome).offset((pagina - 1) * limite).limit(limite).all()
    return {"total": total, "pagina": pagina, "limite": limite, "itens": [usuario_json(x) for x in itens]}


@rota("get", "/usuarios/{id}", "usuarios:ler", "Um usuário", "Cadastros")
def usuario_ler(id: int, ctx: Ctx = Depends(escopo("usuarios:ler"))):
    perfil_permite(ctx.u, "usuarios.ler", "ler Usuários")
    x = ctx.db.get(Usuario, id)
    if not x or eh_servico(x) or x.excluido_em: raise HTTPException(404, "Usuário não encontrado")
    return usuario_json(x)


@rota("post", "/usuarios", "usuarios:criar", "Cadastra usuário de cliente", "Cadastros", status_code=201)
def usuario_criar(dados: UsuarioNovo, ctx: Ctx = Depends(escopo("usuarios:criar"))):
    perfil_permite(ctx.u, "usuarios.criar", "cadastrar Usuários")
    db = ctx.db
    emp = db.get(Empresa, dados.empresa_id)
    if not emp: raise HTTPException(422, f"Empresa não encontrada: {dados.empresa_id}")
    email = _email_ok(db, dados.email)
    perfis = _perfil_cliente(db, dados.responsavel)
    senha = secrets.token_urlsafe(12)
    x = Usuario(nome=M.nome_exibicao(dados.nome, emp) or dados.nome.strip(), email=email, empresa_id=emp.id, perfil=Perfil.cliente,
                ve_empresa=dados.responsavel, telefone=(dados.telefone or "").strip() or None, senha_hash=S.hash_senha(senha), ativo=True)
    x.perfis = perfis
    x.login = S.sugerir_login(x, {l.lower() for (l,) in db.query(Usuario.login).filter(Usuario.login != None)})
    db.add(x); db.flush(); S.matrix_registrar(x, senha)
    if dados.boas_vindas:
        S.email_boas_vindas(x)
    db.commit()
    return usuario_json(x)


@rota("patch", "/usuarios/{id}", "usuarios:atualizar", "Edita usuário de cliente (só os campos enviados)", "Cadastros")
def usuario_editar(id: int, dados: UsuarioEdita, ctx: Ctx = Depends(escopo("usuarios:atualizar"))):
    perfil_permite(ctx.u, "usuarios.atualizar", "editar Usuários")
    db = ctx.db
    x = db.get(Usuario, id)
    if not x or eh_servico(x) or x.excluido_em: raise HTTPException(404, "Usuário não encontrado")
    if x.interno:
        raise HTTPException(403, "A API edita só usuários de clientes; técnicos são editados na Central.")
    v = dados.model_dump(exclude_unset=True)
    if v.get("email"): x.email = _email_ok(db, v["email"], x.id)
    if v.get("empresa_id"):
        if not db.get(Empresa, v["empresa_id"]): raise HTTPException(422, f"Empresa não encontrada: {v['empresa_id']}")
        x.empresa_id = v["empresa_id"]
    if v.get("nome"): x.nome = v["nome"].strip()
    if "telefone" in v: x.telefone = (v["telefone"] or "").strip() or None
    if v.get("responsavel") is not None and v["responsavel"] != bool(x.ve_empresa):
        x.ve_empresa = v["responsavel"]; x.perfis = _perfil_cliente(db, v["responsavel"])
    if v.get("ativo") is not None: x.ativo = v["ativo"]
    db.commit()
    return usuario_json(x)


# ------------------------------------------------------------------- cadastros de apoio
def _apoio(ctx: Ctx):
    exige_equipe(ctx.u)
    return ctx


@rota("get", "/tecnicos", "cadastros:ler", "Técnicos ativos da equipe, com os grupos", "Cadastros de apoio")
def tecnicos_listar(ctx: Ctx = Depends(escopo("cadastros:ler"))):
    _apoio(ctx)
    grupos = defaultdict(list)
    for m in ctx.db.query(GrupoMembro).all():
        grupos[m.usuario_id].append({"id": m.grupo.id, "nome": m.grupo.nome})
    return [{"id": t.id, "nome": t.nome, "email": t.email, "login": t.login, "telefone": t.telefone, "papel": t.papel, "grupos": grupos.get(t.id, [])}
            for t in M.tecnicos(ctx.db) if not eh_servico(t)]


@rota("get", "/grupos", "cadastros:ler", "Grupos de atendimento e membros", "Cadastros de apoio")
def grupos_listar(ctx: Ctx = Depends(escopo("cadastros:ler"))):
    _apoio(ctx)
    return [{"id": g.id, "nome": g.nome, "descricao": g.descricao, "modo": g.modo, "ativo": bool(g.ativo),
             "membros": [{"id": t.id, "nome": t.nome} for t in g.tecnicos]} for g in ctx.db.query(Grupo).order_by(Grupo.nome)]


@rota("get", "/categorias", "cadastros:ler", "Catálogo ITIL (só as folhas são escolhidas no chamado)", "Cadastros de apoio")
def categorias_listar(ativas: bool = True, so_folhas: bool = False, ctx: Ctx = Depends(escopo("cadastros:ler"))):
    _apoio(ctx)
    q = ctx.db.query(Categoria)
    if ativas: q = q.filter(Categoria.ativo == True)
    itens = [{"id": c.id, "nome": c.nome, "caminho": c.caminho, "pai_id": c.pai_id, "tipo": c.tipo, "folha": c.folha,
              "visivel_cliente": bool(c.visivel_cliente), "ativo": bool(c.ativo)} for c in q.order_by(Categoria.ordem, Categoria.nome)]
    itens = [c for c in itens if c["folha"] or not so_folhas]
    return sorted(itens, key=lambda c: c["caminho"].lower())


@rota("get", "/tipos-atividade", "cadastros:ler", "Tipos de atividade das tarefas", "Cadastros de apoio")
def tipos_atividade(ctx: Ctx = Depends(escopo("cadastros:ler"))):
    _apoio(ctx)
    return [{"id": t.id, "nome": t.nome, "ordem": t.ordem, "ativo": bool(t.ativo)} for t in ctx.db.query(TipoAtividade).order_by(TipoAtividade.ordem)]


@rota("get", "/situacoes", "cadastros:ler", "Situações, prioridades, urgências, impactos, tipos e origens", "Cadastros de apoio")
def situacoes(ctx: Ctx = Depends(escopo("cadastros:ler"))):
    _apoio(ctx)
    return {"situacoes": [{"chave": k, "nome": v, "ativa": S.status_ativo(k)} for k, v in STATUS_LABEL.items()],
            "prioridades": [{"chave": k, "nome": PRIORIDADE_LABEL[k]} for k in NIVEIS],
            "urgencias": [{"chave": k, "nome": PRIORIDADE_LABEL[k], "como_cliente_ve": URGENCIA_CLIENTE[k]} for k in NIVEIS],
            "impactos": [{"chave": k, "nome": IMPACTO_LABEL[k]} for k in NIVEIS],
            "tipos": [{"chave": k, "nome": v} for k, v in TIPO_LABEL.items()],
            "origens": [{"chave": k, "nome": v} for k, v in ORIGENS.items()]}


@rota("get", "/tipos-solucao", "cadastros:ler", "Tipos de solução ativos", "Cadastros de apoio")
def tipos_solucao(ctx: Ctx = Depends(escopo("cadastros:ler"))):
    _apoio(ctx)
    return [{"chave": k, "nome": n, "texto_padrao": t} for k, n, t in SOLUCAO_ATIVOS]


# ------------------------------------------------------------------- inventário e licenças
@rota("get", "/maquinas", "inventario:ler", "Computadores do inventário (empresa_id=, busca=)", "Inventário")
def maquinas_listar(empresa_id: int = 0, busca: str = "", ativos: bool = True, ctx: Ctx = Depends(escopo("inventario:ler"))):
    perfil_permite(ctx.u, "inventario", "ver o inventário")
    q = ctx.db.query(Maquina)
    if empresa_id: q = q.filter(Maquina.empresa_id == empresa_id)
    if ativos: q = q.filter(Maquina.ativo == True)
    if busca.strip():
        b = f"%{busca.strip()}%"
        q = q.filter(or_(Maquina.nome.ilike(b), Maquina.usuario.ilike(b), Maquina.serial.ilike(b), Maquina.ip.ilike(b)))
    return [{"id": m.id, "nome": m.nome, "empresa_id": m.empresa_id, "tipo": m.tipo, "fabricante": m.fabricante, "modelo": m.modelo,
             "serial": m.serial, "so": m.so, "so_versao": m.so_versao, "cpu": m.cpu, "ram_mb": m.ram_mb, "disco_gb": m.disco_gb, "ip": m.ip,
             "usuario": m.usuario, "dominio": m.dominio, "antivirus": m.antivirus, "ultimo_inventario": br(m.ultimo_inventario),
             "rustdesk_id": m.rustdesk_id, "ativo": bool(m.ativo)} for m in q.order_by(Maquina.nome).limit(2000)]


class LicencaDados(BaseModel):
    empresa_id: int | None = None
    produto: str | None = None
    edicao: str | None = None
    chave: str | None = None
    quantidade: int | None = None
    em_uso: int | None = None
    inicio: str | None = Field(None, description="AAAA-MM-DD")
    vencimento: str | None = Field(None, description="AAAA-MM-DD")
    fornecedor: str | None = None
    responsavel_email: str | None = None
    alerta_dias: int | None = None
    observacao: str | None = None
    ativo: bool | None = None


def _grava_licenca(db, l: Licenca, d: LicencaDados):
    v = d.model_dump(exclude_unset=True)
    if v.get("empresa_id") and not db.get(Empresa, v["empresa_id"]):
        raise HTTPException(422, f"Empresa não encontrada: {v['empresa_id']}")
    for campo, valor in v.items():
        if campo in ("inicio", "vencimento"):
            valor = dia(valor, campo) if valor else None
        setattr(l, campo, valor)


@rota("get", "/licencas", "licencas:ler", "Licenças (empresa_id=, vencendo_em_dias=)", "Inventário")
def licencas_listar(empresa_id: int = 0, vencendo_em_dias: int = 0, ativos: bool = True, ctx: Ctx = Depends(escopo("licencas:ler"))):
    perfil_permite(ctx.u, "licencas.ler", "ler Licenças")
    q = ctx.db.query(Licenca)
    if empresa_id: q = q.filter(Licenca.empresa_id == empresa_id)
    if ativos: q = q.filter(Licenca.ativo == True)
    if vencendo_em_dias: q = q.filter(Licenca.vencimento <= date.today() + timedelta(days=vencendo_em_dias))
    emp = {e.id: e for e in ctx.db.query(Empresa)}
    return [{**licenca_json(l), "empresa": empresa_curta(emp.get(l.empresa_id))} for l in q.order_by(Licenca.vencimento)]


@rota("post", "/licencas", "licencas:criar", "Cadastra licença", "Inventário", status_code=201)
def licenca_criar(dados: LicencaDados, ctx: Ctx = Depends(escopo("licencas:criar"))):
    perfil_permite(ctx.u, "licencas.criar", "cadastrar Licenças")
    if not dados.empresa_id or not dados.chave or not dados.vencimento:
        raise HTTPException(422, "empresa_id, chave e vencimento são obrigatórios.")
    l = Licenca(ativo=True)
    _grava_licenca(ctx.db, l, dados)
    ctx.db.add(l); ctx.db.commit()
    return {**licenca_json(l), "empresa": empresa_curta(ctx.db.get(Empresa, l.empresa_id))}


@rota("patch", "/licencas/{id}", "licencas:atualizar", "Edita licença (só os campos enviados)", "Inventário")
def licenca_editar(id: int, dados: LicencaDados, ctx: Ctx = Depends(escopo("licencas:atualizar"))):
    perfil_permite(ctx.u, "licencas.atualizar", "editar Licenças")
    l = ctx.db.get(Licenca, id)
    if not l: raise HTTPException(404, "Licença não encontrada")
    _grava_licenca(ctx.db, l, dados)
    ctx.db.commit()
    return {**licenca_json(l), "empresa": empresa_curta(ctx.db.get(Empresa, l.empresa_id))}


M.app.mount("/api/v1", api)


# =====================================================================================================================
# tela: Configuração › API e integrações (só gestor)
# =====================================================================================================================
def rotas_documentadas():
    """(método, caminho, resumo, escopo) de cada rota, para a tabela "Como usar"."""
    sch = api.openapi()
    ordem = {"Geral": 0, "Chamados": 1, "Relatórios": 2, "Cadastros": 3, "Cadastros de apoio": 4, "Inventário": 5}
    out = []
    for caminho, metodos in sch["paths"].items():
        for metodo, op in metodos.items():
            out.append((ordem.get((op.get("tags") or [""])[0], 9), metodo.upper(), caminho, op.get("summary", ""), op.get("x-escopo", "—")))
    return [r[1:] for r in sorted(out, key=lambda r: r[0])]


def _ctx_tela(db, u, **extra):
    chaves = db.query(ChaveApi).order_by(ChaveApi.revogada_em.isnot(None), ChaveApi.criado_em.desc()).all()
    pessoas = sem_servico(db.query(Usuario)).filter(Usuario.ativo == True, Usuario.excluido_em == None,
                                                     Usuario.perfil.in_([Perfil.gestor, Perfil.coordenador, Perfil.tecnico])).order_by(Usuario.nome).all()
    perfis = db.query(PerfilAcesso).filter(PerfilAcesso.ativo == True).order_by(PerfilAcesso.nome).all()
    matriz = {a: {} for a in AREAS}
    for k, (area, acao, desc) in ESCOPOS_API.items():
        matriz[area][acao] = (k, desc)
    return dict(chaves=chaves, pessoas=pessoas, perfis=perfis, matriz=matriz, ESCOPOS=ESCOPOS_API, VALIDADES=VALIDADES,
                rotas=rotas_documentadas(), base=f"{S.APP_URL}/api/v1", **extra)


@M.app.get("/admin/api", response_class=HTMLResponse)
def tela_api(request: Request, editar: int = 0, ok: str = "", u: Usuario = Depends(M.exige_gestor), db: Session = Depends(M.get_db)):
    return M.render(request, "api.html", u, db, **_ctx_tela(db, u, editar=editar, ok=ok))


def _escopos_do_form(form) -> str:
    return ",".join(k for k in ESCOPOS_API if k in form.getlist("escopos"))


def _ips_do_form(texto: str) -> str | None:
    lista = []
    for r in re.split(r"[,;\s]+", texto or ""):
        if not r: continue
        try: ipaddress.ip_network(r, strict=False)
        except ValueError: raise HTTPException(400, f"IP ou rede inválida: {r}")
        lista.append(r)
    return ",".join(lista)[:500] or None


@M.app.post("/admin/api/chaves", response_class=HTMLResponse)
async def tela_api_criar(request: Request, u: Usuario = Depends(M.exige_gestor), db: Session = Depends(M.get_db)):
    form = await request.form()
    nome = str(form.get("nome", "")).strip()[:120]
    if not nome:
        raise HTTPException(400, "Dê um nome à chave.")
    escopos = _escopos_do_form(form)
    if not escopos:
        raise HTTPException(400, "Marque pelo menos uma permissão.")
    if str(form.get("modo")) == "usuario":
        dono = db.get(Usuario, int(form.get("usuario_id") or 0))
        if not dono or not dono.ativo or eh_servico(dono):
            raise HTTPException(400, "Escolha a pessoa em nome de quem a chave age.")
        servico = False
    else:
        perfil = db.get(PerfilAcesso, int(form.get("perfil_id") or 0))
        if not perfil:
            raise HTTPException(400, "Escolha o perfil da conta de serviço.")
        nome_conta = str(form.get("nome_conta", "")).strip()[:120] or nome
        sufixo = secrets.token_hex(3)
        slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", nome_conta).encode("ascii", "ignore").decode().lower()).strip("-")[:40] or "chave"
        dono = Usuario(nome=nome_conta, email=f"api.{slug}.{sufixo}{EMAIL_SERVICO}", login=f"{LOGIN_SERVICO}{slug}.{sufixo}",
                       senha_hash=S.hash_senha(secrets.token_urlsafe(32)), perfil=Perfil.cliente, ativo=False,
                       preferencias='{"conta_servico": true}')
        dono.perfis = [perfil]
        db.add(dono); db.flush()
        servico = True
    bruta = PREFIXO_CHAVE + secrets.token_urlsafe(32)
    dias = int(form.get("validade") or 0) if str(form.get("validade") or "0") in VALIDADES else 365
    ch = ChaveApi(nome=nome, descricao=str(form.get("descricao", "")).strip()[:300] or None, prefixo=bruta[:10], hash=hash_chave(bruta),
                  escopos=escopos, usuario_id=dono.id, conta_servico=servico, ips=_ips_do_form(str(form.get("ips", ""))),
                  criado_por_id=u.id, expira_em=datetime.utcnow() + timedelta(days=dias) if dias else None)
    db.add(ch); db.commit()
    # a chave aparece só agora, na própria resposta (nada de colocar na URL)
    return M.render(request, "api.html", u, db, **_ctx_tela(db, u, nova_chave=bruta, nova=ch))


@M.app.post("/admin/api/chaves/{kid}")
async def tela_api_editar(kid: int, request: Request, u: Usuario = Depends(M.exige_gestor), db: Session = Depends(M.get_db)):
    ch = db.get(ChaveApi, kid)
    if not ch: raise HTTPException(404, "Chave não encontrada")
    form = await request.form()
    escopos = _escopos_do_form(form)
    if not escopos:
        raise HTTPException(400, "Marque pelo menos uma permissão (ou revogue a chave).")
    ch.nome = str(form.get("nome", "")).strip()[:120] or ch.nome
    ch.descricao = str(form.get("descricao", "")).strip()[:300] or None
    ch.escopos, ch.ips = escopos, _ips_do_form(str(form.get("ips", "")))
    if ch.conta_servico and form.get("perfil_id"):
        perfil = db.get(PerfilAcesso, int(form.get("perfil_id")))
        if perfil: ch.usuario.perfis = [perfil]
    db.commit()
    return RedirectResponse("/admin/api?ok=salva", status_code=303)


@M.app.post("/admin/api/chaves/{kid}/revogar")
def tela_api_revogar(kid: int, u: Usuario = Depends(M.exige_gestor), db: Session = Depends(M.get_db)):
    ch = db.get(ChaveApi, kid)
    if ch and not ch.revogada_em:
        ch.revogada_em = datetime.utcnow(); db.commit()
    return RedirectResponse("/admin/api?ok=revogada", status_code=303)


@M.app.post("/admin/api/chaves/{kid}/excluir")
def tela_api_excluir(kid: int, u: Usuario = Depends(M.exige_gestor), db: Session = Depends(M.get_db)):
    """Só chave revogada ou expirada some da lista. A conta de serviço fica (inativa) porque assina o histórico dos chamados."""
    ch = db.get(ChaveApi, kid)
    if ch and ch.situacao != "ativa":
        db.delete(ch); db.commit()
    return RedirectResponse("/admin/api?ok=excluida", status_code=303)
