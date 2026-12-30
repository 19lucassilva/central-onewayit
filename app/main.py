import threading
import json, logging, os, re, secrets, uuid

import httpx
from collections import defaultdict
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

import busca as B
import i18n
import fechamento as FECH
import painel_inicio as PI
import catalogo
import migracao
import inventario as INV
import auditoria as AUD
import transcricao as TR
import whatsapp as WA
import whatsapp_uso as WU
import atendimento_wa as AW
import services as S
from models import (nome_exibicao, ACOES as ACOES_DIREITO, DIREITOS, MODULOS, STATUS_GLPI, UsuarioPerfil, DOMINIOS_EQUIPE, PERMISSOES, PERFIS_PADRAO, BuscaSalva, PerfilAcesso, MODOS_GRUPO, ORIGENS_CANAIS, Formulario, Grupo, GrupoMembro, ModeloSolucao, ModeloTarefa, Pergunta, Regra,
                    IMPACTO_LABEL, NIVEIS, ORIGENS, PERFIL_LABEL, PRIORIDADE_LABEL, PRIORIDADES, SOLUCAO_TIPOS, STATUS_LABEL,
                    TIPO_LABEL, URGENCIA_CLIENTE, Anexo, Categoria, Chamado, Empresa, Evento, Licenca, Local, Maquina,
                    Mensagem, Participante, Perfil, Recorrencia, SessionLocal, Status, Tarefa, TipoAtividade, Usuario, init_db,
                    BLOCOS_PESSOAL, AvisoWhatsapp, FormularioEnvio, FormularioHistorico, EnvioEmail, FechamentoHoras, Auditoria, TipoSolucao, SOLUCAO_ATIVOS, SOLUCAO_FIXOS,
                    Sugestao, SUGESTAO_STATUS, SUGESTAO_TIPO)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("central")

ANEXOS = Path(os.environ.get("ANEXOS_DIR", "./data/anexos")); ANEXOS.mkdir(parents=True, exist_ok=True)
MAX_ANEXO = 25 * 1024 * 1024
FUSO = timedelta(hours=3)   # America/Sao_Paulo (sem horário de verão)

app = FastAPI(title=S.APP_NOME, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory="static"), name="static")
app.add_middleware(AUD.AuditoriaMiddleware)   # Auditoria › Acessos e alterações
tpl = Jinja2Templates(directory="templates")
tpl.env.globals.update(APP_NOME=S.APP_NOME, APP_URL=S.APP_URL, STATUS_LABEL=STATUS_LABEL, PRIORIDADES=PRIORIDADES,
                       PRIORIDADE_LABEL=PRIORIDADE_LABEL, MATRIX_ON=S.MATRIX_ON, MATRIX_URL=os.environ.get("MATRIX_URL", ""),
                       NIVEIS=NIVEIS, URGENCIA_CLIENTE=URGENCIA_CLIENTE, IMPACTO_LABEL=IMPACTO_LABEL, TIPO_LABEL=TIPO_LABEL,
                       ORIGENS=ORIGENS, SOLUCAO_TIPOS=SOLUCAO_TIPOS, SOLUCAO_ATIVOS=SOLUCAO_ATIVOS, PERFIL_LABEL=PERFIL_LABEL,
                       ORIGENS_CANAIS=ORIGENS_CANAIS, MODOS_GRUPO=MODOS_GRUPO, CAMPOS_BUSCA=B.CAMPOS, OPERADORES=B.OPERADORES,
                       LIGACOES=B.LIGACOES, PERMISSOES=PERMISSOES, TIPOS_EVENTO=S.TIPOS_EVENTO)


def fmt(dt, com_hora=True):
    if not dt:
        return ""
    if isinstance(dt, date) and not isinstance(dt, datetime):
        return dt.strftime("%d/%m/%Y")
    return (dt - FUSO).strftime("%d/%m/%Y %H:%M" if com_hora else "%d/%m/%Y")


def relativo(dt):
    if not dt:
        return ""
    d = datetime.utcnow() - dt
    if d < timedelta(minutes=1): return "agora"
    if d < timedelta(hours=1): return f"há {int(d.total_seconds() // 60)} min"
    if d < timedelta(days=1): return f"há {int(d.total_seconds() // 3600)} h"
    return fmt(dt, False)


def horas(min_):
    min_ = int(min_ or 0)
    return f"{min_ // 60}h {min_ % 60:02d}" if min_ else "0h 00"


# duração das tarefas (padrão OneWay IT, 15/10/2026): 5, 10 e 15 min, de 10 em 10 min até 10 h, depois de hora em hora; mínimo 5 min
DURACAO_MIN = 0   # 0 min: tarefa só de registro, sem tempo (03/11/2026)
DURACOES = [0, 5, 10, 15] + list(range(20, 601, 10)) + list(range(660, 24 * 60 + 1, 60))


def rotulo_duracao(m):
    m = int(m or 0)
    return f"{m} min" if m < 60 else f"{m // 60}h" + (f"{m % 60:02d}" if m % 60 else "")


def opcoes_duracao(atual=None):
    """Valores do seletor; um valor antigo fora do padrão (ex.: 15 min importado do GLPI) continua na lista para não mudar sozinho."""
    lista = list(DURACOES)
    if atual is not None and int(atual) not in lista: lista = sorted(lista + [int(atual)])
    return [(m, rotulo_duracao(m)) for m in lista]


def duracao(minutos=0, h=0, m=0):
    """Minutos do formulário (seletor novo; h/min antigos ainda aceitos); 0 min vale (tarefa sem tempo)."""
    total = int(minutos or 0) or max(0, int(h or 0)) * 60 + max(0, int(m or 0))
    return max(DURACAO_MIN, total)


def mb(v):
    v = float(v or 0)
    return f"{v / 1024:.0f} GB" if v >= 1024 else f"{v:.0f} MB"


tpl.env.filters.update(fmt=fmt, relativo=relativo, horas=horas, mb=mb, email_limpo=S.limpar_texto_email)


def corpo_com_imagens(msg):
    """Texto do acompanhamento com as imagens do e-mail no lugar delas (⟦imagem:cid⟧ → miniatura); o resto vai escapado."""
    from markupsafe import Markup
    texto = S.limpar_texto_email(msg.corpo or "")
    por_cid = {a.content_id: a for a in (msg.anexos or []) if a.content_id}
    partes, pos = [], 0
    for m in S._TOKEN_IMG.finditer(texto):
        partes.append(escape(texto[pos:m.start()]))
        a = por_cid.get(m.group(1))
        if a:
            partes.append(f'<a href="/anexos/{a.id}" target="_blank" class="img-email"><img src="/anexos/{a.id}?previa=1" alt="" loading="lazy"></a>')
        pos = m.end()
    partes.append(escape(texto[pos:]))
    return Markup("".join(partes))


tpl.env.globals["corpo_com_imagens"] = corpo_com_imagens
tpl.env.globals.update(t=i18n.t, IDIOMAS=i18n.IDIOMAS, MODULOS=MODULOS, ACOES=ACOES_DIREITO)
tpl.env.globals["opcoes_duracao"] = opcoes_duracao


class _StatusLigado:
    """Nos modelos: {% if STATUS_ON.planejado %} — status desativado em Configuração › Status some dos botões e listas."""
    def __getattr__(self, chave): return S.status_ativo(chave)


tpl.env.globals["STATUS_ON"] = _StatusLigado()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def usuario_atual(request: Request, db: Session = Depends(get_db)) -> Usuario | None:
    uid, fixa, _ = S.sessao(request.cookies.get("sessao", ""))
    u = db.get(Usuario, uid) if uid else None
    if u and fixa and not u.prefs.get("sessao_fixa"):   # tiraram a sessão fixa do usuário: o cookie antigo deixa de valer
        u = None
    if u:
        # perfil escolhido no topo (cookie da sessão) ou o padrão de Minhas configurações
        try: pid = int(request.cookies.get("perfil") or u.prefs.get("perfil") or 0)
        except ValueError: pid = 0
        u.perfil_ativo_id = pid if any(p.id == pid for p in u.perfis) else None
        if pid and not u.perfil_ativo_id and u.gestor_real:   # gestor testando um perfil que não é dele
            teste = db.get(PerfilAcesso, pid)
            u.perfil_teste = teste if teste and teste.ativo else None
    return u


def _meus_chamados_ids(db, u):
    """Chamados em que a pessoa é técnica ou participa (o sino do topo mostra só o que é dela)."""
    ids = {c for (c,) in db.query(Chamado.id).filter(Chamado.tecnico_id == u.id)}
    ids |= {c for (c,) in db.query(Participante.chamado_id).filter(Participante.usuario_id == u.id)}
    return list(ids)


def entidade(request: Request, u: Usuario | None) -> int:
    """Empresa ativa escolhida no topo (GLPI: entidade). 0 = todas. Só vale para a equipe."""
    if not u or not u.interno:
        return 0
    v = request.cookies.get("entidade")
    try: return int(v if v is not None else u.prefs.get("entidade") or 0)
    except ValueError: return 0


SO_DASHBOARDS = ("/dashboards", "/tv", "/conta", "/trocar-senha", "/sair")   # o que abre para o perfil só de Dashboards


def exige(request: Request, db: Session = Depends(get_db)) -> Usuario:
    u = usuario_atual(request, db)
    if not u or not u.ativo:
        raise HTTPException(status_code=303, headers={"Location": "/entrar"})
    if S.precisa_trocar_senha(u):   # entrou com a senha temporária: nada abre antes de definir a própria
        raise HTTPException(status_code=303, headers={"Location": "/trocar-senha"})
    if u.so_dashboards and not request.url.path.startswith(SO_DASHBOARDS):
        raise HTTPException(status_code=303, headers={"Location": "/dashboards"})
    return u


def exige_interno(u: Usuario = Depends(exige)) -> Usuario:
    if not u.interno:
        raise HTTPException(403, "Área da equipe técnica")
    return u


def exige_coord(u: Usuario = Depends(exige)) -> Usuario:
    if not u.coordena:
        raise HTTPException(403, "Área da gestão e coordenação")
    return u


def exige_perm(perm: str):
    def dep(u: Usuario = Depends(exige)) -> Usuario:
        if not u.pode(perm):
            raise HTTPException(403, f"Seu perfil não permite: {PERMISSOES.get(perm, perm).lower()}")
        return u
    return dep


def _checa(u: Usuario, modulo: str, *acoes: str):
    """403 se o perfil não tiver nenhuma das ações no módulo (direitos no estilo do GLPI, Configuração › Perfis)."""
    if not any(u.pode(f"{modulo}.{a}") for a in acoes):
        nome = MODULOS.get(modulo, ("", modulo))[1]
        raise HTTPException(403, f"Seu perfil não permite {' ou '.join(ACOES_DIREITO[a].lower() for a in acoes)} em {nome}")


def exige_direito(modulo: str, *acoes: str):
    def dep(u: Usuario = Depends(exige)) -> Usuario:
        _checa(u, modulo, *acoes)
        return u
    return dep


def exige_gestor(u: Usuario = Depends(exige)) -> Usuario:
    if not u.gestor:
        raise HTTPException(403, "Área do gestor")
    return u


def contadores(db, u: Usuario) -> dict:
    """Números do menu lateral."""
    if not u or not u.interno:
        return {}
    abertos = [Status.novo, Status.em_atendimento, Status.planejado, Status.aguardando_cliente]
    lim = date.today() + timedelta(days=30)
    return {
        "atendendo": db.query(Chamado).filter(Chamado.tecnico_id == u.id, Chamado.status.in_(abertos)).count(),
        "sem_dono": db.query(Chamado).filter(Chamado.tecnico_id == None, Chamado.status.in_(abertos)).count(),
        "grupo": db.query(Chamado).filter(Chamado.tecnico_id == None, Chamado.status.in_(abertos),
                                          Chamado.grupo_id.in_(meus_grupos(db, u) or [0])).count(),
        "wa_pendentes": wa_pendentes(db) if u.pode("conversas.ler") else 0,
        "licencas": db.query(Licenca).filter(Licenca.ativo == True, Licenca.vencimento <= lim).count(),
        "horas_hoje": db.query(func.coalesce(func.sum(Tarefa.minutos), 0)).join(Chamado, Chamado.id == Tarefa.chamado_id).filter(
            Tarefa.tecnico_id == u.id, Tarefa.inicio >= datetime.combine((datetime.utcnow() - FUSO).date(), datetime.min.time()) + FUSO).scalar() or 0,
    }


def wa_pendentes(db) -> int:
    """Conversas do WhatsApp com mensagem não lida ou esperando alguém da equipe assumir (número no menu)."""
    C = AW.ConversaWa
    return db.query(C).filter((C.nao_lidas > 0) | (C.estado == "aguardando")).count()


def meus_grupos(db, u: Usuario) -> list[int]:
    return [m.grupo_id for m in db.query(GrupoMembro).filter(GrupoMembro.usuario_id == u.id)]


def render(request, nome, u=None, db=None, **ctx):
    idioma = (u.prefs.get("idioma") if u else None) or request.cookies.get("idioma") or "pt"
    i18n.usar(idioma)
    cont = contadores(db, u) if db is not None else {}
    topo = {}
    if u is not None and db is not None and (u.interno or u.gestor_real):
        ent = entidade(request, u)
        topo = {"empresas_topo": _empresas(db), "entidade_atual": db.get(Empresa, ent) if ent else None,
                "perfis_topo": (db.query(PerfilAcesso).filter(PerfilAcesso.ativo == True).order_by(PerfilAcesso.nome).all() if u.gestor_real
                                else [p for p in u.perfis if p.ativo]), "login_em": S.login_em(request.cookies.get("sessao", "")),
                "fech_alertas": FECH.alertas(db, u), "fech_conf": FECH.conf(db), "fech_reembolso": FECH.emails_reembolso(FECH.conf(db)),
                "sino": PI.atividades(db, 8, ent, _meus_chamados_ids(db, u))}
    return tpl.TemplateResponse(request, nome, {"u": u, "agora": datetime.utcnow(), "cont": cont, "prefs": u.prefs if u else {},
                                                "APP_VERSAO": S.APP_VERSAO, "APP_VERSAO_DATA": S.APP_VERSAO_DATA, "NOVIDADES": S.NOVIDADES, "VERSOES": S.VERSOES, "APP_ATUALIZADA": S.APP_ATUALIZADA,
                                                "IDIOMA": i18n.atual(), "HTML_LANG": i18n.HTML_LANG[i18n.atual()],
                                                **topo, **ctx})


def tecnicos(db):
    return db.query(Usuario).filter(Usuario.perfil.in_([Perfil.gestor, Perfil.coordenador, Perfil.tecnico]), Usuario.ativo == True) \
             .order_by(Usuario.nome).all()


def pode_ver(u: Usuario, ch: Chamado) -> bool:
    if u.interno: return True
    if ch.solicitante_id == u.id: return True
    if u.ve_empresa_toda and ch.empresa_id == u.empresa_id: return True
    return any(p.usuario_id == u.id for p in ch.participantes)


def pega(db, cid: int, u: Usuario) -> Chamado:
    ch = db.get(Chamado, cid)
    if not ch or not pode_ver(u, ch):
        raise HTTPException(404, "Chamado não encontrado")
    return ch


async def salvar_anexos(db, msg, arquivos: list[UploadFile]):
    """msg pode ser Mensagem ou Tarefa."""
    eh_tarefa = isinstance(msg, Tarefa)
    for f in arquivos or []:
        if not f or not f.filename:
            continue
        dados = await f.read()
        if len(dados) > MAX_ANEXO:
            raise HTTPException(413, f"{f.filename}: arquivo maior que 25 MB")
        nome = re.sub(r"[^\w.\-]+", "_", f.filename)[:120]
        caminho = ANEXOS / f"{msg.chamado_id}" / f"{uuid.uuid4().hex}_{nome}"
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(dados)
        a = Anexo(mensagem_id=None if eh_tarefa else msg.id, tarefa_id=msg.id if eh_tarefa else None, nome=f.filename,
                  mime=f.content_type, tamanho=len(dados), caminho=str(caminho))
        TR.marcar(a); db.add(a)


def tem_arquivo(arquivos):
    return any(f and f.filename for f in (arquivos or []))


def dispositivo(ua: str) -> str:
    ua = ua or ""
    so = ("Windows" if "Windows" in ua else "Android" if "Android" in ua else "iPhone" if "iPhone" in ua else
          "iPad" if "iPad" in ua else "macOS" if "Mac OS X" in ua else "Linux" if "Linux" in ua else "")
    nav = ("Edge" if "Edg/" in ua else "Opera" if "OPR/" in ua else "Chrome" if "Chrome/" in ua else "Firefox" if "Firefox/" in ua else
           "Safari" if "Safari/" in ua else "")
    return " · ".join(x for x in (nav, so) if x) or ua[:80]


def ip_cliente(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "")
    return (xff.split(",")[0].strip() if xff else (request.client.host if request.client else ""))[:60]


def categorias_json(db, cliente: bool):
    """Árvore para os seletores: [{id, nome, tipo, desc, itens:[{id, caminho, tipo}]}] — só folhas ativas."""
    raizes = db.query(Categoria).filter(Categoria.pai_id == None, Categoria.ativo == True).order_by(Categoria.ordem, Categoria.nome).all()
    saida = []
    for r in raizes:
        if cliente and not r.visivel_cliente:
            continue
        itens = []
        def desce(c, prefixo):
            for f in c.filhos:
                if not f.ativo or (cliente and not f.visivel_cliente):
                    continue
                nome = f"{prefixo}{f.nome}"
                if f.folha:
                    itens.append({"id": f.id, "nome": nome, "tipo": f.tipo})
                else:
                    desce(f, nome + " › ")
        desce(r, "")
        if itens:
            saida.append({"id": r.id, "nome": r.nome, "desc": r.descricao or "", "itens": itens})
    return saida


def participa(db, u: Usuario, ch: Chamado, papel: str):
    if u.id in (ch.solicitante_id,) and papel == "observador":
        return
    if papel == "tecnico" and ch.tecnico_id == u.id:
        return
    if not any(p.usuario_id == u.id and p.papel == papel for p in ch.participantes):
        ch.participantes.append(Participante(usuario_id=u.id, papel=papel))


# ---------------- inicialização ----------------
@app.on_event("startup")
def startup():
    migracao.migrar()
    threading.Thread(target=AW.aquecer_ia, daemon=True).start()   # deixa o Llama carregado
    S.aplicar_status()
    S.aplicar_solucoes()
    db = SessionLocal()
    try:
        catalogo.semear(db); db.flush()
        if not db.query(Usuario).count():
            emp = db.query(Empresa).filter(Empresa.nome == "OneWay IT").first()
            if not emp:
                emp = Empresa(nome="OneWay IT", dominios="onewayit.com.br", tag_inventario="OW"); db.add(emp); db.flush()
            adm = Usuario(empresa_id=emp.id, nome=os.environ.get("ADMIN_NOME", "Gestor"),
                          email=os.environ.get("ADMIN_EMAIL", "admin@localhost").lower(),
                          senha_hash=S.hash_senha(os.environ.get("ADMIN_SENHA", "admin123")), perfil=Perfil.gestor)
            db.add(adm); log.info("primeiro acesso: gestor %s criado", adm.email)
        if not db.query(PerfilAcesso).count():
            for nome, perms in PERFIS_PADRAO.items():
                db.add(PerfilAcesso(nome=nome, permissoes=",".join(perms)))
            db.flush()
        pf = {p.nome: p for p in db.query(PerfilAcesso)}
        for x in db.query(Usuario).all():
            if not x.perfis:
                nome = {"gestor": "Gestor", "coordenador": "Analista", "tecnico": "Assistente"}.get(x.perfil.value) \
                    or ("Cliente responsável" if x.ve_empresa else "Cliente")
                if nome in pf: x.perfis.append(pf[nome])
        db.flush(); S.padronizar_logins(db)
        ow = db.query(Empresa).filter(Empresa.nome == "OneWay IT").first()
        if ow and not ow.tag_inventario:
            ow.tag_inventario = "OW"
        for e in db.query(Empresa).filter(Empresa.token_agente == None).all():
            e.token_agente = secrets.token_urlsafe(18)
        db.commit()
        n = S.sincronizar_pausas(db)   # SLA parado nos Pendentes (inclusive os que vieram do GLPI)
        if n: log.info("SLA: pausa acertada em %s chamados", n)
    finally:
        db.close()
    app.state.sched = BackgroundScheduler(timezone="UTC")
    if S.MODO_COPIA:   # cópia interna: os jobs ficam cadastrados mas o agendador não liga (nada de recorrência, caixa suporte@ ou aviso)
        log.warning("MODO_COPIA=1: agendador desligado, sem envio de e-mail e WhatsApp")
    else:
        app.state.sched.start()
    agendar()
    if not S.MODO_COPIA:   # instância "central" da Evolution e o webhook das conversas (tenta de novo enquanto a Evolution sobe)
        def _wa():
            import time as _t
            for _ in range(20):
                r = AW.garantir_instancia(); log.info("whatsapp atendimento: %s", r)
                if "indisponível" not in r: break
                _t.sleep(15)
        threading.Thread(target=_wa, daemon=True).start()


ACOES = {"recorrencias": "Gerar chamados das recorrências", "fechar": "Fechar solucionados sem recusa do cliente",
         "pendentes": "Finalizar pendentes sem retorno do cliente",
         "licencas": "Alertar licenças a vencer", "caixa": "Ler a caixa do SAC (e-mail → chamado)"}   # OCS fora do menu (Ativos desligado)


def agendar():
    """(Re)programa as ações automáticas conforme Configuração › Ações automáticas."""
    sched, a = app.state.sched, S.cfg("automaticas")
    for j in sched.get_jobs():
        j.remove()
    if a["recorrencias"]["ativo"]:   # todo dia às 7h (Brasília), gerando o que vence no dia
        sched.add_job(S.executar_recorrencias, "cron", hour=(int(a["recorrencias"].get("hora", 7)) + 3) % 24, minute=0, id="recorrencias",
                      kwargs={"dia_todo": True})
    if a["fechar"]["ativo"]:
        sched.add_job(S.fechar_resolvidos, "interval", minutes=15, id="fechar")
    if a["pendentes"]["ativo"]:
        sched.add_job(S.finalizar_pendentes, "interval", minutes=15, id="pendentes")
    if a["licencas"]["ativo"]:
        sched.add_job(S.alertar_licencas, "cron", hour=(int(a["licencas"]["hora"]) + 3) % 24, minute=0, id="licencas")
    if a["ocs"]["ativo"] and INV.OCS_ON:
        sched.add_job(INV.sincronizar_ocs, "interval", minutes=max(10, int(a["ocs"]["minutos"])), id="ocs",
                      next_run_time=datetime.utcnow() + timedelta(seconds=40))
    ent = S.cfg("email_entrada")
    if a["caixa"]["ativo"] and (ent.get("ativo") or os.environ.get("GRAPH_CLIENT_ID")):
        sched.add_job(S.ler_caixa_sac, "interval", minutes=max(1, int(a["caixa"]["minutos"])), id="caixa")
    sched.add_job(WA.gerar_avisos, "interval", minutes=1, id="whatsapp", max_instances=1, coalesce=True)
    import pesquisa as PQ
    sched.add_job(PQ.enviar_nps, "cron", hour=(PQ.PADRAO["nps_hora"] + 3) % 24, minute=0, id="nps")   # 10h: só envia no dia do NPS do trimestre
    import tria as TRIA
    sched.add_job(TRIA.atribuir_parados, "interval", minutes=1, id="tria_atribuir", max_instances=1, coalesce=True)   # ninguém assumiu: 40% da 1ª resposta (máx. 2h úteis)
    sched.add_job(TR.transcrever_pendentes, "interval", seconds=20, id="transcricao", max_instances=1, coalesce=True)
    sched.add_job(esvaziar_lixeira, "cron", hour=6, minute=30, id="lixeira")
    import comunicados as COM
    sched.add_job(COM.enviar_pendentes, "interval", minutes=2, id="comunicados", max_instances=1, coalesce=True)   # aprovados cuja hora chegou
    sched.add_job(S.limpar_evidencias_verificacao, "cron", hour=6, minute=50, id="evidencias")   # 03h50 de Brasília: evidências das verificações ficam 15 dias
    sched.add_job(S.limpar_auditoria, "cron", hour=6, minute=45, id="auditoria")   # 03h45 de Brasília: auditoria guarda 1 ano   # 03h30 de Brasília: apaga o que passou de 30 dias


# ---------------- acesso ----------------
@app.get("/entrar", response_class=HTMLResponse)
def entrar_form(request: Request, erro: str = "", aviso: str = ""):
    return render(request, "entrar.html", erro=erro, aviso=aviso)


@app.post("/entrar")
def entrar(request: Request, email: str = Form(...), senha: str = Form(...), db: Session = Depends(get_db)):
    ident = email.strip().lower()
    u = db.query(Usuario).filter(or_(Usuario.email == ident, func.lower(Usuario.login) == ident)).first()
    normal = bool(u and u.ativo and S.confere_senha(senha, u.senha_hash))
    temporaria = bool(u and u.ativo and not normal and S.confere_senha_temporaria(u, senha))
    if not (normal or temporaria):
        motivo = "usuário não encontrado" if not u else "usuário desativado" if not u.ativo else "senha incorreta"
        S.auditar("acesso", "login falhou", f"Entrar · {motivo}", usuario=u, caminho="/entrar", metodo="POST", resultado=401,
                  ip=_ip(request), email=ident, detalhe={"login informado": ident})
        return render(request, "entrar.html", aviso="", erro=(
            "Não encontramos esse usuário ou e-mail. Use o e-mail corporativo ou o usuário informado pela OneWay IT." if not u else
            "Esta conta está desativada. Fale com a OneWay IT pelo sac@onewayit.com.br." if not u.ativo else
            "Senha incorreta. Se não lembrar, use “esqueci minha senha”."))
    if temporaria:
        S.marcar_troca_senha(u, exigir=True); db.commit()
    elif S.precisa_trocar_senha(u) or "senha_temp_hash" in (u.preferencias or ""):
        S.marcar_troca_senha(u, exigir=False); db.commit()   # lembrou a senha antiga: a temporária deixa de valer
    S.auditar("acesso", "login", "Entrar" + (" · senha temporária" if temporaria else ""), usuario=u, caminho="/entrar",
              metodo="POST", resultado=303, ip=_ip(request))
    sugerir = not temporaria and not u.gestor_real and not S.senha_propria(u)   # primeiro acesso: sugere definir a própria senha
    r = RedirectResponse("/trocar-senha" if temporaria else "/trocar-senha?sugestao=1" if sugerir else "/", status_code=303)
    fixa = bool(u.prefs.get("sessao_fixa"))
    r.set_cookie("sessao", S.token_sessao(u.id, fixa), httponly=True, samesite="lax", max_age=S.SESSAO_FIXA_SEG if fixa else S.SESSAO_SEG,
                 secure=S.APP_URL.startswith("https"))
    mt = S.matrix_login(u, senha)
    if mt:
        r.set_cookie("mx", mt, httponly=False, samesite="lax", max_age=8 * 3600, secure=S.APP_URL.startswith("https"))
    return r


def _ip(request: Request) -> str:
    return (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else ""))


@app.get("/sair")
def sair(request: Request):
    uid = S.uid_do_token(request.cookies.get("sessao", ""))
    if uid:
        S.auditar("acesso", "saiu", "Sair", usuario_id=uid, caminho="/sair", metodo="GET", resultado=303, ip=_ip(request))
    r = RedirectResponse("/entrar", status_code=303); r.delete_cookie("sessao"); r.delete_cookie("mx"); return r


@app.post("/esqueci")
def esqueci(request: Request, email: str = Form(...), db: Session = Depends(get_db)):
    ident = email.strip().lower()
    u = db.query(Usuario).filter(or_(Usuario.email == ident, func.lower(Usuario.login) == ident)).first()
    S.auditar("acesso", "pediu nova senha", "Esqueci a senha" + ("" if u else " · login não encontrado"), usuario=u, caminho="/esqueci",
              metodo="POST", resultado=200, ip=_ip(request), email=ident)
    if not u:
        return render(request, "entrar.html", aviso="", erro="Não encontramos esse usuário ou e-mail. Use o e-mail corporativo ou o usuário informado pela OneWay IT.")
    if not u.ativo:
        return render(request, "entrar.html", aviso="", erro="Esta conta está desativada. Fale com a OneWay IT pelo sac@onewayit.com.br.")
    if not u.email or u.email.endswith("@importado.local"):   # veio do GLPI sem e-mail: a senha não teria para onde ir
        return render(request, "entrar.html", aviso="", erro="Esta conta não tem e-mail cadastrado, então não conseguimos enviar a senha. "
                                                              "Fale com a OneWay IT pelo sac@onewayit.com.br para redefinir.")
    temp = S.gerar_senha_temporaria(u)
    if temp:
        db.commit()
        # forcar: o pedido parte da própria pessoa, então sai mesmo com o envio em modo lista/equipe/desligado
        S.enviar_html(u.email, "Senha temporária · Central de Atendimento OneWay IT", S.modelo_email("Senha temporária",
                      f"Olá, {escape(u.nome_pessoa)}. Recebemos um pedido de nova senha para o usuário <b>{escape(u.login or u.email)}</b>.<br><br>"
                      f"Sua senha temporária é:<br>"
                      f"<div style='font-family:Consolas,Menlo,monospace;font-size:22px;letter-spacing:2px;font-weight:700;"
                      f"background:#f3f5f7;border:1px solid #dde3e8;border-radius:8px;padding:12px 16px;margin:10px 0;display:inline-block'>{temp}</div><br>"
                      f"Ela vale por {S.SENHA_TEMP_HORAS} horas. Ao entrar, o sistema vai pedir que você defina uma senha nova.<br><br>"
                      f"<a href='{S.APP_URL}/entrar' style='display:inline-block;background:#0076ce;color:#fff;padding:11px 20px;border-radius:8px;text-decoration:none;font-weight:700'>Acessar a Central</a><br><br>"
                      f"<span style='color:#7c8c99;font-size:12px'>Se não foi você, ignore este e-mail: sua senha atual continua valendo.</span>"),
                      texto=f"Sua senha temporária da Central de Atendimento OneWay IT: {temp}\nVale por {S.SENHA_TEMP_HORAS} horas. "
                            f"Ao entrar, defina uma senha nova.\n{S.APP_URL}/entrar\n\nSe não foi você, ignore: sua senha atual continua valendo.",
                      forcar=True)
    return render(request, "entrar.html", erro="", aviso=f"Enviamos uma senha temporária para o e-mail da conta ({S.mascarar_email(u.email)}). Veja também o lixo eletrônico."
                  if temp else "Já enviamos uma senha temporária há poucos minutos. Confira a caixa de entrada e o lixo eletrônico.")


@app.get("/trocar-senha", response_class=HTMLResponse)
def trocar_senha_form(request: Request, db: Session = Depends(get_db)):
    u = usuario_atual(request, db)
    if not u or not u.ativo:
        return RedirectResponse("/entrar", status_code=303)
    return render(request, "senha.html", usuario=u, temporaria=True,
                  sugestao=request.query_params.get("sugestao") == "1" and not S.precisa_trocar_senha(u))


@app.post("/trocar-senha")
def trocar_senha_salvar(request: Request, senha: str = Form(...), senha_conf: str = Form(...), db: Session = Depends(get_db)):
    u = usuario_atual(request, db)
    if not u or not u.ativo:
        return RedirectResponse("/entrar", status_code=303)
    erro = ("A senha precisa ter pelo menos 8 caracteres." if len(senha) < 8 else
            "As duas senhas não são iguais." if senha != senha_conf else
            "Escolha uma senha diferente da temporária." if S.confere_senha_temporaria(u, senha) else "")
    if erro:
        return render(request, "senha.html", usuario=u, temporaria=True, erro=erro)
    u.senha_hash = S.hash_senha(senha); S.marcar_troca_senha(u, exigir=False); S.marcar_senha_propria(u, True)
    S.matrix_registrar(u, senha); db.commit()
    S.auditar("acesso", "redefiniu a senha", "Senha · troca da temporária", usuario=u, caminho="/trocar-senha", metodo="POST",
              resultado=303, ip=_ip(request))
    return RedirectResponse("/", status_code=303)


@app.get("/senha/{token}", response_class=HTMLResponse)
def senha_form(request: Request, token: str, db: Session = Depends(get_db)):
    uid = S.uid_do_reset(token)
    if not uid:
        return render(request, "entrar.html", erro="Link inválido ou expirado. Peça um novo.", aviso="")
    return render(request, "senha.html", token=token, usuario=db.get(Usuario, uid))


@app.post("/senha/{token}")
def senha_salvar(request: Request, token: str, senha: str = Form(...), db: Session = Depends(get_db)):
    uid = S.uid_do_reset(token); u = db.get(Usuario, uid) if uid else None
    if not u or len(senha) < 8:
        return render(request, "senha.html", token=token, usuario=u, erro="A senha precisa ter pelo menos 8 caracteres.")
    u.senha_hash = S.hash_senha(senha); S.marcar_troca_senha(u, exigir=False); S.marcar_senha_propria(u, True)
    S.matrix_registrar(u, senha); db.commit()
    S.auditar("acesso", "redefiniu a senha", "Senha · link de redefinição", usuario=u, caminho="/senha", metodo="POST", resultado=200, ip=_ip(request))
    return render(request, "entrar.html", erro="", aviso="Senha definida. Entre com seu e-mail e a nova senha.")


# ---------------- início ----------------
@app.get("/")
def home(u: Usuario = Depends(exige)):
    if u.so_dashboards:
        return RedirectResponse("/dashboards", status_code=303)
    if not u.interno:
        return RedirectResponse("/chamados", status_code=303)
    inicio = {"inicio": "/inicio", "visao": "/visao", "pessoal": "/pessoal", "meus": "/meus", "fila": "/painel", "chamados": "/chamados"}.get(u.prefs.get("inicio"))
    pode_ir = {"/inicio": "painel_inicio.ler", "/visao": "visao.ler", "/meus": "meus.ler", "/painel": "fila.ler"}
    for destino in [inicio or "/inicio", "/inicio", "/meus", "/painel", "/visao", "/chamados"]:
        if destino not in pode_ir or u.pode(pode_ir[destino]):
            return RedirectResponse(destino, status_code=303)   # padrão: o Painel


@app.get("/dashboard")
def dashboard_antigo():
    return RedirectResponse("/visao", status_code=303)


# ---------------- visão geral (padrão do Relatório) ----------------
def _periodo(mes: str, de: str, ate: str):
    hoje = (datetime.utcnow() - FUSO).date()
    if de and ate:
        d0, d1 = date.fromisoformat(de), date.fromisoformat(ate)
    else:
        if mes:
            a, m = map(int, mes.split("-"))
        else:
            a, m = hoje.year, hoje.month
        d0 = date(a, m, 1)
        d1 = (date(a + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
    return d0, d1


def _rank(pares, total=None, n=12):
    pares = sorted(pares, key=lambda x: -x[1])
    mx = max([v for _, v in pares] + [1])
    tot = total or sum(v for _, v in pares) or 1
    return [{"nome": k, "v": v, "pct": round(100 * v / mx, 1), "parte": round(100 * v / tot)} for k, v in pares[:n]]


@app.get("/visao", response_class=HTMLResponse)
def visao(request: Request, mes: str = "", de: str = "", ate: str = "", empresa_id: int = 0, tecnico_id: int = 0, tipo_id: int = 0,
          u: Usuario = Depends(exige_direito("visao", "ler")), db: Session = Depends(get_db)):
    d0, d1 = _periodo(mes, de, ate)
    empresa_id = empresa_id or entidade(request, u)
    t0 = datetime.combine(d0, datetime.min.time()) + FUSO
    t1 = datetime.combine(d1 + timedelta(days=1), datetime.min.time()) + FUSO
    emp_ok = None
    if not u.pode("visao_todos"):   # Assistente: só os clientes que atende
        emp_ok = S.empresas_atendidas(db, u)
        if empresa_id not in emp_ok: empresa_id = 0
    q = db.query(Tarefa).join(Chamado).filter(Tarefa.inicio >= t0, Tarefa.inicio < t1)
    if emp_ok is not None: q = q.filter(Chamado.empresa_id.in_(emp_ok or [0]))
    if empresa_id: q = q.filter(Chamado.empresa_id == empresa_id)
    if tecnico_id: q = q.filter(Tarefa.tecnico_id == tecnico_id)
    if tipo_id: q = q.filter(Tarefa.tipo_id == tipo_id)
    ts = q.all()
    tot = sum(t.minutos or 0 for t in ts)
    chamados = {t.chamado_id for t in ts}
    clientes = {t.chamado.empresa_id for t in ts}
    tecs = {t.tecnico_id for t in ts}
    dias = {(t.inicio - FUSO).date() for t in ts}
    uteis = {d for d in dias if d.weekday() < 5}
    kpis = {"horas": tot, "chamados": len(chamados), "lancamentos": len(ts), "clientes": len(clientes), "tecnicos": len(tecs),
            "media_chamado": tot / len(chamados) if chamados else 0, "media_lanc": tot / len(ts) if ts else 0,
            "media_cliente": tot / len(clientes) if clientes else 0, "media_tecnico": tot / len(tecs) if tecs else 0,
            "media_dia": tot / len(uteis) if uteis else 0, "dias": len(dias)}
    # semana a semana (segunda a domingo)
    semanas = defaultdict(lambda: {"min": 0, "n": 0, "ch": set(), "cli": set(), "tec": set()})
    for t in ts:
        dl = (t.inicio - FUSO).date(); k = dl - timedelta(days=dl.weekday())
        s = semanas[k]; s["min"] += t.minutos or 0; s["n"] += 1; s["ch"].add(t.chamado_id); s["cli"].add(t.chamado.empresa_id); s["tec"].add(t.tecnico_id)
    chaves = sorted(semanas)
    max_sem = max([semanas[k]["min"] for k in chaves] + [1])
    sem = [{"ini": k, "fim": k + timedelta(days=6), **{x: semanas[k][x] for x in ("min", "n")}, "ch": len(semanas[k]["ch"]),
            "cli": len(semanas[k]["cli"]), "tec": len(semanas[k]["tec"]), "barra": round(100 * semanas[k]["min"] / max_sem, 1)} for k in chaves]
    # rankings
    por = lambda f: [(k, v) for k, v in _soma(ts, f).items()]
    rk_cli = _rank(por(lambda t: t.chamado.empresa.nome), tot)
    rk_tec = _rank(por(lambda t: t.tecnico.nome), tot)
    rk_tipo = _rank(por(lambda t: t.tipo.nome if t.tipo else "Sem tipo"), tot)
    cats = defaultdict(set)
    for t in ts:
        cats[t.chamado.categoria.raiz.nome if t.chamado.categoria else "A classificar"].add(t.chamado_id)
    rk_cat = _rank([(k, len(v)) for k, v in cats.items()], len(chamados))
    # chamados do período (abertura)
    qc = db.query(Chamado).filter(Chamado.aberto_em >= t0, Chamado.aberto_em < t1)
    if emp_ok is not None: qc = qc.filter(Chamado.empresa_id.in_(emp_ok or [0]))
    if empresa_id: qc = qc.filter(Chamado.empresa_id == empresa_id)
    if tecnico_id: qc = qc.filter(Chamado.tecnico_id == tecnico_id)
    abertos_p = qc.all()
    resolvidos = [c for c in abertos_p if c.resolvido_em]
    resolvidos_sla = [c for c in resolvidos if c.tipo != "projeto" and not c.fixo_planejado]   # projeto e sempre planejado: sem SLA
    no_prazo = sum(1 for c in resolvidos_sla if c.sla_solucao_em and c.resolvido_em <= c.sla_solucao_em)
    notas = [c.avaliacao for c in abertos_p if c.avaliacao]
    fila = db.query(Chamado).filter(Chamado.status.in_([Status.novo, Status.em_atendimento, Status.planejado, Status.aguardando_cliente]))
    if emp_ok is not None: fila = fila.filter(Chamado.empresa_id.in_(emp_ok or [0]))
    if empresa_id: fila = fila.filter(Chamado.empresa_id == empresa_id)
    if tecnico_id: fila = fila.filter(Chamado.tecnico_id == tecnico_id)
    fila = fila.all()
    servico = {"abertos": len(abertos_p), "resolvidos": len(resolvidos), "sla": round(100 * no_prazo / len(resolvidos_sla)) if resolvidos_sla else None,
               "nota": round(sum(notas) / len(notas), 1) if notas else None, "avaliacoes": len(notas),
               "em_aberto": len(fila), "estourados": sum(1 for c in fila if c.sla_estourado),
               "incidentes": sum(1 for c in abertos_p if c.tipo == "incidente")}
    hoje = (datetime.utcnow() - FUSO).date()
    meses = []
    a, m = hoje.year, hoje.month
    for _ in range(13):
        meses.append((f"{a}-{m:02d}", f"{['jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez'][m-1]}/{a}"))
        m -= 1
        if not m: a, m = a - 1, 12
    f = {"mes": mes or (f"{d0.year}-{d0.month:02d}" if not (de and ate) else ""), "de": d0.isoformat(), "ate": d1.isoformat(),
         "empresa_id": empresa_id, "tecnico_id": tecnico_id, "tipo_id": tipo_id}
    return render(request, "visao.html", u, db, k=kpis, sem=sem, rk_cli=rk_cli, rk_tec=rk_tec, rk_tipo=rk_tipo, rk_cat=rk_cat,
                  servico=servico, d0=d0, d1=d1, f=f, meses=meses, tecnicos=tecnicos(db),
                  empresas=[e for e in _empresas(db) if emp_ok is None or e.id in emp_ok],
                  tipos=db.query(TipoAtividade).order_by(TipoAtividade.ordem).all())


def _soma(ts, chave):
    out = defaultdict(int)
    for t in ts:
        out[chave(t)] += t.minutos or 0
    return out


def _empresas(db):
    return db.query(Empresa).filter(Empresa.ativo == True).order_by(Empresa.nome).all()


# ---------------- meus chamados (técnico) ----------------
ABERTOS = [Status.novo, Status.em_atendimento, Status.planejado, Status.aguardando_cliente]


ORDEM_STATUS = {Status.novo: 0, Status.em_atendimento: 1, Status.planejado: 2, Status.aguardando_cliente: 3, Status.resolvido: 4, Status.fechado: 5}
CHAVE_LISTA = {"id": lambda c: c.id, "titulo": lambda c: (c.titulo or "").lower(), "empresa": lambda c: (c.empresa.nome if c.empresa else "").lower(),
               "status": lambda c: ORDEM_STATUS.get(c.status, 9), "aberto_em": lambda c: c.aberto_em or datetime.min,
               "requerente": lambda c: (c.solicitante.nome if c.solicitante else "").lower(),
               "categoria": lambda c: (c.categoria.caminho if c.categoria else "").lower(), "atualizado_em": lambda c: c.atualizado_em or datetime.min}


def ordenar_lista(request, lista, padrao_s="", padrao_d="desc"):
    """Fila e Meus chamados: o cabeçalho da tabela ordena (s = coluna, d = asc|desc), como na lista de Chamados."""
    from urllib.parse import urlencode
    s, d = request.query_params.get("s", padrao_s), request.query_params.get("d", padrao_d)
    if s in CHAVE_LISTA:
        lista = sorted(lista, key=CHAVE_LISTA[s], reverse=d != "asc")
    q = urlencode([(k, v) for k, v in request.query_params.multi_items() if k not in ("s", "d")])
    return lista, {"s": s, "d": d, "q": q}


@app.get("/meus", response_class=HTMLResponse)
def meus(request: Request, aba: str = "atendendo", encerrados: int = 0, empresa_id: int = 0, u: Usuario = Depends(exige_direito("meus", "ler")), db: Session = Depends(get_db)):
    base_status = (lambda q: q) if encerrados else (lambda q: q.filter(Chamado.status.in_(ABERTOS)))
    envolvidos_ids = {p.chamado_id for p in db.query(Participante).filter(Participante.usuario_id == u.id)} \
        | {t.chamado_id for t in db.query(Tarefa.chamado_id).filter(Tarefa.tecnico_id == u.id)} \
        | {m.chamado_id for m in db.query(Mensagem.chamado_id).filter(Mensagem.autor_id == u.id)}
    consultas = {
        "atendendo": db.query(Chamado).filter(Chamado.tecnico_id == u.id),
        "envolvido": db.query(Chamado).filter(Chamado.id.in_(envolvidos_ids or {0}), or_(Chamado.tecnico_id == None, Chamado.tecnico_id != u.id),
                                              Chamado.solicitante_id != u.id),
        "abertos": db.query(Chamado).filter(Chamado.solicitante_id == u.id),
        "grupos": db.query(Chamado).filter(Chamado.grupo_id.in_(meus_grupos(db, u) or [0]), Chamado.tecnico_id == None),
    }
    ent = empresa_id or entidade(request, u)
    if ent:
        consultas = {k: q.filter(Chamado.empresa_id == ent) for k, q in consultas.items()}
    totais = {k: base_status(q).count() for k, q in consultas.items()}
    lista = base_status(consultas.get(aba, consultas["atendendo"])).order_by(Chamado.atualizado_em.desc()).limit(300).all()
    lista, ordem = ordenar_lista(request, lista, "atualizado_em")
    papel = {}
    for p in db.query(Participante).filter(Participante.usuario_id == u.id):
        papel[p.chamado_id] = "Observador" if p.papel == "observador" else "Técnico adicional"
    grupos = db.query(Grupo).filter(Grupo.id.in_(meus_grupos(db, u) or [0])).all()
    return render(request, "meus.html", u, db, lista=lista, aba=aba, totais=totais, encerrados=encerrados, papel=papel, grupos=grupos,
                  ordem=ordem, empresas=_empresas(db), empresa_id=ent)


# ---------------- fila e lista ----------------
@app.get("/painel", response_class=HTMLResponse)
def painel(request: Request, visao: str = "lista", filtro: str = "", empresa_id: int = 0, u: Usuario = Depends(exige_direito("fila", "ler")), db: Session = Depends(get_db)):
    empresa_id = empresa_id or entidade(request, u)
    qs = db.query(Chamado).filter(Chamado.status != Status.fechado)
    if filtro == "sem_dono": qs = qs.filter(Chamado.tecnico_id == None)
    if filtro == "meus_grupos": qs = qs.filter(Chamado.grupo_id.in_(meus_grupos(db, u) or [0]))
    if empresa_id: qs = qs.filter(Chamado.empresa_id == empresa_id)
    ordem = {"critica": 0, "alta": 1, "media": 2, "baixa": 3}
    todos = sorted(qs.all(), key=lambda c: (ordem.get(c.prioridade, 2), c.aberto_em))
    hoje = datetime.utcnow().replace(hour=0, minute=0, second=0) + FUSO
    cols = {"novo": [], "em_atendimento": [], "planejado": [], "aguardando_cliente": [], "resolvido": []}
    for c in todos:
        if c.status == Status.resolvido and (c.resolvido_em or hoje) < hoje: continue
        cols[c.status.value].append(c)
    # Planejado: próxima tarefa agendada de cada chamado, e a coluna em ordem dela (sem tarefa agendada vai para o fim)
    ids_plan = [c.id for c in cols["planejado"]]
    proxima = dict(db.query(Tarefa.chamado_id, func.min(Tarefa.inicio)).filter(Tarefa.chamado_id.in_(ids_plan or [0]), Tarefa.estado == "a_fazer")
                   .group_by(Tarefa.chamado_id).all())
    cols["planejado"].sort(key=lambda c: (proxima.get(c.id) is None, proxima.get(c.id) or datetime.max, ordem.get(c.prioridade, 2)))
    em_1h = datetime.utcnow() + timedelta(hours=1)
    res = {"sem_dono": sum(1 for c in todos if not c.tecnico_id and c.aberto),
           "sla_1h": sum(1 for c in todos if c.aberto and not c.sla_pausado_em and c.sla_solucao_em and c.sla_solucao_em <= em_1h),
           "resolvidos_hoje": db.query(Chamado).filter(Chamado.resolvido_em >= hoje).count(),
           "horas_hoje": db.query(func.coalesce(func.sum(Tarefa.minutos), 0)).join(Chamado, Chamado.id == Tarefa.chamado_id).filter(Tarefa.inicio >= hoje).scalar() or 0}
    lista, ordem_lista = ordenar_lista(request, [c for c in todos if c.aberto])   # sem coluna escolhida: prioridade e abertura, como antes
    return render(request, "painel.html", u, db, cols=cols, res=res, visao=visao, filtro=filtro, lista=lista, ordem=ordem_lista, proxima=proxima, agora_utc=datetime.utcnow(),
                  empresas=_empresas(db), empresa_id=empresa_id)


# ---------------- painel da TV (substitui o plugin Dashboard do GLPI) ----------------
def _tv_chave(db) -> str:
    c = S.cfg("tv", db)
    if not c.get("chave"):
        c["chave"] = secrets.token_urlsafe(18); S.salvar_cfg("tv", c, db)
    return c["chave"]


def _tv_autorizado(request: Request, chave: str, db) -> bool:
    """A TV entra pelo link fixo (?chave=...), sem login de 8 h; a equipe logada também pode abrir."""
    if chave and secrets.compare_digest(chave, _tv_chave(db)):
        return True
    u = usuario_atual(request, db)
    return bool(u and u.ativo and u.pode("painel_tv.ler"))


# ---- Dashboards da equipe (tela cheia): escala de almoço e planilha da pelinha
ALMOCO_PADRAO = {   # 1 = segunda ... 5 = sexta; preencha em Dashboards › Escala de almoço
    "escala": {str(i): {"dia": d, "a": "", "b": ""} for i, d in enumerate(["Segunda-feira", "Terça-feira", "Quarta-feira", "Quinta-feira", "Sexta-feira"], 1)},
    "cores": {}}
PELINHA_PADRAO = {"lista": [],
                  "inicio": "2026-04-01", "hora": "15:00", "dias": {}}
PELINHA_AUDIO = ANEXOS / "dashboards"   # o mp3 da cobrança sobe por WinSCP em data/anexos/dashboards/ (pelinha.mp3 ou o único .mp3 da pasta)


def _almoco(db) -> dict:
    return ALMOCO_PADRAO | S.cfg("almoco", db)


def _pelinha_audio():
    """pelinha.mp3 ou o único .mp3 da pasta (o nome do arquivo enviado não importa)."""
    arq = PELINHA_AUDIO / "pelinha.mp3"
    return arq if arq.is_file() else next(iter(sorted(PELINHA_AUDIO.glob("*.mp3"))), None)


def _pelinha(db) -> dict:
    return json.loads(json.dumps(PELINHA_PADRAO | S.cfg("pelinha", db)))   # cópia: o padrão não pode ser alterado


@app.get("/dashboards", response_class=HTMLResponse)
def dashboards(request: Request, u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    """Início de quem só vê Dashboards; a equipe chega a eles pelo menu."""
    if not u.so_dashboards:
        return RedirectResponse("/", status_code=303)
    return render(request, "dashboards.html", u, db)


@app.get("/dashboards/almoco", response_class=HTMLResponse)
def dash_almoco(request: Request, u: Usuario = Depends(exige_direito("escala_almoco", "ler")), db: Session = Depends(get_db)):
    c = _almoco(db)
    return tpl.TemplateResponse(request, "dash_almoco.html", {"escala": c["escala"], "cores": c["cores"], "ferias": c.get("ferias", []), "pode_editar": u.pode("escala_almoco.atualizar")})


COR_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


@app.post("/dashboards/almoco/config")
async def dash_almoco_config(request: Request, u: Usuario = Depends(exige_direito("escala_almoco", "atualizar")), db: Session = Depends(get_db)):
    """Configurações da escala (na própria tela): quem almoça em cada horário de segunda a sexta, a nota do dia e a cor de cada pessoa."""
    corpo = await request.json()
    c, esc = _almoco(db), corpo.get("escala") or {}
    escala = {}
    for k, padrao in ALMOCO_PADRAO["escala"].items():
        e = esc.get(k) or {}
        a, b = str(e.get("a") or "").strip()[:40], str(e.get("b") or "").strip()[:40]
        if not a or not b:
            raise HTTPException(400, f"{padrao['dia']}: preencha os dois horários")
        escala[k] = {"dia": padrao["dia"], "a": a, "b": b} | ({"nota": n} if (n := str(e.get("nota") or "").strip()[:60]) else {})
    nomes = {x for e in escala.values() for x in (e["a"], e["b"])}
    cores = {n: v for n, v in (corpo.get("cores") or {}).items() if n in nomes and isinstance(v, str) and COR_HEX.match(v)}
    cores |= {n: c["cores"].get(n) or "#64748B" for n in nomes if n not in cores}
    S.salvar_cfg("almoco", {"escala": escala, "cores": cores, "ferias": c.get("ferias", [])}, db)   # férias: mantidas
    S.auditar("dashboards", "almoco", "Escala de almoço alterada", usuario_id=u.id)
    return {"escala": escala, "cores": cores}


@app.get("/dashboards/pelinha", response_class=HTMLResponse)
def dash_pelinha(request: Request, u: Usuario = Depends(exige_direito("pelinha", "ler")), db: Session = Depends(get_db)):
    return tpl.TemplateResponse(request, "dash_pelinha.html", {"dados": _pelinha(db), "pode_editar": u.pode("pelinha.atualizar")})


@app.get("/dashboards/pelinha/dados")
def dash_pelinha_dados(u: Usuario = Depends(exige_direito("pelinha", "ler")), db: Session = Depends(get_db)):
    return _pelinha(db)


@app.post("/dashboards/pelinha/dia")
async def dash_pelinha_dia(request: Request, u: Usuario = Depends(exige_direito("pelinha", "atualizar")), db: Session = Depends(get_db)):
    """Troca o nome de um dia (null = volta ao rodízio) e/ou marca pago · deve · null. Só mexe no que vier no corpo."""
    corpo = await request.json()
    try: dia = date.fromisoformat(str(corpo.get("data")))
    except ValueError: raise HTTPException(400, "data inválida")
    if "status" in corpo and corpo["status"] not in ("pago", "deve", None):
        raise HTTPException(400, "status inválido")
    c = _pelinha(db)
    reg = c["dias"].get(dia.isoformat(), {})
    if "nome" in corpo:
        nome = (str(corpo["nome"]).strip()[:40] or None) if corpo["nome"] is not None else None
        reg["nome"] = nome
    if "status" in corpo:
        reg["status"] = corpo["status"]
    reg = {k: v for k, v in reg.items() if v is not None}
    if reg: c["dias"][dia.isoformat()] = reg
    else: c["dias"].pop(dia.isoformat(), None)
    S.salvar_cfg("pelinha", c, db)
    return c


def _pelinha_quartas_ate(c: dict, ate: date):
    """Quartas do rodízio desde o início até `ate`, com o nome automático de cada uma (mesma conta do avisos-equipe.js)."""
    ini, lista = date.fromisoformat(c["inicio"]), c["lista"]
    d = ini + timedelta(days=(2 - ini.weekday()) % 7)   # primeira quarta a partir do início
    i = 0
    while d <= ate and lista:
        yield d, lista[i % len(lista)]
        d += timedelta(days=7); i += 1


@app.post("/dashboards/pelinha/config")
async def dash_pelinha_config(request: Request, u: Usuario = Depends(exige_direito("pelinha", "atualizar")), db: Session = Depends(get_db)):
    """Configurações da pelinha (na própria tela): ordem do rodízio, data de início e hora da cobrança.
    Mudar a lista ou o início refaz a conta do rodízio: as quartas que já passaram ficam com o nome que tinham."""
    corpo = await request.json()
    lista = [n for n in (str(x).strip()[:40] for x in (corpo.get("lista") or [])) if n]
    if not lista:
        raise HTTPException(400, "coloque pelo menos uma pessoa no rodízio")
    hora = str(corpo.get("hora") or "15:00")
    if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", hora):
        raise HTTPException(400, "hora inválida")
    try: inicio = date.fromisoformat(str(corpo.get("inicio")))
    except ValueError: raise HTTPException(400, "data de início inválida")
    c = _pelinha(db)
    if lista != c["lista"] or inicio.isoformat() != c["inicio"]:
        hoje = (datetime.utcnow() - FUSO).date()
        for d, nome in _pelinha_quartas_ate(c, hoje):   # congela o histórico com a conta antiga
            reg = c["dias"].setdefault(d.isoformat(), {})
            reg.setdefault("nome", nome)
    c.update(lista=lista, hora=hora, inicio=inicio.isoformat())
    S.salvar_cfg("pelinha", c, db)
    S.auditar("dashboards", "pelinha", "Rodízio da pelinha alterado", usuario_id=u.id)
    return c


@app.get("/dashboards/pelinha/audio")
def dash_pelinha_audio(u: Usuario = Depends(exige_direito("pelinha", "ler"))):
    arq = _pelinha_audio()
    if not arq:
        raise HTTPException(404, "Áudio ainda não enviado")
    return FileResponse(arq, media_type="audio/mpeg")


VOZ = "pt-BR-ThalitaMultilingualNeural"   # a Thalita do Microsoft Edge, gerada aqui para tocar em qualquer navegador
VOZ_DIR = ANEXOS / "dashboards" / "voz"


async def _voz_mp3(texto: str):
    """Anúncio falado em mp3 (cache por texto: cada frase é gerada uma vez). Falhou: 503 e a tela usa a voz do navegador."""
    import hashlib
    texto = re.sub(r"\s+", " ", texto or "").strip()[:700]
    if not texto:
        raise HTTPException(404)
    VOZ_DIR.mkdir(parents=True, exist_ok=True)
    arq = VOZ_DIR / (hashlib.sha1(f"{VOZ}|-12%|+8Hz|{texto}".encode()).hexdigest() + ".mp3")
    if not arq.is_file():
        try:
            import edge_tts
            tmp = arq.with_suffix(".parcial")
            await edge_tts.Communicate(texto, VOZ, rate="-12%", pitch="+8Hz").save(str(tmp))
            tmp.rename(arq)
        except Exception as e:
            log.warning("voz dos dashboards: %s", e)
            raise HTTPException(503, "voz indisponível")
    return FileResponse(arq, media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/dashboards/voz")
async def dash_voz(t: str = "", u: Usuario = Depends(exige)):
    if not any(u.pode(f"{m}.ler") for m in ("painel_tv", "escala_almoco", "pelinha")):
        raise HTTPException(403)
    return await _voz_mp3(t)


@app.get("/tv/voz")
async def tv_voz(request: Request, t: str = "", chave: str = "", db: Session = Depends(get_db)):
    """A TV entra pela chave, sem login."""
    if not _tv_autorizado(request, chave, db):
        raise HTTPException(403)
    return await _voz_mp3(t)


@app.get("/tv", response_class=HTMLResponse)
def tv(request: Request, chave: str = "", empresa_id: int = 0, db: Session = Depends(get_db)):
    if not _tv_autorizado(request, chave, db):
        return RedirectResponse("/entrar", status_code=303)
    u = usuario_atual(request, db)
    link = f"{S.APP_URL}/tv?chave={_tv_chave(db)}" + (f"&empresa_id={empresa_id}" if empresa_id else "") \
        if u and u.gestor and not chave else ""
    return tpl.TemplateResponse(request, "tv.html", {"chave": chave, "empresa_id": empresa_id, "link": link,
                                                     "empresa": db.get(Empresa, empresa_id) if empresa_id else None})


@app.post("/tv/chave")
def tv_nova_chave(u: Usuario = Depends(exige_gestor), db: Session = Depends(get_db)):
    S.salvar_cfg("tv", {**S.cfg("tv", db), "chave": secrets.token_urlsafe(18)}, db)
    return RedirectResponse("/tv", status_code=303)


@app.get("/tv/audio")
def tv_audio(request: Request, chave: str = "", db: Session = Depends(get_db)):
    """Áudio da cobrança da pelinha para a TV (vale a chave da TV, sem login)."""
    arq = _pelinha_audio() if _tv_autorizado(request, chave, db) else None
    if not arq:
        raise HTTPException(404)
    return FileResponse(arq, media_type="audio/mpeg")


@app.get("/tv/dados")
def tv_dados(request: Request, chave: str = "", empresa_id: int = 0, db: Session = Depends(get_db)):
    if not _tv_autorizado(request, chave, db):
        return JSONResponse({"erro": "sem acesso"}, status_code=403)
    q = db.query(Chamado).filter(Chamado.status.in_(ABERTOS))
    if empresa_id: q = q.filter(Chamado.empresa_id == empresa_id)
    u = usuario_atual(request, db)
    ocultar = [int(x) for x in (u.prefs.get("tv_ocultar") or [])] if u else []   # clientes que essa pessoa não vê na TV (ex.: owms)
    if ocultar: q = q.filter(Chamado.empresa_id.notin_(ocultar))
    ordem_st = {Status.novo: 0, Status.em_atendimento: 1, Status.planejado: 1, Status.aguardando_cliente: 2}
    ordem_pr = {"critica": 0, "alta": 1, "media": 2, "baixa": 3}
    # chamados dos clientes primeiro; as rotinas das recorrências (geradas às 7h, todas "Novo") vão para o fim e não escondem os de hoje
    # dentro de cada status: crítica e alta na frente; média e baixa pelo mais recente (o e-mail entra como baixa e não pode sumir no fim)
    abertos = sorted(q.all(), key=lambda c: (c.recorrencia_id is not None, ordem_st[c.status], min(ordem_pr.get(c.prioridade, 2), 2), -c.id))
    agora = datetime.utcnow()
    hoje = datetime.combine((agora - FUSO).date(), datetime.min.time()) + FUSO
    qh = db.query(Chamado).filter(Chamado.aberto_em >= hoje)
    qu = db.query(func.max(Chamado.id))
    if empresa_id: qh = qh.filter(Chamado.empresa_id == empresa_id); qu = qu.filter(Chamado.empresa_id == empresa_id)
    if ocultar: qh = qh.filter(Chamado.empresa_id.notin_(ocultar)); qu = qu.filter(Chamado.empresa_id.notin_(ocultar))
    curta = lambda dt: (dt - FUSO).strftime("%d/%m %H:%M") if dt else ""
    return {"equipe": {"escala": _almoco(db)["escala"], "ferias": _almoco(db).get("ferias", []), "pelinha": _pelinha(db)},   # avisos de almoço e pelinha na TV
            "abertos": len(abertos), "hoje": qh.count(), "ultimo_id": qu.scalar() or 0,
            "sem_tecnico": sum(1 for c in abertos if not c.tecnico_id), "sla": sum(1 for c in abertos if c.sla_estourado),
            "em_atendimento": sum(1 for c in abertos if c.status in (Status.em_atendimento, Status.planejado)),
            "pendentes": sum(1 for c in abertos if c.status == Status.aguardando_cliente),
            "chamados": [{"id": c.id, "status": c.status.value, "status_label": c.status_label, "titulo": c.titulo,
                          "tecnico": c.tecnico.nome_pessoa if c.tecnico else "", "requerente": c.solicitante.nome if c.solicitante else "",
                          "requerente_nome": c.solicitante.nome_pessoa if c.solicitante else "",   # sem o " | Empresa": a empresa tem coluna própria
                          "empresa": c.empresa.nome if c.empresa else "", "prioridade": c.prioridade,
                          "prioridade_label": PRIORIDADE_LABEL.get(c.prioridade, c.prioridade), "sla": c.sla_estourado,
                          "aberto_em": curta(c.aberto_em), "sla_em": curta(c.sla_solucao_em),
                          "sla_min": int((c.sla_solucao_em - agora).total_seconds() // 60) if c.sla_solucao_em and not c.sla_pausado_em else None} for c in abertos]}


@app.get("/chamados", response_class=HTMLResponse)
def chamados(request: Request, filtro: str = "abertos", q: str = "", s: str = "aberto_em", d: str = "desc", p: int = 1, pp: int = 50,
             u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    if not u.interno:
        qs = db.query(Chamado)
        obs = [x.chamado_id for x in db.query(Participante).filter(Participante.usuario_id == u.id)]
        cond = [Chamado.solicitante_id == u.id, Chamado.id.in_(obs or [0])]
        if u.ve_empresa_toda: cond.append(Chamado.empresa_id == u.empresa_id)
        qs = qs.filter(or_(*cond))
        base = qs
        if filtro == "abertos": qs = qs.filter(Chamado.status.in_(ABERTOS))
        elif filtro == "resolvidos": qs = qs.filter(Chamado.status.in_([Status.resolvido, Status.fechado]))
        if q:
            qq = q.strip().lstrip("#")
            qs = qs.filter(Chamado.id == int(qq)) if qq.isdigit() else qs.filter(Chamado.titulo.ilike(f"%{q.strip()}%"))
        lista = qs.order_by(Chamado.atualizado_em.desc()).limit(300).all()
        inicio_mes = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0)
        res = {"abertos": base.filter(Chamado.status.in_(ABERTOS)).count(),
               "aguardando": base.filter(Chamado.status.in_([Status.aguardando_cliente, Status.resolvido])).count(),
               "resolvidos_mes": base.filter(Chamado.resolvido_em >= inicio_mes).count()}
        return render(request, "chamados_cliente.html", u, db, lista=lista, filtro=filtro, q=q, res=res)
    # equipe: busca com critérios no estilo do GLPI
    from starlette.datastructures import QueryParams
    from urllib.parse import urlencode
    crit = B.ler_criterios(request.query_params)
    padrao, lembrar = None, None
    if "c" in request.query_params:   # busca feita na tela: fica guardada até fechar o navegador (como no GLPI)
        lembrar = urlencode([(k, v) for k, v in request.query_params.multi_items() if k in ("l", "c", "o", "v", "s", "d")])
    elif not q:
        # sem critérios na URL (voltou de um chamado, menu, ação em massa…): a busca padrão da pessoa sempre manda (03/11/2026:
        # voltar para a última busca deixava o técnico perdido); sem padrão, a última busca da tela
        padrao = busca_padrao(db, u)
        ultima = "" if padrao else request.cookies.get(COOKIE_BUSCA, "")
        qp = QueryParams(ultima or (padrao.consulta if padrao else ""))
        if "c" in qp:
            crit = B.ler_criterios(qp)   # pelo menu a ordem é sempre a abertura, mais recente primeiro (04/11/2026); o cabeçalho troca
    if q:   # busca rápida do topo
        qq = q.strip().lstrip("#")
        crit = [{"l": "and", "c": "id", "o": "eq", "v": qq}] if qq.isdigit() else [{"l": "and", "c": "titulo", "o": "contem", "v": q.strip()}]
    qs = B.aplicar(db.query(Chamado), crit)
    ent = entidade(request, u)
    if ent: qs = qs.filter(Chamado.empresa_id == ent)
    total = qs.count()
    if "pp" not in request.query_params: pp = int(u.prefs.get("pp") or 50)
    pp = pp if pp in (20, 50, 100, 200) else 50
    paginas = max(1, (total + pp - 1) // pp); p = min(max(1, p), paginas)
    lista = B.ordenar(qs, s, d).offset((p - 1) * pp).limit(pp).all()
    if q and total == 1 and q.strip().lstrip("#").isdigit():
        return RedirectResponse(f"/chamados/{lista[0].id}", status_code=303)
    resp = render(request, "chamados.html", u, db, buscas=buscas_visiveis(db, u), lista=lista, crit=crit, total=total, p=p, pp=pp, paginas=paginas, s=s, d=d,
                  busca_padrao=padrao, salva=request.query_params.get("salva", ""),
                  ACOES_MASSA=ACOES_MASSA, CAMPOS_MASSA=CAMPOS_MASSA, tecnicos=tecnicos(db), grupos=db.query(Grupo).filter(Grupo.ativo == True).order_by(Grupo.nome).all(),
                  categorias=db.query(Categoria).filter(Categoria.ativo == True, Categoria.pai_id != None).all(),
                  tipos=db.query(TipoAtividade).filter(TipoAtividade.ativo == True).order_by(TipoAtividade.ordem).all(),
                  pessoas_internas=tecnicos(db), SOLUCAO_TIPOS=SOLUCAO_TIPOS, NIVEIS=NIVEIS,
                  n_lixeira=db.query(func.count(Chamado.id)).execution_options(lixeira=True).filter(Chamado.excluido_em != None).scalar(),
                  opcoes=B.valores_para_rotulo(db), status_esp=B.STATUS_ESPECIAIS)
    if lembrar is not None:
        resp.set_cookie(COOKIE_BUSCA, lembrar, httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return resp


# ---------------- abrir chamado ----------------
@app.get("/chamados/novo", response_class=HTMLResponse)
def novo_form(request: Request, empresa_id: int = 0, u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    empresa_id = empresa_id or entidade(request, u)
    emp_id = empresa_id if (u.interno and empresa_id) else u.empresa_id
    empresas = _empresas(db) if u.interno else []
    if u.interno and not empresa_id and empresas:
        emp_id = None
    locais = db.query(Local).filter(Local.empresa_id == emp_id, Local.ativo == True).order_by(Local.nome).all() if emp_id else []
    maquinas = []
    sugerida = None
    if emp_id:
        maquinas = db.query(Maquina).filter(Maquina.empresa_id == emp_id, Maquina.ativo == True).order_by(Maquina.nome).limit(2000).all()
        if not u.interno:
            login = u.email.split("@")[0].lower()
            sugerida = next((m for m in maquinas if m.usuario and login in m.usuario.lower()), None)
    return render(request, "novo.html", u, db, sla=S.cfg("sla", db), formularios=formularios_de(db, u, emp_id) if emp_id else [], servicos=categorias_json(db, not u.interno), empresas=empresas, emp_id=emp_id,
                  locais=locais, maquinas=maquinas, sugerida=sugerida, tecnicos=tecnicos(db) if u.interno else [])


@app.post("/chamados/novo")
async def novo_salvar(request: Request, titulo: str = Form(...), descricao: str = Form(""), categoria_id: int = Form(0),
                      tipo: str = Form("incidente"), urgencia: str = Form("media"), impacto: str = Form(""),
                      empresa_id: int = Form(0), solicitante_email: str = Form(""), origem: str = Form("portal"),
                      tecnico_id: int = Form(0), local_id: int = Form(0), local_texto: str = Form(""), maquina: str = Form(""),
                      observadores: str = Form(""), geo_lat: str = Form(""), geo_lon: str = Form(""), geo_prec: str = Form(""),
                      arquivos: list[UploadFile] = File(None), u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    cat = db.get(Categoria, categoria_id) if categoria_id else None
    solicitante = u
    if u.interno and solicitante_email.strip():
        solicitante = db.query(Usuario).filter(Usuario.email == solicitante_email.strip().lower()).first()
        if not solicitante:
            raise HTTPException(400, f"Não há usuário com o e-mail {solicitante_email}. Cadastre-o antes em Cadastros › Usuários.")
    emp_id = empresa_id if (u.interno and empresa_id) else solicitante.empresa_id
    urgencia = urgencia if urgencia in NIVEIS else "media"
    impacto = impacto if (u.interno and impacto in NIVEIS) else "baixa"
    ch = Chamado(empresa_id=emp_id, solicitante_id=solicitante.id, categoria_id=cat.id if cat else None, titulo=titulo.strip()[:200],
                 tipo=(cat.tipo if cat else (tipo if tipo in TIPO_LABEL else "incidente")), urgencia=urgencia, impacto=impacto,
                 prioridade=S.calcular_prioridade(urgencia, impacto),
                 origem=(origem if (u.interno and origem in ORIGENS_CANAIS) else "portal"),
                 local_id=local_id or None, local_texto=local_texto.strip()[:200] or None)
    if u.interno:
        ch.tecnico_id = tecnico_id or None
        ch.status = Status.em_atendimento if ch.tecnico_id else Status.novo
    else:
        ch.origem_ip = ip_cliente(request)
        ch.origem_dispositivo = dispositivo(request.headers.get("user-agent", ""))[:200]
        try:
            if geo_lat and geo_lon:
                ch.origem_lat, ch.origem_lon = float(geo_lat), float(geo_lon)
                ch.origem_precisao = int(float(geo_prec or 0))
        except ValueError:
            pass
    if maquina.strip():
        mq = db.query(Maquina).filter(Maquina.empresa_id == emp_id, func.lower(Maquina.nome) == maquina.strip().lower()).first()
        if mq: ch.maquina_id = mq.id
        elif not ch.local_texto: ch.local_texto = f"Computador: {maquina.strip()[:180]}"
    S.aplicar_sla(ch, cat); db.add(ch); db.flush()
    msg = Mensagem(chamado_id=ch.id, autor_id=solicitante.id, corpo=descricao.strip(), canal="portal"); db.add(msg); db.flush()
    await salvar_anexos(db, msg, arquivos)
    for em in re.split(r"[,;\s]+", observadores or ""):
        ob = db.query(Usuario).filter(Usuario.email == em.strip().lower(), Usuario.ativo == True).first() if em.strip() else None
        if ob and ob.id != solicitante.id and (ob.interno or ob.empresa_id == emp_id):
            ch.participantes.append(Participante(usuario_id=ob.id, papel="observador"))
    S.registrar_evento(db, ch, "abertura", f"aberto via {ORIGENS.get(ch.origem, ch.origem)}" + (f" por {u.nome}" if u.id != solicitante.id else ""), u)
    db.flush(); db.refresh(ch)
    S.aplicar_regras(db, ch, u)              # equipe (e técnico, se não escolhido) pelas regras; não troca o que veio da tela
    S.matrix_sala(ch)
    prazo = fmt(ch.sla_resposta_em)
    S.notificar(ch, "Chamado registrado", f"Recebemos sua solicitação e ela recebeu o número <b>#{ch.id}</b>. "
                f"A primeira resposta está prevista até <b>{prazo}</b>." + ("" if u.interno else S.aviso_fora_do_expediente(ch.aberto_em, empresa_id=ch.empresa_id)),
                citacao=descricao.strip() or None,
                para=[p for p in [solicitante] + ch.observadores if not (p.interno and p.id == u.id)])
    if not u.interno or not tecnico_id:
        S.avisar_equipe(db, ch, u)
    elif ch.tecnico_id and ch.tecnico_id != u.id:
        S.notificar(ch, "Chamado atribuído a você", f"{escape(u.nome)} abriu e atribuiu a você este chamado.", para=[ch.tecnico])
    db.commit()
    return RedirectResponse(f"/chamados/{ch.id}?ok=aberto", status_code=303)


# ---------------- chamado ----------------
@app.get("/chamados/{cid}/previa")
def chamado_previa(cid: int, u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    """Texto curto da solicitação (1ª mensagem) para o balão que aparece ao parar o mouse sobre o chamado nas listas."""
    ch = pega(db, cid, u)
    m = ch.mensagens[0] if ch.mensagens else None
    texto = S.limpar_texto_email(m.corpo or "") if m and (m.publica or u.interno) else ""
    texto = re.sub(r"⟦imagem:[^⟧]*⟧|\[cid:[^\]]*\]", "", texto or "")
    if not texto.strip() and ch.respostas:   # chamado aberto por formulário: mostra as respostas
        try:
            texto = "\n".join(f"{p}: {r}" for _, p, r in json.loads(ch.respostas) if str(r).strip())
        except (ValueError, TypeError):
            texto = ""
    texto = re.sub(r"\n{3,}", "\n\n", texto.replace("\r\n", "\n").replace("\r", "\n")).strip()
    corte = len(texto) > 700
    return {"id": ch.id, "titulo": ch.titulo, "texto": (texto[:700].rstrip() + "…") if corte else texto,
            "solicitante": ch.solicitante.nome if ch.solicitante else "", "aberto_em": fmt(ch.aberto_em),
            "anexos": len(m.anexos) if m and getattr(m, "anexos", None) else 0}


@app.get("/chamados/{cid}", response_class=HTMLResponse)
def chamado(request: Request, cid: int, ok: str = "", u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    if u.interno and not db.get(Chamado, cid):
        lx = _da_lixeira(db, cid)
        if lx:   # chamado na lixeira: abre só para consulta, com o aviso e o botão de restaurar
            return render(request, "chamado.html", u, db, ch=lx, linha=[], descricao=lx.mensagens[0] if lx.mensagens else None, ok=ok,
                          checklist=[], por_tipo={}, respostas=[], horas_fechar=0, chat_token="", rd=INV.rustdesk_config(), na_lixeira=True,
                          excluido_por=db.get(Usuario, lx.excluido_por_id) if lx.excluido_por_id else None,
                          tecnicos=[], tipos=[], grupos=[], modelos=[], servicos=[], locais=[], maquinas=[], pessoas=[])
    ch = pega(db, cid, u)
    linha = []
    for m in ch.mensagens[1:] if ch.mensagens else []:
        if m.publica or u.interno:
            linha.append(("doc" if (m.anexos and not m.corpo) else "acomp", m.criado_em, m))
    for t in ch.tarefas:
        if not t.privada or u.interno:
            linha.append(("tarefa", t.criado_em, t))
    if u.interno:
        for e in ch.eventos:
            if e.tipo not in ("mensagem",):
                linha.append(("ev", e.criado_em, e))
    if ch.solucao_texto:
        linha.append(("solucao", ch.resolvido_em or ch.atualizado_em, ch))
    linha.sort(key=lambda x: x[1], reverse=True)   # mais recente primeiro: o compositor fica em cima da linha do tempo
    descricao = ch.mensagens[0] if ch.mensagens else None
    checklist = json.loads(ch.checklist) if ch.checklist else []
    por_tipo = defaultdict(int)
    for t in ch.tarefas:
        por_tipo[t.tipo.nome if t.tipo else "Sem tipo"] += t.minutos or 0
    fv = ch.formulario if ch.formulario and ch.formulario.uso == "verificacao" else None
    verif = fv if (fv and u.interno and ch.status not in (Status.resolvido, Status.fechado)
                   and (not ch.respostas or request.query_params.get("refazer"))) else None
    verif_pode = bool(fv and pode_verificar(db, u, ch))
    ctx = dict(verif=verif, verif_pode=verif_pode, verif_feita=bool(fv and ch.respostas), horas_fechar=S.cfg("automaticas", db)["fechar"]["horas"], respostas=json.loads(ch.respostas) if ch.respostas else [], ch=ch, linha=linha, descricao=descricao, ok=ok, checklist=checklist, por_tipo=dict(por_tipo),
               chat_token=request.cookies.get("mx", ""), rd=INV.rustdesk_config())
    if u.interno:
        ctx.update(grupos=db.query(Grupo).filter(Grupo.ativo == True).order_by(Grupo.nome).all(),
                   modelos=db.query(ModeloTarefa).filter(ModeloTarefa.ativo == True).order_by(ModeloTarefa.nome).all(),
                   modelos_solucao=db.query(ModeloSolucao).filter(ModeloSolucao.ativo == True).order_by(ModeloSolucao.nome).all(),
                   respostas=json.loads(ch.respostas) if ch.respostas else [])
        if not ch.categoria_id and not ch.recorrencia_id:
            import tria
            ctx["tria_sug"] = tria.sugestoes(db, ch)
        ctx.update(tecnicos=tecnicos(db), servicos=categorias_json(db, False),
                   tipos=db.query(TipoAtividade).filter(TipoAtividade.ativo == True).order_by(TipoAtividade.ordem).all(),
                   locais=db.query(Local).filter(Local.empresa_id == ch.empresa_id, Local.ativo == True).order_by(Local.nome).all(),
                   maquinas=db.query(Maquina).filter(Maquina.empresa_id == ch.empresa_id, Maquina.ativo == True).order_by(Maquina.nome).limit(2000).all(),
                   pessoas=db.query(Usuario).filter(Usuario.ativo == True, or_(Usuario.empresa_id == ch.empresa_id,
                           Usuario.perfil.in_([Perfil.gestor, Perfil.coordenador, Perfil.tecnico]))).order_by(Usuario.nome).all())
    if ok == "aberto" and not u.interno:   # aberto fora do expediente: a tela repete o aviso do e-mail
        ctx["fora_expediente"] = S.aviso_fora_do_expediente(ch.aberto_em, empresa_id=ch.empresa_id)
    return render(request, "chamado.html", u, db, **ctx)


def _tocar(ch: Chamado, u: Usuario, publico: bool):
    """Regras comuns depois de uma atividade."""
    ch.atualizado_em = datetime.utcnow()
    if u.interno and publico and not ch.primeira_resposta_em:
        ch.primeira_resposta_em = datetime.utcnow()


@app.post("/chamados/{cid}/acompanhamento")
async def acompanhamento(cid: int, corpo: str = Form(""), privado: str = Form(""), pendente: str = Form(""),
                         arquivos: list[UploadFile] = File(None), u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    ch = pega(db, cid, u)
    if ch.status == Status.fechado or (not corpo.strip() and not tem_arquivo(arquivos)):
        return RedirectResponse(f"/chamados/{cid}", status_code=303)
    publica = not (u.interno and privado == "1")
    msg = Mensagem(chamado_id=ch.id, autor_id=u.id, corpo=corpo.strip(), publica=publica, canal="portal"); db.add(msg); db.flush()
    await salvar_anexos(db, msg, arquivos)
    _tocar(ch, u, publica)
    if u.interno:
        if ch.tecnico_id and ch.tecnico_id != u.id:
            participa(db, u, ch, "tecnico")
        if publica and pendente == "1" and ch.status in (Status.novo, Status.em_atendimento, Status.planejado):
            S.registrar_evento(db, ch, "status", f"{ch.status_label} → Pendente (aguardando o cliente)", u)
            ch.status = Status.aguardando_cliente
        elif publica and ch.status == Status.novo:
            ch.status = Status.em_atendimento
    else:
        if ch.status in (Status.aguardando_cliente,):
            volta = Status.planejado if ch.fixo_planejado else Status.em_atendimento
            S.registrar_evento(db, ch, "status", f"Pendente → {STATUS_LABEL[volta.value]} (resposta do cliente)", u)
            ch.status = volta
    db.flush(); db.refresh(ch); db.refresh(msg)
    anexar, so_link = S.anexos_email(msg.anexos)   # os arquivos seguem junto no e-mail (nota privada: só a equipe recebe)
    S.notificar(ch, "Novo acompanhamento" if publica else "Nota privada no chamado",
                f"<b>{escape(u.nome)}</b> {'escreveu no' if publica else 'registrou uma nota privada no'} chamado."
                + S.anexos_html(msg.anexos, so_link),
                autor=u, citacao=corpo.strip(), publico=publica, so_internos=not publica, anexos=anexar)
    db.commit()
    return RedirectResponse(f"/chamados/{cid}#fim", status_code=303)


@app.post("/chamados/{cid}/documento")
async def documento(cid: int, corpo: str = Form(""), arquivos: list[UploadFile] = File(None), u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    ch = pega(db, cid, u)
    if not tem_arquivo(arquivos):
        return RedirectResponse(f"/chamados/{cid}", status_code=303)
    msg = Mensagem(chamado_id=ch.id, autor_id=u.id, corpo=corpo.strip(), canal="documento"); db.add(msg); db.flush()
    await salvar_anexos(db, msg, arquivos)
    _tocar(ch, u, True)
    nomes = ", ".join(f.filename for f in arquivos if f and f.filename)
    db.flush(); db.refresh(msg)
    anexar, so_link = S.anexos_email(msg.anexos)
    S.notificar(ch, "Documento anexado", f"<b>{escape(u.nome)}</b> anexou: {escape(nomes)}." + S.anexos_html(msg.anexos, so_link),
                autor=u, citacao=corpo.strip() or None, anexos=anexar)
    db.commit()
    return RedirectResponse(f"/chamados/{cid}#fim", status_code=303)


def _sem_retroativo(db, u, inicio, tipo):
    """Mês ou horas extras já fechados: só quem não fecha horas (gestão) lança, edita ou apaga tarefa com data nesse período."""
    nome = tipo.nome if isinstance(tipo, TipoAtividade) else (db.get(TipoAtividade, tipo).nome if tipo else "")
    motivo = FECH.bloqueio(db, u, inicio, nome)
    if motivo:
        raise HTTPException(403, motivo)


@app.post("/chamados/{cid}/tarefa")
async def tarefa(cid: int, arquivos: list[UploadFile] = File(None), descricao: str = Form(""), tipo_id: int = Form(0), data: str = Form(""), hora: str = Form(""),
           duracao_h: int = Form(0), duracao_m: int = Form(0), minutos: int = Form(0), estado: str = Form("feita"), privada: str = Form(""),
           tecnico_id: int = Form(0), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    ch = pega(db, cid, u)
    minutos = duracao(minutos, duracao_h, duracao_m)
    try:
        inicio = datetime.strptime(f"{data} {hora or '00:00'}", "%Y-%m-%d %H:%M") + FUSO if data else datetime.utcnow() - timedelta(minutes=minutos)
    except ValueError:
        inicio = datetime.utcnow()
    resp = db.get(Usuario, tecnico_id) if (tecnico_id and u.coordena) else u
    _sem_retroativo(db, u, inicio, tipo_id)
    t = Tarefa(chamado_id=ch.id, tecnico_id=resp.id, tipo_id=tipo_id or None, descricao=descricao.strip(), inicio=inicio,
               minutos=minutos, estado=estado if estado in ("a_fazer", "feita") else "feita", privada=privada == "1")
    db.add(t); db.flush()
    await salvar_anexos(db, t, arquivos)
    if ch.status == Status.novo:
        S.registrar_evento(db, ch, "status", "Novo → Em atendimento", u); ch.status = Status.em_atendimento
    if not ch.tecnico_id:
        ch.tecnico_id = resp.id; S.registrar_evento(db, ch, "tecnico", f"{resp.nome} assumiu o chamado", u)
    else:
        participa(db, resp, ch, "tecnico")
    S.planejar(db, ch, u)
    _tocar(ch, u, not t.privada)
    db.flush(); db.refresh(ch); db.refresh(t)
    tipo_nome = t.tipo.nome if t.tipo else "Tarefa"
    anexar, so_link = S.anexos_email(t.anexos)   # os arquivos da tarefa seguem junto no e-mail (tarefa privada: só a equipe recebe)
    # padrão do GLPI: dados da tarefa + relatório de todas as tarefas e horas do atendimento
    S.notificar(ch, "Nova tarefa registrada" if t.estado == "feita" else "Tarefa planejada",
                f"<b>{escape(resp.nome)}</b> registrou uma tarefa <b>{escape(tipo_nome.lower())}</b>"
                + (f" de {horas(minutos)}" if minutos else "") + (f" em {fmt(inicio)}" if t.estado == "a_fazer" else "") + "."
                + S.tarefa_email(t, ch.tarefas, com_privadas=t.privada, so_link=so_link),
                autor=u, publico=not t.privada, so_internos=t.privada, anexos=anexar)
    db.commit()
    return RedirectResponse(f"/chamados/{cid}#fim", status_code=303)


@app.post("/chamados/{cid}/tarefa/{tid}/editar")
async def tarefa_editar(cid: int, tid: int, descricao: str = Form(""), tipo_id: int = Form(0), data: str = Form(""), hora: str = Form(""),
                        duracao_h: int = Form(0), duracao_m: int = Form(0), minutos: int = Form(0), estado: str = Form("feita"), privada: str = Form(""),
                        tecnico_id: int = Form(0), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    """Qualquer técnico edita qualquer tarefa do chamado; o que mudou fica no histórico do chamado."""
    ch = pega(db, cid, u)
    t = db.get(Tarefa, tid)
    if not t or t.chamado_id != ch.id:
        raise HTTPException(404, "Tarefa não encontrada")
    _sem_retroativo(db, u, t.inicio, t.tipo)   # a tarefa como está (não dá para tirar de um mês fechado)
    antes = {"Descrição": t.descricao or "", "Tipo": t.tipo.nome if t.tipo else "—", "Início": fmt(t.inicio), "Tempo": horas(t.minutos),
             "Situação": "feita" if t.estado == "feita" else "planejada", "Privada": "sim" if t.privada else "não",
             "Técnico": t.tecnico.nome if t.tecnico else "—"}
    t.descricao = descricao.strip()
    t.tipo_id = tipo_id or None
    t.minutos = duracao(minutos, duracao_h, duracao_m)
    if data:
        try: t.inicio = datetime.strptime(f"{data} {hora or '00:00'}", "%Y-%m-%d %H:%M") + FUSO
        except ValueError: pass
    t.estado = estado if estado in ("a_fazer", "feita") else "feita"
    t.privada = privada == "1"
    if tecnico_id and db.get(Usuario, tecnico_id):
        t.tecnico_id = tecnico_id
    db.flush(); db.refresh(t)
    _sem_retroativo(db, u, t.inicio, t.tipo)   # e como ficou (não dá para pôr num mês fechado)
    S.planejar(db, ch, u)
    depois = {"Descrição": t.descricao or "", "Tipo": t.tipo.nome if t.tipo else "—", "Início": fmt(t.inicio), "Tempo": horas(t.minutos),
              "Situação": "feita" if t.estado == "feita" else "planejada", "Privada": "sim" if t.privada else "não",
              "Técnico": t.tecnico.nome if t.tecnico else "—"}
    mud = [k + (": texto alterado" if k == "Descrição" else f": {antes[k]} → {depois[k]}") for k in antes if antes[k] != depois[k]]
    if mud:
        S.registrar_evento(db, ch, "tarefa", f"Tarefa de {antes['Técnico']} editada · " + " · ".join(mud), u)
        ch.atualizado_em = datetime.utcnow()
    db.commit()
    return RedirectResponse(f"/chamados/{cid}?ok=tarefa-editada#tarefa-{tid}", status_code=303)


@app.post("/chamados/{cid}/tarefa/{tid}/excluir")
def tarefa_excluir(cid: int, tid: int, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    ch = pega(db, cid, u)
    t = db.get(Tarefa, tid)
    if not t or t.chamado_id != ch.id:
        raise HTTPException(404, "Tarefa não encontrada")
    _sem_retroativo(db, u, t.inicio, t.tipo)
    resumo = (f"Tarefa de {t.tecnico.nome if t.tecnico else '—'} excluída · {t.tipo.nome if t.tipo else 'Tarefa'}, {horas(t.minutos)}, "
              f"{fmt(t.inicio)}" + (f" · “{(t.descricao or '')[:120]}”" if t.descricao else ""))
    for a in db.query(Anexo).filter(Anexo.tarefa_id == t.id).all():
        try: Path(a.caminho).unlink(missing_ok=True)
        except OSError: pass
        db.delete(a)
    db.delete(t)
    S.registrar_evento(db, ch, "tarefa", resumo, u)
    S.planejar(db, ch, u)
    ch.atualizado_em = datetime.utcnow()
    db.commit()
    return RedirectResponse(f"/chamados/{cid}?ok=tarefa-excluida#fim", status_code=303)


def _mensagem_do_chamado(db, ch: Chamado, mid: int) -> Mensagem:
    """Acompanhamento ou documento deste chamado. A descrição de abertura (1ª mensagem) não entra."""
    m = db.get(Mensagem, mid)
    if not m or m.chamado_id != ch.id or (ch.mensagens and m.id == ch.mensagens[0].id):
        raise HTTPException(404, "Lançamento não encontrado")
    return m


@app.post("/chamados/{cid}/mensagem/{mid}/editar")
def mensagem_editar(cid: int, mid: int, corpo: str = Form(""), privado: str = Form(""),
                    u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    """Qualquer técnico edita acompanhamento/documento do chamado; o que mudou fica no histórico. Não reenvia e-mail."""
    ch = pega(db, cid, u)
    m = _mensagem_do_chamado(db, ch, mid)
    if not corpo.strip() and not m.anexos:
        return RedirectResponse(f"/chamados/{cid}?ok=acomp-vazio#msg-{mid}", status_code=303)
    autor = m.autor.nome if m.autor else "Sistema"
    mud = []
    if corpo.strip() != (m.corpo or ""):
        m.corpo = corpo.strip(); mud.append("texto alterado")
    publica = privado != "1"
    if publica != m.publica:
        m.publica = publica; mud.append("agora público" if publica else "agora privado")
    if mud:
        S.registrar_evento(db, ch, "acompanhamento", f"Acompanhamento de {autor} ({fmt(m.criado_em)}) editado · " + " · ".join(mud), u)
        ch.atualizado_em = datetime.utcnow()
    db.commit()
    return RedirectResponse(f"/chamados/{cid}?ok=acomp-editado#msg-{mid}", status_code=303)


@app.post("/chamados/{cid}/mensagem/{mid}/excluir")
def mensagem_excluir(cid: int, mid: int, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    ch = pega(db, cid, u)
    m = _mensagem_do_chamado(db, ch, mid)
    nomes = [a.nome for a in m.anexos]
    resumo = (f"Acompanhamento de {m.autor.nome if m.autor else 'Sistema'} ({fmt(m.criado_em)}) excluído"
              + (f" · “{(m.corpo or '')[:120]}”" if m.corpo else "") + (f" · anexos: {', '.join(nomes)[:200]}" if nomes else ""))
    for a in list(m.anexos):
        try: Path(a.caminho).unlink(missing_ok=True)
        except OSError: pass
        db.delete(a)
    db.delete(m)
    S.registrar_evento(db, ch, "acompanhamento", resumo, u)
    ch.atualizado_em = datetime.utcnow()
    db.commit()
    return RedirectResponse(f"/chamados/{cid}?ok=acomp-excluido#fim", status_code=303)


@app.post("/chamados/{cid}/tarefa/{tid}/concluir")
def tarefa_concluir(cid: int, tid: int, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    t = db.get(Tarefa, tid)
    if t and t.chamado_id == cid:
        _sem_retroativo(db, u, t.inicio, t.tipo)
        t.estado = "feita"; t.chamado.atualizado_em = datetime.utcnow(); db.commit()
    return RedirectResponse(f"/chamados/{cid}#fim", status_code=303)


FALTA_CATEGORIA = "Classifique a categoria do chamado antes de solucionar ou fechar."
FALTA_VERIFICACAO = "Preencha o formulário da verificação de ambiente antes de solucionar ou fechar."


def verificacao_pendente(ch: Chamado) -> bool:
    """Chamado de verificação de ambiente (25/11/2026) só encerra com o formulário preenchido."""
    f = ch.formulario
    return bool(f and f.uso == "verificacao" and not ch.respostas)


def pode_verificar(db, u: Usuario, ch: Chamado) -> bool:
    """Quem preenche a verificação (25/11/2026): membros do grupo do chamado, técnico(s) atribuído(s) e a gestão."""
    if not u.interno: return False
    if u.gestor or ch.tecnico_id == u.id: return True
    if any(p.usuario_id == u.id and p.papel == "tecnico" for p in ch.participantes): return True
    if not ch.grupo_id: return True
    return db.query(GrupoMembro.id).filter(GrupoMembro.grupo_id == ch.grupo_id, GrupoMembro.usuario_id == u.id).first() is not None


def _q_visivel(q, valores: dict) -> bool:
    cs = q.condicoes
    return not cs or any(valores.get(i) == v for i, v in cs)


@app.get("/chamados/{cid}/verificacao")
def chamado_verificacao_get(cid: int):
    """Recarregar/voltar depois de enviar a verificação cai aqui (GET): leva de volta ao chamado em vez de "Method Not Allowed"."""
    return RedirectResponse(f"/chamados/{cid}#verificacao", status_code=303)


@app.post("/chamados/{cid}/verificacao")
async def chamado_verificacao(request: Request, cid: int, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    """Formulário de verificação de ambiente preenchido dentro do chamado (substitui o Microsoft Forms)."""
    ch = pega(db, cid, u)
    f = ch.formulario
    if not f or f.uso != "verificacao":
        raise HTTPException(404, "Este chamado não tem formulário de verificação")
    if ch.status in (Status.resolvido, Status.fechado):
        raise HTTPException(400, "O chamado já foi solucionado")
    if not pode_verificar(db, u, ch):
        raise HTTPException(403, f"Só quem é do grupo {ch.grupo.nome if ch.grupo else ''} (ou o técnico do chamado) preenche esta verificação.")
    dados = await request.form()
    agora_br = datetime.utcnow() - FUSO
    respostas = [["Dados da verificação", "Data da verificação", agora_br.strftime("%d/%m/%Y %H:%M")], ["Dados da verificação", "Técnico", u.nome]]
    valores, faltam, arquivos, problemas = {}, [], [], []
    for q in f.perguntas:
        nome = f"q{q.id}"
        if q.tipo == "arquivo":
            fs = [x for x in dados.getlist(nome) if getattr(x, "filename", None)]
            if not _q_visivel(q, valores):
                continue
            if q.obrigatoria and not fs:
                faltam.append(q.rotulo)
            arquivos += fs
            txt = (f"{len(fs)} arquivo(s): " + ", ".join(x.filename for x in fs)) if fs else ""
        else:
            v = dados.getlist(nome) if q.tipo == "multipla" else (dados.get(nome) or "")
            txt = ", ".join(map(str, v)) if isinstance(v, list) else str(v).strip()
            if q.tipo == "data" and txt:
                try: txt = date.fromisoformat(txt).strftime("%d/%m/%Y")
                except ValueError: pass
            valores[q.id] = txt
            if not _q_visivel(q, valores):
                continue
            if q.obrigatoria and not txt:
                faltam.append(q.rotulo)
            ops = q.lista_opcoes
            if q.tipo == "unica" and txt and ops and txt != ops[0]:
                problemas.append(f"{q.rotulo} → {txt}")
        respostas.append([q.secao, q.rotulo, txt])
    if faltam:
        raise HTTPException(400, "Preencha: " + "; ".join(faltam))
    refeita = bool(ch.respostas)
    ch.respostas = json.dumps(respostas, ensure_ascii=False)
    resumo = ("Nenhum problema encontrado." if not problemas else "Itens com problema:\n" + "\n".join(f"• {p}" for p in problemas))
    msg = Mensagem(chamado_id=ch.id, autor_id=u.id, publica=False, canal="formulario",
                   corpo=f"Verificação de ambiente {'refeita' if refeita else 'preenchida'} por {u.nome} ({f.nome}).\n{resumo}"
                         + (f"\nEvidências anexadas: {len(arquivos)} arquivo(s)." if arquivos else ""))
    db.add(msg); db.flush()
    await salvar_anexos(db, msg, arquivos)
    db.add(FormularioEnvio(formulario_id=f.id, chamado_num=ch.id, usuario_id=u.id, usuario_nome=u.nome, origem="central"))
    S.registrar_evento(db, ch, "formulario", f"verificação de ambiente {'refeita' if refeita else 'preenchida'}"
                       + (f" · {len(problemas)} item(ns) com problema" if problemas else " · sem problemas"), u)
    if ch.status == Status.novo:
        ch.status = Status.em_atendimento
    if not ch.tecnico_id:
        ch.tecnico_id = u.id
    _tocar(ch, u, False)
    db.commit()
    return RedirectResponse(f"/chamados/{cid}?ok=verificacao#verificacao", status_code=303)


def _encerrar_ou_recusar(ch: Chamado, u: Usuario, db, massa: bool, categoria_id: int = 0):
    """Solucionar/fechar exige categoria (04/11/2026); sem técnico, quem encerra fica como responsável.
    categoria_id vem do popup da tela do chamado (12/11/2026): classifica ali mesmo, sem perder o texto da solução.
    Devolve o redirecionamento com o aviso quando falta a categoria (na ação em massa, vira erro do item)."""
    if not ch.categoria_id and categoria_id:
        cat = db.get(Categoria, categoria_id)
        if cat and cat.ativo:
            ch.categoria_id, ch.tipo = cat.id, cat.tipo
            S.registrar_evento(db, ch, "classificacao", f"categoria: {cat.caminho} (ao encerrar)", u)
    if not ch.categoria_id:
        if massa:
            raise HTTPException(400, FALTA_CATEGORIA)
        return RedirectResponse(f"/chamados/{ch.id}?ok=falta-categoria", status_code=303)
    if verificacao_pendente(ch):
        if massa:
            raise HTTPException(400, FALTA_VERIFICACAO)
        return RedirectResponse(f"/chamados/{ch.id}?ok=falta-verificacao#verificacao", status_code=303)
    if not ch.tecnico_id:
        ch.tecnico_id = u.id
        S.registrar_evento(db, ch, "atribuicao", f"técnico responsável: {u.nome} (encerrou o chamado)", u)
    return None


@app.post("/chamados/{cid}/solucao")
def solucao(cid: int, solucao_tipo: str = Form("resolvido"), texto: str = Form(""), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db),
            massa: bool = False, categoria_id: int = Form(0)):
    ch = pega(db, cid, u)
    if not texto.strip():
        raise HTTPException(400, "Descreva a solução.")
    recusa = _encerrar_ou_recusar(ch, u, db, massa, categoria_id)
    if recusa: return recusa
    ch.solucao_tipo = solucao_tipo if solucao_tipo in {k for k, _, _ in SOLUCAO_ATIVOS} else "resolvido"
    ch.solucao_texto, ch.solucao_autor_id = texto.strip(), u.id
    S.registrar_evento(db, ch, "status", f"{ch.status_label} → Solucionado ({SOLUCAO_TIPOS[ch.solucao_tipo].lower()})", u)
    ch.status, ch.resolvido_em = Status.resolvido, datetime.utcnow()
    if not ch.tecnico_id: ch.tecnico_id = u.id
    _tocar(ch, u, True)
    db.flush(); db.refresh(ch)
    import pesquisa as PQ
    S.notificar(ch, "Solução registrada", f"<b>{escape(u.nome)}</b> registrou a solução do seu chamado. "
                "Confira e <b>aprove</b> no portal, ou <b>recuse</b> se o problema continuar. Sem resposta em 3 dias, o chamado é fechado."
                + S.relatorio_tarefas(ch.tarefas) + PQ.bloco_csat(ch), autor=u, citacao=ch.solucao_texto)
    db.commit()
    return RedirectResponse(f"/chamados/{cid}#fim", status_code=303)


@app.post("/chamados/{cid}/aprovar")
def aprovar(cid: int, nota: int = Form(0), comentario: str = Form(""), u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    ch = pega(db, cid, u)
    if ch.status != Status.resolvido:
        return RedirectResponse(f"/chamados/{cid}", status_code=303)
    ch.status, ch.fechado_em = Status.fechado, datetime.utcnow()
    if nota:
        ch.avaliacao, ch.avaliacao_comentario = max(1, min(5, nota)), comentario.strip()[:500] or None
        ch.avaliado_em = datetime.utcnow()
    S.registrar_evento(db, ch, "status", "Solucionado → Fechado (solução aprovada" + (f", nota {ch.avaliacao})" if nota else ")"), u)
    db.flush(); db.refresh(ch)
    S.notificar(ch, "Solução aprovada", f"<b>{escape(u.nome)}</b> aprovou a solução e o chamado foi fechado."
                + (f" Avaliação: {'★' * ch.avaliacao}." if nota else ""), autor=u, citacao=comentario.strip() or None)
    db.commit()
    return RedirectResponse(f"/chamados/{cid}?ok=aprovado", status_code=303)


@app.post("/chamados/{cid}/recusar")
def recusar(cid: int, motivo: str = Form(...), u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    ch = pega(db, cid, u)
    if ch.status != Status.resolvido or not motivo.strip():
        return RedirectResponse(f"/chamados/{cid}", status_code=303)
    db.add(Mensagem(chamado_id=ch.id, autor_id=u.id, corpo=f"Solução recusada: {motivo.strip()}", canal="portal"))
    S.registrar_evento(db, ch, "status", "Solucionado → Em atendimento (solução recusada)", u)
    ch.status, ch.resolvido_em = Status.em_atendimento, None
    _tocar(ch, u, True)
    db.flush(); db.refresh(ch)
    S.notificar(ch, "Solução recusada", f"<b>{escape(u.nome)}</b> recusou a solução e o chamado voltou para atendimento.", autor=u, citacao=motivo.strip())
    db.commit()
    return RedirectResponse(f"/chamados/{cid}#fim", status_code=303)


@app.post("/chamados/{cid}/status")
def mudar_status(cid: int, status: str = Form(...), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db), massa: bool = False,
                 categoria_id: int = Form(0), justificativa: str = Form("")):
    ch = pega(db, cid, u); novo = Status(status)
    if novo == ch.status or novo == Status.resolvido:
        return RedirectResponse(f"/chamados/{cid}", status_code=303)   # solucionar é pela aba Solução
    if ch.status == Status.fechado and novo in ABERTOS and not u.pode("reabrir"):
        raise HTTPException(403, "Chamado fechado só pode ser reaberto pelo gestor.")
    reabertura = ch.status in (Status.resolvido, Status.fechado) and novo in ABERTOS
    if reabertura:   # 12/11/2026: reabrir exige justificativa; fica no histórico e numa nota privada com o autor
        justificativa = (justificativa or "").strip()
        if not justificativa:
            if massa:
                raise HTTPException(400, "Reabrir exige justificativa: reabra pela tela do chamado.")
            return RedirectResponse(f"/chamados/{cid}?ok=falta-justificativa", status_code=303)
        db.add(Mensagem(chamado_id=ch.id, autor_id=u.id, corpo=f"Chamado reaberto por {u.nome}.\nJustificativa: {justificativa}",
                        publica=False, canal="portal"))
    if novo == Status.fechado:
        recusa = _encerrar_ou_recusar(ch, u, db, massa, categoria_id)
        if recusa: return recusa
    anterior = ch.status_label
    S.registrar_evento(db, ch, "status", f"{anterior} → {STATUS_LABEL[novo.value]}"
                       + (f" (reaberto por {u.nome}: {justificativa})" if reabertura else ""), u)
    ch.status = novo
    if novo == Status.fechado:
        ch.fechado_em = datetime.utcnow()
    if novo in ABERTOS:
        ch.resolvido_em = None
    _tocar(ch, u, True)
    db.flush(); db.refresh(ch)
    S.notificar(ch, f"Situação alterada: {STATUS_LABEL[novo.value]}", f"<b>{escape(u.nome)}</b> alterou a situação do chamado de "
                f"<b>{anterior}</b> para <b>{STATUS_LABEL[novo.value]}</b>.", autor=u)
    db.commit(); return RedirectResponse(f"/chamados/{cid}", status_code=303)


@app.post("/chamados/{cid}/classificar")
def classificar(cid: int, categoria_id: int = Form(0), urgencia: str = Form(""), impacto: str = Form(""), prioridade: str = Form(""),
                local_id: int = Form(0), maquina_id: int = Form(0), titulo: str = Form(""), tipo: str = Form(""),
                fixo_planejado: str = Form(""), tem_fixo: str = Form(""), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    ch = pega(db, cid, u)
    mud, tipo_antes = [], ch.tipo
    if titulo.strip() and titulo.strip() != ch.titulo:
        mud.append(f"título alterado"); ch.titulo = titulo.strip()[:200]
    if categoria_id and categoria_id != ch.categoria_id:
        cat = db.get(Categoria, categoria_id); ch.categoria_id, ch.tipo = cat.id, cat.tipo
        mud.append(f"categoria: {cat.caminho}")
    if tipo in TIPO_LABEL and tipo != tipo_antes:   # trocado à mão vale sobre o tipo da categoria
        ch.tipo = tipo
    if ch.tipo != tipo_antes:
        mud.append(f"tipo: {TIPO_LABEL.get(tipo_antes, tipo_antes)} → {TIPO_LABEL[ch.tipo]}")
    if tem_fixo and bool(fixo_planejado) != bool(ch.fixo_planejado):
        ch.fixo_planejado = bool(fixo_planejado)
        mud.append("sempre planejado, sem SLA" if ch.fixo_planejado else "deixou de ser sempre planejado: SLA conta a partir de agora")
        # sempre planejado não tem SLA; ao deixar de ser, o prazo conta de agora (não da abertura), como no Projeto
        S.aplicar_sla(ch, db.get(Categoria, ch.categoria_id) if ch.categoria_id else None, base=datetime.utcnow())
        if not ch.fixo_planejado and ch.status in S.SLA_PARADO: S.pausar_sla(ch)
        if ch.fixo_planejado and ch.status in (Status.novo, Status.em_atendimento):
            S.registrar_evento(db, ch, "status", f"{ch.status_label} → {STATUS_LABEL['planejado']} (sempre planejado)", u)
            ch.status = Status.planejado
    novo_u = urgencia if urgencia in NIVEIS else ch.urgencia
    novo_i = impacto if impacto in NIVEIS else ch.impacto
    if (novo_u, novo_i) != (ch.urgencia, ch.impacto):
        ch.urgencia, ch.impacto = novo_u, novo_i
        mud.append(f"urgência {PRIORIDADE_LABEL[novo_u]} × impacto {PRIORIDADE_LABEL[novo_i]}")
    nova_p = prioridade if prioridade in NIVEIS else S.calcular_prioridade(ch.urgencia, ch.impacto)
    if nova_p != ch.prioridade:
        mud.append(f"prioridade: {PRIORIDADE_LABEL[ch.prioridade]} → {PRIORIDADE_LABEL[nova_p]}"); ch.prioridade = nova_p
        S.aplicar_sla(ch, db.get(Categoria, ch.categoria_id) if ch.categoria_id else None)
    if ch.tipo != tipo_antes and "projeto" in (ch.tipo, tipo_antes):
        # virou projeto: some o SLA · deixou de ser projeto: o prazo conta a partir de agora (não da abertura)
        S.aplicar_sla(ch, db.get(Categoria, ch.categoria_id) if ch.categoria_id else None, base=datetime.utcnow())
        if ch.status in S.SLA_PARADO: S.pausar_sla(ch)
    if mud:
        S.registrar_evento(db, ch, "classificacao", "; ".join(mud), u)
        _tocar(ch, u, False)
    db.commit(); return RedirectResponse(f"/chamados/{cid}", status_code=303)


@app.post("/chamados/{cid}/local")
def local_origem(cid: int, local_id: int | None = Form(None), local_texto: str | None = Form(None), origem: str = Form(""),
                 maquina_id: int | None = Form(None), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    # a tela do chamado hoje só manda a origem; local, sala e computador só mudam se vierem no formulário
    ch = pega(db, cid, u); mud = []
    if local_id is not None and (local_id or None) != ch.local_id:
        ch.local_id = local_id or None; mud.append("local alterado")
    if local_texto is not None and (local_texto.strip() or None) != ch.local_texto:
        ch.local_texto = local_texto.strip()[:200] or None; mud.append("sala/setor alterado")
    if origem in ORIGENS_CANAIS and origem != ch.origem:
        mud.append(f"origem: {ORIGENS.get(ch.origem, ch.origem)} → {ORIGENS_CANAIS[origem]}"); ch.origem = origem
    if maquina_id is not None and (maquina_id or None) != ch.maquina_id:
        ch.maquina_id = maquina_id or None; mud.append("computador vinculado" if maquina_id else "computador desvinculado")
    if mud:
        S.registrar_evento(db, ch, "local", "; ".join(mud), u); _tocar(ch, u, False)
    db.commit(); return RedirectResponse(f"/chamados/{cid}", status_code=303)


@app.post("/chamados/{cid}/grupo")
def grupo_chamado(cid: int, grupo_id: int = Form(0), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    ch = pega(db, cid, u)
    if (grupo_id or None) != ch.grupo_id:
        g = db.get(Grupo, grupo_id) if grupo_id else None
        ch.grupo_id = g.id if g else None
        S.registrar_evento(db, ch, "grupo", f"grupo de atendimento: {g.nome if g else 'nenhum'}", u)
        if g and not ch.tecnico_id:
            db.flush(); db.refresh(ch)
            S.notificar(ch, "Chamado no seu grupo", f"{escape(u.nome)} encaminhou este chamado ao grupo <b>{escape(g.nome)}</b>.",
                        para=[x for x in g.tecnicos if x.id != u.id])
        if g:
            db.flush(); db.refresh(ch); WA.avisar_atribuicao(db, ch, u, grupo=True)
        _tocar(ch, u, False)
    db.commit(); return RedirectResponse(f"/chamados/{cid}", status_code=303)


@app.post("/chamados/{cid}/atribuir")
def atribuir(cid: int, tecnico_id: int = Form(0), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    ch = pega(db, cid, u)
    if not tecnico_id or tecnico_id == ch.tecnico_id:
        return RedirectResponse(f"/chamados/{cid}", status_code=303)
    if not u.coordena and tecnico_id != u.id:
        raise HTTPException(403, "Só gestor ou coordenador atribui chamados a outra pessoa.")
    t = db.get(Usuario, tecnico_id)
    if ch.tecnico and ch.tecnico_id != t.id:
        participa(db, ch.tecnico, ch, "tecnico")   # quem saiu continua envolvido
    ch.tecnico_id = t.id
    ch.participantes = [p for p in ch.participantes if not (p.usuario_id == t.id and p.papel == "tecnico")]
    if ch.status == Status.novo:
        ch.status = Status.em_atendimento
    S.registrar_evento(db, ch, "tecnico", f"{t.nome} assumiu o chamado" if t.id == u.id else f"atribuído a {t.nome}", u)
    S.matrix_convidar(ch, t); _tocar(ch, u, False)
    db.flush(); db.refresh(ch)
    WA.avisar_atribuicao(db, ch, u)
    if t.id != u.id:
        S.notificar(ch, "Chamado atribuído a você", f"<b>{escape(u.nome)}</b> atribuiu a você este chamado.", para=[t])
    S.notificar(ch, "Técnico definido", f"<b>{escape(t.nome)}</b> é o técnico responsável pelo seu chamado.", autor=u,
                para=[p for p in [ch.solicitante] + ch.observadores if not p.interno])
    db.commit(); return RedirectResponse(f"/chamados/{cid}", status_code=303)


@app.post("/chamados/{cid}/assumir")
def assumir(cid: int, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    return atribuir(cid, u.id, u, db)


@app.post("/chamados/{cid}/requerente")
def trocar_requerente(cid: int, usuario_id: int = Form(0), email: str = Form(""),
                      u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    """Associa o chamado a outra pessoa. O requerente anterior continua como observador, para não perder o histórico."""
    ch = pega(db, cid, u)
    alvo = db.get(Usuario, usuario_id) if usuario_id else (
        db.query(Usuario).filter(func.lower(Usuario.email) == email.strip().lower()).first() if email.strip() else None)
    if not alvo or not alvo.ativo:
        return RedirectResponse(f"/chamados/{cid}?ok=requerente-nao-achado", status_code=303)
    if alvo.id == ch.solicitante_id:
        return RedirectResponse(f"/chamados/{cid}", status_code=303)
    antigo = ch.solicitante
    ch.solicitante_id = alvo.id
    ch.participantes = [p for p in ch.participantes if not (p.usuario_id == alvo.id and p.papel == "observador")]
    if antigo and antigo.ativo and not any(p.usuario_id == antigo.id and p.papel == "observador" for p in ch.participantes):
        ch.participantes.append(Participante(usuario_id=antigo.id, papel="observador"))
    txt = f"requerente: {antigo.nome if antigo else '—'} → {alvo.nome}"
    if alvo.empresa_id and alvo.empresa_id != ch.empresa_id and not alvo.interno:
        emp_antes = ch.empresa.nome if ch.empresa else "—"
        ch.empresa_id = alvo.empresa_id
        ch.local_id = None; ch.maquina_id = None   # local e computador eram da empresa anterior
        db.flush(); db.refresh(ch)
        txt += f"; cliente: {emp_antes} → {ch.empresa.nome}"
    S.registrar_evento(db, ch, "participante", txt, u)
    _tocar(ch, u, False)
    db.flush(); db.refresh(ch)
    if alvo.id != u.id:
        S.notificar(ch, "Chamado associado a você", f"<b>{escape(u.nome)}</b> registrou você como requerente deste chamado.", para=[alvo])
    db.commit(); return RedirectResponse(f"/chamados/{cid}?ok=requerente", status_code=303)


@app.post("/chamados/{cid}/participante")
def participante_add(cid: int, usuario_id: int = Form(0), email: str = Form(""), papel: str = Form("observador"),
                     u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    ch = pega(db, cid, u)
    alvo = db.get(Usuario, usuario_id) if usuario_id else db.query(Usuario).filter(Usuario.email == email.strip().lower()).first()
    if not alvo or not alvo.ativo:
        raise HTTPException(400, "Usuário não encontrado ou inativo.")
    if not u.interno and (papel != "observador" or (alvo.empresa_id != ch.empresa_id and not alvo.interno)):
        raise HTTPException(403, "Você só pode incluir observadores da sua empresa.")
    if papel == "tecnico" and not alvo.interno:
        papel = "observador"
    participa(db, alvo, ch, papel if papel in ("observador", "tecnico") else "observador")
    S.registrar_evento(db, ch, "participante", f"{alvo.nome} incluído como {'técnico adicional' if papel == 'tecnico' else 'observador'}", u)
    db.flush(); db.refresh(ch)
    if alvo.id != u.id:
        S.notificar(ch, "Você foi incluído em um chamado", f"<b>{escape(u.nome)}</b> incluiu você como "
                    f"{'técnico adicional' if papel == 'tecnico' else 'observador'} deste chamado.", para=[alvo])
    db.commit(); return RedirectResponse(f"/chamados/{cid}", status_code=303)


@app.post("/chamados/{cid}/participante/{pid}/remover")
def participante_rem(cid: int, pid: int, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    p = db.get(Participante, pid)
    if p and p.chamado_id == cid:
        S.registrar_evento(db, p.chamado, "participante", f"{p.usuario.nome} removido do chamado", u)
        db.delete(p); db.commit()
    return RedirectResponse(f"/chamados/{cid}", status_code=303)


@app.post("/chamados/{cid}/checklist")
def checklist(cid: int, itens: list[int] = Form([]), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    ch = pega(db, cid, u); lista = json.loads(ch.checklist or "[]")
    for i, it in enumerate(lista): it["ok"] = i in itens
    ch.checklist = json.dumps(lista); db.commit()
    return RedirectResponse(f"/chamados/{cid}", status_code=303)


@app.get("/anexos/{aid}")
def anexo(aid: int, previa: int = 0, baixar: int = 0, u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    a = db.get(Anexo, aid)
    if not a: raise HTTPException(404)
    dono = a.mensagem if a.mensagem_id else db.get(Tarefa, a.tarefa_id)
    privado = (not dono.publica) if a.mensagem_id else dono.privada
    if not pode_ver(u, dono.chamado) or (privado and not u.interno): raise HTTPException(404)
    if not Path(a.caminho).is_file(): raise HTTPException(404, "Arquivo não encontrado no servidor")
    seguro = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"}   # anexo nunca roda script na Central
    if previa and a.imagem and not baixar:
        jpg = _previa_imagem(a)
        if jpg: return FileResponse(jpg, media_type="image/jpeg", headers={**seguro, "Cache-Control": "private, max-age=86400"})
    import mimetypes
    mime = a.mime if a.mime and a.mime != "application/octet-stream" else (mimetypes.guess_type(a.nome)[0] or "application/octet-stream")
    vis = a.visual
    if vis == "texto": mime = "text/plain; charset=utf-8"
    elif vis == "audio" and not mime.startswith("audio/"): mime = mimetypes.guess_type(a.nome)[0] or "audio/mpeg"
    elif vis == "video" and not mime.startswith("video/"): mime = mimetypes.guess_type(a.nome)[0] or "video/mp4"
    # imagem, PDF, áudio, vídeo e texto abrem no navegador; o resto (e ?baixar=1) baixa com o nome original
    disp = "attachment" if baixar or vis == "arquivo" else "inline"
    if vis == "pdf": seguro.pop("Content-Security-Policy")   # o leitor de PDF do Chrome não abre com sandbox
    return FileResponse(a.caminho, media_type=mime, filename=a.nome, content_disposition_type=disp, headers=seguro)


@app.get("/anexos/{aid}/transcricao")
def anexo_transcricao(aid: int, u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    """A tela do chamado pergunta aqui até o áudio terminar de ser transcrito."""
    a = db.get(Anexo, aid)
    if not a: raise HTTPException(404)
    dono = a.mensagem if a.mensagem_id else db.get(Tarefa, a.tarefa_id)
    privado = (not dono.publica) if a.mensagem_id else dono.privada
    if not pode_ver(u, dono.chamado) or (privado and not u.interno): raise HTTPException(404)
    return {"estado": a.transcricao_estado, "texto": a.transcricao or ""}


NAVEGADOR_MOSTRA = {"png", "jpg", "jpeg", "jfif", "gif", "webp", "avif", "bmp", "ico"}


def _previa_imagem(a):
    """Miniatura em JPEG das imagens que o navegador não mostra (HEIC do iPhone, TIFF…) ou que vieram com tipo errado.
    Fica gravada ao lado do original; se nem o Pillow abrir, devolve None e a tela mostra o arquivo para baixar."""
    destino = Path(a.caminho + ".previa.jpg")
    if destino.is_file(): return destino
    try:
        from PIL import Image, ImageOps
        with open(a.caminho, "rb") as f:
            cab = f.read(32)
        assinaturas = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM")
        if a.ext in NAVEGADOR_MOSTRA and (cab.startswith(assinaturas) or cab[8:12] == b"WEBP"):
            return Path(a.caminho)   # o navegador já mostra: serve o original
        try:
            import pillow_heif; pillow_heif.register_heif_opener()
        except Exception: pass
        with Image.open(a.caminho) as im:
            im = ImageOps.exif_transpose(im); im.thumbnail((2400, 2400))
            im.convert("RGB").save(destino, "JPEG", quality=85)
        return destino
    except Exception as e:
        log.warning("prévia do anexo %s (%s): %s", a.id, a.nome, e); return None


# ---------------- lixeira (GLPI: colocar na lixeira · 30 dias para restaurar) ----------------
LIXEIRA_DIAS = 30


def _da_lixeira(db, cid):
    return db.query(Chamado).execution_options(lixeira=True).filter(Chamado.id == cid, Chamado.excluido_em != None).first()


def lixeira_colocar(db, ch, u):
    ch.excluido_em, ch.excluido_por_id = datetime.utcnow(), u.id
    S.registrar_evento(db, ch, "lixeira", f"chamado colocado na lixeira por {u.nome}", u)


def _apagar_de_vez(db, ch):
    """Exclusão definitiva: o chamado e tudo que pertence a ele, inclusive os arquivos anexados."""
    from sqlalchemy import text as _sql
    ids_msg = [m.id for m in db.query(Mensagem.id).filter(Mensagem.chamado_id == ch.id)]
    ids_tar = [t.id for t in db.query(Tarefa.id).filter(Tarefa.chamado_id == ch.id)]
    for a in db.query(Anexo).filter(or_(Anexo.mensagem_id.in_(ids_msg or [0]), Anexo.tarefa_id.in_(ids_tar or [0]))).all():
        try: Path(a.caminho).unlink(missing_ok=True)
        except OSError: pass
        db.delete(a)
    db.flush()   # 25/11/2026: os anexos precisam sair antes do DELETE em massa das mensagens (FK anexo → mensagem)
    for M in (Mensagem, Tarefa, Participante, Evento):
        db.query(M).filter(M.chamado_id == ch.id).delete(synchronize_session=False)
    if db.execute(_sql("SELECT to_regclass('apontamento')")).scalar():   # tabela da POC antiga: já não existe na produção (17/11/2026)
        db.execute(_sql("DELETE FROM apontamento WHERE chamado_id = :c"), {"c": ch.id})
    db.delete(ch)


def esvaziar_lixeira():
    db = SessionLocal()
    try:
        limite = datetime.utcnow() - timedelta(days=LIXEIRA_DIAS)
        velhos = db.query(Chamado).execution_options(lixeira=True).filter(Chamado.excluido_em != None, Chamado.excluido_em < limite).all()
        for ch in velhos:
            _apagar_de_vez(db, ch)
        db.commit()
        if velhos: log.info("lixeira: %s chamado(s) apagados de vez (mais de %s dias)", len(velhos), LIXEIRA_DIAS)
    finally:
        db.close()


@app.get("/lixeira", response_class=HTMLResponse)
def lixeira(request: Request, ok: str = "", u: Usuario = Depends(exige_direito("lixeira", "ler")), db: Session = Depends(get_db)):
    lista = db.query(Chamado).execution_options(lixeira=True).filter(Chamado.excluido_em != None).order_by(Chamado.excluido_em.desc()).all()
    quem = {x.id: x for x in db.query(Usuario).filter(Usuario.id.in_([c.excluido_por_id for c in lista if c.excluido_por_id] or [0]))}
    agora = datetime.utcnow()
    resta = {c.id: max(0, LIXEIRA_DIAS - (agora - c.excluido_em).days) for c in lista}
    return render(request, "lixeira.html", u, db, lista=lista, quem=quem, resta=resta, ok=ok, dias=LIXEIRA_DIAS)


@app.post("/lixeira/restaurar")
def lixeira_restaurar(ids: list[int] = Form([]), u: Usuario = Depends(exige_direito("lixeira", "atualizar")), db: Session = Depends(get_db)):
    n = 0
    for cid in ids:
        ch = _da_lixeira(db, cid)
        if ch:
            ch.excluido_em = ch.excluido_por_id = None
            S.registrar_evento(db, ch, "lixeira", f"chamado restaurado da lixeira por {u.nome}", u); n += 1
    db.commit()
    return RedirectResponse(f"/lixeira?ok=restaurados-{n}", status_code=303)


@app.post("/lixeira/apagar")
def lixeira_apagar(ids: list[int] = Form([]), u: Usuario = Depends(exige_direito("lixeira", "excluir")), db: Session = Depends(get_db)):
    n = 0
    for cid in ids:
        ch = _da_lixeira(db, cid)
        if ch: _apagar_de_vez(db, ch); n += 1
    db.commit()
    return RedirectResponse(f"/lixeira?ok=apagados-{n}", status_code=303)


# ---------------- ações em massa na lista de chamados (GLPI: Ações) ----------------
ACOES_MASSA = {"atualizar": "Atualizar", "acompanhamento": "Adicionar um novo acompanhamento", "tarefa": "Adicionar uma nova tarefa",
               "ator": "Adicionar um ator", "item": "Adicionar um item (computador)", "resolver": "Resolver chamados selecionados",
               "clonar": "Clonar", "unir": "Unir como acompanhamento", "lixeira": "Colocar na lixeira"}
CAMPOS_MASSA = {"status": "Status", "prioridade": "Prioridade", "urgencia": "Urgência", "impacto": "Impacto", "categoria": "Categoria",
                "tecnico": "Técnico", "grupo": "Grupo de atendimento"}


@app.post("/chamados/massa")
async def chamados_massa(request: Request, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    d = await request.form()
    ids = [int(x) for x in d.getlist("ids") if str(x).isdigit()]
    acao, volta = d.get("acao", ""), d.get("voltar") or "/chamados"
    if not volta.startswith("/chamados"): volta = "/chamados"
    feitos, erros = 0, []
    alvo = int(d.get("alvo_id") or 0) if acao == "unir" else 0
    if acao == "unir" and not (alvo and db.get(Chamado, alvo)):
        return RedirectResponse(volta + ("&" if "?" in volta else "?") + "massa=erro-alvo", status_code=303)
    for cid in ids:
        try:
            ch = pega(db, cid, u)
            if acao == "atualizar":
                campo, v = d.get("campo"), d.get("valor", "")
                if campo == "status" and v in Status.__members__ and v != "resolvido": mudar_status(cid, v, u, db, massa=True, categoria_id=0, justificativa="")
                elif campo == "prioridade" and v in NIVEIS: classificar(cid, 0, ch.urgencia, ch.impacto, v, 0, 0, "", "", fixo_planejado="", tem_fixo="", u=u, db=db)
                elif campo in ("urgencia", "impacto") and v in NIVEIS:   # prioridade recalculada pela matriz, como na tela do chamado
                    classificar(cid, 0, v if campo == "urgencia" else ch.urgencia, v if campo == "impacto" else ch.impacto, "", 0, 0, "", "", fixo_planejado="", tem_fixo="", u=u, db=db)
                elif campo == "categoria" and v.isdigit(): classificar(cid, int(v), ch.urgencia, ch.impacto, ch.prioridade, 0, 0, "", "", fixo_planejado="", tem_fixo="", u=u, db=db)
                elif campo == "tecnico" and v.isdigit(): atribuir(cid, int(v), u, db)
                elif campo == "grupo" and v.isdigit(): grupo_chamado(cid, int(v), u, db)
                else: raise HTTPException(400, "campo ou valor inválido")
            elif acao == "acompanhamento":
                texto = (d.get("texto") or "").strip()
                if not texto: raise HTTPException(400, "texto vazio")
                if ch.status == Status.fechado: raise HTTPException(400, "chamado fechado")
                publica = d.get("privado") != "1"
                db.add(Mensagem(chamado_id=ch.id, autor_id=u.id, corpo=texto, publica=publica, canal="portal"))
                if publica and ch.status == Status.novo: ch.status = Status.em_atendimento
                _tocar(ch, u, publica); db.flush(); db.refresh(ch)
                S.notificar(ch, "Novo acompanhamento" if publica else "Nota privada no chamado", f"<b>{escape(u.nome)}</b> escreveu no chamado.",
                            autor=u, citacao=texto, publico=publica, so_internos=not publica)
                db.commit()
            elif acao == "tarefa":
                minutos = duracao(d.get("minutos"), d.get("duracao_h"), d.get("duracao_m"))
                _sem_retroativo(db, u, datetime.utcnow() - timedelta(minutes=minutos), int(d.get("tipo_id") or 0))
                t = Tarefa(chamado_id=ch.id, tecnico_id=u.id, tipo_id=int(d.get("tipo_id") or 0) or None, descricao=(d.get("texto") or "").strip(),
                           inicio=datetime.utcnow() - timedelta(minutes=minutos), minutos=minutos, estado="feita", privada=d.get("privado") == "1")
                db.add(t)
                if ch.status == Status.novo: ch.status = Status.em_atendimento
                if not ch.tecnico_id: ch.tecnico_id = u.id
                _tocar(ch, u, not t.privada); db.flush(); db.refresh(ch); db.refresh(t)
                S.notificar(ch, "Nova tarefa registrada", f"<b>{escape(u.nome)}</b> registrou uma tarefa"
                            + (f" de {horas(minutos)}" if minutos else "") + "." + S.tarefa_email(t, ch.tarefas, com_privadas=t.privada),
                            autor=u, publico=not t.privada, so_internos=t.privada)
                db.commit()
            elif acao == "ator":
                participante_add(cid, int(d.get("usuario_id") or 0), "", d.get("papel") or "observador", u, db)
            elif acao == "item":
                nome = (d.get("maquina") or "").strip().lower()
                m = db.query(Maquina).filter(func.lower(Maquina.nome) == nome, Maquina.empresa_id == ch.empresa_id).first()
                if not m: raise HTTPException(400, "computador não encontrado na empresa do chamado")
                local_origem(cid, ch.local_id or 0, ch.local_texto or "", "", m.id, u, db)
            elif acao == "resolver":
                if ch.status in (Status.resolvido, Status.fechado): raise HTTPException(400, "já solucionado")
                solucao(cid, d.get("solucao_tipo") or "resolvido", d.get("texto") or "", u, db, massa=True, categoria_id=0)
            elif acao == "clonar":
                novo = Chamado(empresa_id=ch.empresa_id, solicitante_id=ch.solicitante_id, categoria_id=ch.categoria_id, titulo=ch.titulo,
                               tipo=ch.tipo, urgencia=ch.urgencia, impacto=ch.impacto, prioridade=ch.prioridade, origem=ch.origem,
                               local_id=ch.local_id, local_texto=ch.local_texto, maquina_id=ch.maquina_id, grupo_id=ch.grupo_id, status=Status.novo)
                S.aplicar_sla(novo, ch.categoria); db.add(novo); db.flush()
                if ch.mensagens:
                    db.add(Mensagem(chamado_id=novo.id, autor_id=ch.mensagens[0].autor_id, corpo=ch.mensagens[0].corpo, canal=ch.mensagens[0].canal))
                S.registrar_evento(db, novo, "abertura", f"clonado do chamado #{ch.id} por {u.nome}", u)
                S.registrar_evento(db, ch, "clonado", f"clonado no chamado #{novo.id}", u)
                db.commit()
            elif acao == "unir":
                if cid == alvo: continue
                dest = db.get(Chamado, alvo)
                corpo = f"Chamado #{ch.id} unido a este · {ch.titulo}\n\n" + (ch.mensagens[0].corpo if ch.mensagens else "")
                db.add(Mensagem(chamado_id=dest.id, autor_id=ch.solicitante_id, corpo=corpo.strip(), publica=True, canal="portal"))
                for t in list(ch.tarefas): t.chamado_id = dest.id          # as horas vão junto para o chamado de destino
                if ch.solicitante_id != dest.solicitante_id: participa(db, ch.solicitante, dest, "observador")
                S.registrar_evento(db, dest, "unido", f"chamado #{ch.id} unido como acompanhamento por {u.nome}", u)
                S.registrar_evento(db, ch, "unido", f"unido ao chamado #{dest.id}", u)
                lixeira_colocar(db, ch, u); db.commit()
            elif acao == "lixeira":
                lixeira_colocar(db, ch, u); db.commit()
            else:
                raise HTTPException(400, "ação desconhecida")
            feitos += 1
        except HTTPException as e:
            db.rollback(); erros.append(f"#{cid}: {e.detail}")
        except Exception as e:
            db.rollback(); log.exception("ação em massa %s no chamado %s", acao, cid); erros.append(f"#{cid}: erro inesperado")
    q = f"massa={acao}-{feitos}" + (f"&massa_erros={len(erros)}&massa_det=" + "; ".join(erros)[:400] if erros else "")
    from urllib.parse import quote
    return RedirectResponse(volta + ("&" if "?" in volta else "?") + quote(q, safe="=&-;#:"), status_code=303)


# ---------------- regras de busca salvas ----------------
COOKIE_BUSCA = "busca_chamados"   # última busca da lista de Chamados (vale até fechar o navegador)


def _sem_ultima_busca(resp):
    """Salvou ou trocou a padrão: a lista volta a abrir pela regra padrão."""
    resp.delete_cookie(COOKIE_BUSCA)
    return resp


def _ve_busca(u, b) -> bool:
    """Cada técnico vê só as regras que criou; o gestor vê as de todo mundo."""
    return bool(b) and (b.usuario_id == u.id or u.gestor)


def buscas_visiveis(db, u):
    qs = db.query(BuscaSalva)
    if not u.gestor:
        qs = qs.filter(BuscaSalva.usuario_id == u.id)
    return qs.order_by(BuscaSalva.ordem, BuscaSalva.nome).all()


def busca_padrao(db, u):
    bid = u.prefs.get("busca_padrao") or 0
    b = db.get(BuscaSalva, bid) if bid else None
    return b if _ve_busca(u, b) else None


@app.get("/buscas", response_class=HTMLResponse)
def buscas(request: Request, editar: int = 0, u: Usuario = Depends(exige_direito("buscas", "ler")), db: Session = Depends(get_db)):
    lista = buscas_visiveis(db, u)
    contagem = {}
    for b in lista:
        try:
            from urllib.parse import parse_qs
            from starlette.datastructures import QueryParams
            contagem[b.id] = B.aplicar(db.query(Chamado), B.ler_criterios(QueryParams(b.consulta))).count()
        except Exception:
            contagem[b.id] = None
    pb = busca_padrao(db, u)
    return render(request, "buscas.html", u, db, lista=lista, contagem=contagem, ed=b_ed if _ve_busca(u, b_ed := db.get(BuscaSalva, editar) if editar else None) else None,
                  padrao_id=pb.id if pb else 0, ok=request.query_params.get("ok", ""))


@app.post("/buscas")
def busca_salvar(id: int = Form(0), nome: str = Form(...), consulta: str = Form(...), publica: str = Form(""), ordem: int = Form(0),
                 u: Usuario = Depends(exige_direito("buscas", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "buscas", "atualizar" if id else "criar")
    b = db.get(BuscaSalva, id) if id else BuscaSalva(usuario_id=u.id)
    if b.id and b.usuario_id != u.id and not u.gestor:
        raise HTTPException(403, "Só o dono ou o gestor edita esta regra de busca.")
    b.nome, b.ordem = nome.strip()[:120], ordem
    b.consulta = consulta.split("?", 1)[-1].strip()[:4000]
    b.publica = False   # regra é de quem criou (o gestor vê todas)
    if id:
        db.commit(); return _sem_ultima_busca(RedirectResponse("/buscas", status_code=303))
    db.add(b); db.flush()
    _salvar_prefs(db, u, busca_padrao=b.id)   # busca nova vira a padrão de Chamados (troca em Configuração › Regras de busca)
    return _sem_ultima_busca(RedirectResponse("/chamados?salva=1", status_code=303))


@app.post("/buscas/padrao")
def busca_definir_padrao(busca_id: int = Form(0), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    b = db.get(BuscaSalva, busca_id) if busca_id else None
    _salvar_prefs(db, u, busca_padrao=b.id if _ve_busca(u, b) else 0)
    return _sem_ultima_busca(RedirectResponse("/buscas?ok=padrao", status_code=303))


@app.post("/buscas/{bid}/excluir")
def busca_excluir(bid: int, u: Usuario = Depends(exige_direito("buscas", "excluir")), db: Session = Depends(get_db)):
    b = db.get(BuscaSalva, bid)
    if b and (b.usuario_id == u.id or u.gestor):
        if u.prefs.get("busca_padrao") == b.id:
            _salvar_prefs(db, u, busca_padrao=0)
        db.delete(b); db.commit()
    return RedirectResponse("/buscas", status_code=303)


# ---------------- formulários (GLPI: Formcreator) ----------------
NAO_VERIF = or_(Formulario.uso == None, Formulario.uso != "verificacao")   # verificação de ambiente só existe dentro do chamado da recorrência


def formularios_de(db, u: Usuario, empresa_id: int | None):
    qs = db.query(Formulario).filter(Formulario.ativo == True, NAO_VERIF)
    emp = empresa_id if u.interno else u.empresa_id
    if emp:
        qs = qs.filter(or_(Formulario.empresa_id == emp, Formulario.empresa_id == None))
    elif not u.interno:
        qs = qs.filter(Formulario.empresa_id == None)
    return qs.order_by(Formulario.nome).all()


@app.get("/formularios", response_class=HTMLResponse)
def formularios(request: Request, empresa_id: int = 0, u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    lista = formularios_de(db, u, empresa_id or None)
    por = {}
    if u.interno and not empresa_id:
        for f in db.query(Formulario).filter(Formulario.ativo == True, NAO_VERIF).all():
            por.setdefault(f.empresa or None, []).append(f)
    clientes = sorted([(e, fs) for e, fs in por.items() if e], key=lambda x: x[0].nome)
    return render(request, "formularios.html", u, db, lista=lista, empresas=_empresas(db) if u.interno else [], empresa_id=empresa_id,
                  clientes=clientes, gerais=por.get(None, []), emp=db.get(Empresa, empresa_id) if empresa_id else None)


@app.get("/formularios/{fid}", response_class=HTMLResponse)
def formulario(request: Request, fid: int, u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    f = db.get(Formulario, fid)
    if not f or not f.ativo or (not u.interno and f.empresa_id not in (None, u.empresa_id)) or (f.uso == "verificacao" and not u.interno):
        raise HTTPException(404, "Formulário não encontrado")
    return render(request, "formulario.html", u, db, f=f, previa=f.uso == "verificacao")


@app.post("/formularios/{fid}")
async def formulario_enviar(request: Request, fid: int, u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    f = db.get(Formulario, fid)
    if not f or not f.ativo or (not u.interno and f.empresa_id not in (None, u.empresa_id)) or f.uso == "verificacao":
        raise HTTPException(404, "Formulário não encontrado")
    dados = await request.form()
    respostas, faltam = [], []
    for q in f.perguntas:
        v = dados.getlist(f"q{q.id}") if q.tipo == "multipla" else (dados.get(f"q{q.id}") or "")
        txt = ", ".join(v) if isinstance(v, list) else str(v).strip()
        if q.tipo == "data" and txt:
            try: txt = date.fromisoformat(txt).strftime("%d/%m/%Y")
            except ValueError: pass
        if q.obrigatoria and not txt:
            faltam.append(q.rotulo)
        respostas.append([q.secao, q.rotulo, txt])
    if faltam:
        return render(request, "formulario.html", u, db, f=f, erro="Preencha: " + ", ".join(faltam), valores=dados)
    emp_id = f.empresa_id or u.empresa_id
    nome_ref = next((r[2] for r in respostas if "nome" in r[1].lower() and r[2]), "")
    corpo, secao = [], None
    for sec, rot, txt in respostas:
        if sec != secao:
            corpo.append(f"\n{sec.upper()}" if sec else ""); secao = sec
        corpo.append(f"{rot}: {txt or '—'}")
    cat = f.categoria
    ch = Chamado(empresa_id=emp_id, solicitante_id=u.id, categoria_id=cat.id if cat else None,
                 titulo=(f"{f.nome}" + (f" – {nome_ref}" if nome_ref else ""))[:200], tipo=f.tipo or "requisicao",
                 urgencia="media", impacto="baixa", prioridade="media", origem="formulario", formulario_id=f.id,
                 respostas=json.dumps(respostas, ensure_ascii=False),
                 origem_ip=None if u.interno else ip_cliente(request),
                 origem_dispositivo=None if u.interno else dispositivo(request.headers.get("user-agent", ""))[:200])
    S.aplicar_sla(ch, cat); db.add(ch); db.flush()
    db.add(Mensagem(chamado_id=ch.id, autor_id=u.id, corpo="\n".join(corpo).strip(), canal="formulario"))
    S.registrar_evento(db, ch, "abertura", f"aberto pelo formulário “{f.nome}”", u)
    db.add(FormularioEnvio(formulario_id=f.id, chamado_num=ch.id, usuario_id=u.id, usuario_nome=u.nome, origem="central"))
    S.aplicar_regras(db, ch, u)
    S.notificar(ch, "Chamado registrado", f"Recebemos o formulário <b>{escape(f.nome)}</b>. O chamado é o <b>#{ch.id}</b>."
                + S.aviso_fora_do_expediente(ch.aberto_em, empresa_id=ch.empresa_id), para=[u] if not u.interno else [])
    S.avisar_equipe(db, ch, u)
    db.commit()
    return RedirectResponse(f"/chamados/{ch.id}?ok=aberto", status_code=303)


# ---------------- recorrências ----------------
@app.get("/recorrencias", response_class=HTMLResponse)
def recorrencias(request: Request, empresa_id: int | None = None, q: str = "", situacao: str = "", periodicidade: str = "", ok: str = "",
                 u: Usuario = Depends(exige_direito("recorrencias", "ler")), db: Session = Depends(get_db)):
    """Primeiro os clientes (cartões); dentro de cada cliente, as rotinas dele. A busca procura em todos."""
    if empresa_id is None:                       # sem escolha na tela: vale a empresa do topo (0 = todos os clientes)
        empresa_id = max(entidade(request, u), 0)
    base = db.query(Recorrencia).join(Empresa)
    if empresa_id: base = base.filter(Recorrencia.empresa_id == empresa_id)
    if situacao == "ativas": base = base.filter(Recorrencia.ativo == True)
    elif situacao == "pausadas": base = base.filter(Recorrencia.ativo == False)
    if periodicidade: base = base.filter(Recorrencia.periodicidade == periodicidade)
    if q:
        like = f"%{q.strip()}%"
        base = base.filter(or_(Recorrencia.titulo.ilike(like), Recorrencia.nome.ilike(like), Empresa.nome.ilike(like)))
    f = {"q": q, "situacao": situacao, "periodicidade": periodicidade}
    total = db.query(Recorrencia).count()
    ativas = db.query(Recorrencia).filter(Recorrencia.ativo == True).count()
    ctx = dict(total=total, ativas=ativas, periodos=S.PERIODOS, f=f, ok=ok, tecnicos=tecnicos(db), nomes={t.id: t.nome for t in tecnicos(db)},
               grupos=db.query(Grupo).filter(Grupo.ativo != False).order_by(Grupo.nome).all(), empresa=db.get(Empresa, empresa_id) if empresa_id else None)
    if empresa_id or q or situacao or periodicidade:
        lista = base.order_by(Empresa.nome, Recorrencia.ativo.desc(), Recorrencia.proxima_execucao).all()
        return render(request, "recorrencias.html", u, db, lista=lista, clientes=None, so_leitura=not u.pode_mudar("recorrencias"), **ctx)
    resumo = {e: (n, a or 0, p) for e, n, a, p in db.query(
        Recorrencia.empresa_id, func.count(Recorrencia.id), func.sum(case((Recorrencia.ativo == True, 1), else_=0)),
        func.min(case((Recorrencia.ativo == True, Recorrencia.proxima_execucao), else_=None))).group_by(Recorrencia.empresa_id).all()}
    clientes = [(e, *resumo.get(e.id, (0, 0, None))) for e in _empresas(db)]
    clientes.sort(key=lambda c: (c[1] == 0, c[0].nome.lower()))
    return render(request, "recorrencias.html", u, db, lista=None, clientes=clientes, so_leitura=not u.pode_mudar("recorrencias"), **ctx)


def _rec_usuarios(request, u, db, r):
    """Requerente e observadores da rotina: com uma empresa ativa no topo, só os usuários cadastrados nela (11/11/2026).
    Quem já está na rotina continua na lista, mesmo de outra empresa, para salvar sem perder o requerente."""
    q = db.query(Usuario).filter(Usuario.ativo == True)
    ent = entidade(request, u)
    if ent:
        ja = {i for i in [r.solicitante_id] + r.observadores_ids if i}
        q = q.filter(or_(Usuario.empresa_id == ent, Usuario.id.in_(ja)) if ja else Usuario.empresa_id == ent)
    return q.order_by(Usuario.nome).all()


def _rec_form(request, u, db, r):
    ref = r.inicio or r.proxima_execucao
    ini = (ref - S.FUSO_BR) if ref else datetime.combine((datetime.utcnow() - S.FUSO_BR).date() + timedelta(days=1), datetime.min.time()).replace(hour=8)
    return render(request, "recorrencia_form.html", u, db, so_leitura=not u.pode("recorrencias.atualizar" if r.id else "recorrencias.criar"), r=r, ini=ini, fim_br=(r.fim - S.FUSO_BR) if r.fim else None, empresas=_empresas(db), servicos=categorias_json(db, False),
                  tecnicos=tecnicos(db), grupos=db.query(Grupo).filter(Grupo.ativo != False).order_by(Grupo.nome).all(),
                  usuarios=_rec_usuarios(request, u, db, r), periodos=S.PERIODOS,
                  verificacoes=db.query(Formulario).filter(Formulario.uso == "verificacao", Formulario.ativo == True).order_by(Formulario.nome).all(),
                  chamados=(db.query(Chamado).filter(Chamado.recorrencia_id == r.id).order_by(Chamado.id.desc()).limit(10).all() if r.id else []))


@app.get("/recorrencias/nova", response_class=HTMLResponse)
def recorrencia_nova_tela(request: Request, empresa_id: int = 0, u: Usuario = Depends(exige_direito("recorrencias", "criar")), db: Session = Depends(get_db)):
    emp = empresa_id or entidade(request, u)
    return _rec_form(request, u, db, Recorrencia(id=0, empresa_id=emp if emp > 0 else None, periodicidade="mensal", dias_uteis=True,
                                                  ativo=True, solicitante_id=u.id, titulo="", descricao="", checklist=""))


@app.get("/recorrencias/{rid}", response_class=HTMLResponse)
def recorrencia_tela(rid: int, request: Request, u: Usuario = Depends(exige_direito("recorrencias", "ler")), db: Session = Depends(get_db)):
    r = db.get(Recorrencia, rid)
    if not r: raise HTTPException(404)
    return _rec_form(request, u, db, r)


@app.post("/recorrencias/{rid}")
def recorrencia_salvar(rid: int, titulo: str = Form(...), nome: str = Form(""), empresa_id: int = Form(...), categoria_id: int = Form(0),
                       tecnicos_sel: list[int] = Form([]), grupo_id: int = Form(0), solicitante_id: int = Form(0), observadores: list[int] = Form([]),
                       periodicidade: str = Form("mensal"), inicio: str = Form(...), hora: str = Form("08:00"), fim: str = Form(""),
                       dias_uteis: bool = Form(False), planejado: bool = Form(False), ativo: bool = Form(False), descricao: str = Form(""), checklist: str = Form(""),
                       formulario_id: int = Form(0),
                       u: Usuario = Depends(exige_direito("recorrencias", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "recorrencias", "atualizar" if rid else "criar")
    r = db.get(Recorrencia, rid) if rid else None
    if rid and not r: raise HTTPException(404)
    if not r:
        r = Recorrencia(); db.add(r)
    try:
        h, m = (int(x) for x in (hora or "08:00").split(":")[:2])
    except ValueError:
        h, m = 8, 0
    novo_inicio = datetime.strptime(inicio, "%Y-%m-%d") + timedelta(hours=h, minutes=m) + S.FUSO_BR     # Brasília → UTC
    mudou_serie = r.inicio != novo_inicio or r.periodicidade != periodicidade or r.dias_uteis != dias_uteis
    r.titulo, r.nome = titulo.strip()[:200], (nome.strip() or None) and nome.strip()[:200]
    r.empresa_id, r.categoria_id = empresa_id, categoria_id or None
    tecs = [i for i in dict.fromkeys(tecnicos_sel) if i]
    r.tecnicos, r.tecnico_id = ",".join(map(str, tecs)), (tecs[0] if tecs else None)
    r.grupo_id, r.solicitante_id = grupo_id or None, solicitante_id or None
    r.observadores = ",".join(str(i) for i in observadores if i)
    r.periodicidade = periodicidade if periodicidade in S.PERIODOS else "mensal"
    r.inicio, r.dias_uteis, r.ativo, r.planejado = novo_inicio, dias_uteis, ativo, planejado
    r.fim = (datetime.strptime(fim, "%Y-%m-%d") + timedelta(hours=23, minutes=59) + S.FUSO_BR) if fim else None
    r.descricao, r.checklist = descricao, checklist
    fv = db.get(Formulario, formulario_id) if formulario_id else None
    r.formulario_id = fv.id if fv and fv.uso == "verificacao" else None
    if mudou_serie or not r.proxima_execucao:
        agora = datetime.utcnow()
        r.proxima_execucao = r.inicio if r.inicio > agora else S.proxima(r, agora)
    db.commit()
    return RedirectResponse(f"/recorrencias/{r.id}?ok=salvo", status_code=303)


# ---------------- Comunicados aos clientes (16/12/2026) ----------------
def _com(db, cid: int):
    from models import Comunicado
    c = db.get(Comunicado, cid)
    if not c: raise HTTPException(404)
    return c


@app.get("/comunicados", response_class=HTMLResponse)
def comunicados_tela(request: Request, ok: str = "", u: Usuario = Depends(exige_direito("comunicados", "ler")), db: Session = Depends(get_db)):
    import comunicados as COM
    from models import Comunicado
    lista = db.query(Comunicado).order_by(Comunicado.enviar_em).all()
    return render(request, "comunicados.html", u, db, lista=lista, cal=COM.calendario(), situacoes=COM.SITUACOES, ok=ok,
                  n_dest=len(COM.destinatarios(db, Comunicado())), agora=datetime.utcnow(), pode=u.pode_mudar("comunicados"))


@app.post("/comunicados/gerar-feriados")
def comunicados_gerar(u: Usuario = Depends(exige_direito("comunicados", "criar")), db: Session = Depends(get_db)):
    import comunicados as COM
    n = COM.gerar_feriados(db); db.commit()
    return RedirectResponse(f"/comunicados?ok=gerados-{n}", status_code=303)


@app.get("/comunicados/arte/{cid}.png")
def comunicado_arte(cid: int, db: Session = Depends(get_db)):
    """Arte do comunicado (imagem do e-mail). Pública: o programa de e-mail do cliente baixa sem login."""
    import comunicados as COM
    from models import Comunicado
    c = db.get(Comunicado, cid)
    if not c or c.situacao == "cancelado" or COM.dados_arte(c) is None: raise HTTPException(404)
    return Response(COM.arte_png(c), media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/comunicados/whatsapp", response_class=HTMLResponse)
def comunicados_whatsapp(request: Request, u: Usuario = Depends(exige_direito("comunicados", "ler")), db: Session = Depends(get_db)):
    import comunicados as COM
    import whatsapp as W
    from models import Comunicado
    lista = db.query(Comunicado).order_by(Comunicado.enviar_em).all()
    try:
        conectado = W.estado() == "open"
    except Exception:
        conectado = False
    return render(request, "comunicados_whatsapp.html", u, db, lista=lista, situacoes=COM.SITUACOES, conectado=conectado,
                  n_wa=len(COM.destinatarios_whatsapp(db, Comunicado())), grupo=W.conf().get("resumo_grupo") or "",
                  pode=u.pode_mudar("comunicados"))


@app.get("/comunicados/{cid}/whatsapp", response_class=HTMLResponse)
def comunicado_whatsapp(cid: int, request: Request, ok: str = "", u: Usuario = Depends(exige_direito("comunicados", "ler")), db: Session = Depends(get_db)):
    import comunicados as COM
    import whatsapp as W
    c = _com(db, cid)
    dest_wa = COM.destinatarios_whatsapp(db, c)
    exemplo = dest_wa[0][0] if dest_wa else None
    return render(request, "comunicado_whatsapp.html", u, db, c=c, ok=ok, situacoes=COM.SITUACOES, dest_wa=dest_wa, exemplo=exemplo,
                  previa=COM.wa_html(COM.texto_whatsapp(c, exemplo)), grupo=W.conf().get("resumo_grupo") or "",
                  pode=u.pode_mudar("comunicados"))


@app.get("/comunicados/novo", response_class=HTMLResponse)
def comunicado_novo(request: Request, u: Usuario = Depends(exige_direito("comunicados", "criar")), db: Session = Depends(get_db)):
    from models import Comunicado
    c = Comunicado(id=0, assunto="", titulo="", rotulo="Comunicado", corpo="Olá, {nome}! Tudo bem?<br><br>", situacao="rascunho",
                   enviar_em=datetime.utcnow() + timedelta(days=1))
    return render(request, "comunicado_form.html", u, db, c=c, empresas=_empresas(db), n_dest=None)


@app.get("/comunicados/{cid}", response_class=HTMLResponse)
def comunicado_tela(cid: int, request: Request, ok: str = "", u: Usuario = Depends(exige_direito("comunicados", "ler")), db: Session = Depends(get_db)):
    import comunicados as COM
    c = _com(db, cid)
    return render(request, "comunicado_form.html", u, db, c=c, empresas=_empresas(db), ok=ok, situacoes=COM.SITUACOES,
                  dest=COM.destinatarios(db, c), dest_wa=COM.destinatarios_whatsapp(db, c), pode=u.pode_mudar("comunicados"))


@app.get("/comunicados/{cid}/previa", response_class=HTMLResponse)
def comunicado_previa(cid: int, u: Usuario = Depends(exige_direito("comunicados", "ler")), db: Session = Depends(get_db)):
    import comunicados as COM
    return HTMLResponse(COM.montar(_com(db, cid), u)[0])


@app.post("/comunicados/{cid}")
def comunicado_salvar(cid: int, assunto: str = Form(...), titulo: str = Form(...), rotulo: str = Form("Comunicado"), corpo: str = Form(""),
                      botao_texto: str = Form(""), botao_link: str = Form(""), empresa_id: int = Form(0), data: str = Form(...), hora: str = Form("09:00"),
                      u: Usuario = Depends(exige_direito("comunicados", "criar", "atualizar")), db: Session = Depends(get_db)):
    from models import Comunicado
    _checa(u, "comunicados", "atualizar" if cid else "criar")
    c = _com(db, cid) if cid else Comunicado(tipo="aviso")
    if c.situacao in ("enviando", "enviado"): raise HTTPException(400, "Comunicado já enviado")
    if not cid: db.add(c)
    try:
        h, m = (int(x) for x in (hora or "09:00").split(":")[:2])
    except ValueError:
        h, m = 9, 0
    c.assunto, c.titulo, c.rotulo = assunto.strip()[:200], titulo.strip()[:200], (rotulo.strip() or "Comunicado")[:60]
    if not c.modelo:
        c.corpo = corpo
    c.botao_texto, c.botao_link = botao_texto.strip()[:60] or None, botao_link.strip()[:300] or None
    c.empresa_id = empresa_id or None
    c.enviar_em = datetime.strptime(data, "%Y-%m-%d") + timedelta(hours=h, minutes=m) + S.FUSO_BR
    if c.situacao == "aprovado":   # mexeu depois de aprovar: volta para aprovação
        c.situacao, c.aprovado_por, c.aprovado_em = "rascunho", None, None
    db.commit()
    return RedirectResponse(f"/comunicados/{c.id}?ok=salvo", status_code=303)


@app.post("/comunicados/{cid}/{acao}")
def comunicado_acao(cid: int, acao: str, u: Usuario = Depends(exige_direito("comunicados", "atualizar")), db: Session = Depends(get_db)):
    import comunicados as COM
    c = _com(db, cid)
    if acao == "teste":
        COM.enviar(cid, so_para=u.email)
        return RedirectResponse(f"/comunicados/{cid}?ok=teste", status_code=303)
    if acao == "teste-whatsapp":
        if not u.telefone: raise HTTPException(400, "Cadastre seu telefone para receber o teste no WhatsApp")
        COM.enviar_whatsapp_teste(cid, u.telefone)
        return RedirectResponse(f"/comunicados/{cid}/whatsapp?ok=teste-whatsapp", status_code=303)
    if acao in ("canal-email", "canal-whatsapp"):
        if c.situacao in ("enviando", "enviado"): raise HTTPException(400, "Comunicado já enviado")
        if acao == "canal-email":
            c.canal_email = c.canal_email is False
        else:
            c.canal_whatsapp = c.canal_whatsapp is False
        db.commit()
        return RedirectResponse(f"/comunicados/{cid}{'/whatsapp' if acao == 'canal-whatsapp' else ''}?ok={acao}", status_code=303)
    if c.situacao in ("enviando", "enviado"): raise HTTPException(400, "Comunicado já enviado")
    if acao == "aprovar":
        c.situacao, c.aprovado_por, c.aprovado_em = "aprovado", u.id, datetime.utcnow()
    elif acao == "cancelar":
        c.situacao = "cancelado"
    elif acao == "reabrir":
        c.situacao, c.aprovado_por, c.aprovado_em = "rascunho", None, None
    elif acao == "excluir":
        _checa(u, "comunicados", "excluir"); db.delete(c); db.commit()
        return RedirectResponse("/comunicados?ok=excluido", status_code=303)
    else:
        raise HTTPException(404)
    db.commit()
    return RedirectResponse(f"/comunicados/{cid}?ok={acao}", status_code=303)


@app.post("/recorrencias/{rid}/alternar")
def recorrencia_alternar(rid: int, request: Request, u: Usuario = Depends(exige_direito("recorrencias", "atualizar")), db: Session = Depends(get_db)):
    r = db.get(Recorrencia, rid); r.ativo = not r.ativo
    if r.ativo and r.proxima_execucao <= datetime.utcnow():          # reativada: não gera o atrasado, segue da próxima data
        r.proxima_execucao = S.proxima(r, datetime.utcnow())
    db.commit()
    return RedirectResponse(request.headers.get("referer") or "/recorrencias", status_code=303)


@app.post("/recorrencias/{rid}/executar")
def recorrencia_executar(rid: int, u: Usuario = Depends(exige_direito("recorrencias", "atualizar")), db: Session = Depends(get_db)):
    S.executar_recorrencias(so_id=rid)
    ch = db.query(Chamado).filter(Chamado.recorrencia_id == rid).order_by(Chamado.id.desc()).first()
    return RedirectResponse(f"/chamados/{ch.id}" if ch else f"/recorrencias/{rid}", status_code=303)


@app.post("/recorrencias/massa/{acao}")
def recorrencia_massa(acao: str, request: Request, ids: list[int] = Form([]), grupo_id: int = Form(0), tecnicos_sel: list[int] = Form([]), u: Usuario = Depends(exige_direito("recorrencias", "atualizar", "excluir")), db: Session = Depends(get_db)):
    _checa(u, "recorrencias", "excluir" if "exclu" in acao else "atualizar")
    agora = datetime.utcnow()
    for r in db.query(Recorrencia).filter(Recorrencia.id.in_(ids)).all():
        if acao == "ativar" and not r.ativo:
            r.ativo = True
            if r.proxima_execucao <= agora: r.proxima_execucao = S.proxima(r, agora)
        elif acao == "pausar":
            r.ativo = False
        elif acao == "atribuir":                         # troca grupo e técnicos das selecionadas
            tecs = [i for i in dict.fromkeys(tecnicos_sel) if i]
            r.grupo_id = grupo_id or None
            r.tecnicos, r.tecnico_id = ",".join(map(str, tecs)), (tecs[0] if tecs else None)
    db.commit()
    return RedirectResponse(request.headers.get("referer") or "/recorrencias", status_code=303)


# ---------------- inventário ----------------
@app.get("/inventario", response_class=HTMLResponse)
def inventario(request: Request, empresa_id: int = 0, tipo: str = "", q: str = "", situacao: str = "", ok: str = "",
               u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    empresa_id = empresa_id or entidade(request, u)
    base = db.query(Maquina).filter(Maquina.ativo == True)
    if empresa_id == -1: base = base.filter(Maquina.empresa_id == None)
    elif empresa_id: base = base.filter(Maquina.empresa_id == empresa_id)
    qs = base
    if tipo: qs = qs.filter(Maquina.tipo == tipo)
    if q:
        like = f"%{q.strip()}%"
        qs = qs.filter(or_(Maquina.nome.ilike(like), Maquina.usuario.ilike(like), Maquina.ip.ilike(like), Maquina.serial.ilike(like),
                           Maquina.rustdesk_id.ilike(like), Maquina.modelo.ilike(like)))
    lim30 = datetime.utcnow() - timedelta(days=30)
    if situacao == "parada": qs = qs.filter(Maquina.ultimo_inventario < lim30)
    elif situacao == "sem_remoto": qs = qs.filter(Maquina.rustdesk_id == None)
    elif situacao == "agente": qs = qs.filter(Maquina.origem == "agente")
    total = qs.count()
    lista = qs.order_by(Maquina.ultimo_inventario.desc().nullslast()).limit(500).all()
    k = {"total": base.count(), "servidores": base.filter(Maquina.tipo == "servidor").count(),
         "notebooks": base.filter(Maquina.tipo == "notebook").count(),
         "paradas": base.filter(Maquina.ultimo_inventario < lim30).count(),
         "remoto": base.filter(Maquina.rustdesk_id != None).count(), "agente": base.filter(Maquina.origem == "agente").count()}
    return render(request, "inventario.html", u, db, lista=lista, total=total, k=k, empresas=_empresas(db), empresa_id=empresa_id,
                  tipo=tipo, q=q, situacao=situacao, ok=ok, ocs_on=INV.OCS_ON, soltas=INV.tags_sem_empresa(db))


@app.post("/inventario/sincronizar")
def inventario_sincronizar(u: Usuario = Depends(exige_perm("ocs"))):
    r = INV.sincronizar_ocs()
    return RedirectResponse("/inventario?ok=" + (f"ocs-{r.get('total', 0)}" if r.get("ok") else "ocs-erro"), status_code=303)


@app.post("/inventario/nova")
def inventario_nova(nome: str = Form(...), empresa_id: int = Form(...), tipo: str = Form("estacao"), rustdesk_id: str = Form(""),
                    usuario: str = Form(""), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    m = Maquina(nome=nome.strip()[:120], empresa_id=empresa_id, tipo=tipo, origem="manual", rustdesk_id=re.sub(r"\s", "", rustdesk_id) or None,
                usuario=usuario.strip() or None)
    db.add(m); db.commit()
    return RedirectResponse(f"/inventario/{m.id}", status_code=303)


@app.get("/inventario/{mid}", response_class=HTMLResponse)
def maquina(request: Request, mid: int, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    m = db.get(Maquina, mid)
    if not m: raise HTTPException(404, "Máquina não encontrada")
    dados = json.loads(m.dados) if m.dados else {}
    softwares = json.loads(m.softwares) if m.softwares else []
    if m.origem == "ocs" and m.ocs_id:
        extra = INV.ocs_detalhe(m.ocs_id)
        dados = {**dados, **{k: v for k, v in extra.items() if k != "softwares"}}
        softwares = extra.get("softwares", softwares)
    chamados = db.query(Chamado).filter(Chamado.maquina_id == m.id).order_by(Chamado.aberto_em.desc()).limit(30).all()
    locais = db.query(Local).filter(Local.empresa_id == m.empresa_id).order_by(Local.nome).all() if m.empresa_id else []
    return render(request, "maquina.html", u, db, m=m, dados=dados, softwares=softwares, chamados=chamados, empresas=_empresas(db),
                  locais=locais, rd=INV.rustdesk_config())


@app.post("/inventario/{mid}")
def maquina_salvar(mid: int, empresa_id: int = Form(0), local_id: int = Form(0), tipo: str = Form(""), rustdesk_id: str = Form(""),
                   anydesk_id: str = Form(""), acesso_obs: str = Form(""), ativo: str = Form("1"), u: Usuario = Depends(exige_interno),
                   db: Session = Depends(get_db)):
    m = db.get(Maquina, mid)
    m.empresa_id = empresa_id or None; m.local_id = local_id or None
    if tipo in ("estacao", "notebook", "servidor"): m.tipo = tipo
    m.rustdesk_id = re.sub(r"\s", "", rustdesk_id) or None; m.anydesk_id = re.sub(r"\s", "", anydesk_id) or None
    m.acesso_obs = acesso_obs.strip()[:300] or None; m.ativo = ativo == "1"
    db.commit()
    return RedirectResponse(f"/inventario/{mid}", status_code=303)


@app.post("/inventario/agente/{token}")
async def agente(token: str, request: Request, db: Session = Depends(get_db)):
    """Endpoint do GLPI Agent (server = <APP_URL>/inventario/agente/<token>)."""
    emp = db.query(Empresa).filter(Empresa.token_agente == token, Empresa.ativo == True).first()
    if not emp:
        return JSONResponse({"status": "error", "message": "token inválido", "expiration": 24}, status_code=403)
    try:
        msg = INV.decodificar(await request.body(), request.headers.get("content-type", ""))
    except Exception as e:
        log.warning("agente: corpo ilegível (%s) de %s", e, ip_cliente(request))
        return JSONResponse({"status": "error", "message": "formato não suportado: use o GLPI Agent 1.x", "expiration": 24}, status_code=400)
    acao = msg.get("action")
    if acao == "contact":
        return JSONResponse(INV.resposta_contato(msg))
    if acao == "inventory":
        m = INV.gravar_inventario_agente(db, emp, msg); db.commit()
        log.info("agente: inventário de %s (%s) recebido", m.nome, emp.nome)
        return JSONResponse({"status": "ok", "expiration": 12})
    return JSONResponse({"status": "ok", "expiration": 24})


@app.get("/inventario/agente/{token}")
def agente_get(token: str):
    return JSONResponse({"status": "ok", "message": "Central OneWay IT: endpoint do GLPI Agent", "expiration": 24})


# ---------------- acesso remoto ----------------
@app.get("/remoto", response_class=HTMLResponse)
def remoto(request: Request, empresa_id: int = 0, q: str = "", todos: int = 0, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    qs = db.query(Maquina).filter(Maquina.ativo == True)
    if not todos: qs = qs.filter(or_(Maquina.rustdesk_id != None, Maquina.anydesk_id != None))
    if empresa_id: qs = qs.filter(Maquina.empresa_id == empresa_id)
    if q:
        like = f"%{q.strip()}%"
        qs = qs.filter(or_(Maquina.nome.ilike(like), Maquina.usuario.ilike(like), Maquina.rustdesk_id.ilike(like), Maquina.ip.ilike(like)))
    lista = qs.order_by(Maquina.nome).limit(600).all()
    por_emp = defaultdict(list)
    for m in lista:
        por_emp[m.empresa.nome if m.empresa else "Sem empresa"].append(m)
    tot = db.query(Maquina).filter(Maquina.ativo == True)
    k = {"com_id": tot.filter(Maquina.rustdesk_id != None).count(), "total": tot.count(),
         "empresas": db.query(func.count(func.distinct(Maquina.empresa_id))).filter(Maquina.rustdesk_id != None).scalar()}
    return render(request, "remoto.html", u, db, grupos=sorted(por_emp.items()), empresas=_empresas(db), empresa_id=empresa_id, q=q,
                  todos=todos, k=k, rd=S.cfg("rustdesk", db), ok=request.query_params.get("ok", ""))


@app.post("/remoto/config")
async def remoto_config(request: Request, msi: UploadFile = File(None), u: Usuario = Depends(exige_gestor), db: Session = Depends(get_db)):
    d = await request.form(); c = S.cfg("rustdesk", db)
    for k in ("host", "relay", "api", "chave", "senha", "msi_url"):
        c[k] = (d.get(k) or "").strip()
    if msi and msi.filename:
        dados = await msi.read()
        destino = ANEXOS / "rustdesk"; destino.mkdir(parents=True, exist_ok=True)
        (destino / "instalador-oneway.msi").write_bytes(dados)
        c["msi_proprio"] = msi.filename; c["msi_tamanho"] = len(dados)
    if d.get("remover_msi") == "1":
        (ANEXOS / "rustdesk" / "instalador-oneway.msi").unlink(missing_ok=True); c.pop("msi_proprio", None)
    S.salvar_cfg("rustdesk", c, db)
    return RedirectResponse("/remoto?ok=config", status_code=303)


def rustdesk_string(c: dict) -> str:
    """Mesma string do "Exportar configuração" do RustDesk: base64url do JSON, ao contrário."""
    import base64
    js = json.dumps({"host": c.get("host", ""), "relay": c.get("relay", "") or c.get("host", ""), "api": c.get("api", ""),
                     "key": c.get("chave", "")}, separators=(",", ":"))
    return base64.urlsafe_b64encode(js.encode()).decode().rstrip("=")[::-1]


@app.get("/remoto/instalador.cmd")
def remoto_instalador(u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    """Instalador de um clique para Windows: eleva, baixa o RustDesk, aplica o servidor da OneWay IT e a senha padrão."""
    import base64
    c = S.cfg("rustdesk", db)
    if not (c.get("host") and c.get("chave")):
        raise HTTPException(400, "Configure o servidor RustDesk antes (Acesso remoto › Servidor).")
    msi_url = f"{S.APP_URL}/remoto/msi?t={S.serializer.dumps({'msi': 1})}" if c.get("msi_proprio") else c.get("msi_url")
    ps = f"""$ErrorActionPreference = 'Stop'
$Host.UI.RawUI.WindowTitle = 'OneWay IT - Acesso remoto'
Write-Host ''
Write-Host '  ONEWAY IT' -ForegroundColor DarkYellow
Write-Host '  Central de Atendimento - instalacao do acesso remoto' -ForegroundColor Gray
Write-Host ''
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$msi = Join-Path $env:TEMP 'rustdesk-oneway.msi'
Write-Host '  1/4 Baixando o RustDesk...'
Invoke-WebRequest -Uri '{msi_url}' -OutFile $msi -UseBasicParsing
Write-Host '  2/4 Instalando...'
Start-Process msiexec.exe -ArgumentList ('/i "' + $msi + '" /qn CREATEDESKTOPSHORTCUTS=Y') -Wait
$exe = Join-Path $env:ProgramFiles 'RustDesk\rustdesk.exe'
for ($i = 0; $i -lt 30 -and -not (Test-Path $exe); $i++) {{ Start-Sleep 2 }}
Start-Sleep 5
Write-Host '  3/4 Aplicando o servidor da OneWay IT e a senha padrao...'
& $exe --config '{rustdesk_string(c)}' | Out-Null
Start-Sleep 2
& $exe --password '{c.get("senha", "").replace("'", "''")}' | Out-Null
Start-Sleep 3
$id = (& $exe --get-id | Out-String).Trim()
Write-Host ''
Write-Host ('  4/4 Pronto! ID desta maquina: ' + $id) -ForegroundColor Green
Write-Host '  Informe este ID a equipe da OneWay IT (ele tambem chega sozinho pelo inventario).'
Write-Host ''
Read-Host '  Pressione Enter para fechar'
"""
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    cmd = ("@echo off\r\ntitle OneWay IT - Acesso remoto\r\n"
           "net session >nul 2>&1 || (powershell -NoProfile -Command \"Start-Process -FilePath '%~f0' -Verb RunAs\" & exit /b)\r\n"
           f"powershell -NoProfile -ExecutionPolicy Bypass -EncodedCommand {enc}\r\n")
    return HTMLResponse(cmd, media_type="application/octet-stream",
                        headers={"Content-Disposition": 'attachment; filename="OneWay IT-AcessoRemoto.cmd"'})


@app.get("/remoto/msi")
def remoto_msi(t: str = "", request: Request = None, db: Session = Depends(get_db)):
    """MSI próprio (com a marca da OneWay IT), se foi enviado. Aceita sessão da equipe ou o link assinado do instalador (7 dias)."""
    u = usuario_atual(request, db)
    ok = (u and u.interno)
    if not ok:
        try: ok = S.serializer.loads(t, max_age=7 * 86400).get("msi") == 1
        except Exception: ok = False
    arq = ANEXOS / "rustdesk" / "instalador-oneway.msi"
    if not ok or not arq.exists():
        raise HTTPException(404, "Instalador não disponível")
    return FileResponse(arq, media_type="application/x-msi", filename="RustDesk-OneWay IT.msi")


# ---------------- topo no padrão do GLPI: empresa ativa, perfil, minhas configurações ----------------
def _voltar(request: Request, padrao="/"):
    ref = request.headers.get("referer") or ""
    return ref if ref.startswith(S.APP_URL) or ref.startswith("/") else padrao


@app.post("/topo/entidade")
def topo_entidade(request: Request, empresa_id: int = Form(0), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    r = RedirectResponse(_voltar(request), status_code=303)
    r.set_cookie("entidade", str(empresa_id if empresa_id and db.get(Empresa, empresa_id) else 0), httponly=True, samesite="lax",
                 max_age=8 * 3600, secure=S.APP_URL.startswith("https"))
    return r


@app.post("/topo/perfil")
def topo_perfil(request: Request, perfil_id: int = Form(0), u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    pid = perfil_id if any(p.id == perfil_id for p in u.perfis) else 0
    if not pid and perfil_id and u.gestor_real and db.get(PerfilAcesso, perfil_id):   # gestor testando outro perfil
        pid = perfil_id
    r = RedirectResponse("/", status_code=303)   # o perfil novo pode não ver a tela atual
    r.set_cookie("perfil", str(pid), httponly=True, samesite="lax", max_age=8 * 3600, secure=S.APP_URL.startswith("https"))
    return r


def _salvar_prefs(db, u: Usuario, **novos):
    atual = {k: v for k, v in u.prefs.items()}
    atual.update(novos)
    u.preferencias = json.dumps(atual, ensure_ascii=False)
    db.commit()


@app.post("/conta/idioma")
def conta_idioma(request: Request, idioma: str = Form("pt"), db: Session = Depends(get_db)):
    """Troca de idioma pelo menu do usuário ou pela tela de entrada (sem login, fica só no navegador)."""
    idioma = idioma if idioma in i18n.IDIOMAS else "pt"
    u = usuario_atual(request, db)
    if u: _salvar_prefs(db, u, idioma=idioma)
    r = RedirectResponse(_voltar(request, "/"), status_code=303)
    r.set_cookie("idioma", idioma, max_age=365 * 86400, samesite="lax", secure=S.APP_URL.startswith("https"))
    return r


@app.post("/conta/pref")
async def conta_pref(request: Request, u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    """Gravação silenciosa do tema e do menu (botões do topo e da lateral)."""
    d = await request.json()
    ok = {}
    if d.get("tema") in ("claro", "escuro"): ok["tema"] = d["tema"]
    if d.get("menu") in ("aberto", "recolhido"): ok["menu"] = d["menu"]
    if ok: _salvar_prefs(db, u, **ok)
    return JSONResponse({"ok": bool(ok)})


@app.get("/conta", response_class=HTMLResponse)
def conta(request: Request, aba: str = "principal", ok: str = "", erro: str = "", u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    if not u.interno and aba != "principal":
        aba = "principal"
    return render(request, "conta.html", u, db, aba=aba, ok=ok, erro=erro, empresas=_empresas(db) if u.interno else [],
                  BLOCOS=BLOCOS_PESSOAL, BLOCOS_PAINEL=PI.BLOCOS, PAINEL_PADRAO=PI.BLOCOS_PADRAO)


@app.post("/conta/principal")
def conta_principal(telefone: str = Form(""), senha_atual: str = Form(""), senha_nova: str = Form(""), senha_conf: str = Form(""),
                    u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    u.telefone = telefone.strip()[:30] or None
    if senha_nova:
        if not S.confere_senha(senha_atual, u.senha_hash):
            db.commit(); return RedirectResponse("/conta?erro=senha-atual", status_code=303)
        if len(senha_nova) < 8 or senha_nova != senha_conf:
            db.commit(); return RedirectResponse("/conta?erro=senha-nova", status_code=303)
        u.senha_hash = S.hash_senha(senha_nova); S.matrix_registrar(u, senha_nova); S.marcar_senha_propria(u, True)
    db.commit()
    return RedirectResponse("/conta?ok=" + ("senha" if senha_nova else "principal"), status_code=303)


@app.post("/conta/foto")
async def conta_foto(foto: UploadFile = File(None), remover: str = Form(""), u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    """Foto do usuário: recortada em quadrado de 256 px e regravada em JPEG (sem metadados)."""
    pasta = ANEXOS / "fotos"; pasta.mkdir(parents=True, exist_ok=True)
    antiga = pasta / u.foto if u.foto else None
    if remover:
        u.foto = None
    else:
        dados = await foto.read() if foto else b""
        if not dados or len(dados) > 8 * 1024 * 1024:
            return RedirectResponse("/conta?erro=foto", status_code=303)
        try:
            import io
            from PIL import Image, ImageOps
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(dados))).convert("RGB")
            lado = min(im.size)
            im = im.crop(((im.width - lado) // 2, (im.height - lado) // 2, (im.width + lado) // 2, (im.height + lado) // 2)).resize((256, 256))
            nome = f"{u.id}-{uuid.uuid4().hex[:8]}.jpg"
            im.save(pasta / nome, "JPEG", quality=86)
        except Exception:
            return RedirectResponse("/conta?erro=foto", status_code=303)
        u.foto = nome
    db.commit()
    if antiga and antiga.exists() and antiga.name != u.foto:
        antiga.unlink(missing_ok=True)
    return RedirectResponse("/conta?ok=" + ("foto-removida" if remover else "foto"), status_code=303)


@app.get("/foto/{uid}")
def foto_usuario(uid: int, u: Usuario = Depends(exige), db: Session = Depends(get_db)):
    x = db.get(Usuario, uid)
    arq = ANEXOS / "fotos" / x.foto if x and x.foto else None
    if not arq or not arq.exists():
        raise HTTPException(404)
    return FileResponse(arq, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/conta/personalizacao")
def conta_personalizacao(request: Request, estilo: str = Form("vidro"), tema: str = Form(""), menu: str = Form("aberto"), posicao: str = Form("vertical"), pp: int = Form(50), inicio: str = Form("auto"),
                         entidade_padrao: int = Form(0), perfil_padrao: int = Form(0), idioma: str = Form("pt"),
                         u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    _salvar_prefs(db, u, tema=tema if tema in ("claro", "escuro") else "", menu=menu if menu == "recolhido" else "aberto",
                  posicao="horizontal" if posicao == "horizontal" else "vertical", idioma=idioma if idioma in i18n.IDIOMAS else "pt",
                  estilo="classico" if estilo == "classico" else "vidro",
                  pp=pp if pp in (20, 50, 100, 200) else 50, inicio=inicio if inicio in ("auto", "inicio", "visao", "pessoal", "meus", "fila", "chamados") else "auto",
                  entidade=entidade_padrao if db.get(Empresa, entidade_padrao) else 0,
                  perfil=perfil_padrao if any(p.id == perfil_padrao for p in u.perfis) else 0)
    r = RedirectResponse("/conta?aba=personalizacao&ok=personalizacao", status_code=303)
    r.delete_cookie("entidade"); r.delete_cookie("perfil")   # passam a valer os padrões salvos
    return r


@app.post("/conta/painel")
async def conta_painel(request: Request, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    d = await request.form()
    ordem = sorted((int(d.get(f"ordem_{k}") or 99), k) for k in PI.BLOCOS if d.get(f"bloco_{k}") == "1")
    _salvar_prefs(db, u, painel_blocos=[k for _, k in ordem])
    return RedirectResponse("/conta?aba=painel&ok=painel", status_code=303)


@app.post("/conta/pessoal")
async def conta_pessoal(request: Request, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    d = await request.form()
    ordem = sorted((int(d.get(f"ordem_{k}") or 99), k) for k in BLOCOS_PESSOAL if d.get(f"bloco_{k}") == "1")
    _salvar_prefs(db, u, blocos=[k for _, k in ordem])
    return RedirectResponse("/conta?aba=pessoal&ok=pessoal", status_code=303)


@app.get("/pessoal", response_class=HTMLResponse)
def pessoal(request: Request, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    """Visão pessoal (GLPI: página inicial › Visão pessoal), com os blocos escolhidos em Minhas configurações."""
    ent = entidade(request, u)
    agora = datetime.utcnow()

    def ch(*filtros):
        q = db.query(Chamado).filter(*filtros)
        if ent: q = q.filter(Chamado.empresa_id == ent)
        return q.order_by(Chamado.atualizado_em.desc()).limit(50).all()

    blocos = [b for b in u.prefs.get("blocos", []) if b in BLOCOS_PESSOAL]
    dados = {}
    if "horas" in blocos:
        hoje_l = (agora - FUSO).date()
        def soma(desde):
            q = db.query(func.coalesce(func.sum(Tarefa.minutos), 0)).join(Chamado, Chamado.id == Tarefa.chamado_id).filter(Tarefa.tecnico_id == u.id,
                                                                            Tarefa.inicio >= datetime.combine(desde, datetime.min.time()) + FUSO)
            return q.scalar() or 0
        dados["horas"] = {"hoje": soma(hoje_l), "semana": soma(hoje_l - timedelta(days=hoje_l.weekday())), "mes": soma(hoje_l.replace(day=1))}
    if "atendendo" in blocos:
        dados["atendendo"] = ch(Chamado.tecnico_id == u.id, Chamado.status.in_([Status.novo, Status.em_atendimento, Status.planejado]))
    if "sla" in blocos:
        dados["sla"] = ch(Chamado.tecnico_id == u.id, Chamado.status.in_(ABERTOS), Chamado.sla_pausado_em == None, Chamado.sla_solucao_em != None,
                          Chamado.sla_solucao_em <= agora + timedelta(hours=24))
    if "tarefas" in blocos:
        q = db.query(Tarefa).join(Chamado).filter(Tarefa.tecnico_id == u.id, Tarefa.estado == "a_fazer")
        if ent: q = q.filter(Chamado.empresa_id == ent)
        dados["tarefas"] = q.order_by(Tarefa.inicio).limit(50).all()
    if "pendentes" in blocos:
        dados["pendentes"] = ch(Chamado.tecnico_id == u.id, Chamado.status == Status.aguardando_cliente)
    if "aprovacao" in blocos:
        dados["aprovacao"] = ch(Chamado.tecnico_id == u.id, Chamado.status == Status.resolvido)
    if "grupos" in blocos:
        dados["grupos"] = ch(Chamado.grupo_id.in_(meus_grupos(db, u) or [0]), Chamado.tecnico_id == None, Chamado.status.in_(ABERTOS))
    if "observador" in blocos:
        ids = [p.chamado_id for p in db.query(Participante).filter(Participante.usuario_id == u.id, Participante.papel == "observador")]
        dados["observador"] = ch(Chamado.id.in_(ids or [0]), Chamado.status != Status.fechado)
    if "licencas" in blocos:
        q = db.query(Licenca).filter(Licenca.ativo == True, Licenca.vencimento <= date.today() + timedelta(days=30))
        if ent: q = q.filter(Licenca.empresa_id == ent)
        dados["licencas"] = q.order_by(Licenca.vencimento).all()
    return render(request, "pessoal.html", u, db, blocos=blocos, dados=dados, BLOCOS=BLOCOS_PESSOAL)



# ---------------- pesquisa de satisfação (CSAT em 1 clique e NPS trimestral, 28/11/2026) ----------------
@app.get("/avaliar/{cid}/{tok}/{nota}", response_class=HTMLResponse)
def avaliar_link(request: Request, cid: int, tok: str, nota: int, db: Session = Depends(get_db)):
    import pesquisa as PQ
    ch = db.get(Chamado, cid)
    if not ch or ch.excluido_em or not PQ.confere("csat", cid, tok) or nota not in (1, 2, 3, 4, 5):
        return render(request, "pesquisa.html", tipo="invalido")
    return render(request, "pesquisa.html", tipo="csat", ch=ch, nota=nota, tok=tok, CARAS=PQ.CARAS,
                  acao=f"/avaliar/{cid}/{tok}")


@app.post("/avaliar/{cid}/{tok}")
def avaliar_gravar(request: Request, cid: int, tok: str, nota: int = Form(...), comentario: str = Form(""), js: str = Form(""),
                   db: Session = Depends(get_db)):
    import pesquisa as PQ
    ch = db.get(Chamado, cid)
    if not ch or ch.excluido_em or not PQ.confere("csat", cid, tok):
        raise HTTPException(404, "Pesquisa não encontrada.")
    PQ.gravar_csat(db, ch, nota, comentario); db.commit()
    if js:
        return JSONResponse({"ok": True})
    return render(request, "pesquisa.html", tipo="csat", ch=ch, nota=ch.avaliacao, tok=tok, CARAS=PQ.CARAS, acao=f"/avaliar/{cid}/{tok}",
                  enviado=bool(comentario.strip()))


@app.get("/nps/{rid}/{tok}/{nota}", response_class=HTMLResponse)
def nps_link(request: Request, rid: int, tok: str, nota: int, db: Session = Depends(get_db)):
    import pesquisa as PQ
    from models import NpsResposta
    r = db.get(NpsResposta, rid)
    if not r or not PQ.confere("nps", rid, tok) or not 0 <= nota <= 10:
        return render(request, "pesquisa.html", tipo="invalido")
    return render(request, "pesquisa.html", tipo="nps", r=r, nota=nota, tok=tok, acao=f"/nps/{rid}/{tok}")


@app.post("/nps/{rid}/{tok}")
def nps_gravar(request: Request, rid: int, tok: str, nota: int = Form(...), comentario: str = Form(""), js: str = Form(""),
               db: Session = Depends(get_db)):
    import pesquisa as PQ
    from models import NpsResposta
    r = db.get(NpsResposta, rid)
    if not r or not PQ.confere("nps", rid, tok) or not 0 <= nota <= 10:
        raise HTTPException(404, "Pesquisa não encontrada.")
    r.nota, r.respondido_em = nota, datetime.utcnow()
    if comentario.strip():
        r.comentario = comentario.strip()[:1000]
    db.commit()
    if js:
        return JSONResponse({"ok": True})
    return render(request, "pesquisa.html", tipo="nps", r=r, nota=r.nota, tok=tok, acao=f"/nps/{rid}/{tok}", enviado=bool(comentario.strip()))


@app.get("/satisfacao", response_class=HTMLResponse)
def satisfacao(request: Request, dias: int = 90, u: Usuario = Depends(exige_gestor), db: Session = Depends(get_db)):
    import pesquisa as PQ
    from models import NpsResposta
    dias = max(7, min(730, dias))
    desde = datetime.utcnow() - timedelta(days=dias)
    av = (db.query(Chamado).filter(Chamado.avaliacao != None, Chamado.excluido_em == None, Chamado.glpi_id == None,
                                   func.coalesce(Chamado.avaliado_em, Chamado.fechado_em) >= desde).all())
    pedidos = db.query(Chamado).filter(Chamado.resolvido_em >= desde, Chamado.recorrencia_id == None, Chamado.glpi_id == None,
                                       Chamado.excluido_em == None).count()
    por = lambda chave, nome: sorted(({"nome": k, **PQ.resumo_csat(v)} for k, v in _agrupa(av, chave, nome).items()),
                                     key=lambda x: (-x["total"], x["nome"]))
    respostas = db.query(NpsResposta).order_by(NpsResposta.trimestre.desc()).all()
    tris = sorted({r.trimestre for r in respostas}, reverse=True)
    nps_tri = [{"trimestre": t, **PQ.resumo_nps([r for r in respostas if r.trimestre == t])} for t in tris]
    ultimo = [r for r in respostas if tris and r.trimestre == tris[0]]
    nps_emp = sorted(({"nome": k, **PQ.resumo_nps(v)} for k, v in _agrupa(ultimo, lambda r: r.empresa_id, lambda r: r.empresa.nome if r.empresa else "—").items()),
                     key=lambda x: (-x["respostas"], x["nome"]))
    comentarios = sorted([c for c in av if c.avaliacao_comentario], key=lambda c: c.avaliado_em or c.fechado_em or datetime.min, reverse=True)[:30]
    nps_coment = [r for r in respostas if r.comentario][:30]
    return render(request, "satisfacao.html", u, db, pagina="satisfacao", dias=dias, csat=PQ.resumo_csat(av), pedidos=pedidos,
                  por_tecnico=por(lambda c: c.tecnico_id, lambda c: c.tecnico.nome if c.tecnico else "Sem técnico"),
                  por_empresa=por(lambda c: c.empresa_id, lambda c: c.empresa.nome if c.empresa else "—"),
                  comentarios=comentarios, nps_tri=nps_tri, nps_emp=nps_emp, nps_coment=nps_coment, conf_pq=PQ.conf(db))


def _agrupa(itens, chave, nome) -> dict:
    out = defaultdict(list); nomes = {}
    for x in itens:
        k = chave(x); nomes.setdefault(k, nome(x)); out[k].append(x)
    return {nomes[k]: v for k, v in out.items()}

# ---------------- fechamento de horas (horas extras dia 28 ao meio-dia, fev 26 · mês dia 2, às 18h) ----------------
def _equipe_fechamento(db):
    return FECH.equipe(db)


@app.get("/fechamento", response_class=HTMLResponse)
def fechamento(request: Request, ok: str = "", u: Usuario = Depends(exige_direito("fechamento", "ler")), db: Session = Depends(get_db)):
    c = FECH.conf(db); tst = FECH.teste(u); cs = FECH.ciclos_de(db, u)
    feitos = FECH.confirmacoes(db, u.id, cs)
    if tst:   # no teste vale o que foi clicado no teste, não o que está gravado de verdade
        feitos = {(x, k["competencia"]): FechamentoHoras(tipo=x, competencia=k["competencia"], minutos=0, confirmado_em=datetime.utcnow())
                  for k in cs for x in tst.get("ok", []) if x == k["tipo"]}
    meus = [{**x, "tarefas": FECH.tarefas(db, u.id, x), "feito": feitos.get((x["tipo"], x["competencia"]))} for x in cs]
    for x in meus: x["minutos"] = sum(t.minutos for t in x["tarefas"])
    equipe = []
    if u.coordena:
        todos = {(f.usuario_id, f.tipo, f.competencia): f for f in db.query(FechamentoHoras).filter(
            FechamentoHoras.competencia.in_([x["competencia"] for x in cs])).all()}
        for p in _equipe_fechamento(db):
            linha = {"u": p}
            for x in cs:
                linha[x["tipo"]] = {"min": sum(t.minutos for t in FECH.tarefas(db, p.id, x)), "feito": todos.get((p.id, x["tipo"], x["competencia"]))}
            equipe.append(linha)
        from models import Usuario as U_
        for uid in c["isentos_visiveis"]:   # gestores isentos: aparecem com as horas, mas não confirmam
            p = db.get(U_, uid)
            if p and p.ativo:
                equipe.append({"u": p, "isento": True, **{x["tipo"]: {"min": sum(t.minutos for t in FECH.tarefas(db, p.id, x)), "feito": None} for x in cs}})
    return render(request, "fechamento.html", u, db, so_leitura=not u.pode("fechamento.atualizar"), ciclos=meus, equipe=equipe, conf=c, fecha=FECH.fecha_horas(c, u) or bool(tst), ok=ok, agora_local=FECH.agora_local(),
                  reembolso=FECH.emails_reembolso(c), teste=tst, CENARIOS=FECH.CENARIOS)


@app.post("/fechamento/confirmar")
def fechamento_confirmar(tipo: str = Form(...), u: Usuario = Depends(exige_direito("fechamento", "atualizar")), db: Session = Depends(get_db)):
    tst = FECH.teste(u)
    if not tst and not FECH.fecha_horas(FECH.conf(db), u):
        raise HTTPException(403, "O fechamento de horas não se aplica a você.")
    x = next((c for c in FECH.ciclos_de(db, u) if c["tipo"] == tipo), None)
    if tst and x and x["aberto"] and x["liberado"]:
        _salvar_prefs(db, u, fech_teste={**tst, "ok": sorted(set(tst.get("ok", [])) | {tipo})})
        return RedirectResponse(f"/fechamento?ok={tipo}", status_code=303)
    if not x or not x["aberto"]:
        return RedirectResponse("/fechamento?ok=prazo", status_code=303)
    if not x["liberado"]:
        return RedirectResponse("/fechamento?ok=cedo", status_code=303)
    if not db.query(FechamentoHoras).filter_by(usuario_id=u.id, tipo=tipo, competencia=x["competencia"]).first():
        db.add(FechamentoHoras(usuario_id=u.id, tipo=tipo, competencia=x["competencia"],
                               minutos=sum(t.minutos for t in FECH.tarefas(db, u.id, x))))
        db.commit()
    return RedirectResponse(f"/fechamento?ok={tipo}", status_code=303)


@app.post("/fechamento/reabrir")
def fechamento_reabrir(tipo: str = Form(...), u: Usuario = Depends(exige_direito("fechamento", "atualizar")), db: Session = Depends(get_db)):
    """Até o prazo, o técnico pode desfazer o OK para lançar algo que esqueceu."""
    tst = FECH.teste(u)
    if tst:
        _salvar_prefs(db, u, fech_teste={**tst, "ok": [x for x in tst.get("ok", []) if x != tipo]})
        return RedirectResponse("/fechamento?ok=reaberto", status_code=303)
    x = next((c for c in FECH.ciclos_de(db, u) if c["tipo"] == tipo), None)
    if x and x["aberto"]:
        db.query(FechamentoHoras).filter_by(usuario_id=u.id, tipo=tipo, competencia=x["competencia"]).delete(); db.commit()
    return RedirectResponse("/fechamento?ok=reaberto", status_code=303)


@app.post("/fechamento/teste")
def fechamento_teste(cenario: str = Form(""), u: Usuario = Depends(exige_coord), db: Session = Depends(get_db)):
    """Liga (ou desliga, com cenário vazio) a simulação dos alertas na própria conta, até o fim do dia."""
    _salvar_prefs(db, u, fech_teste={"cenario": cenario, "ate": FECH.agora_local().strftime("%Y-%m-%d"), "ok": []} if cenario in FECH.CENARIOS else {})
    return RedirectResponse("/fechamento?ok=" + ("teste" if cenario in FECH.CENARIOS else "teste-fim"), status_code=303)


@app.post("/fechamento/config")
def fechamento_config(extras_dia: int = Form(28), extras_dia_fev: int = Form(26), extras_hora: int = Form(12), extras_corte: int = Form(18),
                      mensal_dia: int = Form(30), hora: int = Form(18), alerta_extras: int = Form(2),
                      alerta_mensal: int = Form(1), intervalo_h: int = Form(3),
                      expediente_ini: int = Form(8), expediente_fim: int = Form(18), reembolso_emails: str = Form(""),
                      whatsapp_ids: list[int] = Form([]), fecham: list[int] = Form([]), u: Usuario = Depends(exige_gestor), db: Session = Depends(get_db)):
    lim = lambda v, a, b: max(a, min(b, v))
    S.salvar_cfg("fechamento", {"extras_dia": lim(extras_dia, 1, 31), "extras_dia_fev": lim(extras_dia_fev, 1, 28),
                                "extras_hora": lim(extras_hora, 0, 23), "extras_corte": lim(extras_corte, 0, 23),
                                "whatsapp_ids": sorted(set(whatsapp_ids)), "fecham": sorted(set(fecham)), "isentos": FECH.conf(db)["isentos"],
                                "mensal_dia": lim(mensal_dia, 1, 31), "hora": lim(hora, 0, 23),
                                "alerta_extras": lim(alerta_extras, 0, 10), "alerta_mensal": lim(alerta_mensal, 0, 10),
                                "intervalo_h": lim(intervalo_h, 1, 24), "expediente_ini": lim(expediente_ini, 0, 23),
                                "expediente_fim": lim(max(expediente_fim, expediente_ini + 1), 1, 24),
                                "reembolso_emails": ", ".join(e.strip().lower() for e in re.split(r"[,;\s]+", reembolso_emails) if "@" in e)}, db)
    return RedirectResponse("/admin?aba=fechamento&ok=config", status_code=303)


@app.get("/inicio", response_class=HTMLResponse)
def inicio(request: Request, dias: int = 7, u: Usuario = Depends(exige_direito("painel_inicio", "ler")), db: Session = Depends(get_db)):
    """Painel no modelo "Dashboard OneWay IT em Vidro e Gradientes"."""
    ent = entidade(request, u); agora_l = datetime.utcnow() - FUSO
    dias = dias if dias in (7, 30, 90) else 7
    blocos = [b for b in (u.prefs.get("painel_blocos") or PI.BLOCOS_PADRAO) if b in PI.BLOCOS]
    sla = PI.sla_proximos(db, ent) if "sla" in blocos else {"cartao": [], "proximos": [], "vencidos": []}
    return render(request, "inicio.html", u, db, saudacao=PI.saudacao(agora_l), hoje_ext=PI.data_extenso(agora_l), hora=agora_l.strftime("%H:%M"),
                  kpis=PI.kpis(db, ent) if "indicadores" in blocos else [], barras=PI.por_status(db, dias, ent) if "status" in blocos else [],
                  dias=dias, atividades=PI.atividades(db, 8, ent) if "atividades" in blocos else [],
                  sla=sla, recentes=PI.chamados_recentes(db, ent) if "chamados" in blocos else [],
                  blocos=blocos, empresa_nome=db.get(Empresa, ent).nome if ent else "")


@app.get("/guia", response_class=HTMLResponse)
def guia(request: Request, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    """Ajuda › Me guie pela plataforma (mesmo modelo do guia do DP)."""
    agora = datetime.utcnow()
    rotina = {"atendendo": db.query(Chamado).filter(Chamado.tecnico_id == u.id, Chamado.status.in_(ABERTOS)).count(),
              "sem_dono": db.query(Chamado).filter(Chamado.tecnico_id == None, Chamado.status.in_(ABERTOS)).count(),
              "sla": db.query(Chamado).filter(Chamado.tecnico_id == u.id, Chamado.status.in_(ABERTOS), Chamado.sla_pausado_em == None, Chamado.sla_solucao_em != None,
                                              Chamado.sla_solucao_em <= agora + timedelta(hours=24)).count(),
              "pendentes": db.query(Chamado).filter(Chamado.tecnico_id == u.id, Chamado.status == Status.aguardando_cliente).count(),
              "licencas": db.query(Licenca).filter(Licenca.ativo == True, Licenca.vencimento <= date.today() + timedelta(days=30)).count()}
    return render(request, "guia.html", u, db, rotina=rotina)


# ---------------- relatórios (GLPI: Ferramentas › Relatórios › Relatório técnico) ----------------
def _tarefas_periodo(db, inicio: date, fim: date, tecnico_id=0, empresa_id=0):
    """Tarefas com tempo lançado no período (datas locais, -03), como o relatório técnico do GLPI."""
    q = db.query(Tarefa).join(Chamado, Chamado.id == Tarefa.chamado_id).filter(
        Tarefa.minutos != None,   # 0 min entra, como no relatório técnico do GLPI
        Tarefa.inicio >= datetime.combine(inicio, datetime.min.time()) + timedelta(hours=3),
        Tarefa.inicio < datetime.combine(fim + timedelta(days=1), datetime.min.time()) + timedelta(hours=3))
    if tecnico_id: q = q.filter(Tarefa.tecnico_id == tecnico_id)
    if empresa_id: q = q.filter(Chamado.empresa_id == empresa_id)
    from sqlalchemy.orm import joinedload
    q = q.options(joinedload(Tarefa.chamado).joinedload(Chamado.empresa), joinedload(Tarefa.chamado).joinedload(Chamado.solicitante),
                  joinedload(Tarefa.chamado).joinedload(Chamado.categoria), joinedload(Tarefa.tecnico), joinedload(Tarefa.tipo))
    return q.order_by(Tarefa.inicio, Tarefa.id).all()


@app.get("/relatorios")
def relatorios_antigo():
    return RedirectResponse("/relatorio?vista=exportavel", status_code=303)


# ---------------- Relatório de Chamados dentro da Central (Administração › Relatório) ----------------
import painel_relatorio as PR


def exige_relatorio(u: Usuario = Depends(exige)) -> Usuario:
    if not u.relatorio_escopo:
        raise HTTPException(403, "Seu perfil não tem acesso ao Relatório (permissão Relatório (leitor) em Perfis)")
    return u


def exige_relatorio_total(u: Usuario = Depends(exige_relatorio)) -> Usuario:
    """Controle › Relatório exportável: só gestão e coordenação."""
    if u.relatorio_escopo != "tudo":
        raise HTTPException(403, "O Relatório exportável é da gestão e da coordenação")
    return u


@app.get("/relatorio", response_class=HTMLResponse)
def relatorio_central(request: Request, vista: str = "", u: Usuario = Depends(exige_relatorio), db: Session = Depends(get_db)):
    return render(request, "relatorio.html", u, db, vista=re.sub(r"[^a-z]", "", vista))


@app.get("/relatorio/painel")
def relatorio_painel(u: Usuario = Depends(exige_relatorio)):
    return FileResponse(Path("static/relatorio/painel.html"), media_type="text/html", headers={"Cache-Control": "no-store"})


@app.get("/relatorio/api/sessao")
def relatorio_sessao(u: Usuario = Depends(exige_relatorio), db: Session = Depends(get_db)):
    esc = u.relatorio_escopo
    return {"email": u.email, "nome": u.nome, "perfil": u.papel, "origem": "central", "podeImportar": False, "podeAuditar": False,
            "podeExportar": esc == "tudo", "escopo": esc,
            "clientes": [u.empresa.nome] if esc == "cliente" and u.empresa else
                        sorted(e.nome for e in db.query(Empresa).filter(Empresa.id.in_(S.empresas_atendidas(db, u) or [0]))) if esc == "atendidos" else None}


@app.get("/relatorio/api/dados")
def relatorio_dados(request: Request, u: Usuario = Depends(exige_relatorio), db: Session = Depends(get_db)):
    esc = u.relatorio_escopo
    emp = S.empresas_atendidas(db, u) if esc == "atendidos" else None
    ent = u.empresa_id if esc == "cliente" else entidade(request, u)
    if emp is not None and ent not in emp: ent = 0
    return JSONResponse(PR.dados(db, esc, u.id, ent, empresas=emp))


@app.get("/relatorio/api/versao")
def relatorio_versao(u: Usuario = Depends(exige_relatorio), db: Session = Depends(get_db)):
    return {"versao": PR.versao(db), "fonte": "central"}


def _rel_params(inicio, fim):
    try:
        a, b = date.fromisoformat(inicio), date.fromisoformat(fim)
    except ValueError:
        raise HTTPException(400, "Informe data inicial e data final.")
    return (a, b) if a <= b else (b, a)


@app.get("/relatorio/api/relatorio-tecnico/opcoes")
def relatorio_opcoes(u: Usuario = Depends(exige_relatorio_total), db: Session = Depends(get_db)):
    tecs = db.query(Usuario).filter(Usuario.id.in_(db.query(Tarefa.tecnico_id).distinct())).order_by(Usuario.nome).all()
    return {"tecnicos": [{"id": t.id, "nome": t.nome, "ativo": t.ativo} for t in tecs],
            "clientes": [{"id": e.id, "nome": e.nome} for e in db.query(Empresa).order_by(Empresa.nome).all()]}


@app.get("/relatorio/api/relatorio-tecnico")
def relatorio_tecnico_json(request: Request, inicio: str = "", fim: str = "", tecnico: int = 0, cliente: int = 0,
                           u: Usuario = Depends(exige_relatorio_total), db: Session = Depends(get_db)):
    a, b = _rel_params(inicio, fim)
    lista = sorted(_tarefas_periodo(db, a, b, tecnico, cliente or entidade(request, u)), key=lambda t: (t.inicio, t.id), reverse=True)
    campos = ["demanda", "data", "cliente", "tipo", "requerente", "atividade", "analista", "categoria", "tempo"]
    linhas = [dict(zip(campos, l), segundos=t.minutos * 60) for t, l in zip(lista, linhas_glpi(lista))]
    return {"de": a.isoformat(), "ate": b.isoformat(), "linhas": linhas}


@app.get("/relatorio/api/relatorio-tecnico.csv")
def relatorio_tecnico_csv(request: Request, inicio: str = "", fim: str = "", tecnico: int = 0, cliente: int = 0,
                          u: Usuario = Depends(exige_relatorio_total), db: Session = Depends(get_db)):
    a, b = _rel_params(inicio, fim)
    return relatorios_csv(a.isoformat(), b.isoformat(), tecnico, cliente or entidade(request, u), u, db)


# CSV no formato do GLPI (Ferramentas › Relatórios › Relatório técnico), o que a planilha de relatório técnico lê
TIPO_GLPI = {"presencial": "01.Tarefa Presencial", "remoto": "02.Tarefa Remota", "tarefa presencial": "01.Tarefa Presencial",
             "tarefa remota": "02.Tarefa Remota", "hora extra tecnica": "03.Hora Extra Técnico", "hora extra tecnica": "03.Hora Extra Técnico",
             "hora extra tecnico": "03.Hora Extra Técnico", "hora extra cliente": "04.Hora Extra Cliente", "deslocamento": "05.Deslocamento",
             "participacao em reuniao": "06.Participação em Reunião", "gerenciamento": "07.Gerenciamento", "treinamento": "08.Treinamento",
             "gestao": "09.Gestão", "servicos adicionais": "10.Serviços Adicionais"}


def _sem_acento(t):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t or "") if unicodedata.category(c) != "Mn").lower().strip()


def _texto_glpi(html_):
    """Conteúdo da tarefa como o GLPI exporta: texto puro, quebras de linha mantidas."""
    import html as _h
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", html_ or "")
    t = _h.unescape(re.sub(r"<[^>]+>", "", t))
    return re.sub(r"\n{3,}", "\n\n", t.replace("\r", "")).strip()


def _pessoa_glpi(u):
    """Nome como no GLPI: "Fulano de Tal - OneWay" (na Central é "Fulano de Tal | OneWay IT")."""
    if not u:
        return ""
    nome, _, org = u.nome.partition(" | ")
    org = "OneWay IT" if _sem_acento(org).startswith("ow") else org
    return f"{nome.strip()} - {org.strip()}" if org else nome.strip()


def linhas_glpi(lista):
    for t in lista:
        ch = t.chamado
        emp = ch.empresa.nome if ch.empresa else ""
        cliente = "OneWay IT" if _sem_acento(emp).startswith("ow") else f"00.{emp}"
        tipo = TIPO_GLPI.get(_sem_acento(t.tipo.nome), t.tipo.nome) if t.tipo else ""
        cat = (ch.categoria.caminho if ch.categoria else "").replace(" › ", " > ")
        yield [str(ch.id), (t.inicio - FUSO).strftime("%d-%m-%Y"), cliente, tipo, _pessoa_glpi(ch.solicitante),
               _texto_glpi(t.descricao), _pessoa_glpi(t.tecnico), cat,
               f"{t.minutos // 60:02d}:{t.minutos % 60:02d}:00"]


def dias_uteis(a: date, b: date) -> int:
    """Segunda a sexta entre a e b, sem os feriados nacionais (os mesmos do Fechamento de horas)."""
    from fechamento import FERIADOS
    return sum(1 for i in range((b - a).days + 1) if (d := a + timedelta(days=i)).weekday() < 5 and d not in FERIADOS)


@app.get("/relatorio/api/relatorio-tecnico.xlsx")
def relatorio_tecnico_xlsx(request: Request, inicio: str = "", fim: str = "", tecnico: int = 0, cliente: int = 0,
                           u: Usuario = Depends(exige_relatorio_total), db: Session = Depends(get_db)):
    """Planilha no layout do modelo de relatório técnico: uma aba, Ticket…Duração, total em I2000 e dias úteis em L1/O1."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side
    a, b = _rel_params(inicio, fim)
    lista = sorted(_tarefas_periodo(db, a, b, tecnico, cliente or entidade(request, u)), key=lambda t: (t.inicio, t.id), reverse=True)
    wb = Workbook(); ws = wb.active; ws.title = "Planilha1"
    fonte, meio = Font(name="Aptos Narrow", size=9), Alignment(horizontal="center", vertical="center")
    for col, larg in zip("ABCDEFGHIJKLMNOP", (4.7, 8.4, 23.6, 16.6, 16.2, 59.0, 13.7, 11.5, 10.7, 9.0, 0.9, 8.9, 12.0, 7.1, 7.4, 8.9)):
        ws.column_dimensions[col].width = larg
    for i, cab in enumerate(["Ticket", "Data", "Cliente", "Atividade", "Requerente", "Descrição", "Técnico", "Categoria", "Duração"], 1):
        c = ws.cell(1, i, cab); c.font, c.alignment = fonte, Alignment(horizontal="center", vertical="center", wrap_text=i == 6)
    fino = Side(style="thin")
    c = ws["L1"]; c.value, c.font, c.alignment, c.border = "Dias úteis Mês Medição", fonte, meio, Border(fino, fino, fino, fino)
    c = ws["O1"]; c.value, c.font, c.alignment = dias_uteis(a, b), fonte, meio
    for r, (t, l) in enumerate(zip(lista, linhas_glpi(lista)), 2):
        valores = [t.chamado_id, (t.inicio - FUSO).date(), *l[2:8], (t.minutos or 0) / 1440]
        for i, v in enumerate(valores, 1):
            c = ws.cell(r, i, v or None if i in (4, 8) else v); c.font = fonte
            c.alignment = meio if i in (1, 9) else Alignment(vertical="center", wrap_text=i == 6)
        ws.cell(r, 2).number_format = "mm-dd-yy"
        ws.cell(r, 9).number_format = "h:mm:ss"
    tot = max(2000, len(lista) + 3)   # o modelo soma em I2000; período grande empurra o total para baixo
    c = ws.cell(tot, 9, f"=SUM(I2:I{tot - 1})"); c.font, c.alignment, c.number_format = fonte, meio, "[h]:mm:ss;@"
    buf = io.BytesIO(); wb.save(buf)
    nome = f"relatorio-tecnico-{a:%Y%m%d}-{b:%Y%m%d}.xlsx"
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{nome}"'})


@app.get("/relatorios/tecnico.csv")
def relatorios_csv(inicio: str, fim: str, tecnico_id: int = 0, empresa_id: int = 0,
                   u: Usuario = Depends(exige_relatorio_total), db: Session = Depends(get_db)):
    d_ini, d_fim = date.fromisoformat(inicio), date.fromisoformat(fim)
    lista = sorted(_tarefas_periodo(db, d_ini, d_fim, tecnico_id, empresa_id), key=lambda t: (t.inicio, t.id), reverse=True)
    q = lambda v: '"' + v.replace('"', '""') + '"'
    cab = ["Demanda", "Data", "Cliente", "Tipo de Atendimento", "Requerente", "Atividade", "Analista", "Categoria", "Tempo de Atendimento"]
    corpo = "".join(";".join(q(c) for c in linha) + ";\n" for linha in [cab, *linhas_glpi(lista)])
    nome = f"relatorio-tecnico-{d_ini:%Y%m%d}-{d_fim:%Y%m%d}.csv"
    return HTMLResponse("\ufeff" + corpo, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{nome}"'})


# ---------------- falhas e melhorias da Central (23/11/2026) ----------------
SUGESTOES = ANEXOS / "sugestoes"


@app.get("/melhorias", response_class=HTMLResponse)
def melhorias(request: Request, ok: str = "", status: str = "abertas", tipo: str = "", u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    """Equipe da OneWay IT envia falhas e sugestões da própria Central; quem administra o sistema muda o status e responde."""
    q = db.query(Sugestao)
    if status == "abertas":
        q = q.filter(Sugestao.status.in_(("nova", "analise", "andamento")))
    elif status in SUGESTAO_STATUS:
        q = q.filter(Sugestao.status == status)
    if tipo in SUGESTAO_TIPO:
        q = q.filter(Sugestao.tipo == tipo)
    ordem = case({"nova": 0, "andamento": 1, "analise": 2, "feita": 3, "recusada": 4}, value=Sugestao.status)
    lista = q.order_by(ordem, Sugestao.criado_em.desc()).all()
    for x in lista:
        x.lista_anexos = json.loads(x.anexos) if x.anexos else []
    cont = dict(db.query(Sugestao.status, func.count(Sugestao.id)).group_by(Sugestao.status).all())
    return render(request, "melhorias.html", u, db, lista=lista, ok=ok, filtro_status=status, filtro_tipo=tipo, contagem=cont,
                  SUGESTAO_STATUS=SUGESTAO_STATUS, SUGESTAO_TIPO=SUGESTAO_TIPO, pode_gerir=u.gestor)


@app.post("/melhorias")
async def melhorias_nova(titulo: str = Form(...), descricao: str = Form(""), tipo: str = Form("melhoria"), pagina: str = Form(""),
                         arquivos: list[UploadFile] = File(None), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    if not titulo.strip():
        raise HTTPException(400, "Escreva um título")
    sg = Sugestao(autor_id=u.id, tipo=tipo if tipo in SUGESTAO_TIPO else "melhoria", titulo=titulo.strip()[:200],
                  descricao=descricao.strip(), pagina=pagina.strip()[:300] or None)
    db.add(sg); db.flush()
    anexos = []
    for f in arquivos or []:
        if not f or not f.filename:
            continue
        dados = await f.read()
        if len(dados) > MAX_ANEXO:
            raise HTTPException(413, f"{f.filename}: arquivo maior que 25 MB")
        limpo = re.sub(r"[^\w.\-]+", "_", f.filename)[:120]
        arq = f"{sg.id}/{uuid.uuid4().hex}_{limpo}"
        (SUGESTOES / arq).parent.mkdir(parents=True, exist_ok=True)
        (SUGESTOES / arq).write_bytes(dados)
        anexos.append({"nome": f.filename, "arquivo": arq, "mime": f.content_type, "tamanho": len(dados)})
    sg.anexos = json.dumps(anexos, ensure_ascii=False) if anexos else None
    db.commit()
    return RedirectResponse(f"/melhorias?ok=enviada#s{sg.id}", status_code=303)


@app.post("/melhorias/{sid}")
def melhorias_gerir(sid: int, status: str = Form(...), resposta: str = Form(""), u: Usuario = Depends(exige_gestor), db: Session = Depends(get_db)):
    sg = db.get(Sugestao, sid)
    if not sg: raise HTTPException(404)
    if status in SUGESTAO_STATUS:
        sg.status = status
    if (resposta.strip() or None) != sg.resposta:
        sg.resposta, sg.respondido_por_id = resposta.strip() or None, u.id
    sg.atualizado_em = datetime.utcnow()
    db.commit()
    return RedirectResponse(f"/melhorias?ok=atualizada&status=todas#s{sg.id}", status_code=303)


@app.post("/melhorias/{sid}/apagar")
def melhorias_apagar(sid: int, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    """Quem enviou pode apagar enquanto ainda está Nova; o gestor apaga sempre."""
    sg = db.get(Sugestao, sid)
    if not sg: raise HTTPException(404)
    if not (u.gestor or (sg.autor_id == u.id and sg.status == "nova")):
        raise HTTPException(403, "Só quem enviou (enquanto está Nova) ou o gestor pode apagar")
    import shutil
    shutil.rmtree(SUGESTOES / str(sg.id), ignore_errors=True)
    db.delete(sg); db.commit()
    return RedirectResponse("/melhorias?ok=apagada", status_code=303)


@app.get("/melhorias/{sid}/anexo/{n}")
def melhorias_anexo(sid: int, n: int, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    sg = db.get(Sugestao, sid)
    lst = json.loads(sg.anexos) if sg and sg.anexos else []
    if not 0 <= n < len(lst): raise HTTPException(404)
    a = lst[n]
    caminho = (SUGESTOES / a["arquivo"]).resolve()
    if not caminho.is_relative_to(SUGESTOES.resolve()) or not caminho.is_file(): raise HTTPException(404, "Arquivo não encontrado no servidor")
    import mimetypes
    mime = a.get("mime") or mimetypes.guess_type(a["nome"])[0] or "application/octet-stream"
    img = mime.startswith("image/") and not mime.endswith("svg+xml")
    return FileResponse(caminho, media_type=mime, filename=a["nome"], content_disposition_type="inline" if img or mime == "application/pdf" else "attachment",
                        headers={"X-Content-Type-Options": "nosniff", **({} if mime == "application/pdf" else {"Content-Security-Policy": "sandbox"})})


# ---------------- licenças ----------------
@app.get("/licencas", response_class=HTMLResponse)
def licencas(request: Request, empresa_id: int = 0, produto: str = "", situacao: str = "", editar: int = 0, ok: str = "",
             u: Usuario = Depends(exige_direito("licencas", "ler")), db: Session = Depends(get_db)):
    empresa_id = empresa_id or entidade(request, u)
    base = db.query(Licenca).filter(Licenca.ativo == True)
    qs = base
    if empresa_id: qs = qs.filter(Licenca.empresa_id == empresa_id)
    if produto: qs = qs.filter(Licenca.produto == produto)
    hoje = date.today()
    if situacao == "vencidas": qs = qs.filter(Licenca.vencimento < hoje)
    elif situacao == "30": qs = qs.filter(Licenca.vencimento >= hoje, Licenca.vencimento <= hoje + timedelta(days=30))
    elif situacao == "90": qs = qs.filter(Licenca.vencimento >= hoje, Licenca.vencimento <= hoje + timedelta(days=90))
    lista = qs.order_by(Licenca.vencimento).all()
    todas = base.all()
    k = {"total": len(todas), "vencidas": sum(1 for l in todas if l.dias_restantes < 0),
         "d30": sum(1 for l in todas if 0 <= l.dias_restantes <= 30), "d90": sum(1 for l in todas if 30 < l.dias_restantes <= 90),
         "empresas": len({l.empresa_id for l in todas}), "estacoes": sum(l.quantidade or 0 for l in todas)}
    produtos = sorted({l.produto for l in todas} | {"Bitdefender GravityZone"})
    sem_licenca = [e for e in _empresas(db) if e.id not in {l.empresa_id for l in todas if l.produto.lower().startswith("bitdefender")}
                   and e.nome != "OneWay IT"]
    return render(request, "licencas.html", u, db, so_leitura=not u.pode_mudar("licencas"), lista=lista, k=k, empresas=_empresas(db), empresa_id=empresa_id, produto=produto,
                  situacao=situacao, produtos=produtos, edit=db.get(Licenca, editar) if editar else None, ok=ok, sem_licenca=sem_licenca)


@app.post("/licencas/salvar")
def licenca_salvar(id: int = Form(0), empresa_id: int = Form(...), produto: str = Form("Bitdefender GravityZone"), edicao: str = Form(""),
                   chave: str = Form(...), quantidade: str = Form(""), em_uso: str = Form(""), inicio: str = Form(""), vencimento: str = Form(...),
                   fornecedor: str = Form(""), responsavel_email: str = Form(""), alerta_dias: int = Form(30), observacao: str = Form(""),
                   u: Usuario = Depends(exige_direito("licencas", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "licencas", "atualizar" if id else "criar")
    l = db.get(Licenca, id) if id else Licenca()
    l.empresa_id, l.produto, l.edicao = empresa_id, produto.strip() or "Bitdefender GravityZone", edicao.strip() or None
    l.chave = chave.strip()
    l.quantidade = int(quantidade) if quantidade.strip().isdigit() else None
    l.em_uso = int(em_uso) if em_uso.strip().isdigit() else None
    l.inicio = date.fromisoformat(inicio) if inicio else None
    novo_venc = date.fromisoformat(vencimento)
    if l.vencimento != novo_venc:
        l.ultimo_alerta = None   # renovou: volta a alertar no próximo ciclo
    l.vencimento = novo_venc
    l.fornecedor, l.responsavel_email = fornecedor.strip() or None, responsavel_email.strip().lower() or None
    l.alerta_dias, l.observacao = max(1, alerta_dias), observacao.strip()[:500] or None
    if not id: db.add(l)
    db.commit()
    return RedirectResponse("/licencas?ok=salva", status_code=303)


@app.post("/licencas/{lid}/excluir")
def licenca_excluir(lid: int, u: Usuario = Depends(exige_direito("licencas", "excluir")), db: Session = Depends(get_db)):
    l = db.get(Licenca, lid); l.ativo = False; db.commit()
    return RedirectResponse("/licencas?ok=removida", status_code=303)


@app.post("/licencas/alertar")
def licenca_alertar(u: Usuario = Depends(exige_direito("licencas", "atualizar"))):
    n = S.alertar_licencas(forcar=True)
    return RedirectResponse(f"/licencas?ok=alerta-{n}", status_code=303)


# ---------------- cadastros ----------------
ABA_MODULO = {"empresas": "entidades", "usuarios": "usuarios", "tecnicos": "tecnicos", "grupos": "grupos", "perfis": "perfis",
              "categorias": "categorias", "atividades": "atividades", "modelos": "modelos", "modelos_solucao": "modelos_solucao", "solucoes": "solucoes", "status": "status",
              "sla": "sla", "email": "notificacoes", "whatsapp": "notificacoes", "fechamento": "notificacoes", "automaticas": "automaticas", "regras": "regras"}


@app.get("/admin", response_class=HTMLResponse)
def admin(request: Request, aba: str = "empresas", editar: int = 0, situacao: str = "ativos", empresa_id: int | None = None, u: Usuario = Depends(exige_interno),
          db: Session = Depends(get_db)):
    if aba == "formularios":
        return RedirectResponse("/admin/formularios", status_code=303)
    mod = ABA_MODULO.get(aba)
    so_eu = aba == "tecnicos" and not u.pode("tecnicos.atualizar")   # quem não gerencia a equipe vê e edita só o próprio cadastro
    if not mod or not (u.pode(f"{mod}.ler") or so_eu):
        raise HTTPException(403, f"Seu perfil não permite ler {MODULOS[mod][1] if mod else 'esta tela'}")
    if so_eu and not editar:
        editar = u.id
    ctx = dict(aba=aba, empresas=db.query(Empresa).order_by(Empresa.nome).all(), editar=editar, so_eu=so_eu,
               so_leitura=not u.pode_mudar(mod) and not so_eu)
    # Empresas, Usuários e Técnicos: abas Ativos · Inativos · Todos (+ Lixeira de pessoas). Inativo fica como histórico, sem acesso
    situacoes = ("ativos", "inativos", "todos") + (("lixeira",) if aba in ("usuarios", "tecnicos") else ())
    situacao = ctx["situacao"] = situacao if situacao in situacoes else "ativos"
    na_situacao = lambda lista: [x for x in lista if situacao == "todos" or x.ativo == (situacao == "ativos")]
    if aba == "empresas":
        ctx["contagem_situacao"] = {"ativos": sum(e.ativo for e in ctx["empresas"]), "inativos": sum(not e.ativo for e in ctx["empresas"]),
                                    "todos": len(ctx["empresas"])}
        ctx["empresas_lista"] = na_situacao(ctx["empresas"])
    if aba in ("usuarios", "tecnicos"):
        tec = aba == "tecnicos"
        qs = db.query(Usuario).filter(Usuario.perfil.in_([Perfil.gestor, Perfil.coordenador, Perfil.tecnico]) if tec else Usuario.perfil == Perfil.cliente,
                                      or_(Usuario.login == None, ~Usuario.login.like("api.%")))   # contas de serviço da API ficam na tela da API
        # Usuários: cartões por empresa (como Recorrências); clicou num cartão ou há empresa no topo = lista daquela empresa.
        # empresa_id=-1 = lista de todas. Técnicos são todos da OneWay IT.
        ed_emp = db.get(Usuario, editar).empresa_id if editar and db.get(Usuario, editar) else None
        ent = 0 if tec else (empresa_id if empresa_id is not None else ed_emp or entidade(request, u))
        if not tec and not ent and not editar and situacao != "lixeira":
            cont = {}
            for eid, ativo, n in db.query(Usuario.empresa_id, Usuario.ativo, func.count(Usuario.id)).filter(
                    Usuario.perfil == Perfil.cliente, Usuario.excluido_em == None, or_(Usuario.login == None, ~Usuario.login.like("api.%"))).group_by(Usuario.empresa_id, Usuario.ativo):
                cont.setdefault(eid, [0, 0])[0 if ativo else 1] += n
            ctx["clientes_usu"] = [(e, *cont.get(e.id, (0, 0))) for e in ctx["empresas"] if e.ativo or e.id in cont]
            ctx["total_usu"] = [sum(v[0] for v in cont.values()), sum(v[1] for v in cont.values())]
        ctx["qemp"] = f"&empresa_id={ent}" if not tec and ent else ""
        if ent > 0: qs = qs.filter(Usuario.empresa_id == ent)
        if so_eu: qs = qs.filter(Usuario.id == u.id)
        todos = qs.order_by(Usuario.ativo.desc(), Usuario.nome).all()
        lixo = [x for x in todos if x.excluido_em]
        todos = [x for x in todos if not x.excluido_em]
        ctx["contagem_situacao"] = {"ativos": sum(x.ativo for x in todos), "inativos": sum(not x.ativo for x in todos), "todos": len(todos),
                                    "lixeira": len(lixo)}
        ctx["usuarios"] = lixo if situacao == "lixeira" else na_situacao(todos)
        ctx["ent_usuarios"] = db.get(Empresa, ent) if ent > 0 else None
        ctx["perfis"] = db.query(PerfilAcesso).filter(PerfilAcesso.ativo == True).order_by(PerfilAcesso.nome).all()
        ctx["grupos_de"] = {}
        for m in db.query(GrupoMembro).all():
            ctx["grupos_de"].setdefault(m.usuario_id, []).append(m.grupo.nome)
    elif aba == "perfis":
        ctx["perfis"] = db.query(PerfilAcesso).order_by(PerfilAcesso.nome).all()
        ctx["contagem"] = dict(db.query(UsuarioPerfil.perfil_id, func.count()).group_by(UsuarioPerfil.perfil_id).all())
    elif aba == "categorias":
        ctx.update(_ctx_categorias(db, request, editar))
    elif aba == "atividades":
        ctx["tipos"] = db.query(TipoAtividade).order_by(TipoAtividade.ordem).all()
        from sqlalchemy import text
        ctx["uso_tipo"] = dict(db.execute(text("SELECT tipo_id, count(*) FROM tarefa WHERE tipo_id IS NOT NULL GROUP BY tipo_id")).all())
        ctx["modelos_tipo"] = dict(db.execute(text("SELECT tipo_id, count(*) FROM modelo_tarefa WHERE tipo_id IS NOT NULL GROUP BY tipo_id")).all())
    elif aba == "status":
        ctx["itens"] = S.status_itens(db)
        ctx["glpi"] = STATUS_GLPI
        ctx["auto_planejado"] = S.cfg("status", db).get("auto_planejado", True)
        ctx["uso"] = {s.value: n for s, n in db.query(Chamado.status, func.count(Chamado.id)).group_by(Chamado.status).all()}
    elif aba == "solucoes":
        ctx["solucoes"] = db.query(TipoSolucao).order_by(TipoSolucao.ordem, TipoSolucao.nome).all()
        ctx["uso"] = dict(db.query(Chamado.solucao_tipo, func.count(Chamado.id)).execution_options(lixeira=True).group_by(Chamado.solucao_tipo).all())
        ctx["fixos"] = SOLUCAO_FIXOS
    elif aba == "modelos_solucao":
        ctx["modelos"] = db.query(ModeloSolucao).order_by(ModeloSolucao.nome).all()
    elif aba == "modelos":
        ctx["modelos"] = db.query(ModeloTarefa).order_by(ModeloTarefa.nome).all()
        ctx["tipos"] = db.query(TipoAtividade).filter(TipoAtividade.ativo == True).order_by(TipoAtividade.ordem).all()
    elif aba == "grupos":
        ctx["grupos"] = db.query(Grupo).order_by(Grupo.nome).all()
        ctx["tecnicos"] = tecnicos(db)
        ctx["abertos_grupo"] = dict(db.query(Chamado.grupo_id, func.count(Chamado.id)).filter(Chamado.status.in_(ABERTOS)).group_by(Chamado.grupo_id).all())
    elif aba == "regras":
        ctx["regras"] = db.query(Regra).order_by(Regra.ordem, Regra.id).all()
        ctx["grupos"] = db.query(Grupo).filter(Grupo.ativo == True).order_by(Grupo.nome).all()
        ctx["tecnicos"] = tecnicos(db)
        ctx["servicos_raiz"] = db.query(Categoria).filter(Categoria.pai_id == None, Categoria.ativo == True).order_by(Categoria.ordem).all()
        ctx["pessoas"] = db.query(Usuario).filter(Usuario.ativo == True).order_by(Usuario.nome).all()
    elif aba == "formularios":
        ctx["formularios"] = db.query(Formulario).order_by(Formulario.ativo.desc(), Formulario.nome).all()
        por = {}
        for f in ctx["formularios"]:
            por.setdefault(f.empresa.nome if f.empresa else "Todos os clientes", []).append(f)
        ctx["por_cliente"] = sorted(por.items())
        ctx["usos"] = dict(db.query(Chamado.formulario_id, func.count(Chamado.id)).group_by(Chamado.formulario_id).all())
    elif aba == "automaticas":
        ctx["jobs"] = {j.id: getattr(j, "next_run_time", None) for j in app.state.sched.get_jobs()}   # agendador parado (MODO_COPIA): sem próxima execução
        ctx["auto"] = S.cfg("automaticas", db); ctx["ACOES"] = ACOES; ctx["ocs_on"] = INV.OCS_ON
        ctx["entrada"] = S.cfg("email_entrada", db)
    elif aba == "email":
        ctx["envio"] = S.cfg("email_envio", db); ctx["layout"] = S.cfg("email_layout", db); ctx["entrada"] = S.cfg("email_entrada", db)
        ctx["retorno"] = f"{S.APP_URL}/admin/email/oauth/retorno"
    elif aba == "fechamento":
        ctx["conf"] = FECH.conf(db); ctx["reembolso"] = FECH.emails_reembolso(ctx["conf"]); ctx["teste"] = FECH.teste(u)
        ctx["CENARIOS"] = FECH.CENARIOS; ctx["tecnicos"] = tecnicos(db); ctx["WA_numero"] = WA.numero
    elif aba == "whatsapp":
        ctx["wa"] = WA.conf(db); ctx["wa_estado"] = WA.estado()
        ctx["wa_sinc_em"] = datetime.fromisoformat(ctx["wa"]["sincronizado_em"]) if ctx["wa"]["sincronizado_em"] else None
        ctx["wa_inicio"] = (datetime.fromisoformat(ctx["wa"]["ativado_em"]) - FUSO) if ctx["wa"]["ativado_em"] else None; ctx["agora_br"] = datetime.utcnow() - FUSO
        ctx["wa_grupos"] = WA.grupos_whatsapp() if ctx["wa_estado"] == "open" else []
        ctx["wa_info"] = WA.info_grupos() if ctx["wa_estado"] == "open" else []
        ctx["wa_numero"] = WA.numero_conectado() if ctx["wa_estado"] == "open" else ""
        ctx["grupos_central"] = db.query(Grupo).filter(Grupo.ativo == True).order_by(Grupo.nome).all()
        ctx["wa_fila"] = db.query(AvisoWhatsapp).order_by(AvisoWhatsapp.id.desc()).limit(15).all()
        ctx["wa_pendentes"] = db.query(AvisoWhatsapp).filter(AvisoWhatsapp.enviado_em == None).count()
        ctx["tec_sem_celular"] = sorted({m.usuario.nome_pessoa for g in ctx["grupos_central"] for m in g.membros
                                         if m.usuario.ativo and not WA.numero(m.usuario.telefone)})
        ctx["pode_grupos"] = u.pode("grupos.atualizar"); ctx["tecnicos"] = tecnicos(db); ctx["WA_numero"] = WA.numero; ctx["WA_grupo_real"] = WA.grupo_real
    elif aba == "formularios":
        pass
    elif aba == "sla":
        ctx["sla"] = S.cfg("sla", db); ctx["matriz"] = S.cfg("matriz", db); ctx["expediente"] = S.cfg("expediente", db)
        ctx["exp_clientes"] = db.query(Empresa).filter(or_(Empresa.expediente_inicio != None, Empresa.expediente_fim != None)).order_by(Empresa.nome).all()
        ctx["cats_sla"] = [c for c in db.query(Categoria).filter(Categoria.sla_solucao_min != None).all()]
    elif aba == "empresas":
        ctx["soltas"] = INV.tags_sem_empresa(db)
        ctx["maq"] = dict(db.query(Maquina.empresa_id, func.count(Maquina.id)).group_by(Maquina.empresa_id).all())
    return render(request, "admin.html", u, db, **ctx)


@app.get("/admin/email-modelo", response_class=HTMLResponse)
def email_modelo(request: Request, u: Usuario = Depends(exige_direito("notificacoes", "ler")), db: Session = Depends(get_db)):
    """Pré-visualização do e-mail de notificação com um chamado de exemplo."""
    class Fake:  # objeto só para a pré-visualização
        pass
    ch = Fake(); ch.id = 1042; ch.titulo = "Outlook não abre depois da atualização"; ch.status = Status.em_atendimento
    ch.prioridade = "alta"; ch.categoria = db.query(Categoria).filter(Categoria.nome == "Erro no e-mail ou Outlook").first()
    ch.tecnico = u
    tipos = {t.nome: t for t in db.query(TipoAtividade).all()}
    def _t(desc, tipo, minutos, horas_atras):
        x = Fake(); x.descricao, x.tipo, x.minutos, x.estado, x.privada, x.tecnico = desc, tipos.get(tipo), minutos, "feita", False, u
        x.inicio = datetime.utcnow() - timedelta(hours=horas_atras); return x
    ts = [_t("Contato com o usuário e coleta do erro ao abrir o Outlook.", "Remoto", 15, 26),
          _t("Atualização do Office e limpeza do cache de credenciais.", "Remoto", 30, 25),
          _t("Reparei o perfil do Outlook e recriei o arquivo OST. Pode testar, por favor?", "Remoto", 40, 0)]
    return HTMLResponse(S.modelo_email("Nova tarefa registrada", f"<b>{escape(u.nome)}</b> registrou uma tarefa <b>remoto</b> de 0h 40."
                        + S.tarefa_email(ts[-1], ts), rotulo="Chamado #1042", ch=ch,
                        botao=("Abrir chamado #1042", f"{S.APP_URL}/chamados/1042"),
                        nota="Aviso automático: <b>não é necessário responder este e-mail</b>. Para acompanhar ou interagir com o chamado, use o botão acima.",
                        layout={**S.cfg("email_layout", db), **{k: v for k, v in request.query_params.items()}}))


@app.post("/admin/email-teste")
def email_teste(u: Usuario = Depends(exige_direito("notificacoes", "atualizar"))):
    S.enviar_html(u.email, "Teste · Central de Atendimento OneWay IT", S.modelo_email("E-mail de teste",
                  f"Se você está lendo isto, o envio da Central de Atendimento está funcionando. Enviado para {escape(u.email)}."), forcar=True)
    return RedirectResponse("/admin?aba=email&ok=1", status_code=303)


EMPRESA_FICHA = ("telefone", "site", "email_contato", "cep", "logradouro", "numero", "complemento", "bairro", "cidade", "uf", "observacoes",
                 "expediente_inicio", "expediente_fim")


@app.post("/admin/empresas")
async def admin_empresa(request: Request, id: int = Form(0), nome: str = Form(...), cnpj: str = Form(""), dominios: str = Form(""),
                        tag_inventario: str | None = Form(None), u: Usuario = Depends(exige_direito("entidades", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "entidades", "atualizar" if id else "criar")
    e = db.get(Empresa, id) if id else Empresa(token_agente=secrets.token_urlsafe(18))
    e.nome, e.cnpj, e.dominios = nome.strip(), cnpj.strip() or None, dominios.strip().lower()
    if tag_inventario is not None:                         # campo escondido na tela: mantém a TAG gravada
        e.tag_inventario = ",".join(t.strip().upper() for t in tag_inventario.split(",") if t.strip()) or None
    form = await request.form()
    for campo in EMPRESA_FICHA:                            # só a ficha manda esses campos; o cadastro rápido não mexe neles
        if campo in form:
            v = str(form[campo]).strip()
            if campo == "uf": v = v.upper()[:2]
            if campo == "cep": v = re.sub(r"\D", "", v)[:8]; v = f"{v[:5]}-{v[5:]}" if len(v) == 8 else v
            if campo == "site" and v and not re.match(r"https?://", v): v = "https://" + v
            if campo.startswith("expediente_") and v and not re.fullmatch(r"\d{2}:\d{2}", v): v = ""
            setattr(e, campo, v or None)
    if not id: db.add(e)
    db.flush(); INV.religar_tags(db)
    if "expediente_inicio" in form:   # horário do cliente mudou: prazos dos chamados abertos dele acompanham
        S.limpar_cache_expediente(); _recalcular_sla_abertos(db, e.id)
    db.commit()
    return RedirectResponse(f"/admin/empresas/{e.id}?ok=1" if form.get("ficha") or not id else "/admin?aba=empresas", status_code=303)


@app.get("/admin/empresas/{eid}", response_class=HTMLResponse)
def admin_empresa_ficha(eid: int, request: Request, aba: str = "dados", situacao: str = "ativos", ok: str = "",
                        u: Usuario = Depends(exige_direito("entidades", "ler")), db: Session = Depends(get_db)):
    """Ficha do cliente (GLPI: entidade): dados e endereço, usuários, chamados e locais."""
    e = db.get(Empresa, eid)
    if not e:
        raise HTTPException(404)
    usuarios = sorted((x for x in e.usuarios if not x.excluido_em), key=lambda x: (not x.ativo, x.nome.lower()))   # lixeira fica de fora
    contagem = {"ativos": sum(x.ativo for x in usuarios), "inativos": sum(not x.ativo for x in usuarios), "todos": len(usuarios)}
    situacao = situacao if situacao in contagem else "ativos"
    base = db.query(Chamado).filter(Chamado.empresa_id == eid)
    resumo = {"total": base.count(), "abertos": base.filter(Chamado.status.in_(ABERTOS)).count(),
              "primeiro": base.with_entities(func.min(Chamado.aberto_em)).scalar(), "ultimo": base.with_entities(func.max(Chamado.aberto_em)).scalar()}
    chamados = base.order_by(Chamado.aberto_em.desc()).limit(100).all() if aba == "chamados" else []
    return render(request, "empresa.html", u, db, so_leitura=not u.pode_mudar("entidades"), expediente=S.cfg("expediente", db), e=e, aba=aba if aba in ("dados", "usuarios", "chamados", "locais") else "dados", ok=ok,
                  resumo=resumo, chamados=chamados, contagem=contagem, situacao=situacao,
                  usuarios=[x for x in usuarios if situacao == "todos" or x.ativo == (situacao == "ativos")])


@app.get("/api/cep/{cep}")
def api_cep(cep: str, u: Usuario = Depends(exige_direito("entidades", "ler"))):
    """Endereço pelo CEP (ViaCEP), consultado pelo servidor para o navegador não depender de site de fora."""
    cep = re.sub(r"\D", "", cep)
    if len(cep) != 8:
        raise HTTPException(400, "CEP precisa ter 8 dígitos")
    try:
        r = httpx.get(f"https://viacep.com.br/ws/{cep}/json/", timeout=8); r.raise_for_status(); d = r.json()
    except Exception:
        raise HTTPException(502, "Não foi possível consultar o CEP agora. Preencha o endereço à mão.")
    if d.get("erro"):
        raise HTTPException(404, "CEP não encontrado")
    return {"cep": d.get("cep"), "logradouro": d.get("logradouro"), "bairro": d.get("bairro"), "cidade": d.get("localidade"), "uf": d.get("uf"),
            "complemento": d.get("complemento")}


@app.post("/admin/empresas/{eid}/alternar")
def admin_empresa_alternar(eid: int, volta: str = Form(""), u: Usuario = Depends(exige_direito("entidades", "excluir")), db: Session = Depends(get_db)):
    """Ex-cliente: a empresa e os usuários dela ficam inativos (sem acesso, fora das listas); os chamados seguem como histórico.
    Reativar a empresa não reativa os usuários: cada um volta pela aba Usuários › Inativos."""
    e = db.get(Empresa, eid)
    if e and e.nome != "OneWay IT":
        e.ativo = not e.ativo
        if not e.ativo:
            for x in e.usuarios:
                if x.perfil == Perfil.cliente: x.ativo = False
        db.commit()
    if volta.startswith("/admin/empresas/"):
        return RedirectResponse(volta, status_code=303)
    return RedirectResponse(f"/admin?aba=empresas&situacao={'ativos' if e and e.ativo else 'inativos'}", status_code=303)


@app.post("/admin/empresas/{eid}/local")
def admin_local(eid: int, nome: str = Form(...), endereco: str = Form(""), u: Usuario = Depends(exige_direito("entidades", "atualizar")), db: Session = Depends(get_db)):
    db.add(Local(empresa_id=eid, nome=nome.strip()[:120], endereco=endereco.strip()[:250] or None)); db.commit()
    return RedirectResponse(f"/admin/empresas/{eid}?aba=locais", status_code=303)


@app.post("/admin/locais/{lid}/remover")
def admin_local_rem(lid: int, u: Usuario = Depends(exige_direito("entidades", "atualizar")), db: Session = Depends(get_db)):
    l = db.get(Local, lid); l.ativo = not l.ativo; db.commit()
    return RedirectResponse(f"/admin/empresas/{l.empresa_id}?aba=locais", status_code=303)


@app.post("/admin/empresas/{eid}/token")
def admin_token(eid: int, u: Usuario = Depends(exige_direito("entidades", "atualizar")), db: Session = Depends(get_db)):
    e = db.get(Empresa, eid); e.token_agente = secrets.token_urlsafe(18); db.commit()
    return RedirectResponse(f"/admin?aba=empresas&editar={eid}", status_code=303)


def tipo_conta(perfis) -> Perfil:
    perms = {p for pf in perfis for p in pf.lista}
    return Perfil.gestor if "admin" in perms else Perfil.coordenador if "atribuir" in perms else Perfil.tecnico if "chamado_todos" in perms else Perfil.cliente


@app.post("/admin/usuarios")
def admin_usuario(id: int = Form(0), nome: str = Form(...), email: str = Form(...), empresa_id: int = Form(...), perfis: list[int] = Form([]),
                  login: str = Form(""),
                  senha: str = Form(""), telefone: str = Form(""), voltar: str = Form("usuarios"), u: Usuario = Depends(exige_interno),
                  db: Session = Depends(get_db)):
    alvo = db.get(Usuario, id) if id else None
    mod = "tecnicos" if (alvo.interno if alvo else voltar == "tecnicos") else "usuarios"
    proprio = bool(alvo and alvo.id == u.id)
    if not proprio:
        _checa(u, mod, "atualizar" if id else "criar")
    elif not u.pode(f"{mod}.atualizar"):
        empresa_id = alvo.empresa_id   # editando só o próprio cadastro: dados pessoais e senha, sem trocar empresa
    if not u.pode("perfis.atualizar"):
        if alvo and alvo.gestor_real and not proprio:
            raise HTTPException(403, "Só quem pode alterar Perfis edita um gestor.")
        perfis = [p.id for p in alvo.perfis] if alvo else []   # mantém os perfis; cadastro novo recebe o perfil padrão
    email = email.strip().lower()
    outro = db.query(Usuario).filter(Usuario.email == email).first()
    if outro and outro.id != id:
        raise HTTPException(400, "E-mail já cadastrado")
    login = re.sub(r"[^a-z0-9._-]", "", login.strip().lower())[:80]
    if login and db.query(Usuario).filter(func.lower(Usuario.login) == login, Usuario.id != id).first():
        raise HTTPException(400, f"O login {login} já é de outra pessoa.")
    escolhidos = db.query(PerfilAcesso).filter(PerfilAcesso.id.in_(perfis or [0])).all()
    if not escolhidos:
        escolhidos = db.query(PerfilAcesso).filter(PerfilAcesso.nome == ("Assistente" if voltar == "tecnicos" else "Cliente")).all()
    if id:
        x = db.get(Usuario, id)
        x.nome, x.email, x.empresa_id, x.telefone = nome_exibicao(nome, db.get(Empresa, empresa_id)) or nome.strip(), email, empresa_id, telefone.strip() or None
        if x.id != u.id or any("admin" in p.lista for p in escolhidos):   # ninguém tira o próprio acesso de gestor
            x.perfis = escolhidos; x.perfil = tipo_conta(escolhidos); x.ve_empresa = any("chamado_empresa" in p.lista for p in escolhidos)
        x.login = login or x.login or S.sugerir_login(x, {l.lower() for (l,) in db.query(Usuario.login).filter(Usuario.login != None)})
        if senha:
            if len(senha) < 8:
                raise HTTPException(400, "A senha precisa ter pelo menos 8 caracteres.")
            x.senha_hash = S.hash_senha(senha); S.matrix_registrar(x, senha); S.marcar_senha_propria(x, False)   # senha dada por outro: sugere trocar
        db.commit(); return RedirectResponse(_volta_usuario(x) + ("&ok=senha" if senha else ""), status_code=303)
    senha_def = senha or uuid.uuid4().hex[:12]
    novo = Usuario(nome=nome_exibicao(nome, db.get(Empresa, empresa_id)) or nome.strip(), email=email, empresa_id=empresa_id, perfil=tipo_conta(escolhidos),
                   ve_empresa=any("chamado_empresa" in p.lista for p in escolhidos), telefone=telefone.strip() or None, senha_hash=S.hash_senha(senha_def))
    novo.perfis = escolhidos
    novo.login = login or S.sugerir_login(novo, {l.lower() for (l,) in db.query(Usuario.login).filter(Usuario.login != None)})
    db.add(novo); db.flush(); S.matrix_registrar(novo, senha_def)
    S.email_boas_vindas(novo)
    db.commit(); return RedirectResponse(_volta_usuario(novo), status_code=303)


def _volta_usuario(x: Usuario) -> str:
    """Depois de salvar/ativar/excluir: volta para a lista da empresa da pessoa (Usuários) ou para Técnicos."""
    return "/admin?aba=tecnicos" if x.interno else f"/admin?aba=usuarios&empresa_id={x.empresa_id or -1}"


@app.post("/admin/usuarios/{uid}/alternar")
def admin_usuario_alternar(uid: int, volta: str = Form(""), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    alvo = db.get(Usuario, uid)
    _checa(u, "tecnicos" if alvo and alvo.interno else "usuarios", "excluir")
    if alvo and alvo.gestor_real and not u.pode("perfis.atualizar"):
        raise HTTPException(403, "Só quem pode alterar Perfis desativa um gestor.")
    x = db.get(Usuario, uid)
    if x.id != u.id: x.ativo = not x.ativo; db.commit()
    if volta.startswith("/admin/empresas/"):
        return RedirectResponse(volta, status_code=303)
    return RedirectResponse(_volta_usuario(x), status_code=303)


@app.post("/admin/usuarios/{uid}/excluir")
def admin_usuario_excluir(uid: int, volta: str = Form(""), u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    """Manda a pessoa para a lixeira (some das listas e perde o acesso); dá para restaurar na aba Lixeira."""
    alvo = db.get(Usuario, uid)
    if not alvo or alvo.id == u.id:
        raise HTTPException(400, "Não é possível excluir o próprio cadastro.")
    _checa(u, "tecnicos" if alvo.interno else "usuarios", "excluir")
    if alvo.gestor_real and not u.pode("perfis.atualizar"):
        raise HTTPException(403, "Só quem pode alterar Perfis exclui um gestor.")
    alvo.excluido_em, alvo.ativo = datetime.utcnow(), False
    S.auditar("cadastro", "excluiu usuário", f"Usuário {alvo.nome} ({alvo.email}) enviado para a lixeira", usuario=u)
    db.commit()
    return RedirectResponse(volta if volta.startswith("/admin") else _volta_usuario(alvo), status_code=303)


@app.post("/admin/usuarios/{uid}/restaurar")
def admin_usuario_restaurar(uid: int, u: Usuario = Depends(exige_interno), db: Session = Depends(get_db)):
    alvo = db.get(Usuario, uid)
    if not alvo or not alvo.excluido_em:
        raise HTTPException(404)
    _checa(u, "tecnicos" if alvo.interno else "usuarios", "excluir")
    alvo.excluido_em, alvo.ativo = None, True
    S.auditar("cadastro", "restaurou usuário", f"Usuário {alvo.nome} ({alvo.email}) restaurado da lixeira", usuario=u)
    db.commit()
    return RedirectResponse(f"/admin?aba={'tecnicos' if alvo.interno else 'usuarios'}&situacao=lixeira", status_code=303)


# ---- categorias ITIL: primeiro os serviços (cartões); dentro de cada serviço, a lista com filtros e ações em massa
def _cat_nivel(c) -> int:
    n = 1
    while c.pai is not None:
        c = c.pai; n += 1
    return n


def _cat_altura(c) -> int:
    """Quantos níveis existem abaixo de c (0 = sem filhos)."""
    return 1 + max(_cat_altura(f) for f in c.filhos) if c.filhos else 0


def _cat_refs(db) -> set:
    """Categorias citadas em recorrências, formulários e regras: não podem ser apagadas (só desativadas)."""
    refs = {i for (i,) in db.query(Recorrencia.categoria_id).filter(Recorrencia.categoria_id != None)}
    refs |= {i for (i,) in db.query(Formulario.categoria_id).filter(Formulario.categoria_id != None)}
    refs |= {i for (i,) in db.query(Regra.cond_servico_id).filter(Regra.cond_servico_id != None)}
    return refs


def _volta_cat(volta: str, c=None, ok: str = "") -> str:
    """Volta para a mesma tela (serviço + filtros) de onde veio a ação, sem os parâmetros de uma vez só."""
    from urllib.parse import urlsplit, parse_qsl, urlencode
    if volta.startswith("/admin?") and "aba=categorias" in volta:
        q = [(k, v) for k, v in parse_qsl(urlsplit(volta).query, keep_blank_values=True) if k not in ("editar", "nova", "ok", "destaque")]
    else:
        q = [("aba", "categorias")] + ([("servico", str(c.raiz.id))] if c is not None and c.id else [])
    if ok: q.append(("ok", ok))
    return "/admin?" + urlencode(q) + (f"#c{c.id}" if c is not None and c.id and c.pai_id and not ok.startswith("massa") else "")


def _ctx_categorias(db, request, editar: int) -> dict:
    from urllib.parse import urlencode
    qp = request.query_params
    todas_cats = db.query(Categoria).order_by(Categoria.ordem, Categoria.nome).all()
    uso = dict(db.query(Chamado.categoria_id, func.count(Chamado.id)).group_by(Chamado.categoria_id).all())
    uso_tudo = dict(db.query(Chamado.categoria_id, func.count(Chamado.id)).execution_options(lixeira=True).group_by(Chamado.categoria_id).all())
    filhos = defaultdict(list)
    for c in todas_cats:
        filhos[c.pai_id].append(c)
    folha = {c.id: not any(f.ativo for f in filhos[c.id]) for c in todas_cats}
    def desc(c):                                       # descendentes na ordem da árvore
        out = []
        for f in filhos[c.id]:
            out.append(f); out += desc(f)
        return out
    raizes = sorted(filhos[None], key=lambda c: (not c.ativo, c.ordem or 0, c.nome.lower()))
    nivel = {}
    for r in raizes:
        nivel[r.id] = 1
        for d in desc(r):
            nivel[d.id] = nivel[d.pai_id] + 1
    ativas = [c for c in todas_cats if c.ativo]
    folhas = [c for c in ativas if c.pai_id and folha[c.id]]
    kc = {"servicos": sum(1 for r in raizes if r.ativo), "incidentes": sum(1 for c in folhas if c.tipo == "incidente"),
          "requisicoes": sum(1 for c in folhas if c.tipo == "requisicao"), "projetos": sum(1 for c in folhas if c.tipo == "projeto"), "sem_uso": sum(1 for c in folhas if not uso.get(c.id)),
          "a_classificar": uso.get(None, 0), "inativas": sum(1 for c in todas_cats if not c.ativo)}

    ed = db.get(Categoria, editar) if editar else None
    try: servico = int(qp.get("servico") or 0)
    except ValueError: servico = 0
    if ed and not servico: servico = ed.raiz.id
    srv = db.get(Categoria, servico) if servico else None
    if srv is not None and srv.pai_id: srv = srv.raiz
    f = {"q": (qp.get("q") or "").strip(), "situacao": qp.get("situacao") if qp.get("situacao") in ("ativas", "inativas", "sem_uso") else "",
         "tipo": qp.get("tipo") if qp.get("tipo") in TIPO_LABEL else ""}
    nova = qp.get("nova")
    ctx = dict(raizes=raizes, uso=uso, kc=kc, ed=ed, srv=srv, f=f, nivel=nivel, folha=folha,
               nova=(int(nova) if nova and nova.isdigit() else None),
               destaque=int(qp.get("destaque")) if (qp.get("destaque") or "").isdigit() else 0,
               volta_cat="/admin?" + urlencode([(k, v) for k, v in qp.multi_items() if k not in ("editar", "nova", "ok", "destaque")]),
               pais=sorted([c for c in ativas if nivel.get(c.id, 9) <= 2], key=lambda c: c.caminho.lower()),
               todas=ativas)                           # todas = ativas (como antes; usado pelo formulário de edição)
    if srv is None and not (f["q"] or f["situacao"] or f["tipo"]):
        cartoes = []
        for r in raizes:
            d = desc(r); fl = [c for c in d if c.ativo and folha[c.id]]
            cartoes.append(dict(r=r, subs=len(d), ativas=sum(1 for c in d if c.ativo), inativas=sum(1 for c in d if not c.ativo),
                                chamados=uso.get(r.id, 0) + sum(uso.get(c.id, 0) for c in d), sem_uso=sum(1 for c in fl if not uso.get(c.id)),
                                inc=sum(1 for c in fl if c.tipo == "incidente"), req=sum(1 for c in fl if c.tipo == "requisicao"), proj=sum(1 for c in fl if c.tipo == "projeto"),
                                busca=" ".join([r.nome] + [c.nome for c in d]).lower()))
        ctx.update(cartoes=cartoes, lista=None)
        return ctx
    fonte = desc(srv) if srv is not None else [x for r in raizes for x in [r] + desc(r)]
    refs = _cat_refs(db); q = f["q"].lower()
    lista = []
    for c in fonte:
        if f["situacao"] == "ativas" and not c.ativo: continue
        if f["situacao"] == "inativas" and c.ativo: continue
        if f["situacao"] == "sem_uso" and not (c.ativo and c.pai_id and folha[c.id] and not uso.get(c.id)): continue
        if f["tipo"] and (c.tipo != f["tipo"] or not c.pai_id): continue
        if q and q not in (c.caminho + " " + (c.descricao or "")).lower(): continue
        lista.append(dict(c=c, nivel=nivel[c.id], uso=uso.get(c.id, 0), folha=folha[c.id], n_filhos=len(filhos[c.id]),
                          apagavel=not filhos[c.id] and not uso_tudo.get(c.id) and c.id not in refs))
    ctx.update(cartoes=None, lista=lista, total_srv=len(fonte))
    return ctx


@app.post("/admin/categorias")
def admin_categoria(id: int = Form(0), nome: str = Form(...), pai_id: int = Form(0), tipo: str = Form("requisicao"), descricao: str = Form(""),
                    sla_resposta_min: str = Form(""), sla_solucao_min: str = Form(""), visivel_cliente: str = Form(""), ordem: str = Form(""),
                    volta: str = Form(""), u: Usuario = Depends(exige_direito("categorias", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "categorias", "atualizar" if id else "criar")
    c = db.get(Categoria, id) if id else Categoria()
    c.nome, c.pai_id, c.tipo, c.descricao = nome.strip(), (pai_id or None) if pai_id != id else c.pai_id, tipo if tipo in TIPO_LABEL else "requisicao", descricao.strip() or None
    c.sla_resposta_min = int(sla_resposta_min) if sla_resposta_min.strip().isdigit() else None
    c.sla_solucao_min = int(sla_solucao_min) if sla_solucao_min.strip().isdigit() else None
    c.visivel_cliente = visivel_cliente == "1"
    if ordem.strip().lstrip("-").isdigit():
        c.ordem = int(ordem)
    elif not id:                                     # nova sem ordem: entra no fim do mesmo nível
        c.ordem = (db.query(func.max(Categoria.ordem)).filter(Categoria.pai_id == c.pai_id if c.pai_id else Categoria.pai_id == None).scalar() or 0) + 1
    if not id: db.add(c)
    db.commit(); db.refresh(c)
    return RedirectResponse(_volta_cat(volta if id else "", c, "salva"), status_code=303)


@app.post("/admin/categorias/rapido")
def admin_categoria_rapido(nome: str = Form(...), pai_id: int = Form(...), tipo: str = Form("requisicao"), volta: str = Form(""),
                           u: Usuario = Depends(exige_direito("categorias", "criar")), db: Session = Depends(get_db)):
    pai = db.get(Categoria, pai_id)
    n = (db.query(func.max(Categoria.ordem)).filter(Categoria.pai_id == pai_id).scalar() or 0) + 1
    c = Categoria(nome=nome.strip()[:120], pai_id=pai_id, tipo=tipo if tipo in TIPO_LABEL else "requisicao",
                  visivel_cliente=pai.visivel_cliente if pai else True, ordem=n)
    db.add(c); db.commit(); db.refresh(c)
    return RedirectResponse(_volta_cat(volta, c, "incluida"), status_code=303)


@app.post("/admin/categorias/massa/{acao}")
def admin_categoria_massa(acao: str, ids: list[int] = Form([]), destino: int = Form(-1), novo_tipo: str = Form(""), volta: str = Form(""),
                          u: Usuario = Depends(exige_direito("categorias", "atualizar")), db: Session = Depends(get_db)):
    """Ações em massa: ativar, desativar, mover (para outro serviço/pai ou virar serviço) e trocar o tipo. Só mexe em ativo, pai_id e tipo."""
    if acao not in ("ativar", "desativar", "mover", "tipo"):
        raise HTTPException(400, "Ação inválida")
    dest, nivel_dest = None, 0
    if acao == "mover":
        if destino < 0:
            return RedirectResponse(_volta_cat(volta, None, "massa-erro-destino"), status_code=303)
        if destino:
            dest = db.get(Categoria, destino)
            if dest is None: raise HTTPException(400, "Destino não encontrado")
            nivel_dest = _cat_nivel(dest)
    if acao == "tipo" and novo_tipo not in TIPO_LABEL:
        return RedirectResponse(_volta_cat(volta, None, "massa-erro-tipo"), status_code=303)
    feitos = pulados = 0
    for cid in dict.fromkeys(ids):
        c = db.get(Categoria, cid)
        if c is None: continue
        if acao in ("ativar", "desativar"):
            alvo = acao == "ativar"
            if c.ativo != alvo: c.ativo = alvo; feitos += 1
        elif acao == "tipo":
            if c.tipo != novo_tipo: c.tipo = novo_tipo; feitos += 1
        else:
            anc, ok = dest, True                      # não entra dentro de si mesma nem de uma filha; no máximo 3 níveis
            while anc is not None:
                if anc.id == c.id: ok = False; break
                anc = anc.pai
            if not ok or nivel_dest + 1 + _cat_altura(c) > 3:
                pulados += 1; continue
            novo_pai = dest.id if dest else None
            if c.pai_id != novo_pai:
                c.pai_id = novo_pai; feitos += 1
                db.flush(); db.expire_all()
                if dest is not None: dest = db.get(Categoria, dest.id)
    db.commit()
    log.info("categorias em massa: %s em %s (feitas %s, puladas %s) por %s", acao, ids, feitos, pulados, u.email)
    return RedirectResponse(_volta_cat(volta, None, f"massa-{acao}-{feitos}-{pulados}"), status_code=303)


@app.post("/admin/categorias/{cid}/tipo")
def admin_categoria_tipo(cid: int, volta: str = Form(""), u: Usuario = Depends(exige_direito("categorias", "atualizar")), db: Session = Depends(get_db)):
    c = db.get(Categoria, cid); c.tipo = {"incidente": "requisicao", "requisicao": "projeto"}.get(c.tipo, "incidente"); db.commit()   # I → R → P → I
    return RedirectResponse(_volta_cat(volta, c), status_code=303)


@app.post("/admin/categorias/{cid}/alternar")
def admin_categoria_alternar(cid: int, volta: str = Form(""), u: Usuario = Depends(exige_direito("categorias", "atualizar")), db: Session = Depends(get_db)):
    c = db.get(Categoria, cid); c.ativo = not c.ativo; db.commit()
    return RedirectResponse(_volta_cat(volta, c), status_code=303)


@app.post("/admin/categorias/{cid}/excluir")
def admin_categoria_excluir(cid: int, volta: str = Form(""), u: Usuario = Depends(exige_direito("categorias", "excluir")), db: Session = Depends(get_db)):
    """Apaga de vez só a categoria que nunca foi usada: sem chamados (nem na lixeira), sem subcategorias,
    e que não aparece em recorrência, formulário ou regra. Nos outros casos o caminho é Desativar."""
    c = db.get(Categoria, cid)
    if c is None:
        raise HTTPException(404, "Categoria não encontrada")
    em_uso = (db.query(Categoria).filter(Categoria.pai_id == cid).count() or
              db.query(Chamado).execution_options(lixeira=True).filter(Chamado.categoria_id == cid).count() or cid in _cat_refs(db))
    if em_uso:
        return RedirectResponse(_volta_cat(volta, None, "nao-apagada"), status_code=303)
    pai = c.pai; nome = c.caminho
    db.delete(c); db.commit()
    log.info("categoria %s (%s) apagada por %s", cid, nome, u.email)
    return RedirectResponse(_volta_cat(volta, pai, "apagada") if volta else f"/admin?aba=categorias&ok=apagada" + (f"&servico={pai.raiz.id}" if pai else ""), status_code=303)


@app.post("/admin/atividades")
def admin_atividade(nome: str = Form(...), u: Usuario = Depends(exige_direito("atividades", "criar")), db: Session = Depends(get_db)):
    n = db.query(func.max(TipoAtividade.ordem)).scalar() or 0
    db.add(TipoAtividade(nome=nome.strip()[:80], ordem=n + 1)); db.commit()
    return RedirectResponse("/admin?aba=atividades", status_code=303)


@app.post("/admin/atividades/{tid}/alternar")
def admin_atividade_alternar(tid: int, u: Usuario = Depends(exige_direito("atividades", "atualizar")), db: Session = Depends(get_db)):
    t = db.get(TipoAtividade, tid); t.ativo = not t.ativo; db.commit()
    return RedirectResponse("/admin?aba=atividades", status_code=303)


@app.post("/admin/atividades/{tid}/excluir")
def admin_atividade_excluir(tid: int, u: Usuario = Depends(exige_direito("atividades", "excluir")), db: Session = Depends(get_db)):
    """Apaga o tipo de vez. Se alguma tarefa (inclusive na lixeira) usa o tipo, não apaga: as horas perderiam a classificação;
    nesse caso o caminho é Desativar. Modelos de tarefa com este tipo ficam sem tipo."""
    t = db.get(TipoAtividade, tid)
    if not t:
        raise HTTPException(404, "Tipo de atividade não encontrado")
    from sqlalchemy import text
    n = db.execute(text("SELECT count(*) FROM tarefa WHERE tipo_id = :t"), {"t": tid}).scalar()   # SQL direto: pega também a lixeira
    if n:
        raise HTTPException(400, f"O tipo {t.nome} está em {n} tarefa(s) e não pode ser apagado, senão as horas perdem a classificação. Use Desativar.")
    db.execute(text("UPDATE modelo_tarefa SET tipo_id = NULL WHERE tipo_id = :t"), {"t": tid})
    db.delete(t); db.commit()
    log.info("tipo de atividade %s (%s) apagado por %s", tid, t.nome, u.email)
    return RedirectResponse("/admin?aba=atividades", status_code=303)


# ---- perfis de acesso
@app.post("/admin/perfis")
def admin_perfil(id: int = Form(0), nome: str = Form(...), descricao: str = Form(""), permissoes: list[str] = Form([]),
                 u: Usuario = Depends(exige_direito("perfis", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "perfis", "atualizar" if id else "criar")
    p = db.get(PerfilAcesso, id) if id else PerfilAcesso()
    perms = [x for x in permissoes if x in PERMISSOES or x in DIREITOS]
    if p.id and "admin" in p.lista and "admin" not in perms and \
            db.query(UsuarioPerfil).filter(UsuarioPerfil.perfil_id == p.id).count() and \
            not db.query(PerfilAcesso).filter(PerfilAcesso.id != p.id, PerfilAcesso.permissoes.like("%admin%")).count():
        raise HTTPException(400, "É preciso manter ao menos um perfil com acesso de administração.")
    if "admin" in perms and not u.pode("admin"):
        raise HTTPException(403, "Só um gestor dá acesso total (Administração) a um perfil.")
    p.nome, p.descricao, p.permissoes = nome.strip()[:80], descricao.strip()[:250] or None, ",".join(perms)
    if not id: db.add(p)
    db.flush()
    for x in db.query(Usuario).join(UsuarioPerfil, UsuarioPerfil.usuario_id == Usuario.id).filter(UsuarioPerfil.perfil_id == p.id):
        x.perfil = tipo_conta(x.perfis); x.ve_empresa = any("chamado_empresa" in q.lista for q in x.perfis)
    db.commit(); return RedirectResponse(f"/admin?aba=perfis&editar={p.id}&ok=1", status_code=303)


@app.post("/admin/perfis/matriz")
async def admin_perfis_matriz(request: Request, u: Usuario = Depends(exige_direito("perfis", "atualizar")), db: Session = Depends(get_db)):
    """Salva a tabela de permissões inteira: cada caixinha é perfil × permissão."""
    d = await request.form()
    perfis = db.query(PerfilAcesso).all()
    novos = {p.id: [k for k in PERMISSOES if d.get(f"p_{p.id}_{k}") == "1"] for p in perfis}
    if not any("admin" in v for v in novos.values()):
        raise HTTPException(400, "Pelo menos um perfil precisa manter a permissão de administração.")
    eu = {p.id for p in u.perfis}
    if not any("admin" in novos[i] for i in eu):
        raise HTTPException(400, "Você não pode tirar a administração dos seus próprios perfis — você perderia o acesso a esta tela.")
    for p in perfis:
        p.permissoes = ",".join(novos[p.id])
    db.flush()
    for x in db.query(Usuario).all():
        if x.perfis:
            x.perfil = tipo_conta(x.perfis); x.ve_empresa = any("chamado_empresa" in p.lista for p in x.perfis)
    db.commit()
    return RedirectResponse("/admin?aba=perfis&ok=1", status_code=303)


@app.post("/admin/perfis/{pid}/excluir")
def admin_perfil_excluir(pid: int, u: Usuario = Depends(exige_direito("perfis", "excluir")), db: Session = Depends(get_db)):
    p = db.get(PerfilAcesso, pid)
    if not p:
        raise HTTPException(404)
    if "admin" in p.lista:
        raise HTTPException(400, "O perfil com Administração (acesso total) não pode ser excluído.")
    n = db.query(UsuarioPerfil).filter(UsuarioPerfil.perfil_id == pid).count()
    if n:
        raise HTTPException(400, f"O perfil {p.nome} ainda tem {n} pessoa(s). Troque o perfil delas em Técnicos ou Usuários e exclua depois.")
    S.auditar("cadastro", "excluiu perfil", f"Perfil {p.nome} excluído", usuario=u)
    db.delete(p); db.commit()
    return RedirectResponse("/admin?aba=perfis", status_code=303)


@app.post("/admin/perfis/{pid}/alternar")
def admin_perfil_alternar(pid: int, u: Usuario = Depends(exige_direito("perfis", "atualizar")), db: Session = Depends(get_db)):
    p = db.get(PerfilAcesso, pid)
    if "admin" not in p.lista: p.ativo = not p.ativo; db.commit()
    return RedirectResponse("/admin?aba=perfis", status_code=303)


# ---- SLAs
def _recalcular_sla_abertos(db, empresa_id: int | None = None) -> int:
    """Os chamados em aberto passam a seguir o expediente (do cliente) e os prazos atuais."""
    q = db.query(Chamado).filter(Chamado.status.in_(ABERTOS))
    if empresa_id: q = q.filter(Chamado.empresa_id == empresa_id)
    n = 0
    for ch in q:
        S.aplicar_sla(ch, ch.categoria); n += 1
    return n


@app.post("/admin/sla")
async def admin_sla(request: Request, u: Usuario = Depends(exige_direito("sla", "atualizar")), db: Session = Depends(get_db)):
    d = await request.form()
    sla = {}
    for n in NIVEIS:
        def m(campo):
            return max(0, int(d.get(f"{n}_{campo}_h") or 0)) * 60 + max(0, int(d.get(f"{n}_{campo}_m") or 0))
        sla[n] = [m("resp") or 30, m("sol") or 60]
    matriz = {ur: {im: (d.get(f"m_{ur}_{im}") if d.get(f"m_{ur}_{im}") in NIVEIS else S.cfg("matriz", db)[ur][im]) for im in NIVEIS} for ur in NIVEIS}
    exp = {"inicio": d.get("exp_inicio") or "07:00", "fim": d.get("exp_fim") or "18:00",
           "dias": sorted(int(x) for x in d.getlist("exp_dias") if x.isdigit() and 0 <= int(x) <= 6)}
    if S.minutos_do_dia(exp["fim"], 0) <= S.minutos_do_dia(exp["inicio"], 0) or not exp["dias"]:
        raise HTTPException(400, "O expediente precisa terminar depois de começar e ter ao menos um dia.")
    S.salvar_cfg("sla", sla, db); S.salvar_cfg("matriz", matriz, db); S.salvar_cfg("expediente", exp, db)
    S.limpar_cache_expediente()
    n = _recalcular_sla_abertos(db)
    db.commit()
    return RedirectResponse(f"/admin?aba=sla&ok={n}", status_code=303)


# ---- notificações: envio (conta do SAC no Microsoft 365), layout, eventos e caixa do SAC (OAuth)
@app.post("/admin/email/envio")
async def admin_email_envio(request: Request, u: Usuario = Depends(exige_direito("notificacoes", "atualizar")), db: Session = Depends(get_db)):
    d = await request.form(); c = S.cfg("email_envio", db)
    c["modo"] = d.get("modo") if d.get("modo") in ("desligado", "lista", "equipe", "todos") else "desligado"
    c["liberados"] = sorted({e.strip().lower() for e in re.split(r"[\s,;]+", d.get("liberados", "")) if "@" in e})
    c["nome"], c["provedor"] = d.get("nome", "").strip(), "microsoft"   # remetente = conta do SAC conectada
    c["responder_para"] = d.get("responder_para", "").strip()
    c["eventos"] = {k: d.get(f"ev_{k}") == "1" for k in S.TIPOS_EVENTO}
    S.salvar_cfg("email_envio", c, db)
    return RedirectResponse("/admin?aba=email&ok=envio", status_code=303)


@app.get("/admin/whatsapp/uso", response_class=HTMLResponse)
def admin_whatsapp_uso(request: Request, dias: int = 30, de: str = "", ate: str = "",
                       u: Usuario = Depends(exige_direito("notificacoes", "ler")), db: Session = Depends(get_db)):
    """Notificações › Uso do WhatsApp: volume, horários de pico, avisos da Lia e projeção para a API Oficial."""
    d0, d1, escolha = WU.periodo(dias, de, ate)
    return render(request, "whatsapp_uso.html", u, db, d=WU.dados(db, d0, d1), escolha=escolha, estado=WA.estado())


@app.get("/admin/whatsapp/uso.csv")
def admin_whatsapp_uso_csv(dias: int = 30, de: str = "", ate: str = "",
                           u: Usuario = Depends(exige_direito("notificacoes", "ler")), db: Session = Depends(get_db)):
    import csv, io
    d0, d1, _ = WU.periodo(dias, de, ate)
    buf = io.StringIO(); csv.writer(buf, delimiter=";").writerows(WU.csv_linhas(WU.dados(db, d0, d1)))
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="uso-whatsapp-{d0:%Y%m%d}-{d1:%Y%m%d}.csv"'})


@app.get("/admin/whatsapp/qr")
def admin_whatsapp_qr(u: Usuario = Depends(exige_direito("notificacoes", "atualizar"))):
    est = WA.estado()
    if est == "indisponivel":   # instância ainda não criada na Evolution
        AW.garantir_instancia(); est = WA.estado()
    if est == "open":
        return {"estado": est, "numero": WA.numero_conectado()}
    try:
        return {"estado": est, "qr": WA.qrcode()}
    except Exception as e:
        return {"estado": est, "erro": str(e)[:200]}


@app.post("/admin/whatsapp")
async def admin_whatsapp(request: Request, u: Usuario = Depends(exige_direito("notificacoes", "atualizar")), db: Session = Depends(get_db)):
    d = await request.form(); c = WA.conf(db)
    ligar = d.get("ativo") == "1"
    inicio = (d.get("inicio") or "").strip()   # AAAA-MM-DD: começa à 0h (Brasília) desse dia; vazio = agora
    if ligar and inicio:
        try:
            c["ativado_em"] = (datetime.fromisoformat(inicio) + FUSO).isoformat(timespec="seconds")
        except ValueError:
            pass
    elif ligar and not c["ativo"]:
        c["ativado_em"] = datetime.utcnow().isoformat(timespec="seconds")   # só avisa do que acontecer daqui em diante
    c["ativo"] = ligar
    c["eventos"] = {k: d.get(f"ev_{k}") == "1" for k in WA.PADRAO["eventos"]}
    c["limite"] = min(95, max(50, int(d.get("limite") or 75)))
    c["segurar_fora_expediente"] = d.get("segurar") == "1"
    c["grupos"] = {k[3:]: v.strip() for k, v in d.items() if k.startswith("gr_") and v.strip()}
    c["padrao"], c["resumo_grupo"] = d.get("padrao", "").strip(), d.get("resumo_grupo", "").strip()
    c["resumo_hora"] = d.get("resumo_hora") or "08:30"
    S.salvar_cfg("whatsapp", c, db)
    if u.pode("grupos.atualizar"):   # membros das equipes editados na mesma tela
        for g in db.query(Grupo).filter(Grupo.ativo == True):
            if not d.get(f"mem_{g.id}"):
                continue
            quer = {int(k.rsplit("_", 1)[1]) for k in d if k.startswith(f"mem_{g.id}_")}
            atuais = {m.usuario_id: m for m in g.membros}
            for uid in set(atuais) - quer:
                g.membros.remove(atuais[uid])
            for uid in quer - set(atuais):
                g.membros.append(GrupoMembro(usuario_id=uid))
        db.commit()
    return RedirectResponse("/admin?aba=whatsapp&ok=whatsapp", status_code=303)


@app.post("/admin/whatsapp/teste")
def admin_whatsapp_teste(grupo: str = Form(""), u: Usuario = Depends(exige_direito("notificacoes", "atualizar"))):
    jid = WA.jid_do_grupo(grupo)
    if not jid:
        return RedirectResponse("/admin?aba=whatsapp&ok=whatsapp-erro", status_code=303)
    try:
        WA.enviar(jid, WA.TEXTO_APRESENTACAO)
    except Exception as e:
        log.warning("WhatsApp: teste falhou: %s", e)
        return RedirectResponse("/admin?aba=whatsapp&ok=" + ("whatsapp-admin" if "administrador" in str(e) else "whatsapp-erro"), status_code=303)
    return RedirectResponse("/admin?aba=whatsapp&ok=whatsapp-teste", status_code=303)


@app.post("/admin/whatsapp/sincronizar")
def admin_whatsapp_sincronizar(u: Usuario = Depends(exige_direito("notificacoes", "atualizar")), db: Session = Depends(get_db)):
    """Atualiza na hora a conexão e a lista de grupos do número e manda o que estiver na fila."""
    r = WA.sincronizar(db, u)
    return RedirectResponse(f"/admin?aba=whatsapp&ok={'whatsapp-sync' if r['ok'] else 'whatsapp-sync-erro'}", status_code=303)


@app.post("/admin/whatsapp/grupos/criar")
def admin_whatsapp_grupo_criar(nome: str = Form(...), descricao: str = Form(""), participantes: list[int] = Form([]), admins: list[int] = Form([]),
                               equipe_id: int = Form(0), u: Usuario = Depends(exige_direito("notificacoes", "atualizar")), db: Session = Depends(get_db)):
    pessoas = {x.id: WA.numero(x.telefone) for x in db.query(Usuario).filter(Usuario.id.in_(participantes or [0]))}
    numeros = [n for n in pessoas.values() if n]
    if not nome.strip() or not numeros:
        return RedirectResponse("/admin?aba=whatsapp&ok=whatsapp-grupo-vazio#wa-grupos", status_code=303)
    try:
        jid = WA.criar_grupo(nome.strip(), numeros, [pessoas[i] for i in admins if pessoas.get(i)], descricao.strip())
    except Exception as e:
        log.warning("WhatsApp: criar grupo falhou: %s", e)
        return RedirectResponse("/admin?aba=whatsapp&ok=whatsapp-grupo-erro#wa-grupos", status_code=303)
    if equipe_id and jid:   # já liga a equipe da Central ao grupo novo
        c = WA.conf(db); c["grupos"][str(equipe_id)] = nome.strip(); S.salvar_cfg("whatsapp", c, db)
    log.info("WhatsApp: grupo %s criado por %s", nome, u.nome_pessoa)
    return RedirectResponse("/admin?aba=whatsapp&ok=whatsapp-grupo-criado#wa-grupos", status_code=303)


@app.post("/admin/whatsapp/grupos/apagar")
def admin_whatsapp_grupo_apagar(jid: str = Form(...), u: Usuario = Depends(exige_direito("notificacoes", "excluir")), db: Session = Depends(get_db)):
    g = next((x for x in WA.info_grupos() if x["id"] == jid), None)
    if not g or not g["dona"]:   # só os grupos que a Lia criou (não desmonta grupo de outra pessoa)
        return RedirectResponse("/admin?aba=whatsapp&ok=whatsapp-grupo-erro#wa-grupos", status_code=303)
    try:
        WA.apagar_grupo(jid)
    except Exception as e:
        log.warning("WhatsApp: apagar grupo falhou: %s", e)
        return RedirectResponse("/admin?aba=whatsapp&ok=whatsapp-grupo-erro#wa-grupos", status_code=303)
    c = WA.conf(db)   # tira o grupo apagado dos vínculos das equipes
    for k, v in list(c["grupos"].items()):
        if v and WA._chave(v) == WA._chave(g["nome"]):
            c["grupos"].pop(k)
    for k in ("padrao", "resumo_grupo"):
        if c[k] and WA._chave(c[k]) == WA._chave(g["nome"]): c[k] = ""
    S.salvar_cfg("whatsapp", c, db)
    log.info("WhatsApp: grupo %s apagado por %s", g["nome"], u.nome_pessoa)
    return RedirectResponse("/admin?aba=whatsapp&ok=whatsapp-grupo-apagado#wa-grupos", status_code=303)


@app.post("/admin/whatsapp/desconectar")
def admin_whatsapp_desconectar(u: Usuario = Depends(exige_direito("notificacoes", "atualizar"))):
    try:
        WA.desconectar()
    except Exception as e:
        log.warning("WhatsApp: desconectar falhou: %s", e)
    return RedirectResponse("/admin?aba=whatsapp", status_code=303)


@app.post("/admin/email/auditoria/conferir")
def admin_email_conferir(u: Usuario = Depends(exige_direito("notificacoes", "atualizar"))):
    n = S.conferir_entregas()
    return RedirectResponse(f"/auditoria/emails?ok=conferidos-{n}", status_code=303)


# ---------------- auditoria ----------------
@app.get("/auditoria", response_class=HTMLResponse)
def auditoria(request: Request, dias: str = "7", tipo: str = "", acao: str = "", usuario: str = "", q: str = "", u: Usuario = Depends(exige_direito("auditoria", "ler")),
              db: Session = Depends(get_db)):
    """Auditoria › Acessos e alterações: logins, saídas, exportações e toda gravação feita no sistema."""
    dias_n = int(dias) if dias.isdigit() else 7
    base = db.query(Auditoria).filter(Auditoria.em >= datetime.utcnow() - timedelta(days=dias_n))
    cont = {"login": base.filter(Auditoria.acao == "login").count(), "falhou": base.filter(Auditoria.acao == "login falhou").count(),
            "alteracao": base.filter(Auditoria.tipo == "alteracao", Auditoria.resultado < 400).count(),
            "negado": base.filter(Auditoria.resultado >= 400, Auditoria.acao != "login falhou").count()}
    filt = base
    if tipo in ("acesso", "alteracao"): filt = filt.filter(Auditoria.tipo == tipo)
    if acao == "falhou": filt = filt.filter(Auditoria.acao == "login falhou")
    elif acao == "login": filt = filt.filter(Auditoria.acao == "login")
    elif acao == "negado": filt = filt.filter(Auditoria.resultado >= 400, Auditoria.acao != "login falhou")
    elif acao == "alteracao": filt = filt.filter(Auditoria.tipo == "alteracao", Auditoria.resultado < 400)
    if usuario.isdigit(): filt = filt.filter(Auditoria.usuario_id == int(usuario))
    if q.strip():
        t = f"%{q.strip()}%"
        filt = filt.filter(or_(Auditoria.descricao.ilike(t), Auditoria.caminho.ilike(t), Auditoria.usuario_nome.ilike(t),
                               Auditoria.usuario_email.ilike(t), Auditoria.ip.ilike(t), Auditoria.detalhe.ilike(t)))
    total = filt.count()
    lista = filt.order_by(Auditoria.em.desc()).limit(500).all()
    quem = (db.query(Auditoria.usuario_id, func.max(Auditoria.usuario_nome)).filter(Auditoria.usuario_id != None)
            .group_by(Auditoria.usuario_id).order_by(func.max(Auditoria.usuario_nome)).all())
    for a in lista:
        try: a.campos = json.loads(a.detalhe) if a.detalhe else None
        except ValueError: a.campos = {"texto": a.detalhe}
    return render(request, "auditoria.html", u, db, lista=lista, total=total, cont=cont, quem=quem,
                  f={"dias": dias_n, "tipo": tipo, "acao": acao, "usuario": usuario, "q": q})


@app.get("/auditoria/emails", response_class=HTMLResponse)
def auditoria_emails(request: Request, dias: str = "7", st: str = "", q: str = "", ok: str = "", u: Usuario = Depends(exige_direito("auditoria", "ler")),
                     db: Session = Depends(get_db)):
    """Auditoria › Envios de e-mail: o que saiu, o que ficou retido e o que falhou."""
    dias_n = int(dias) if dias.isdigit() else 7
    base = db.query(EnvioEmail).filter(EnvioEmail.em >= datetime.utcnow() - timedelta(days=dias_n))
    contagem = dict(base.with_entities(EnvioEmail.status, func.count(EnvioEmail.id)).group_by(EnvioEmail.status).all())
    entrega = dict(base.filter(EnvioEmail.entrega != None).with_entities(EnvioEmail.entrega, func.count(EnvioEmail.id))
                   .group_by(EnvioEmail.entrega).all())
    filt = base
    if st: filt = filt.filter(EnvioEmail.status == st)
    if q: filt = filt.filter(or_(EnvioEmail.para.ilike(f"%{q}%"), EnvioEmail.assunto.ilike(f"%{q}%")))
    return render(request, "auditoria_emails.html", u, db, aud=filt.order_by(EnvioEmail.em.desc()).limit(300).all(), aud_contagem=contagem,
                  aud_entrega=entrega, aud_filtro={"dias": dias_n, "st": st, "q": q}, ok=ok,
                  cfg_envio_resend=S.cfg("email_envio", db).get("provedor") == "resend")


@app.post("/admin/email/layout")
async def admin_email_layout(request: Request, u: Usuario = Depends(exige_direito("notificacoes", "atualizar")), db: Session = Depends(get_db)):
    d = await request.form(); c = S.cfg("email_layout", db)
    for k in ("cor", "cor_texto", "fundo", "titulo_topo", "rodape", "assinatura", "texto_botao", "prefixo_assunto"):
        c[k] = d.get(k, "").strip()
    c["mostrar_resumo"] = d.get("mostrar_resumo") == "1"
    S.salvar_cfg("email_layout", c, db)
    return RedirectResponse("/admin?aba=email&ok=layout#layout", status_code=303)


@app.post("/admin/email/layout/padrao")
def admin_email_layout_padrao(u: Usuario = Depends(exige_direito("notificacoes", "atualizar")), db: Session = Depends(get_db)):
    S.salvar_cfg("email_layout", {}, db)
    return RedirectResponse("/admin?aba=email#layout", status_code=303)


@app.post("/admin/email/entrada")
async def admin_email_entrada(request: Request, u: Usuario = Depends(exige_direito("notificacoes", "atualizar")), db: Session = Depends(get_db)):
    d = await request.form(); c = S.cfg("email_entrada", db)
    c["ativo"] = d.get("ativo") == "1"
    c["modo"] = d.get("modo") if d.get("modo") in ("oauth", "app", "imap") else "oauth"
    for k in ("tenant", "client_id", "caixa"):
        c[k] = d.get(k, "").strip()
    c["bloquear_respostas"] = d.get("bloquear_respostas") == "1"
    c["respostas_acompanhamento"] = d.get("respostas_acompanhamento") == "1"
    for k in ("msg_sem_cadastro", "msg_resposta"):
        c[k] = d.get(k, "").strip()[:2000] or S.PADROES["email_entrada"][k]
    if d.get("client_secret", "").strip():
        c["client_secret"] = d["client_secret"].strip()
    S.salvar_cfg("email_entrada", c, db); agendar()
    return RedirectResponse("/admin?aba=email&ok=entrada#entrada", status_code=303)


@app.get("/admin/email/oauth/iniciar")
def admin_oauth_iniciar(u: Usuario = Depends(exige_direito("notificacoes", "atualizar")), db: Session = Depends(get_db)):
    c = S.cfg("email_entrada", db)
    if not (c.get("client_id") and c.get("client_secret")):
        raise HTTPException(400, "Preencha e salve o ID do aplicativo e o segredo antes de conectar.")
    return RedirectResponse(S.oauth_url_autorizar(c, S.serializer.dumps({"oauth": u.id})), status_code=303)


@app.get("/admin/email/oauth/retorno")
def admin_oauth_retorno(code: str = "", state: str = "", error: str = "", error_description: str = "", u: Usuario = Depends(exige_direito("notificacoes", "atualizar")),
                        db: Session = Depends(get_db)):
    c = S.cfg("email_entrada", db)
    try:
        if error or error_description:
            raise ValueError(error_description or error)
        if not code or not state:
            raise ValueError("a Microsoft voltou sem autorização — use o botão “Conectar com a Microsoft” em vez de abrir o endereço de retorno direto")
        try: dono = S.serializer.loads(state, max_age=900).get("oauth")
        except Exception: dono = None
        if dono != u.id:
            raise ValueError("o login demorou mais de 15 min ou foi iniciado por outro usuário — clique em “Conectar com a Microsoft” de novo")
        c.update(S.oauth_trocar_codigo(c, code)); c["ultimo_erro"] = ""; c["modo"] = "oauth"; c["ativo"] = True
        S.salvar_cfg("email_entrada", c, db); agendar()
        return RedirectResponse("/admin?aba=email&ok=oauth#entrada", status_code=303)
    except Exception as e:
        c["ultimo_erro"] = f"conexão OAuth: {e}"[:300]; S.salvar_cfg("email_entrada", c, db)
        return RedirectResponse("/admin?aba=email&ok=oauth-erro#entrada", status_code=303)


@app.post("/admin/email/oauth/desconectar")
def admin_oauth_desconectar(u: Usuario = Depends(exige_direito("notificacoes", "atualizar")), db: Session = Depends(get_db)):
    c = S.cfg("email_entrada", db); c["refresh_token"] = ""; c["conta"] = ""; c["ativo"] = False
    S.salvar_cfg("email_entrada", c, db); agendar()
    return RedirectResponse("/admin?aba=email#entrada", status_code=303)


@app.post("/admin/email/entrada/ler")
def admin_email_ler(u: Usuario = Depends(exige_direito("notificacoes", "atualizar"))):
    S.ler_caixa_sac()
    return RedirectResponse("/admin?aba=email&ok=lida#entrada", status_code=303)


# ---- ações automáticas
@app.post("/admin/automaticas")
async def admin_automaticas(request: Request, u: Usuario = Depends(exige_direito("automaticas", "atualizar")), db: Session = Depends(get_db)):
    d = await request.form(); a = S.cfg("automaticas", db)
    for k, conf in a.items():
        if k not in ACOES:
            continue   # OCS: fora da tela, fica como está
        conf["ativo"] = d.get(f"{k}_ativo") == "1"
        for campo in ("minutos", "horas", "hora", "dias"):
            if campo in conf and (d.get(f"{k}_{campo}") or "").strip().isdigit():
                conf[campo] = int(d[f"{k}_{campo}"])
    S.salvar_cfg("automaticas", a, db); agendar()
    return RedirectResponse("/admin?aba=automaticas&ok=1", status_code=303)


@app.post("/admin/automaticas/{acao}/executar")
def admin_automatica_executar(acao: str, u: Usuario = Depends(exige_direito("automaticas", "atualizar"))):
    f = {"recorrencias": S.executar_recorrencias, "fechar": S.fechar_resolvidos, "pendentes": S.finalizar_pendentes, "licencas": lambda: S.alertar_licencas(forcar=True),
         "ocs": INV.sincronizar_ocs, "caixa": S.ler_caixa_sac}.get(acao)
    if f: f()
    return RedirectResponse(f"/admin?aba=automaticas&ok=exec-{acao}", status_code=303)


# ---- tipos de atividade (editar nome e número)
@app.post("/admin/atividades/{tid}")
def admin_atividade_editar(tid: int, nome: str = Form(...), ordem: int = Form(0), u: Usuario = Depends(exige_direito("atividades", "atualizar")), db: Session = Depends(get_db)):
    t = db.get(TipoAtividade, tid); t.nome, t.ordem = nome.strip()[:80], ordem; db.commit()
    return RedirectResponse("/admin?aba=atividades", status_code=303)


# ---- status (os 6 do GLPI)
@app.post("/admin/status")
def admin_status(chave: str = Form(...), nome: str = Form(...), cor: str = Form("#2f6fb5"), descricao: str = Form(""),
                 u: Usuario = Depends(exige_direito("status", "atualizar")), db: Session = Depends(get_db)):
    if chave not in STATUS_GLPI: raise HTTPException(404)
    c = S.cfg("status", db); itens = c.get("itens", {})
    itens[chave] = {**itens.get(chave, {}), "nome": nome.strip()[:60] or S.ROTULO_PADRAO[chave],
                    "cor": cor if re.fullmatch(r"#[0-9a-fA-F]{6}", cor or "") else S.STATUS_PADRAO[chave]["cor"], "descricao": descricao.strip()[:250]}
    S.salvar_cfg("status", {**c, "itens": itens}, db); S.aplicar_status(db)
    return RedirectResponse("/admin?aba=status", status_code=303)


@app.post("/admin/status/{chave}/alternar")
def admin_status_alternar(chave: str, u: Usuario = Depends(exige_direito("status", "atualizar")), db: Session = Depends(get_db)):
    if chave not in S.STATUS_OPCIONAIS: raise HTTPException(400, "Este status faz parte do fluxo e não pode ser desativado.")
    c = S.cfg("status", db); itens = c.get("itens", {})
    # desativar não mexe nos chamados que já estão nele; o status só deixa de ser oferecido e de ser aplicado sozinho
    itens[chave] = {**itens.get(chave, {}), "ativo": not S.status_itens(db)[chave]["ativo"]}
    S.salvar_cfg("status", {**c, "itens": itens}, db)
    return RedirectResponse("/admin?aba=status", status_code=303)


@app.post("/admin/status/automatico")
def admin_status_auto(auto_planejado: str = Form(""), u: Usuario = Depends(exige_direito("status", "atualizar")), db: Session = Depends(get_db)):
    S.salvar_cfg("status", {**S.cfg("status", db), "auto_planejado": auto_planejado == "1"}, db)
    return RedirectResponse("/admin?aba=status", status_code=303)


@app.post("/admin/status/{chave}/padrao")
def admin_status_padrao(chave: str, u: Usuario = Depends(exige_direito("status", "atualizar")), db: Session = Depends(get_db)):
    c = S.cfg("status", db); itens = c.get("itens", {})
    ativo = itens.get(chave, {}).get("ativo", True)
    itens[chave] = {"ativo": ativo} if chave in S.STATUS_OPCIONAIS else {}
    S.salvar_cfg("status", {**c, "itens": itens}, db); S.aplicar_status(db)
    return RedirectResponse("/admin?aba=status", status_code=303)


# ---- tipos de solução (Configuração › Tipos de solução)
@app.post("/admin/solucoes")
def admin_solucao(id: int = Form(0), nome: str = Form(...), texto: str = Form(""), ordem: int = Form(0),
                  u: Usuario = Depends(exige_direito("solucoes", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "solucoes", "atualizar" if id else "criar")
    t = db.get(TipoSolucao, id) if id else None
    if not t:
        import unicodedata
        base = re.sub(r"[^a-z0-9]+", "_", unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().lower()).strip("_")[:24] or "tipo"
        chave, n = base, 2
        while db.query(TipoSolucao).filter(TipoSolucao.chave == chave).first():
            chave, n = f"{base}_{n}", n + 1
        ultimo = db.query(func.max(TipoSolucao.ordem)).scalar() or 0
        t = TipoSolucao(chave=chave, ordem=ultimo + 1); db.add(t)
    t.nome, t.texto = nome.strip()[:120], texto.strip()
    if ordem: t.ordem = ordem
    db.commit(); S.aplicar_solucoes(db)
    return RedirectResponse("/admin?aba=solucoes", status_code=303)


@app.post("/admin/solucoes/{sid}/alternar")
def admin_solucao_alternar(sid: int, u: Usuario = Depends(exige_direito("solucoes", "atualizar")), db: Session = Depends(get_db)):
    t = db.get(TipoSolucao, sid)
    if not t: raise HTTPException(404, "Tipo de solução não encontrado")
    if t.chave == "resolvido" and t.ativo: raise HTTPException(400, "“Resolvido” é o tipo padrão e não pode ser desativado")
    t.ativo = not t.ativo; db.commit(); S.aplicar_solucoes(db)
    return RedirectResponse("/admin?aba=solucoes", status_code=303)


@app.post("/admin/solucoes/{sid}/excluir")
def admin_solucao_excluir(sid: int, u: Usuario = Depends(exige_direito("solucoes", "excluir")), db: Session = Depends(get_db)):
    """Só apaga tipo que nenhum chamado usa (nem na lixeira); os usados se desativam, para o histórico continuar com o nome."""
    t = db.get(TipoSolucao, sid)
    if not t: raise HTTPException(404, "Tipo de solução não encontrado")
    if t.chave in SOLUCAO_FIXOS: raise HTTPException(400, f"“{t.nome}” é usado pelo sistema e não pode ser apagado (pode renomear)")
    if db.query(Chamado).execution_options(lixeira=True).filter(Chamado.solucao_tipo == t.chave).count():
        raise HTTPException(400, f"“{t.nome}” já foi usado em chamados: use Desativar para tirar de uso")
    db.delete(t); db.commit(); S.aplicar_solucoes(db)
    log.info("tipo de solução %s (%s) apagado por %s", t.chave, t.nome, u.email)
    return RedirectResponse("/admin?aba=solucoes", status_code=303)


# ---- modelos de tarefa
@app.post("/admin/modelos")
def admin_modelo(id: int = Form(0), nome: str = Form(...), descricao: str = Form(""), tipo_id: int = Form(0), minutos: int = Form(0),
                 privada: str = Form(""), u: Usuario = Depends(exige_direito("modelos", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "modelos", "atualizar" if id else "criar")
    m = db.get(ModeloTarefa, id) if id else ModeloTarefa()
    m.nome, m.descricao, m.tipo_id, m.minutos, m.privada = nome.strip()[:120], descricao.strip(), tipo_id or None, duracao(minutos), privada == "1"
    if not id: db.add(m)
    db.commit(); return RedirectResponse("/admin?aba=modelos", status_code=303)


@app.post("/admin/modelos/{mid}/alternar")
def admin_modelo_alternar(mid: int, u: Usuario = Depends(exige_direito("modelos", "atualizar")), db: Session = Depends(get_db)):
    m = db.get(ModeloTarefa, mid); m.ativo = not m.ativo; db.commit()
    return RedirectResponse("/admin?aba=modelos", status_code=303)


@app.post("/admin/modelos/{mid}/excluir")
def admin_modelo_excluir(mid: int, u: Usuario = Depends(exige_direito("modelos", "excluir")), db: Session = Depends(get_db)):
    """Apaga o modelo de vez. As tarefas já lançadas com ele não mudam (o modelo só preenche o formulário)."""
    m = db.get(ModeloTarefa, mid)
    if not m:
        raise HTTPException(404, "Modelo não encontrado")
    db.delete(m); db.commit()
    log.info("modelo de tarefa %s (%s) apagado por %s", mid, m.nome, u.email)
    return RedirectResponse("/admin?aba=modelos", status_code=303)



# ---- modelos de solução
@app.post("/admin/modelos_solucao")
def admin_modelo_solucao(id: int = Form(0), nome: str = Form(...), texto: str = Form(""), tipo: str = Form("resolvido"),
                         u: Usuario = Depends(exige_direito("modelos_solucao", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "modelos_solucao", "atualizar" if id else "criar")
    m = db.get(ModeloSolucao, id) if id else ModeloSolucao()
    m.nome, m.texto = nome.strip()[:120], texto.strip()
    m.tipo = tipo if db.query(TipoSolucao.id).filter(TipoSolucao.chave == tipo).first() else "resolvido"
    if not id: db.add(m)
    db.commit(); return RedirectResponse("/admin?aba=modelos_solucao", status_code=303)


@app.post("/admin/modelos_solucao/{mid}/alternar")
def admin_modelo_solucao_alternar(mid: int, u: Usuario = Depends(exige_direito("modelos_solucao", "atualizar")), db: Session = Depends(get_db)):
    m = db.get(ModeloSolucao, mid); m.ativo = not m.ativo; db.commit()
    return RedirectResponse("/admin?aba=modelos_solucao", status_code=303)


@app.post("/admin/modelos_solucao/{mid}/excluir")
def admin_modelo_solucao_excluir(mid: int, u: Usuario = Depends(exige_direito("modelos_solucao", "excluir")), db: Session = Depends(get_db)):
    """Apaga o modelo de vez. As soluções já registradas com ele não mudam (o modelo só preenche o formulário)."""
    m = db.get(ModeloSolucao, mid)
    if not m:
        raise HTTPException(404, "Modelo não encontrado")
    db.delete(m); db.commit()
    log.info("modelo de solução %s (%s) apagado por %s", mid, m.nome, u.email)
    return RedirectResponse("/admin?aba=modelos_solucao", status_code=303)


# ---- grupos de atendimento
@app.post("/admin/grupos")
def admin_grupo(id: int = Form(0), nome: str = Form(...), descricao: str = Form(""), modo: str = Form("menor_carga"),
                membros: list[int] = Form([]), u: Usuario = Depends(exige_direito("grupos", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "grupos", "atualizar" if id else "criar")
    g = db.get(Grupo, id) if id else Grupo()
    g.nome, g.descricao, g.modo = nome.strip()[:120], descricao.strip()[:250] or None, modo if modo in MODOS_GRUPO else "menor_carga"
    if not id: db.add(g); db.flush()
    atuais = {m.usuario_id: m for m in g.membros}
    for uid in set(atuais) - set(membros):
        g.membros.remove(atuais[uid])
    for uid in set(membros) - set(atuais):
        g.membros.append(GrupoMembro(usuario_id=uid))
    db.commit(); return RedirectResponse("/admin?aba=grupos", status_code=303)


@app.post("/admin/grupos/{gid}/alternar")
def admin_grupo_alternar(gid: int, u: Usuario = Depends(exige_direito("grupos", "atualizar")), db: Session = Depends(get_db)):
    g = db.get(Grupo, gid); g.ativo = not g.ativo; db.commit()
    return RedirectResponse("/admin?aba=grupos", status_code=303)


@app.post("/admin/grupos/{gid}/excluir")
def admin_grupo_excluir(gid: int, u: Usuario = Depends(exige_direito("grupos", "excluir")), db: Session = Depends(get_db)):
    """Apaga o grupo de vez: chamados e recorrências ficam sem grupo; regras que só atribuíam este grupo são apagadas,
    as que fazem mais alguma coisa (técnico, prioridade, observadores) só perdem a ação de grupo."""
    g = db.get(Grupo, gid)
    if not g:
        raise HTTPException(404, "Grupo não encontrado")
    from sqlalchemy import text
    db.execute(text("UPDATE chamado SET grupo_id = NULL WHERE grupo_id = :g"), {"g": gid})   # SQL direto: pega também a lixeira
    db.execute(text("UPDATE recorrencia SET grupo_id = NULL WHERE grupo_id = :g"), {"g": gid})
    for r in db.query(Regra).filter(Regra.acao_grupo_id == gid).all():
        if r.acao_tecnico_id or r.acao_prioridade or r.acao_observadores:
            r.acao_grupo_id = None
        else:
            db.delete(r)
    db.delete(g); db.commit()
    log.info("grupo %s (%s) apagado por %s", gid, g.nome, u.email)
    return RedirectResponse("/admin?aba=grupos", status_code=303)


# ---- regras de negócio
@app.post("/admin/regras")
def admin_regra(id: int = Form(0), nome: str = Form(...), ordem: int = Form(0), parar: str = Form(""), cond_empresa_id: int = Form(0),
                cond_servico_id: int = Form(0), cond_tipo: str = Form(""), cond_origem: str = Form(""), cond_palavra: str = Form(""),
                acao_grupo_id: int = Form(0), acao_tecnico_id: int = Form(0), acao_prioridade: str = Form(""),
                acao_observadores: list[int] = Form([]), u: Usuario = Depends(exige_direito("regras", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "regras", "atualizar" if id else "criar")
    r = db.get(Regra, id) if id else Regra()
    if not id:
        ordem = (db.query(func.max(Regra.ordem)).scalar() or 0) + 10
    r.nome, r.ordem, r.parar = nome.strip()[:150], (ordem or r.ordem or 0) if id else ordem, parar == "1"
    r.cond_empresa_id, r.cond_servico_id = cond_empresa_id or None, cond_servico_id or None
    r.cond_tipo, r.cond_origem = cond_tipo or None, cond_origem or None
    r.cond_palavra = cond_palavra.strip()[:120] or None
    r.acao_grupo_id, r.acao_tecnico_id = acao_grupo_id or None, acao_tecnico_id or None
    r.acao_prioridade = acao_prioridade if acao_prioridade in NIVEIS else None
    r.acao_observadores = ",".join(map(str, acao_observadores)) or None
    if not id: db.add(r)
    db.commit(); return RedirectResponse("/admin?aba=regras", status_code=303)


@app.post("/admin/regras/{rid}/alternar")
def admin_regra_alternar(rid: int, u: Usuario = Depends(exige_direito("regras", "atualizar")), db: Session = Depends(get_db)):
    r = db.get(Regra, rid); r.ativo = not r.ativo; db.commit()
    return RedirectResponse("/admin?aba=regras", status_code=303)


@app.get("/admin/regras/testar", response_class=HTMLResponse)
def admin_regra_testar(empresa_id: int = 0, u: Usuario = Depends(exige_direito("regras", "ler")), db: Session = Depends(get_db)):
    """Simula a abertura de um chamado do cliente e mostra quais regras bateriam (sem gravar nada)."""
    emp = db.get(Empresa, empresa_id)
    falso = Chamado(empresa_id=empresa_id, tipo="incidente", origem="portal", titulo="", categoria=None)
    out = [r for r in db.query(Regra).filter(Regra.ativo == True).order_by(Regra.ordem, Regra.id).all() if S._bate(r, falso)]
    if not out:
        return HTMLResponse(f"<p>Nenhuma regra para <b>{escape(emp.nome if emp else '?')}</b>: o chamado iria para a coordenação.</p>")
    r = out[0]
    alvo = r.tecnico.nome if r.tecnico else (f"grupo {r.grupo.nome} ({MODOS_GRUPO[r.grupo.modo].lower()})" if r.grupo else "—")
    return HTMLResponse(f"<p>Para <b>{escape(emp.nome)}</b> vale a regra <b>{escape(r.nome)}</b> → {escape(alvo)}.</p>")


# ---- formulários
@app.get("/admin/formularios/{fid}", response_class=HTMLResponse)
def admin_formulario(request: Request, fid: int, u: Usuario = Depends(exige_direito("formularios", "ler")), db: Session = Depends(get_db)):
    f = db.get(Formulario, fid) if fid else None
    hist = db.query(FormularioHistorico).filter_by(formulario_id=fid).order_by(FormularioHistorico.em.desc()).all() if fid else []
    envios = db.query(func.count(FormularioEnvio.id)).filter_by(formulario_id=fid).scalar() if fid else 0
    uso = (f.uso if f else request.query_params.get("uso")) or "chamado"
    if uso == "verificacao" and not u.gestor:
        raise HTTPException(403, "Verificações de ambiente: área do gestor")
    return render(request, "formulario_editar.html", u, db, f=f, empresas=_empresas(db), servicos=categorias_json(db, False),
                  historico=hist, n_envios=envios, uso=uso, rotulos={q.id: q.rotulo for q in (f.perguntas if f else [])})


@app.get("/admin/verificacoes", response_class=HTMLResponse)
def admin_verificacoes(request: Request, u: Usuario = Depends(exige_gestor), db: Session = Depends(get_db)):
    """Configuração › Verificações de ambiente: os checklists dos clientes (antes no Microsoft Forms)."""
    forms = db.query(Formulario).filter(Formulario.uso == "verificacao").order_by(Formulario.nome).all()
    ids = [f.id for f in forms] or [0]
    recs = defaultdict(list)
    for r in db.query(Recorrencia).filter(Recorrencia.formulario_id.in_(ids)).order_by(Recorrencia.nome).all():
        recs[r.formulario_id].append(r)
    envios = dict(db.query(FormularioEnvio.formulario_id, func.count(FormularioEnvio.id)).filter(FormularioEnvio.formulario_id.in_(ids)).group_by(FormularioEnvio.formulario_id).all())
    ultimo = dict(db.query(FormularioEnvio.formulario_id, func.max(FormularioEnvio.em)).filter(FormularioEnvio.formulario_id.in_(ids)).group_by(FormularioEnvio.formulario_id).all())
    return render(request, "verificacoes_admin.html", u, db, forms=forms, recs=recs, envios=envios, ultimo=ultimo)


@app.post("/admin/formularios/{fid}")
async def admin_formulario_salvar(request: Request, fid: int, u: Usuario = Depends(exige_direito("formularios", "criar", "atualizar")), db: Session = Depends(get_db)):
    _checa(u, "formularios", "atualizar" if fid else "criar")
    d = await request.form()
    f = db.get(Formulario, fid) if fid else Formulario()
    if (f.uso == "verificacao" or d.get("uso") == "verificacao") and not u.gestor:
        raise HTTPException(403, "Verificações de ambiente: área do gestor")
    antes = _retrato_form(f) if fid else None
    f.nome, f.descricao = d.get("nome", "").strip()[:150] or "Formulário", d.get("descricao", "").strip()[:300] or None
    f.empresa_id = int(d.get("empresa_id") or 0) or None
    f.categoria_id = int(d.get("categoria_id") or 0) or None
    if not f.categoria_id:   # 12/11/2026: todo formulário gera chamado já classificado
        raise HTTPException(400, "Escolha a categoria do chamado gerado pelo formulário.")
    f.tipo = d.get("tipo") if d.get("tipo") in TIPO_LABEL else "requisicao"
    f.ativo = d.get("ativo") == "1"
    if d.get("uso") in ("chamado", "verificacao"):
        f.uso = d.get("uso")
    if not fid: db.add(f); db.flush()
    # perguntas: q_<id>_campo; novas: n_<i>_campo
    existentes = {q.id: q for q in f.perguntas}
    vistos = set()
    chaves = sorted({k.split("_")[0] + "_" + k.split("_")[1] for k in d.keys() if k[:2] in ("q_", "n_") and k.count("_") >= 2})
    for chave in chaves:
        rot = (d.get(f"{chave}_rotulo") or "").strip()
        if not rot or d.get(f"{chave}_excluir") == "1":
            continue
        if chave.startswith("q_"):
            q = existentes.get(int(chave[2:]))
            if not q: continue
        else:
            q = Pergunta(); f.perguntas.append(q)
        q.rotulo, q.secao = rot[:250], (d.get(f"{chave}_secao") or "").strip()[:150]
        q.tipo = d.get(f"{chave}_tipo") or "texto"
        q.obrigatoria = d.get(f"{chave}_obrigatoria") == "1"
        ops = [x.strip() for x in (d.get(f"{chave}_opcoes") or "").splitlines() if x.strip()]
        q.opcoes = json.dumps(ops, ensure_ascii=False) if ops else None
        q.ordem = int(d.get(f"{chave}_ordem") or 0)
        q.ajuda = (d.get(f"{chave}_ajuda") or "").strip()[:500] or None
        if d.get(f"{chave}_semcond") == "1":
            q.mostrar_se = None
        if q.id: vistos.add(q.id)
    for qid, q in existentes.items():
        if qid not in vistos:
            f.perguntas.remove(q)
    db.flush()
    mudancas = _diff_form(antes, _retrato_form(f)) if antes else [f"Formulário criado com {len(f.perguntas)} pergunta(s)"]
    if mudancas:
        db.add(FormularioHistorico(formulario_id=f.id, usuario_id=u.id, resumo=(mudancas[0] + (f" (+{len(mudancas) - 1})" if len(mudancas) > 1 else ""))[:300],
                                   detalhes=json.dumps(mudancas, ensure_ascii=False)))
    db.commit()
    return RedirectResponse(f"/admin/formularios/{f.id}?ok=1", status_code=303)


TIPOS_PERGUNTA = {"texto": "Texto curto", "textarea": "Texto longo", "data": "Data", "email": "E-mail", "numero": "Número",
                  "unica": "Opção única", "multipla": "Várias opções", "lista": "Lista suspensa", "arquivo": "Anexo (evidência)"}


def _retrato_form(f):
    return {"Nome": f.nome or "", "Descrição": f.descricao or "", "Cliente": f.empresa.nome if f.empresa else "Todos os clientes",
            "Categoria": f.categoria.caminho if f.categoria else "—", "Tipo": TIPO_LABEL.get(f.tipo, f.tipo or ""),
            "Situação": "ativo" if f.ativo else "inativo",
            "perguntas": {q.id: {"rotulo": q.rotulo, "Seção": q.secao or "—", "Tipo": TIPOS_PERGUNTA.get(q.tipo, q.tipo),
                                 "Obrigatória": "sim" if q.obrigatoria else "não", "Opções": ", ".join(q.lista_opcoes) or "—",
                                 "Ordem": str(q.ordem or 0), "Ajuda": q.ajuda or "—"} for q in f.perguntas if q.id}}


def _diff_form(a, b):
    """Lista legível do que mudou entre dois retratos do formulário."""
    out = [f"{k}: “{a[k]}” → “{b[k]}”" for k in ("Nome", "Descrição", "Cliente", "Categoria", "Tipo", "Situação") if a[k] != b[k]]
    pa, pb = a["perguntas"], b["perguntas"]
    out += [f"Pergunta incluída: “{pb[i]['rotulo']}”" for i in pb if i not in pa]
    out += [f"Pergunta removida: “{pa[i]['rotulo']}”" for i in pa if i not in pb]
    for i in pb:
        if i in pa:
            if pa[i]["rotulo"] != pb[i]["rotulo"]:
                out.append(f"Pergunta renomeada: “{pa[i]['rotulo']}” → “{pb[i]['rotulo']}”")
            for k in ("Seção", "Tipo", "Obrigatória", "Opções", "Ordem", "Ajuda"):
                if pa[i][k] != pb[i][k]:
                    out.append(f"“{pb[i]['rotulo']}” · {k}: {pa[i][k]} → {pb[i][k]}")
    return out


# ---- formulários por cliente: catálogo, auditoria de envios e pré-visualização
@app.get("/admin/formularios", response_class=HTMLResponse)
def admin_formularios(request: Request, empresa_id: int = -1, u: Usuario = Depends(exige_direito("formularios", "ler")), db: Session = Depends(get_db)):
    forms = db.query(Formulario).filter(NAO_VERIF).order_by(Formulario.nome).all()
    total_envios = dict(db.query(FormularioEnvio.formulario_id, func.count(FormularioEnvio.id)).group_by(FormularioEnvio.formulario_id).all())
    clientes = {}
    for f in forms:
        clientes.setdefault(f.empresa_id or 0, {"empresa": f.empresa, "forms": [], "envios": 0})
        clientes[f.empresa_id or 0]["forms"].append(f)
        clientes[f.empresa_id or 0]["envios"] += total_envios.get(f.id, 0)
    menu = sorted(clientes.items(), key=lambda kv: (kv[0] != 0 and 1, kv[1]["empresa"].nome if kv[1]["empresa"] else ""))
    if empresa_id == -1:
        ent = entidade(request, u)
        empresa_id = ent if ent in clientes else (menu[0][0] if menu else 0)
    sel = clientes.get(empresa_id)
    ctx = {"menu": menu, "empresa_id": empresa_id, "sel": sel, "total_envios": total_envios, "nomes_form": {f.id: f.nome for f in forms}}
    if sel:
        ids = [f.id for f in sel["forms"]]
        envios = db.query(FormularioEnvio).filter(FormularioEnvio.formulario_id.in_(ids or [0])).order_by(FormularioEnvio.em.desc()).all()
        hoje = (datetime.utcnow() - FUSO).date()
        meses = []
        for i in range(11, -1, -1):
            y, m = hoje.year, hoje.month - i
            while m <= 0: y, m = y - 1, m + 12
            meses.append((y, m))
        por_mes = {k: {"admissional": 0, "demissional": 0, "outro": 0} for k in meses}
        k = {"admissional": 0, "demissional": 0, "outro": 0, "adm_mes": 0, "dem_mes": 0, "adm_30": 0, "dem_30": 0}
        limite30 = datetime.utcnow() - timedelta(days=30)
        for e in envios:
            fin = e.formulario.finalidade; loc = (e.em - FUSO).date()
            k[fin] += 1
            if (loc.year, loc.month) in por_mes: por_mes[(loc.year, loc.month)][fin] += 1
            if (loc.year, loc.month) == (hoje.year, hoje.month): k["adm_mes" if fin == "admissional" else "dem_mes" if fin == "demissional" else "outro"] += fin != "outro"
            if e.em >= limite30 and fin != "outro": k["adm_30" if fin == "admissional" else "dem_30"] += 1
        ultimo = {}
        for e in envios: ultimo.setdefault(e.formulario_id, e.em)
        na_central = {c for (c,) in db.query(Chamado.id).filter(Chamado.id.in_([e.chamado_num for e in envios[:200] if e.chamado_num] or [0]))}
        ctx.update(envios=envios[:200], k=k, por_mes=[(f"{m:02d}/{str(y)[2:]}", por_mes[(y, m)]) for y, m in meses],
                   maximo=max([v["admissional"] + v["demissional"] + v["outro"] for v in por_mes.values()] + [1]), ultimo=ultimo, na_central=na_central,
                   historico=db.query(FormularioHistorico).filter(FormularioHistorico.formulario_id.in_(ids or [0]))
                               .order_by(FormularioHistorico.em.desc()).limit(30).all())
    return render(request, "formularios_admin.html", u, db, **ctx)


class _ClientePrevia:
    """Usuário de mentira para a pré-visualização: a tela sai exatamente como o cliente vê."""
    interno = False; id = 0; foto = None; ve_empresa_toda = False; relatorio_escopo = None; prefs = {}; perfis = []

    def __init__(self, empresa):
        self.empresa, self.empresa_id = empresa, empresa.id if empresa else None
        self.nome, self.iniciais = "Cliente (pré-visualização)", "CL"


@app.get("/admin/formularios/{fid}/previa", response_class=HTMLResponse)
def admin_formulario_previa(request: Request, fid: int, u: Usuario = Depends(exige_direito("formularios", "ler")), db: Session = Depends(get_db)):
    f = db.get(Formulario, fid)
    if not f:
        raise HTTPException(404, "Formulário não encontrado")
    return tpl.TemplateResponse(request, "formulario.html", {"u": _ClientePrevia(f.empresa), "f": f, "previa": True, "cont": {}, "prefs": {},
                                                            "agora": datetime.utcnow(), "APP_VERSAO": S.APP_VERSAO})


@app.get("/.well-known/matrix/client")
def wellknown():
    return JSONResponse({"m.homeserver": {"base_url": os.environ.get("MATRIX_URL", S.APP_URL)}}, headers={"Access-Control-Allow-Origin": "*"})


@app.get("/saude")
def saude(db: Session = Depends(get_db)):
    return {"ok": True, "chamados": db.query(Chamado).count(), "maquinas": db.query(Maquina).count(), "hora": datetime.utcnow().isoformat()}


# ---------------- Conversas do WhatsApp (atendimento_wa.py) ----------------
from fastapi import BackgroundTasks


@app.post("/webhook/whatsapp")
async def webhook_whatsapp(request: Request, tarefas: BackgroundTasks, token: str = ""):
    if AW.WEBHOOK_TOKEN and not secrets.compare_digest(token or request.headers.get("x-webhook-token", ""), AW.WEBHOOK_TOKEN):
        return JSONResponse({"erro": "token inválido"}, status_code=401)
    try:
        corpo = await request.json()
    except Exception:
        return JSONResponse({"erro": "json inválido"}, status_code=400)
    tarefas.add_task(AW.processar_webhook, corpo)   # responde já; processa depois
    return {"ok": True}


def _conv(db, cid: int) -> "AW.ConversaWa":
    c = db.get(AW.ConversaWa, cid)
    if not c:
        raise HTTPException(404, "Conversa não encontrada.")
    return c


@app.get("/conversas", response_class=HTMLResponse)
def conversas_tela(request: Request, u: Usuario = Depends(exige_direito("conversas", "ler")), db: Session = Depends(get_db)):
    return render(request, "conversas.html", u, db, wa_conf=AW.conf(db), pode_conf=u.pode("notificacoes.atualizar"),
                  pode_responder=u.pode("conversas.atualizar"), pode_apagar=u.pode("conversas.excluir"))


@app.get("/api/conversas")
def conversas_lista(u: Usuario = Depends(exige_direito("conversas", "ler")), db: Session = Depends(get_db)):
    lista = db.query(AW.ConversaWa).order_by(func.coalesce(AW.ConversaWa.ultima_em, AW.ConversaWa.criado_em).desc()).limit(500).all()
    return {"conversas": [AW.resumo(c) for c in lista], "estado": WA.estado(), "bot_ativo": AW.conf(db)["bot_ativo"]}


@app.post("/api/conversas")
async def conversas_nova(request: Request, u: Usuario = Depends(exige_direito("conversas", "atualizar")), db: Session = Depends(get_db)):
    d = await request.json()
    tel = AW.para_e164(d.get("telefone"))
    if not tel or len(tel) < 12:
        raise HTTPException(400, "Informe um telefone válido, com DDD.")
    c = AW.conversa_por_telefone(db, tel, (d.get("nome") or "").strip()[:120] or None)
    if c.estado != "humano": AW.mudar_estado(c, "humano", u.id)
    db.commit()
    return AW.completa(db, c)


@app.get("/api/conversas/contatos")
def conversas_contatos(q: str = "", u: Usuario = Depends(exige_direito("conversas", "atualizar")), db: Session = Depends(get_db)):
    """Nova conversa: contatos que já temos (usuários com celular no cadastro e conversas anteriores)."""
    import unicodedata
    def norm(t): return unicodedata.normalize("NFD", str(t or "")).encode("ascii", "ignore").decode().lower()
    termo, dig = norm(q).strip(), re.sub(r"\D", "", q or "")
    convs = {c.telefone_e164: c for c in db.query(AW.ConversaWa).all()}
    vistos, out = set(), []
    for us in db.query(Usuario).filter(Usuario.ativo == True, Usuario.telefone != None, Usuario.telefone != "").order_by(Usuario.nome).all():
        for pedaco in re.split(r"[/;,]| e ", us.telefone or ""):
            e164 = AW.para_e164(pedaco)
            if not e164 or len(e164) < 12 or e164 in vistos:
                continue
            vistos.add(e164)
            c = convs.get(e164)
            out.append({"nome": us.nome, "empresa": us.empresa.nome if us.empresa else ("Equipe OneWay IT" if us.interno else None),
                        "telefone": AW.formatar_tel(e164), "e164": e164, "conversa_id": c.id if c else None, "usuario_id": us.id})
    for e164, c in convs.items():
        if e164 not in vistos and not e164.endswith("@lid"):
            out.append({"nome": AW.nome_conversa(c), "empresa": None, "telefone": AW.formatar_tel(e164), "e164": e164, "conversa_id": c.id, "usuario_id": None})
    if termo or dig:
        out = [x for x in out if (termo and (termo in norm(x["nome"]) or termo in norm(x["empresa"]))) or (len(dig) >= 3 and dig in x["e164"])]
    out.sort(key=lambda x: norm(x["nome"]))
    return {"contatos": out[:60], "total": len(out)}


@app.get("/api/conversas/novas")
def conversas_novas(desde: int = 0, u: Usuario = Depends(exige_direito("conversas", "ler")), db: Session = Depends(get_db)):
    """Mensagens novas dos clientes (para a notificação no canto da tela). Sem `desde`, só devolve o último id."""
    M = AW.MensagemWa
    ultimo = db.query(func.max(M.id)).filter(M.direcao == "in", M.autor == "cliente").scalar() or 0
    if not desde:
        return {"ultimo": ultimo, "novas": [], "pendentes": wa_pendentes(db)}
    novas = (db.query(M).filter(M.id > desde, M.direcao == "in", M.autor == "cliente").order_by(M.id.desc()).limit(10).all())
    out = []
    for m in reversed(novas):
        c = db.get(AW.ConversaWa, m.conversa_id)
        if not c:
            continue
        rot = {"image": "📷 Foto", "audio": "🎤 Áudio", "video": "🎬 Vídeo", "file": "📄 Documento", "sticker": "🏷️ Figurinha"}.get(m.tipo)
        texto = (rot + (" · " + m.texto if m.texto and not m.texto.startswith("[") else "")) if rot else (m.texto or "")
        out.append({"id": m.id, "conversa_id": c.id, "nome": AW.nome_conversa(c), "texto": texto[:180], "estado": c.estado,
                    "empresa": c.usuario.empresa.nome if c.usuario and c.usuario.empresa else None})
    return {"ultimo": ultimo, "novas": out, "pendentes": wa_pendentes(db)}


@app.get("/api/conversas/{cid}")
def conversas_ver(cid: int, u: Usuario = Depends(exige_direito("conversas", "ler")), db: Session = Depends(get_db)):
    c = _conv(db, cid)
    if c.nao_lidas: c.nao_lidas = 0; db.commit()
    return AW.completa(db, c)


@app.post("/api/conversas/{cid}/mensagens")
async def conversas_responder(cid: int, request: Request, u: Usuario = Depends(exige_direito("conversas", "atualizar")), db: Session = Depends(get_db)):
    c = _conv(db, cid)
    texto = str((await request.json()).get("texto") or "").strip()
    if not texto:
        raise HTTPException(400, "Mensagem vazia.")
    if c.estado != "humano": AW.mudar_estado(c, "humano", u.id)
    envio = AW.enviar_cliente(db, c, texto, "equipe", u.id, nome=u.nome)
    db.commit()
    return {"ok": True, "entregue": envio["ok"], "aviso": None if envio["ok"] else envio.get("erro"), "conversa": AW.completa(db, c)}


@app.post("/api/conversas/{cid}/midia")
async def conversas_midia(cid: int, request: Request, u: Usuario = Depends(exige_direito("conversas", "atualizar")), db: Session = Depends(get_db)):
    """Anexo da equipe (foto, documento, vídeo ou áudio gravado no navegador): corpo = arquivo cru."""
    from urllib.parse import unquote
    c = _conv(db, cid)
    dados = await request.body()
    try:
        md = AW.salvar_midia(dados, request.headers.get("content-type", ""), unquote(request.headers.get("x-arquivo-nome", "")) or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    legenda = "" if md["tipo"] == "audio" else unquote(request.headers.get("x-legenda", "")).strip()[:1024]
    if c.estado != "humano": AW.mudar_estado(c, "humano", u.id)
    import base64 as _b
    envio = AW.enviar_midia(c.telefone_e164, md["tipo"], md["midia_mime"], md["midia_nome"], _b.b64encode(dados).decode(),
                           legenda if md["tipo"] == "audio" else AW.com_assinatura(u.nome, legenda))   # áudio não leva legenda no WhatsApp
    AW.registrar(db, c, "out", "equipe", legenda, tipo=md["tipo"], wa_id=envio.get("wa_id"), status="enviado" if envio["ok"] else "falha",
                 autor_id=u.id, midia=md)
    db.commit()
    return {"ok": True, "entregue": envio["ok"], "aviso": None if envio["ok"] else envio.get("erro"), "conversa": AW.completa(db, c)}


@app.post("/api/conversas/{cid}/assumir")
def conversas_assumir(cid: int, u: Usuario = Depends(exige_direito("conversas", "atualizar")), db: Session = Depends(get_db)):
    c = _conv(db, cid); AW.mudar_estado(c, "humano", u.id)
    AW.registrar(db, c, "out", "sistema", f"{u.nome} assumiu a conversa", "system"); db.commit()
    return AW.completa(db, c)


@app.post("/api/conversas/{cid}/devolver")
def conversas_devolver(cid: int, u: Usuario = Depends(exige_direito("conversas", "atualizar")), db: Session = Depends(get_db)):
    c = _conv(db, cid); AW.mudar_estado(c, "bot"); AW.gravar_bot(c, {})
    AW.registrar(db, c, "out", "sistema", "Atendimento devolvido à Lia", "system"); db.commit()
    return AW.completa(db, c)


@app.put("/api/conversas/{cid}/nome")
async def conversas_renomear(cid: int, request: Request, u: Usuario = Depends(exige_direito("conversas", "atualizar")), db: Session = Depends(get_db)):
    c = _conv(db, cid)
    nome = re.sub(r"\s+", " ", str((await request.json()).get("nome") or "")).strip()[:120]
    if not nome:
        raise HTTPException(400, "Informe o nome.")
    c.nome_exibicao = nome; db.commit()
    return AW.completa(db, c)


@app.put("/api/conversas/{cid}/usuario")
async def conversas_vincular(cid: int, request: Request, u: Usuario = Depends(exige_direito("conversas", "atualizar")), db: Session = Depends(get_db)):
    """Liga a conversa a um usuário (contato do cliente) pelo e-mail; vazio desliga."""
    c = _conv(db, cid)
    email = str((await request.json()).get("email") or "").strip().lower()
    if not email:
        c.usuario_id = None
    else:
        alvo = db.query(Usuario).filter(Usuario.email == email, Usuario.excluido_em == None).first()
        if not alvo:
            raise HTTPException(404, f"Não há usuário com o e-mail {email}.")
        c.usuario_id, c.nome_exibicao = alvo.id, alvo.nome
        if not alvo.telefone: alvo.telefone = AW.formatar_tel(c.telefone_e164)
    db.commit()
    return AW.completa(db, c)


@app.post("/api/conversas/{cid}/chamado")
async def conversas_abrir_chamado(cid: int, request: Request, u: Usuario = Depends(exige_direito("conversas", "atualizar")), db: Session = Depends(get_db)):
    """A equipe abre um chamado a partir da conversa (solicitante = contato ligado à conversa)."""
    c = _conv(db, cid)
    if not c.usuario:
        raise HTTPException(400, "Ligue a conversa a um usuário (contato do cliente) antes de abrir o chamado.")
    d = await request.json()
    texto = str(d.get("descricao") or "").strip() or "\n".join(m.texto for m in db.query(AW.MensagemWa).filter(
        AW.MensagemWa.conversa_id == c.id, AW.MensagemWa.direcao == "in").order_by(AW.MensagemWa.id.desc()).limit(5)[::-1] if m.texto)
    ch = AW._abrir_chamado(db, c, c.usuario, texto or "Solicitação pelo WhatsApp")
    if (d.get("titulo") or "").strip(): ch.titulo = d["titulo"].strip()[:200]
    AW.registrar(db, c, "out", "sistema", f"{u.nome} abriu o chamado #{ch.id}", "system")
    st = AW.ler_bot(c); st.update(ultimo_chamado=ch.id, ultimo_chamado_em=__import__("time").time()); AW.gravar_bot(c, st)
    db.commit()
    return {"chamado": ch.id, "conversa": AW.completa(db, c)}


@app.delete("/api/conversas/{cid}")
def conversas_apagar(cid: int, u: Usuario = Depends(exige_direito("conversas", "excluir")), db: Session = Depends(get_db)):
    c = _conv(db, cid)
    S.auditar("alteracao", "apagou", f"conversa do WhatsApp {AW.nome_conversa(c)} · {AW.formatar_tel(c.telefone_e164)}", usuario_id=u.id)
    AW.apagar_conversa(db, c); db.commit()
    return {"ok": True}


@app.get("/api/conversas/{cid}/foto")
def conversas_foto(cid: int, u: Usuario = Depends(exige_direito("conversas", "ler")), db: Session = Depends(get_db)):
    arq = AW.foto_perfil(_conv(db, cid).telefone_e164)
    if not arq:
        return Response(status_code=404, headers={"Cache-Control": "private, max-age=3600"})
    return FileResponse(arq, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600", "Content-Security-Policy": "default-src 'none'; sandbox"})


@app.get("/api/conversas/midia/{mid}")
def conversas_arquivo(mid: int, u: Usuario = Depends(exige_direito("conversas", "ler")), db: Session = Depends(get_db)):
    from urllib.parse import quote
    m = db.get(AW.MensagemWa, mid)
    arq = AW.caminho_midia(m.midia_arquivo) if m else None
    if not arq:
        raise HTTPException(404, "Anexo não encontrado.")
    inline = m.tipo in ("image", "audio", "video", "sticker")
    nome = m.midia_nome or f"anexo-{m.id}{arq.suffix}"
    ascii_ = re.sub(r'[^ -~]|"', "_", nome)
    disp = ("inline" if inline else "attachment") + f'; filename="{ascii_}"; filename*=UTF-8\'\'{quote(nome)}'
    return FileResponse(arq, media_type=m.midia_mime or "application/octet-stream", headers={
        "Content-Security-Policy": "default-src 'none'; sandbox", "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": disp})


@app.get("/api/conversas-config")
def conversas_conf(u: Usuario = Depends(exige_direito("conversas", "ler")), db: Session = Depends(get_db)):
    return {**AW.conf(db), "expediente": S.texto_expediente(), "ia": bool(AW.IA_KEY)}


@app.put("/api/conversas-config")
async def conversas_conf_salvar(request: Request, u: Usuario = Depends(exige_direito("notificacoes", "atualizar")), db: Session = Depends(get_db)):
    d = await request.json(); c = AW.conf(db)
    for k in AW.PADRAO:
        if k in d:
            c[k] = bool(d[k]) if k == "bot_ativo" else (str(d[k]).strip()[:1500] or AW.PADRAO[k])
    AW.salvar_conf(c, db)
    return AW.conf(db)


@app.post("/api/conversas-config/instancia")
def conversas_instancia(u: Usuario = Depends(exige_direito("notificacoes", "atualizar"))):
    try:
        return {"ok": True, "resultado": AW.garantir_instancia()}
    except Exception as e:
        return {"ok": False, "resultado": str(e)[:300]}


@app.middleware("http")
async def renovar_sessao_fixa(request: Request, call_next):
    """Sessão fixa (Usuários: sessao_fixa, ex.: owms na TV): renova o cookie a cada acesso, para nunca vencer no navegador."""
    resp = await call_next(request)
    ck = request.cookies.get("sessao", "")
    if ck and S.sessao(ck)[1] and "sessao=" not in resp.headers.get("set-cookie", ""):
        resp.set_cookie("sessao", ck, httponly=True, samesite="lax", max_age=S.SESSAO_FIXA_SEG, secure=S.APP_URL.startswith("https"))
    return resp


@app.exception_handler(HTTPException)
async def trata_http(request: Request, exc: HTTPException):
    if exc.status_code == 303:
        return RedirectResponse(exc.headers["Location"], status_code=303)
    if "application/json" in request.headers.get("content-type", ""):   # fetch das telas (ex.: Dashboards): a mensagem, não a página
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    return tpl.TemplateResponse(request, "erro.html", {"u": None, "codigo": exc.status_code, "detalhe": exc.detail, "cont": {}}, status_code=exc.status_code)


# ---------------- API REST (/api/v1) e Configuração › API e integrações ----------------
import api_externa  # noqa: E402,F401  (registra as rotas; precisa vir depois de tudo acima)
