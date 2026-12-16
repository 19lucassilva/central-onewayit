import base64, hashlib, hmac, json, logging, os, re, smtplib, threading, time, uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from email import policy as email_policy
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from html import escape, unescape
from urllib.parse import quote, unquote

import bcrypt, httpx
from sqlalchemy import event, func
from itsdangerous import BadSignature, URLSafeTimedSerializer

from models import (nome_exibicao, nome_pessoa, STATUS_PADRAO, STATUS_OPCIONAIS, Tarefa, DOMINIOS_EQUIPE, Config, Grupo, Participante, Regra, MATRIZ_PRIORIDADE, PRIORIDADE_LABEL, SLA_PRIORIDADE, STATUS_LABEL, Categoria, Chamado, Empresa, Evento,
                    Licenca, Mensagem, Perfil, Recorrencia, SessionLocal, Status, Usuario)

log = logging.getLogger("central")
APP_NOME = os.environ.get("APP_NOME", "Central de Atendimento")
# versão mostrada em Sobre (ajuda do topo): sai sozinha das NOVIDADES, uma versão por dia com update.
# Cada dia com novidade sobe o último número: 02/10/2026 = 1.0.1, o dia seguinte com update = 1.0.2…
NOVIDADES = [   # mais nova primeiro; toda melhoria entra aqui com a data do dia (aparece em Sobre)
    ("15/12/2026", "Central de Atendimento da OneWay IT: chamados com SLA, catálogo de serviços, tarefas e horas, recorrências, inventário, acesso remoto, licenças, relatórios, painel da TV, e-mails automáticos e avisos no WhatsApp."),
]


def _versoes() -> dict:
    """{data: versão} a partir das datas das NOVIDADES."""
    chave = lambda d: tuple(reversed(d.split("/")))
    datas = sorted({d for d, _ in NOVIDADES}, key=chave)
    return {d: f"1.0.{i}" for i, d in enumerate(datas, 1)}


VERSOES = _versoes()
APP_VERSAO_DATA = max(VERSOES, key=lambda d: tuple(reversed(d.split("/"))))
APP_VERSAO = VERSOES[APP_VERSAO_DATA]
try:   # quando a Central foi atualizada pela última vez (o código entra na imagem a cada update)
    APP_ATUALIZADA = (datetime.utcfromtimestamp(max(os.path.getmtime(os.path.join(os.path.dirname(__file__), f))
                                                    for f in os.listdir(os.path.dirname(__file__)) if f.endswith(".py")))
                      - timedelta(hours=3)).strftime("%d/%m/%Y às %H:%M")
except OSError:
    APP_ATUALIZADA = APP_VERSAO_DATA
APP_URL = os.environ.get("APP_URL", "http://localhost:8070").rstrip("/")
MODO_COPIA = os.environ.get("MODO_COPIA", "0") == "1"   # cópia interna: sem rotinas agendadas, sem e-mail e sem WhatsApp
SECRET = os.environ.get("SECRET_KEY", "dev-secret")
serializer = URLSafeTimedSerializer(SECRET)
_envio = ThreadPoolExecutor(max_workers=2, thread_name_prefix="smtp")

# ---------------- configurações editáveis (tabela config) ----------------
PADROES = {
    "sla": {k: list(v) for k, v in SLA_PRIORIDADE.items()},
    "expediente": {"inicio": "08:00", "fim": "18:00", "dias": [0, 1, 2, 3, 4]},   # padrão dos clientes, SLA em horas úteis (0 = segunda)
    "matriz": MATRIZ_PRIORIDADE,
    "email_envio": {"modo": "desligado", "provedor": "microsoft", "api_key": "", "remetente": "suporte@onewayit.com.br",   # sai pela conta do SAC (Graph)
                    "nome": "OneWay IT · Atendimento", "responder_para": "suporte@onewayit.com.br",
                    "eventos": {"abertura": True, "status": True, "acompanhamento": True, "tarefa": True, "solucao": True,
                                "documento": True, "atribuicao": True, "licencas": True}},
    "email_layout": {"cor": "#0076ce", "cor_texto": "#12212c", "fundo": "#f2f5f8", "titulo_topo": "Central de Atendimento",
                     "rodape": "<b>OneWay IT</b> · Tecnologia que impulsiona seu negócio · onewayit.com.br",
                     "assinatura": "", "texto_botao": "Abrir chamado", "mostrar_resumo": True, "prefixo_assunto": ""},
    "email_entrada": {"ativo": False, "modo": "oauth", "tenant": "", "client_id": "", "client_secret": "", "caixa": "suporte@onewayit.com.br",
                      "refresh_token": "", "conta": "", "ultimo_erro": "", "ultima_leitura": "",
                      "bloquear_respostas": True,
                      "msg_sem_cadastro": "No momento não foi possível encontrar o seu cadastro na nossa Central de Atendimento, por isso sua mensagem não foi registrada como chamado.\n\nPor favor, entre em contato com a OneWay IT pelo WhatsApp (31) 9653-5199 para concluirmos o seu cadastro e darmos andamento ao atendimento.",
                      "respostas_acompanhamento": False,
                      "msg_resposta_chamado": "Recebemos a sua mensagem sobre o chamado #{numero}, que já está registrado na nossa Central de Atendimento. Como os e-mails dos chamados são avisos automáticos, a sua mensagem não foi incluída no chamado.\n\nPara mais informações sobre o andamento do chamado #{numero}, fale diretamente com a OneWay IT pelo WhatsApp (31) 9653-5199.",
                      "msg_resposta": "Esta caixa não recebe respostas. Os e-mails dos chamados são avisos automáticos e não precisam ser respondidos, por isso a sua mensagem não foi registrada.\n\nPara abrir um novo chamado, envie um e-mail novo com um assunto que descreva o problema. Para acompanhar ou interagir com um chamado já aberto, acesse a Central de Atendimento pelo botão do aviso que você recebeu.\n\nDúvidas: WhatsApp (31) 9653-5199."},
    "automaticas": {"recorrencias": {"ativo": True, "hora": 7}, "fechar": {"ativo": True, "horas": 24},
                    "pendentes": {"ativo": True, "dias": 7, "desde": "2026-11-01T03:00:00"},   # Pendente sem retorno: finaliza após N dias (conta da virada)
                    "licencas": {"ativo": True, "hora": 8}, "ocs": {"ativo": True, "minutos": 60}, "caixa": {"ativo": True, "minutos": 1}},
    "status": {"auto_planejado": True, "itens": {}},   # itens: {chave: {nome, cor, descricao, ativo}}
    "rustdesk": {"host": "", "relay": "", "api": "", "chave": "", "senha": "", "msi_url": "https://github.com/rustdesk/rustdesk/releases/download/1.4.2/rustdesk-1.4.2-x86_64.msi"},
}


def cfg(chave: str, db=None) -> dict:
    sess = db or SessionLocal()
    try:
        c = sess.get(Config, chave)
        val = json.loads(c.valor) if c and c.valor else {}
    finally:
        if db is None: sess.close()
    pad = PADROES.get(chave, {})
    if isinstance(pad, dict):
        out = {**pad, **val}
        for k, v in pad.items():   # um nível de mescla para dicionários internos (eventos, ações)
            if isinstance(v, dict) and isinstance(val.get(k), dict):
                out[k] = {**v, **val[k]}
        return out
    return val or pad


def salvar_cfg(chave: str, valor: dict, db=None):
    sess = db or SessionLocal()
    try:
        c = sess.get(Config, chave) or Config(chave=chave)
        c.valor = json.dumps(valor, ensure_ascii=False)
        sess.add(c); sess.commit()
    finally:
        if db is None: sess.close()
    if chave == "email_entrada" and "tok" in _graph_cache and valor.get("refresh_token") != _graph_cache.get("rt"):
        _graph_cache.clear()   # conta conectada, trocada ou desconectada: pede token novo


# ---------------- senhas e sessão ----------------
def hash_senha(s: str) -> str:
    return bcrypt.hashpw(s.encode(), bcrypt.gensalt()).decode()

def confere_senha(s: str, h: str) -> bool:
    try:
        return bcrypt.checkpw(s.encode(), h.encode())
    except Exception:
        return False

SESSAO_SEG = 8 * 3600
SESSAO_FIXA_SEG = 400 * 86400   # sessão fixa (ex.: owms na TV): o limite dos navegadores; o cookie é renovado a cada acesso


def token_sessao(uid: int, fixa: bool = False) -> str:
    return serializer.dumps({"uid": uid, "fixa": 1} if fixa else {"uid": uid})


def sessao(t: str):
    """(uid, fixa, criada_em) do cookie; a comum vale 8 h, a fixa não vence (vale só se o usuário tiver sessao_fixa)."""
    try:
        d, ts = serializer.loads(t, return_timestamp=True)
    except Exception:
        return None, False, None
    fixa = bool(d.get("fixa"))
    if not fixa and (datetime.now(ts.tzinfo) - ts).total_seconds() > SESSAO_SEG:
        return None, False, None
    return d.get("uid"), fixa, ts.replace(tzinfo=None)


def uid_do_token(t: str):
    return sessao(t)[0]

def login_em(t: str):
    """Hora em que a sessão foi criada (o token é assinado no login); None se inválido."""
    return sessao(t)[2]

CONVITE_DIAS = 7   # link "Definir senha" do e-mail de boas-vindas; o do "Esqueci minha senha" vale 30 min


def token_reset(uid: int, convite: bool = False) -> str:
    return serializer.dumps({"reset": uid, "convite": 1} if convite else {"reset": uid})

def uid_do_reset(t: str):
    try:
        d, quando = serializer.loads(t, max_age=CONVITE_DIAS * 86400, return_timestamp=True)
    except Exception:
        return None
    if not d.get("convite") and (datetime.now(quando.tzinfo) - quando).total_seconds() > 1800:
        return None
    return d["reset"]


def email_boas_vindas(u: Usuario) -> str:
    """E-mail padrão de cadastro (tela de Usuários e cadastro automático pela caixa do SAC): usuário e botão Definir senha."""
    return enviar_email(u.email, "Seu acesso à Central de Atendimento OneWay IT", "Seu acesso foi criado",
                        f"Olá, {escape(u.nome_pessoa)}. A OneWay IT criou seu acesso à Central de Atendimento. Seu usuário é <b>{escape(u.login or u.email)}</b> "
                        f"(ou o seu e-mail). Defina sua senha pelo botão abaixo (o link vale {CONVITE_DIAS} dias; depois use \"Esqueci minha senha\").<br><br>"
                        f"<a href='{APP_URL}/senha/{token_reset(u.id, convite=True)}' style='display:inline-block;background:#0076ce;color:#fff;padding:11px 20px;"
                        f"border-radius:8px;text-decoration:none;font-weight:700'>Definir senha</a>")


# ---------------- senha temporária (Esqueci minha senha) ----------------
# Fica nas preferências do usuário (sem coluna nova): hash, validade e hora do pedido.
# A senha antiga continua valendo até a troca, então pedir pelo e-mail de outra pessoa não a tranca fora.
SENHA_TEMP_HORAS = 24
SENHA_TEMP_INTERVALO = 5 * 60          # segundos entre dois pedidos para o mesmo usuário
_ALFABETO_TEMP = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"   # sem 0/O, 1/l/I


def _prefs_brutas(u: Usuario) -> dict:
    try: v = json.loads(u.preferencias or "{}")
    except ValueError: v = {}
    return v if isinstance(v, dict) else {}


def _gravar_prefs(u: Usuario, v: dict):
    u.preferencias = json.dumps(v, ensure_ascii=False)


def mascarar_email(e: str) -> str:
    """ana.carvalho@grupoexe.com.br -> an***@grupoexe.com.br (mostra para onde foi sem expor o endereço inteiro)."""
    nome, _, dom = (e or "").partition("@")
    return f"{nome[:2]}***@{dom}" if dom else ""


def gerar_senha_temporaria(u: Usuario) -> str | None:
    """Cria a senha temporária (vale SENHA_TEMP_HORAS). None se houve pedido há menos de 5 minutos."""
    import secrets
    v, agora = _prefs_brutas(u), datetime.utcnow()
    try:
        if v.get("senha_temp_em") and (agora - datetime.fromisoformat(v["senha_temp_em"])).total_seconds() < SENHA_TEMP_INTERVALO:
            return None
    except ValueError:
        pass
    senha = "".join(secrets.choice(_ALFABETO_TEMP) for _ in range(10))
    v.update(senha_temp_hash=hash_senha(senha), senha_temp_em=agora.isoformat(timespec="seconds"),
             senha_temp_ate=(agora + timedelta(hours=SENHA_TEMP_HORAS)).isoformat(timespec="seconds"))
    _gravar_prefs(u, v)
    return senha


def confere_senha_temporaria(u: Usuario, senha: str) -> bool:
    v = _prefs_brutas(u)
    try:
        if not v.get("senha_temp_hash") or datetime.utcnow() > datetime.fromisoformat(v.get("senha_temp_ate", "")):
            return False
    except ValueError:
        return False
    return confere_senha(senha, v["senha_temp_hash"])


def precisa_trocar_senha(u: Usuario) -> bool:
    return bool(_prefs_brutas(u).get("trocar_senha"))


def empresas_atendidas(db, u: Usuario) -> set[int]:
    """Clientes que a pessoa atende: os das regras de atribuição que mandam para um grupo dela (ou direto para ela).
    Sem nenhuma regra, os clientes em que lançou tarefa nos últimos 6 meses. Vale para a Visão geral e o Relatório do Assistente."""
    from sqlalchemy import or_
    from models import GrupoMembro
    grupos = [g for (g,) in db.query(GrupoMembro.grupo_id).filter(GrupoMembro.usuario_id == u.id)]
    ids = {e for (e,) in db.query(Regra.cond_empresa_id).filter(Regra.ativo == True, Regra.cond_empresa_id != None,
                                                                 or_(Regra.acao_grupo_id.in_(grupos or [0]), Regra.acao_tecnico_id == u.id))}
    if not ids:
        desde = datetime.utcnow() - timedelta(days=183)
        ids = {e for (e,) in db.query(Chamado.empresa_id).join(Tarefa, Tarefa.chamado_id == Chamado.id)
               .filter(Tarefa.tecnico_id == u.id, Tarefa.inicio >= desde).distinct() if e}
    return ids


def senha_propria(u: Usuario) -> bool:
    """A pessoa já definiu a própria senha? Enquanto não, o login sugere a troca (menos para gestores)."""
    return bool(_prefs_brutas(u).get("senha_propria"))


def marcar_senha_propria(u: Usuario, sim: bool):
    v = _prefs_brutas(u)
    if sim: v["senha_propria"] = True
    else: v.pop("senha_propria", None)
    _gravar_prefs(u, v)


def marcar_troca_senha(u: Usuario, exigir: bool):
    """exigir=True: entrou com a temporária e precisa definir a própria. False: senha resolvida, apaga a temporária."""
    v = _prefs_brutas(u)
    if exigir:
        v["trocar_senha"] = True
    else:
        for k in ("trocar_senha", "senha_temp_hash", "senha_temp_ate"):
            v.pop(k, None)
    _gravar_prefs(u, v)


# ---------------- login no padrão da OneWay ----------------
PARTICULAS = {"da", "de", "do", "das", "dos", "e", "di", "du"}


def _partes_nome(nome: str) -> list[str]:
    import unicodedata
    base = nome_pessoa(nome)                               # "Fulano de Tal | OneWay IT" → "Fulano de Tal"
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode().lower()
    return [p for p in re.findall(r"[a-z]+", base) if p not in PARTICULAS]


def sugerir_login(u: Usuario, ocupados: set) -> str:
    """Equipe OneWay IT: ow + inicial do nome + inicial do sobrenome (owcl). Clientes: nome.sobrenome."""
    partes = _partes_nome(u.nome) or [re.sub(r"[^a-z0-9]", "", u.email.split("@")[0].lower())]
    if u.email.lower().endswith(DOMINIOS_EQUIPE) or u.interno:
        base = "ow" + partes[0][0] + (partes[-1][0] if len(partes) > 1 else "")
    else:
        base = partes[0] + ("." + partes[-1] if len(partes) > 1 else "")
    login, n = base, 2
    while login in ocupados:
        login, n = f"{base}{n}", n + 1
    return login


def padronizar_logins(db, sobrescrever=False) -> int:
    """Gera o login de quem não tem (ou de todos, com sobrescrever). Ativos primeiro, para ficarem com o login sem número."""
    usuarios = db.query(Usuario).order_by(Usuario.ativo.desc(), Usuario.id).all()
    ocupados = set() if sobrescrever else {u.login.lower() for u in usuarios if u.login}
    n = 0
    for u in usuarios:
        if u.login and not sobrescrever:
            continue
        novo = sugerir_login(u, ocupados)
        ocupados.add(novo)
        if novo != u.login:
            u.login = novo; n += 1
    return n


# ---------------- prioridade e SLA (ITIL) ----------------
def calcular_prioridade(urgencia: str, impacto: str) -> str:
    return cfg("matriz").get(urgencia or "media", {}).get(impacto or "baixa", "media")


from fechamento import FERIADOS, feriado as _feriado   # feriados: SLA não corre (20/11/2026); exceção por empresa (08/12/2026)


def minutos_do_dia(txt: str, padrao: int) -> int:
    try: h, m = str(txt).split(":"); return max(0, min(24 * 60, int(h) * 60 + int(m)))
    except (ValueError, TypeError): return padrao


def somar_horas_uteis(inicio_utc: datetime, minutos: int, exp: dict | None = None) -> datetime:
    """inicio + minutos contando só o expediente (Configuração › SLAs; padrão seg a sex, 7h às 18h, horário de Brasília).
    Aberto fora do expediente, o prazo começa a correr na abertura do próximo dia útil.
    Feriados nacionais (fechamento.FERIADOS) não contam: o SLA fica parado o dia todo (20/11/2026)."""
    exp = exp or cfg("expediente")
    ini, fim, dias = minutos_do_dia(exp.get("inicio"), 7 * 60), minutos_do_dia(exp.get("fim"), 18 * 60), set(exp.get("dias") or [])
    if not dias or fim <= ini:
        return inicio_utc + timedelta(minutes=minutos)   # expediente mal configurado: horas corridas
    t, resta = inicio_utc - FUSO_BR, float(minutos)
    for _ in range(3700):   # ~10 anos de dias, só por segurança
        dia = t.replace(hour=0, minute=0, second=0, microsecond=0)
        a, b = dia + timedelta(minutes=ini), dia + timedelta(minutes=fim)
        if t.weekday() in dias and not _feriado(t.date(), exp.get("empresa_id")) and t < b:
            t = max(t, a)
            livre = (b - t).total_seconds() / 60
            if resta <= livre:
                return t + timedelta(minutes=resta) + FUSO_BR
            resta -= livre
        t = dia + timedelta(days=1)
    return inicio_utc + timedelta(minutes=minutos)


def minutos_uteis_entre(a_utc: datetime, b_utc: datetime, exp: dict | None = None) -> int:
    """Minutos de expediente entre dois instantes (o inverso de somar_horas_uteis). 0 se b não passa de a."""
    exp = exp or cfg("expediente")
    ini, fim, dias = minutos_do_dia(exp.get("inicio"), 7 * 60), minutos_do_dia(exp.get("fim"), 18 * 60), set(exp.get("dias") or [])
    if b_utc <= a_utc:
        return 0
    if not dias or fim <= ini:
        return int((b_utc - a_utc).total_seconds() // 60)
    t, b, total = a_utc - FUSO_BR, b_utc - FUSO_BR, 0.0
    for _ in range(3700):
        dia = t.replace(hour=0, minute=0, second=0, microsecond=0)
        if t >= b:
            break
        if t.weekday() in dias and not _feriado(t.date(), exp.get("empresa_id")):
            x, y = max(t, dia + timedelta(minutes=ini)), min(b, dia + timedelta(minutes=fim))
            if y > x: total += (y - x).total_seconds() / 60
        t = dia + timedelta(days=1)
    return int(round(total))


def pausar_sla(ch: Chamado, agora: datetime | None = None):
    """Pendente ou Planejado: guarda quantos minutos úteis faltavam em cada prazo; o relógio para até o chamado sair do Pendente."""
    if ch.sla_pausado_em:
        return
    agora, exp = agora or datetime.utcnow(), expediente_empresa(ch.empresa_id)
    ch.sla_resta_resposta = minutos_uteis_entre(agora, ch.sla_resposta_em, exp) if ch.sla_resposta_em and not ch.primeira_resposta_em else None
    ch.sla_resta_solucao = minutos_uteis_entre(agora, ch.sla_solucao_em, exp) if ch.sla_solucao_em else None
    ch.sla_pausado_em = agora


def retomar_sla(ch: Chamado, agora: datetime | None = None):
    """Saiu do Pendente/Planejado: os prazos voltam a correr a partir de agora com o que faltava (já estourado continua estourado)."""
    if not ch.sla_pausado_em:
        return
    agora, exp = agora or datetime.utcnow(), expediente_empresa(ch.empresa_id)
    if ch.sla_resta_resposta is not None and ch.sla_resposta_em and ch.sla_resposta_em > ch.sla_pausado_em:
        ch.sla_resposta_em = somar_horas_uteis(agora, ch.sla_resta_resposta, exp)
    if ch.sla_resta_solucao is not None and ch.sla_solucao_em and ch.sla_solucao_em > ch.sla_pausado_em:
        ch.sla_solucao_em = somar_horas_uteis(agora, ch.sla_resta_solucao, exp)
    ch.sla_pausado_em = ch.sla_resta_resposta = ch.sla_resta_solucao = None


SLA_PARADO = (Status.aguardando_cliente, Status.planejado)   # Pendente e Em atendimento (planejado): o relógio do SLA para


@event.listens_for(Chamado.status, "set")
def _sla_pendente(ch, novo, antigo, _ini):
    """Qualquer mudança de status (tela, e-mail, regra, importação) pausa ou retoma o SLA do Pendente e do Planejado.
    Chamado recém-criado (antigo vazio) não entra: quem cria já calcula o prazo."""
    if not isinstance(antigo, Status) or novo == antigo or ch.tipo == "projeto" or ch.fixo_planejado:
        return
    if novo in SLA_PARADO and antigo not in SLA_PARADO:
        pausar_sla(ch)
    elif antigo in SLA_PARADO and novo not in SLA_PARADO:
        retomar_sla(ch)


DIAS_SEMANA = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
_exp_cache: dict = {}


def expediente_empresa(empresa_id: int | None) -> dict:
    """Expediente que vale para o cliente: o padrão (Configuração › SLAs) com o início/fim próprio da empresa, se houver
    (ex.: um cliente que abre às 7h). Guardado por 60 s para a importação não consultar a cada chamado."""
    agora = datetime.utcnow()
    hit = _exp_cache.get(empresa_id)
    if hit and (agora - hit[0]).total_seconds() < 60:
        return hit[1]
    exp = dict(cfg("expediente"))
    exp["empresa_id"] = empresa_id   # feriado em que a empresa trabalha (fechamento.TRABALHA_NO_FERIADO) não para o SLA
    if empresa_id:
        sess = SessionLocal()
        try:
            e = sess.get(Empresa, empresa_id)
            if e and e.expediente_inicio: exp["inicio"] = e.expediente_inicio
            if e and e.expediente_fim: exp["fim"] = e.expediente_fim
        finally:
            sess.close()
    _exp_cache[empresa_id] = (agora, exp)
    return exp


def limpar_cache_expediente():
    _exp_cache.clear()


def texto_expediente(exp: dict | None = None) -> str:
    """"segunda a sexta, das 7h às 18h" (a partir de Configuração › SLAs › Expediente)."""
    exp = exp or cfg("expediente")
    dias = sorted(exp.get("dias") or [])
    corrido = dias and dias == list(range(dias[0], dias[-1] + 1)) and len(dias) > 2
    d = f"{DIAS_SEMANA[dias[0]]} a {DIAS_SEMANA[dias[-1]]}" if corrido else ", ".join(DIAS_SEMANA[i] for i in dias)
    h = lambda t: t[:2].lstrip("0") + "h" + ("" if t.endswith(":00") else t[3:])
    return f"{d}, das {h(exp['inicio'])} às {h(exp['fim'])}"


def aviso_fora_do_expediente(quando: datetime | None = None, exp: dict | None = None, empresa_id: int | None = None) -> str:
    """Parágrafo para o e-mail de chamado registrado quando a abertura cai fora do expediente do cliente; vazio dentro dele."""
    exp = exp or expediente_empresa(empresa_id)
    quando = quando or datetime.utcnow()
    volta = somar_horas_uteis(quando, 0, exp)   # dentro do expediente devolve o próprio horário
    if volta <= quando:
        return ""
    loc, hoje = volta - FUSO_BR, (quando - FUSO_BR).date()
    dia = "hoje" if loc.date() == hoje else "amanhã" if loc.date() == hoje + timedelta(days=1) else DIAS_SEMANA[loc.weekday()]
    hora = f"{loc.hour}h" + (f"{loc.minute:02d}" if loc.minute else "")
    return (f"<br><br><b>Seu chamado foi registrado fora do nosso horário de atendimento</b> ({texto_expediente(exp)}). "
            f"Ele será atendido assim que as atividades iniciarem: <b>{dia}, {loc:%d/%m}, a partir das {hora}</b>.")


def aplicar_sla(ch: Chamado, cat: Categoria | None = None, exp: dict | None = None, base: datetime | None = None):
    """Prazos a partir da abertura (ou de base), em horas úteis: o da categoria, se ela tiver, senão o da prioridade.
    Projeto e Sempre planejado (diretoria, consultorias) não têm SLA: ficam sem prazos, então não geram aviso,
    não estouram e não entram no % no prazo (Sempre planejado: decidido em 09/11/2026)."""
    if ch.tipo == "projeto" or ch.fixo_planejado:
        ch.sla_resposta_em = ch.sla_solucao_em = ch.sla_pausado_em = ch.sla_resta_resposta = ch.sla_resta_solucao = None
        return
    base = base or ch.aberto_em or datetime.utcnow()
    tabela = cfg("sla")
    resp, sol = tabela.get(ch.prioridade or "media", tabela["media"])
    if cat:
        resp, sol = cat.sla_resposta_min or resp, cat.sla_solucao_min or sol
    exp = exp or expediente_empresa(ch.empresa_id)   # horário do cliente do chamado
    pausado, ch.sla_pausado_em = ch.sla_pausado_em, None
    ch.sla_resposta_em = somar_horas_uteis(base, resp, exp)
    ch.sla_solucao_em = somar_horas_uteis(base, sol, exp)
    if pausado:   # Pendente: prazos novos, mas o relógio continua parado desde a mesma hora
        pausar_sla(ch, pausado)


def sincronizar_pausas(db) -> int:
    """Acerta a pausa do SLA de quem ficou fora do evento de status (chamados criados já Pendentes, importação do GLPI)."""
    n = 0
    for ch in db.query(Chamado).filter(Chamado.status.in_(SLA_PARADO), Chamado.sla_pausado_em == None, Chamado.tipo != "projeto",
                                       Chamado.fixo_planejado.isnot(True)):
        pausar_sla(ch); n += 1
    for ch in db.query(Chamado).filter(Chamado.status.notin_(SLA_PARADO), Chamado.sla_pausado_em != None):
        retomar_sla(ch); n += 1
    db.commit()
    return n


def registrar_evento(db, ch: Chamado, tipo: str, descricao: str, autor: Usuario | None):
    db.add(Evento(chamado_id=ch.id, tipo=tipo, descricao=descricao[:300], autor_id=autor.id if autor else None))


# ---------------- e-mail de saída (modelo branco, identidade OneWay IT) ----------------
COR_BASE = {"laranja": "#0076ce", "marinho": "#0e1a24", "tinta": "#12212c", "apoio": "#4a5b68", "fraca": "#6b7c89",
       "linha": "#e3e9ef", "fundo": "#f2f5f8", "campo": "#f7f9fb"}
COR = COR_BASE   # usado pelas tabelas fora do modelo (alerta de licenças)
COR_STATUS = {"novo": "#6b7c89", "em_atendimento": "#2f6fb5", "planejado": "#6d5bd0", "aguardando_cliente": "#b07d10",
              "resolvido": "#1f8f57", "fechado": "#4a5b68"}
ROTULO_PADRAO = dict(STATUS_LABEL)


def status_itens(db=None) -> dict:
    """Os 6 status (padrão do GLPI) já com o que foi editado em Configuração › Status."""
    salvos = cfg("status", db).get("itens", {})
    return {k: {"nome": ROTULO_PADRAO[k], "ativo": True, **STATUS_PADRAO[k], **salvos.get(k, {}),
                **({"ativo": True} if k not in STATUS_OPCIONAIS else {})} for k in STATUS_PADRAO}


def status_ativo(chave: str) -> bool:
    return status_itens()[chave]["ativo"]


def aplicar_solucoes(db=None):
    """Tipos de solução da tabela valem em toda a Central (dicionário e lista atualizados no lugar). Semeia na 1ª vez."""
    from models import SOLUCAO_ATIVOS, SOLUCAO_PADRAO, SOLUCAO_TIPOS, TipoSolucao
    proprio = db is None
    db = db or SessionLocal()
    try:
        if not db.query(TipoSolucao).count():
            for i, (k, v) in enumerate(SOLUCAO_PADRAO.items(), start=1):
                db.add(TipoSolucao(chave=k, nome=v, ordem=i))
            db.commit()
        tipos = db.query(TipoSolucao).order_by(TipoSolucao.ordem, TipoSolucao.nome).all()
        SOLUCAO_TIPOS.update({t.chave: t.nome for t in tipos})
        for k in [k for k in SOLUCAO_TIPOS if k not in {t.chave for t in tipos}]:
            SOLUCAO_TIPOS.pop(k, None)
        SOLUCAO_ATIVOS[:] = [(t.chave, t.nome, t.texto or "") for t in tipos if t.ativo]
    finally:
        if proprio: db.close()


def aplicar_status(db=None):
    """Nome e cor editados passam a valer em toda a Central (os dicionários são atualizados no lugar)."""
    for k, it in status_itens(db).items():
        STATUS_LABEL[k] = it["nome"]
        COR_STATUS[k] = it["cor"]


def planejar(db, ch: Chamado, autor: Usuario | None = None):
    """GLPI: chamado com tarefa "a fazer" fica Em atendimento (planejado); sem tarefa pendente volta a Em atendimento (atribuído)."""
    if not cfg("status", db).get("auto_planejado", True) or not status_ativo("planejado"):
        return
    db.flush()
    tem = db.query(Tarefa).filter(Tarefa.chamado_id == ch.id, Tarefa.estado == "a_fazer").count() > 0
    if tem and ch.status in (Status.novo, Status.em_atendimento):
        registrar_evento(db, ch, "status", f"{STATUS_LABEL[ch.status.value]} → {STATUS_LABEL['planejado']} (tarefa planejada)", autor)
        ch.status = Status.planejado
    elif not tem and ch.status == Status.planejado and not ch.fixo_planejado:
        registrar_evento(db, ch, "status", f"{STATUS_LABEL['planejado']} → {STATUS_LABEL['em_atendimento']} (sem tarefa a fazer)", autor)
        ch.status = Status.em_atendimento
FONTE = "Poppins,'Segoe UI',Helvetica,Arial,sans-serif"


def texto_html(t: str) -> str:
    """Texto digitado pelo usuário → HTML seguro, mantendo as quebras de linha."""
    return escape(t or "").replace("\n", "<br>")


WHATSAPP_ATENDIMENTO = "https://wa.me/553196535199"   # (31) 9653-5199 (Lia), botão "Falar no WhatsApp" dos e-mails
CONTATO_EMAIL = "sac@onewayit.com.br"   # e-mail de atendimento mostrado no rodapé dos e-mails


def modelo_email(titulo: str, intro_html: str, rotulo: str = "", citacao: dict | None = None, ch: Chamado | None = None,
                 botao: tuple | None = None, nota: str = "", layout: dict | None = None, aviso_whatsapp: bool = True) -> str:
    """Card branco, faixa na cor da marca, ONEWAY — tabelas e estilos inline para o Outlook. Layout editável em Notificações."""
    L = layout or cfg("email_layout")
    COR = {**COR_BASE, "laranja": L.get("cor") or COR_BASE["laranja"], "tinta": L.get("cor_texto") or COR_BASE["tinta"],
           "fundo": L.get("fundo") or COR_BASE["fundo"]}
    cit = ""
    if citacao:
        cit = f"""<tr><td style="padding:6px 32px 4px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{COR['campo']};border-left:3px solid {COR['laranja']};border-radius:6px">
<tr><td style="padding:14px 16px;font:13px/1.6 {FONTE};color:{COR['tinta']}">
<div style="font:600 12px {FONTE};color:{COR['apoio']};margin-bottom:6px">{escape(citacao.get('autor',''))}<span style="color:{COR['fraca']};font-weight:400"> · {escape(citacao.get('quando',''))}</span></div>
{citacao.get('html','')}</td></tr></table></td></tr>"""
    resumo = ""
    if ch is not None and L.get("mostrar_resumo", True):
        cor = COR_STATUS.get(ch.status.value, COR["fraca"])
        linhas = [("Chamado", f"<b>#{ch.id}</b> · {escape(ch.titulo)}"),
                  ("Situação", f"<span style=\"display:inline-block;padding:2px 10px;border-radius:999px;background:{cor}1a;color:{cor};font-weight:600;font-size:12px\">{STATUS_LABEL[ch.status.value]}</span>"),
                  ("Prioridade", PRIORIDADE_LABEL.get(ch.prioridade or "media", "")),
                  ("Categoria", escape(ch.categoria.caminho) if ch.categoria else "A classificar"),
                  ("Técnico", escape(ch.tecnico.nome) if ch.tecnico else "Aguardando atribuição")]
        tds = "".join(f"""<tr><td style="padding:7px 0;width:110px;font:12px {FONTE};color:{COR['fraca']};vertical-align:top;border-bottom:1px solid {COR['linha']}">{k}</td>
<td style="padding:7px 0;font:13px {FONTE};color:{COR['tinta']};border-bottom:1px solid {COR['linha']}">{v}</td></tr>""" for k, v in linhas)
        resumo = f"""<tr><td style="padding:16px 32px 4px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0">{tds}</table></td></tr>"""
    bt = ""
    if botao:
        bt = f"""<tr><td style="padding:20px 32px 6px"><a href="{botao[1]}" style="display:inline-block;background:{COR['laranja']};color:#ffffff;font:700 14px {FONTE};text-decoration:none;padding:12px 22px;border-radius:8px">{escape(botao[0])}</a></td></tr>"""
    nt = f"""<tr><td style="padding:10px 32px 0;font:12px/1.6 {FONTE};color:{COR['fraca']}">{nota}</td></tr>""" if nota else ""
    aviso = ""
    if aviso_whatsapp and cfg("email_entrada").get("bloquear_respostas", True):   # resposta ao aviso não vira acompanhamento (comunicado interno: sem o bloco)
        qual = f"informe o número do chamado <b>#{ch.id}</b>" if ch is not None else "informe o número do chamado"
        aviso = f"""<tr><td style="padding:18px 32px 0"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fff8e6;border:1px solid #f3d58a;border-radius:8px">
<tr><td style="padding:12px 14px;font:12px/1.6 {FONTE};color:#7a5a00"><b>Não responda este e-mail.</b> Esta é uma mensagem automática e as respostas não chegam à equipe. Para falar sobre a solicitação, chame a OneWay IT no WhatsApp e {qual}.<br>
<a href="{WHATSAPP_ATENDIMENTO}" style="display:inline-block;margin-top:8px;background:#25D366;color:#ffffff;font:700 13px {FONTE};text-decoration:none;padding:9px 18px;border-radius:8px">Falar no WhatsApp</a></td></tr></table></td></tr>"""
    rot = f"""<div style="font:600 11px {FONTE};letter-spacing:.09em;text-transform:uppercase;color:{COR['laranja']};margin-bottom:6px">{escape(rotulo)}</div>""" if rotulo else ""
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light"><title>{escape(titulo)}</title></head>
<body style="margin:0;padding:0;background:{COR['fundo']}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{COR['fundo']}"><tr><td align="center" style="padding:28px 12px">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:100%;max-width:600px;background:#ffffff;border:1px solid {COR['linha']};border-radius:12px;overflow:hidden">
<tr><td style="height:4px;line-height:4px;font-size:0;background:{COR['laranja']}">&nbsp;</td></tr>
<tr><td style="padding:22px 32px 18px;border-bottom:1px solid {COR['linha']}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
<td style="vertical-align:middle"><img src="{APP_URL}/static/ow-logo.png?v=2" alt="OneWay IT" height="48" style="display:block;height:48px;width:auto;border:0"></td>
<td align="right" style="vertical-align:middle;font:600 12px {FONTE};color:{COR['apoio']}">{escape(L.get("titulo_topo") or APP_NOME)}</td></tr></table></td></tr>
<tr><td style="padding:26px 32px 8px">{rot}<h1 style="margin:0 0 8px;font:700 20px/1.3 {FONTE};color:{COR['tinta']}">{escape(titulo)}</h1>
<div style="font:14px/1.6 {FONTE};color:{COR['apoio']}">{intro_html}</div></td></tr>
{cit}{resumo}{bt}{nt}{aviso}{f'<tr><td style="padding:18px 32px 0;font:13px/1.6 {FONTE};color:{COR["apoio"]}">{L["assinatura"]}</td></tr>' if L.get("assinatura") else ""}
<tr><td style="padding:26px 32px 0"></td></tr>
<tr><td style="padding:16px 32px;background:{COR['campo']};border-top:1px solid {COR['linha']};font:11px/1.6 {FONTE};color:{COR['fraca']}">
{L.get("rodape") or ""}<br>
<a href="mailto:{CONTATO_EMAIL}" style="color:{COR['fraca']};text-decoration:none">{CONTATO_EMAIL}</a> · <a href="{WHATSAPP_ATENDIMENTO}" style="color:{COR['fraca']};text-decoration:none">WhatsApp (31) 9653-5199</a></td></tr>
</table></td></tr></table></body></html>"""


def auditar_email(para, assunto, status, detalhe="", provedor=None, id_externo=None, message_id=None, modo=None):
    """Grava o envio na auditoria de Notificações (nunca derruba o envio se o banco falhar)."""
    try:
        from models import EnvioEmail
        db = SessionLocal()
        try:
            db.add(EnvioEmail(para=(para or "")[:200], assunto=(assunto or "")[:300], status=status, detalhe=(detalhe or "")[:500],
                              provedor=provedor, id_externo=id_externo, message_id=(message_id or "")[:200],
                              modo=modo or cfg("email_envio", db).get("modo")))
            db.commit()
        finally:
            db.close()
    except Exception as e:
        log.error("auditoria de e-mail falhou: %s", e)


def _entregar_microsoft(msg: EmailMessage) -> bool:
    """Envia pela conta do SAC no Microsoft 365 (Graph sendMail com o MIME pronto: mantém Message-ID, In-Reply-To e anexos).
    Usa a mesma conexão da Caixa do SAC. Sem conexão, devolve False e o envio cai no SMTP/log.
    O Exchange aceita até 30 e-mails por minuto por caixa: em 429 espera o Retry-After e tenta de novo."""
    para = msg["To"]
    try:
        tok, base = _graph_token()
    except Exception as e:
        auditar_email(para, msg["Subject"], "falha", f"conta do SAC: {e}"[:300], "microsoft", message_id=msg["Message-ID"])
        return True
    if not tok:
        return False
    ent = cfg("email_entrada")
    caixa = ent.get("conta") or ent.get("caixa") or "suporte@onewayit.com.br"
    nome = cfg("email_envio").get("nome") or "OneWay IT"
    del msg["From"]; msg["From"] = formataddr((nome, caixa))
    try:
        for tentativa in range(4):
            r = httpx.post(f"{base}/sendMail", content=base64.b64encode(msg.as_bytes(policy=email_policy.SMTP)), timeout=30,   # MIME com CRLF: com \n o Exchange estraga o quoted-printable
                           headers={"Authorization": f"Bearer {tok}", "Content-Type": "text/plain"})
            if r.status_code != 429 or tentativa == 3:
                break
            time.sleep(min(60, int(r.headers.get("Retry-After") or 10)))
        if r.status_code >= 300:
            log.error("Microsoft recusou o envio para %s: %s %s", para, r.status_code, r.text[:300])
            auditar_email(para, msg["Subject"], "falha", f"Microsoft {r.status_code}: {r.text[:300]}", "microsoft", message_id=msg["Message-ID"])
        else:
            log.info("e-mail enviado (conta do SAC) para %s: %s", para, msg["Subject"])
            auditar_email(para, msg["Subject"], "enviado", f"aceito pelo Microsoft 365 ({caixa})", "microsoft", message_id=msg["Message-ID"])
    except Exception as e:
        log.error("falha no envio pela conta do SAC para %s: %s", para, e)
        auditar_email(para, msg["Subject"], "falha", str(e)[:300], "microsoft", message_id=msg["Message-ID"])
    return True


def _entregar(msg: EmailMessage, html: str, texto: str):
    """Entrega de fato: conta do SAC no Microsoft 365 (padrão); Resend só se escolhido; senão SMTP do .env; senão só registra no log."""
    conf = cfg("email_envio")
    para = msg["To"]
    if conf.get("provedor", "microsoft") == "microsoft" and _entregar_microsoft(msg):
        return
    if conf.get("api_key") and conf.get("provedor") == "resend":
        try:
            cab = {k: msg[k] for k in ("In-Reply-To", "References") if msg[k]}
            cab["X-Entity-Ref-ID"] = msg["Message-ID"]
            corpo = {"from": msg["From"], "to": [para], "subject": msg["Subject"], "html": html, "text": texto, "headers": cab}
            if conf.get("responder_para"):
                corpo["reply_to"] = conf["responder_para"]
            arqs = [{"filename": a.get_filename() or "anexo", "content": base64.b64encode(a.get_payload(decode=True) or b"").decode()}
                    for a in msg.iter_attachments()]
            if arqs:
                corpo["attachments"] = arqs
            r = httpx.post("https://api.resend.com/emails", json=corpo, timeout=20,
                           headers={"Authorization": f"Bearer {conf['api_key']}"})
            if r.status_code >= 300:
                log.error("Resend recusou o envio para %s: %s %s", para, r.status_code, r.text[:300])
                auditar_email(para, msg["Subject"], "falha", f"Resend {r.status_code}: {r.text[:300]}", "resend", message_id=msg["Message-ID"])
            else:
                log.info("e-mail enviado (Resend) para %s: %s", para, msg["Subject"])
                try: rid = r.json().get("id")
                except Exception: rid = None
                auditar_email(para, msg["Subject"], "enviado", "aceito pelo Resend", "resend", rid, msg["Message-ID"])
        except Exception as e:
            log.error("falha no Resend para %s: %s", para, e)
            auditar_email(para, msg["Subject"], "falha", str(e), "resend", message_id=msg["Message-ID"])
        return
    host, user, pw = os.environ.get("SMTP_HOST"), os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASS")
    if not (host and user and pw):
        log.info("[e-mail simulado] para=%s assunto=%s", para, msg["Subject"])
        auditar_email(para, msg["Subject"], "simulado", "sem provedor configurado: só registrado", message_id=msg["Message-ID"])
        return
    try:
        with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=20) as s:
            s.starttls(); s.login(user, pw); s.send_message(msg)
        log.info("e-mail enviado para %s: %s", para, msg["Subject"])
        auditar_email(para, msg["Subject"], "enviado", "aceito pelo servidor SMTP", "smtp", message_id=msg["Message-ID"])
    except Exception as e:
        log.error("falha ao enviar e-mail para %s: %s", para, e)
        auditar_email(para, msg["Subject"], "falha", str(e), "smtp", message_id=msg["Message-ID"])


def conferir_entregas(limite=100) -> int:
    """Pergunta ao Resend o último evento (delivered, bounced...) dos envios recentes ainda sem confirmação."""
    from models import EnvioEmail
    from sqlalchemy import or_
    conf = cfg("email_envio")
    if not conf.get("api_key"):
        return 0
    db = SessionLocal(); n = 0
    try:
        q = db.query(EnvioEmail).filter(EnvioEmail.provedor == "resend", EnvioEmail.id_externo != None,
                                        or_(EnvioEmail.entrega == None, EnvioEmail.entrega.in_(["sent", "queued", "scheduled", "delivery_delayed"])))
        for e in q.order_by(EnvioEmail.id.desc()).limit(limite).all():
            try:
                r = httpx.get(f"https://api.resend.com/emails/{e.id_externo}", timeout=15, headers={"Authorization": f"Bearer {conf['api_key']}"})
                if r.status_code == 401 and "restricted" in r.text:
                    return -1          # chave do Resend só envia: não pode consultar entrega
                if r.status_code < 300:
                    e.entrega = (r.json().get("last_event") or "")[:30] or None; n += 1
            except Exception:
                pass
        db.commit()
    finally:
        db.close()
    return n


def email_falso(email: str | None) -> bool:
    """Endereço que não tem caixa de verdade: vazio, sem @ ou de domínio .local (ex.: glpi.fulano@importado.local)."""
    e = (email or "").strip().lower().rstrip(">")
    return "@" not in e or e.endswith(".local")


def enviar_html(para: str, assunto: str, html: str, texto: str = "", in_reply_to: str | None = None, esperar=False,
                forcar=False, anexos: list | None = None, cco: list | None = None) -> str:
    """Monta e envia em segundo plano, respeitando o modo de envio:
    desligado = só log · lista = só os e-mails liberados (POC) · equipe = só e-mails da OneWay IT (teste) · todos = clientes também.
    Retorna o Message-ID."""
    conf = cfg("email_envio")
    remetente = conf.get("remetente") or os.environ.get("SMTP_FROM") or "nao-responda@onewayit.com.br"
    if cco:
        cco = [e for e in cco if not email_falso(e)]
    if email_falso(para):   # 16/11/2026: endereço inventado na importação do GLPI volta como NDR e queima a reputação do suporte@
        mid = make_msgid(domain=remetente.split("@")[-1])
        log.info("[e-mail retido · endereço falso] para=%s assunto=%s", para, assunto)
        auditar_email(para, assunto, "retido", "endereço sem caixa real (@importado.local): não envia", message_id=mid)
        return mid
    msg = EmailMessage()
    msg["From"] = formataddr((conf.get("nome") or "OneWay IT", remetente))
    pref = cfg("email_layout").get("prefixo_assunto") or ""
    msg["To"], msg["Subject"] = para, (f"{pref} " if pref else "") + assunto
    if cco:   # comunicado para listas: cópia oculta (o Microsoft 365 entrega e tira o cabeçalho)
        msg["Bcc"] = ", ".join(cco)
    mid = make_msgid(domain=remetente.split("@")[-1])
    msg["Message-ID"] = mid
    msg["Auto-Submitted"] = "auto-generated"
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to; msg["References"] = in_reply_to
    texto = texto or "Abra este e-mail em um programa com suporte a HTML."
    msg.set_content(texto)
    msg.add_alternative(html, subtype="html")
    for nome, mime, dados in anexos or []:   # (nome, mime, bytes)
        principal, _, sub = (mime or "application/octet-stream").partition("/")
        msg.add_attachment(dados, maintype=principal, subtype=sub or "octet-stream", filename=nome)
    modo = conf.get("modo", "desligado")
    liberados = {e.strip().lower() for e in conf.get("liberados") or []}
    if MODO_COPIA:
        log.info("[e-mail retido · cópia] para=%s assunto=%s", para, msg["Subject"])
        auditar_email(para, msg["Subject"], "retido", "cópia interna (MODO_COPIA): não envia e-mail", message_id=mid, modo="cópia")
        return mid
    if not forcar and (modo == "desligado" or (modo == "lista" and para.strip().lower() not in liberados)
                       or (modo == "equipe" and not para.lower().endswith(DOMINIOS_EQUIPE))):
        log.info("[e-mail retido · modo %s] para=%s assunto=%s", modo, para, msg["Subject"])
        auditar_email(para, msg["Subject"], "retido", f"modo de envio “{modo}”: destinatário fora da lista", message_id=mid, modo=modo)
        return mid
    if esperar:
        _entregar(msg, html, texto)
    else:
        _envio.submit(_entregar, msg, html, texto)
    return mid


def enviar_email(para: str, assunto: str, titulo: str, corpo_html: str, in_reply_to: str | None = None) -> str:
    """E-mail avulso (convite, senha, aviso) no mesmo modelo branco."""
    return enviar_html(para, assunto, modelo_email(titulo, corpo_html), in_reply_to=in_reply_to)


def _fmt(dt):
    return (dt - timedelta(hours=3)).strftime("%d/%m/%Y %H:%M") if dt else ""


def destinatarios(ch: Chamado, publico=True, so_internos=False) -> list[Usuario]:
    """Lançamentos no chamado vão por e-mail para o requerente e os observadores do cliente (11/11/2026), sem a equipe OneWay IT,
    em todos os clientes. A equipe acompanha pela Central e pelo WhatsApp; o suporte@ foi bloqueado pelo 365 por volume."""
    pessoas = []
    if publico and not so_internos:
        pessoas += [ch.solicitante] + [p.usuario for p in ch.participantes if p.papel == "observador" and not p.usuario.interno]
    vistos, saida = set(), []
    for p in pessoas:
        if p and p.ativo and p.email and p.id not in vistos:
            vistos.add(p.id); saida.append(p)
    return saida


TIPOS_EVENTO = {"abertura": "Chamado registrado (para o cliente)", "atribuicao": "Novo chamado, atribuição e grupo (para a equipe)",
                "status": "Mudança de situação e fechamento", "acompanhamento": "Acompanhamento", "tarefa": "Tarefa",
                "documento": "Documento anexado", "solucao": "Solução, aprovação e recusa", "licencas": "Licenças a vencer"}


def tipo_evento(evento: str) -> str:
    e = evento.lower()
    for chave, prefixos in (("abertura", ["chamado registrado"]), ("acompanhamento", ["novo acompanhamento", "nota privada"]),
                            ("tarefa", ["nova tarefa", "tarefa planejada"]), ("documento", ["documento"]),
                            ("solucao", ["solução"]), ("status", ["situação", "chamado fechado", "chamado reaberto"])):
        if any(e.startswith(p) for p in prefixos):
            return chave
    return "atribuicao"


def _hm(minutos):
    m = int(minutos or 0)
    return f"{m // 60}h {m % 60:02d}"


ANEXO_EMAIL_MAX = 15 * 1024 * 1024   # soma dos arquivos que vão junto no e-mail; acima disso o arquivo fica só como link


def anexos_email(lista) -> tuple[list, list]:
    """Separa os anexos que cabem no e-mail (nome, mime, bytes) dos que vão só como link. Devolve (anexar, so_link)."""
    anexar, so_link, total = [], [], 0
    for a in lista or []:
        try:
            dados = Path(a.caminho).read_bytes()
        except OSError:
            so_link.append(a); continue
        if total + len(dados) > ANEXO_EMAIL_MAX:
            so_link.append(a); continue
        total += len(dados); anexar.append((a.nome, a.mime or "application/octet-stream", dados))
    return anexar, so_link


def _tam(b):
    return f"{b / 1024 / 1024:.1f} MB" if b >= 1024 * 1024 else f"{max(1, round(b / 1024))} KB"


def anexos_html(lista, so_link=()) -> str:
    """Bloco "Anexos" dos avisos de acompanhamento e documento: nome, tamanho e link para baixar."""
    if not lista:
        return ""
    C, F = COR_BASE, FONTE
    itens = "<br>".join(
        f'<a href="{APP_URL}/anexos/{a.id}?baixar=1" style="color:{C["tinta"]}">{escape(a.nome)}</a> '
        f'<span style="color:{C["fraca"]}">({_tam(a.tamanho or 0)}{" · grande demais para o e-mail, baixe pelo link" if a in so_link else " · anexado a este e-mail"})</span>'
        for a in lista)
    return (f'<table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="margin:10px 0 4px;background:{C["campo"]};border-radius:8px">'
            f'<tr><td style="padding:12px 16px;font:13px/1.55 {F};color:{C["tinta"]}"><b>Anexos</b><br>{itens}</td></tr></table>')


def tarefa_email(t, tarefas, com_privadas=False, so_link=()) -> str:
    """Corpo do e-mail de tarefa no padrão do GLPI: os dados da tarefa e, no fim, o relatório do atendimento
    com todas as tarefas do chamado e o total de horas. Tarefas privadas só entram no aviso interno."""
    C, F = COR_BASE, FONTE
    td = f"padding:7px 10px;border-bottom:1px solid {C['linha']};font:13px/1.5 {F};color:{C['tinta']};vertical-align:top"
    th = f"padding:7px 10px;border-bottom:2px solid {C['linha']};font:600 11px {F};letter-spacing:.06em;text-transform:uppercase;color:{C['fraca']};text-align:left"
    rot = f"padding:6px 12px 6px 0;font:600 12px {F};color:{C['apoio']};white-space:nowrap;vertical-align:top;width:110px"
    val = f"padding:6px 0;font:13px/1.55 {F};color:{C['tinta']}"
    cat = t.tipo.nome if t.tipo else "—"
    desc = texto_html((t.descricao or "")[:4000]) or "<i>sem descrição</i>"
    det = (f'<table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="margin:10px 0 4px;background:{C["campo"]};border-radius:8px">'
           f'<tr><td style="padding:12px 16px"><table role="presentation" cellpadding="0" cellspacing="0" width="100%">'
           f'<tr><td style="{rot}">Técnico</td><td style="{val}">{escape(t.tecnico.nome if t.tecnico else "—")}</td></tr>'
           f'<tr><td style="{rot}">Categoria</td><td style="{val}">{escape(cat)}</td></tr>'
           f'<tr><td style="{rot}">Data</td><td style="{val}">{_fmt(t.inicio)}</td></tr>'
           f'<tr><td style="{rot}">Tempo</td><td style="{val}"><b>{_hm(t.minutos)}</b></td></tr>'
           f'<tr><td style="{rot}">Descrição</td><td style="{val}">{desc}</td></tr>'
           + (f'<tr><td style="{rot}">Anexos</td><td style="{val}">' + "<br>".join(
               f'<a href="{APP_URL}/anexos/{a.id}?baixar=1" style="color:{C["tinta"]}">{escape(a.nome)}</a> '
               f'<span style="color:{C["fraca"]}">({_tam(a.tamanho or 0)}{" · grande demais para o e-mail, baixe pelo link" if a in so_link else " · anexado a este e-mail"})</span>'
               for a in t.anexos) + '</td></tr>' if getattr(t, "anexos", None) else "")
           + '</table></td></tr></table>')
    return det + relatorio_tarefas(tarefas, com_privadas)


def relatorio_tarefas(tarefas, com_privadas=False) -> str:
    """Relatório do atendimento: todas as tarefas feitas do chamado e o total de horas (vai no e-mail de cada tarefa
    e, completo, no de Solução registrada). Tarefas privadas só entram no aviso interno."""
    C, F = COR_BASE, FONTE
    td = f"padding:7px 10px;border-bottom:1px solid {C['linha']};font:13px/1.5 {F};color:{C['tinta']};vertical-align:top"
    th = f"padding:7px 10px;border-bottom:2px solid {C['linha']};font:600 11px {F};letter-spacing:.06em;text-transform:uppercase;color:{C['fraca']};text-align:left"
    lista = [x for x in tarefas if x.estado == "feita" and (com_privadas or not x.privada)]
    if not lista:
        return ""
    lista.sort(key=lambda x: (x.inicio or datetime.min))
    mostrar = lista[-30:]   # chamados longos: as 30 mais recentes na tabela; o total soma todas
    linhas = (f'<tr><td colspan="5" style="{td};color:{C["fraca"]}">… {len(lista) - 30} tarefa(s) anterior(es) somada(s) no total</td></tr>' if len(lista) > 30 else "") + "".join(f'<tr><td style="{td};white-space:nowrap">{_fmt(x.inicio)}</td><td style="{td}">{escape(x.tecnico.nome if x.tecnico else "—")}</td>'
                     f'<td style="{td}">{escape(x.tipo.nome if x.tipo else "—")}</td><td style="{td}">{escape(re.sub(r"<[^>]+>", " ", x.descricao or "")[:160])}</td>'
                     f'<td style="{td};text-align:right;white-space:nowrap">{_hm(x.minutos)}</td></tr>' for x in mostrar)
    total = sum(x.minutos or 0 for x in lista)
    rel = (f'<div style="font:600 13px {F};color:{C["tinta"]};margin:22px 0 6px">Relatório do atendimento</div>'
           f'<table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="border-collapse:collapse">'
           f'<tr><th style="{th}">Data</th><th style="{th}">Técnico</th><th style="{th}">Categoria</th><th style="{th}">Descrição</th><th style="{th};text-align:right">Tempo</th></tr>'
           f'{linhas}<tr><td colspan="4" style="{td};font-weight:600;border-bottom:0">Total: {len(lista)} tarefa{"s" if len(lista) != 1 else ""}</td>'
           f'<td style="{td};font-weight:700;text-align:right;white-space:nowrap;border-bottom:0">{_hm(total)}</td></tr></table>')
    return rel


INTERNOS_POR_EMAIL = ("Novo acompanhamento", "Nota privada", "Documento", "Você foi incluído", "Solução recusada")


def interno_por_email(evento: str) -> bool:
    """A equipe só recebe por e-mail o que não tem aviso no WhatsApp (resposta do cliente, documento, inclusão no chamado).
    Corte de 09/11/2026: o suporte@ foi bloqueado pelo 365 (5.1.8) com ~880 e-mails/dia, mais da metade para a própria equipe."""
    return evento.startswith(INTERNOS_POR_EMAIL)


_bloqueio_avisado = [0.0]


def marcar_nao_entregue(corpo: str, assunto: str = "") -> int:
    """Aviso de não entrega do 365 (NDR) que chegou no suporte@: marca o envio como falha na auditoria de Notificações.
    Acha pelo Message-ID original; sem ele, pelo destinatário e assunto mais recente. Devolve quantos marcou."""
    from models import EnvioEmail
    cod = re.search(r"Remote server returned '([^']+)'", corpo) or re.search(r"(5\.\d\.\d+[^\n]{0,120})", corpo)
    detalhe = f"NÃO ENTREGUE · {cod.group(1).strip() if cod else 'aviso de não entrega do Microsoft 365'}"[:500]
    mid = re.search(r"Message-ID:\s*(<[^>\s]+>)", corpo, re.I)
    para = re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", corpo.split("Original message headers")[0])
    para = [x.lower() for x in para if not x.lower().startswith(("microsoftexchange", "postmaster", "suporte@", "sac@"))]
    db = SessionLocal()
    try:
        q = db.query(EnvioEmail).filter(EnvioEmail.status == "enviado")
        if mid:
            achados = q.filter(EnvioEmail.message_id == mid.group(1)).all()
        else:
            orig = re.sub(r"^(Não é possível entregar:\s*)?(Undeliverable:\s*)?", "", assunto or "").strip()
            achados = [e for e in [q.filter(EnvioEmail.para == x, EnvioEmail.assunto.like(f"%{orig[:120]}%")).order_by(EnvioEmail.id.desc()).first()
                                   for x in set(para)] if e] if orig else []
        for e in achados:
            e.status, e.detalhe = "falha", detalhe
        db.commit()
        if achados and "5.1.8" in detalhe and time.time() - _bloqueio_avisado[0] > 3600:
            _bloqueio_avisado[0] = time.time()
            log.error("E-MAIL BLOQUEADO: o Microsoft 365 recusou o envio do remetente (%s). Liberar em security.microsoft.com/restrictedentities", detalhe)
        return len(achados)
    finally:
        db.close()


def notificar(ch: Chamado, evento: str, intro_html: str, autor: Usuario | None = None, citacao: str | None = None,
              publico=True, so_internos=False, para: list[Usuario] | None = None, anexos: list | None = None):
    """Avisa por e-mail quem participa do chamado. Quem fez a ação não recebe. Eventos desligados em Notificações não saem."""
    if not cfg("email_envio")["eventos"].get(tipo_evento(evento), True):
        return
    lista = para if para is not None else destinatarios(ch, publico, so_internos)
    cit = None
    if citacao is not None:
        cit = {"autor": autor.nome if autor else "Sistema", "quando": _fmt(datetime.utcnow()), "html": texto_html(sem_imagens(citacao)[:3000]) or "<i>(anexo)</i>"}
    link = f"{APP_URL}/chamados/{ch.id}"
    for p in lista:
        if autor and p.id == autor.id:
            continue
        if p.interno:
            continue   # equipe OneWay IT não recebe e-mail dos chamados: acompanha pela Central e pelo WhatsApp (11/11/2026)
        if not p.interno and not publico:
            continue
        if not p.interno and ch.recorrencia_id:
            continue   # chamado de rotina recorrente: o cliente não recebe aviso das atividades (15/10/2026)
        nota = ("Aviso automático: <b>não é necessário responder este e-mail</b>. Para acompanhar ou interagir com o chamado, use o botão acima." if not p.interno
                else "Aviso automático por você fazer parte do atendimento. Não responda este e-mail: registre no chamado pela Central.")
        lay = cfg("email_layout")
        html = modelo_email(f"{evento}", intro_html, rotulo=f"Chamado #{ch.id}", citacao=cit, ch=ch,
                            botao=(f"{lay.get('texto_botao') or 'Abrir chamado'} #{ch.id}", link), nota=nota, layout=lay)
        mid = enviar_html(p.email, f"[#{ch.id}] {evento} · {ch.titulo}", html,
                          texto=f"{evento} — chamado #{ch.id}: {ch.titulo}\n{link}", in_reply_to=ch.email_thread, anexos=anexos)
        if mid and not ch.email_thread:
            ch.email_thread = mid


# ---------------- regras de negócio: atribuição por grupo ----------------
def _bate(r: Regra, ch: Chamado) -> bool:
    if r.cond_empresa_id and r.cond_empresa_id != ch.empresa_id: return False
    if r.cond_tipo and r.cond_tipo != ch.tipo: return False
    if r.cond_origem and r.cond_origem != ch.origem: return False
    if r.cond_servico_id:
        if not ch.categoria or ch.categoria.raiz.id != r.cond_servico_id: return False
    if r.cond_palavra and r.cond_palavra.lower() not in (ch.titulo or "").lower(): return False
    return True


def escolher_tecnico(db, g: Grupo) -> Usuario | None:
    membros = [u for u in g.tecnicos if u.interno]
    if not membros or g.modo != "rodizio":
        return None
    if g.modo == "rodizio":
        ids = [u.id for u in membros]
        prox = ids[(ids.index(g.ultimo_tecnico_id) + 1) % len(ids)] if g.ultimo_tecnico_id in ids else ids[0]
        g.ultimo_tecnico_id = prox
        return next(u for u in membros if u.id == prox)



def grupo_pelo_tecnico(db, ch: Chamado) -> int | None:
    """Chamado aberto já com técnico: a equipe vem de quem atende. Se o técnico está na equipe do cliente (regra), fica
    essa; se ele atende uma equipe só, vai para ela; em várias equipes sem a do cliente, decide a regra (None)."""
    from models import GrupoMembro
    if not ch.tecnico_id:
        return None
    dele = [m.grupo_id for m in db.query(GrupoMembro).join(Grupo).filter(GrupoMembro.usuario_id == ch.tecnico_id,
                                                                            Grupo.ativo == True)]
    if not dele:
        return None
    da_regra = None
    for r in db.query(Regra).filter(Regra.ativo == True).order_by(Regra.ordem, Regra.id).all():
        if _bate(r, ch):
            if r.acao_grupo_id:
                if r.cond_palavra or r.cond_servico_id or r.cond_tipo or r.cond_origem:
                    return None          # regra específica (ex.: "Demandas internas → Gestão") vale mais que o técnico
                da_regra = r.acao_grupo_id; break
            if r.parar:
                break
    if da_regra in dele:
        return da_regra
    return dele[0] if len(set(dele)) == 1 else None


def aplicar_regras(db, ch: Chamado, autor: Usuario | None = None) -> list[str]:
    """Roda na abertura. Devolve o que foi feito, para registrar no histórico."""
    feito = []
    db.flush(); db.refresh(ch)
    if not ch.recorrencia_id:   # 28/11/2026: Lia classifica (categoria e prioridade) antes das regras, que dependem do serviço
        import tria
        tria.triar(db, ch)
    if not ch.grupo_id and (gid := grupo_pelo_tecnico(db, ch)):
        ch.grupo_id = gid
        registrar_evento(db, ch, "regra", f"equipe {db.get(Grupo, gid).nome} (equipe do técnico {ch.tecnico.nome_pessoa})", None)
    for r in db.query(Regra).filter(Regra.ativo == True).order_by(Regra.ordem, Regra.id).all():
        if not _bate(r, ch):
            continue
        if r.acao_grupo_id and not ch.grupo_id:
            ch.grupo_id = r.acao_grupo_id
            feito.append(f"grupo {r.grupo.nome}")
        if not ch.tecnico_id:
            t = r.tecnico if r.acao_tecnico_id else (escolher_tecnico(db, r.grupo) if r.acao_grupo_id else None)
            if t:
                ch.tecnico_id = t.id
                if ch.status == Status.novo:
                    ch.status = Status.em_atendimento
                feito.append(f"técnico {t.nome}")
        if r.acao_prioridade and r.acao_prioridade in MATRIZ_PRIORIDADE:
            ch.prioridade = r.acao_prioridade; aplicar_sla(ch, ch.categoria); feito.append(f"prioridade {r.acao_prioridade}")
        for uid in [int(x) for x in (r.acao_observadores or "").split(",") if x.strip().isdigit()]:
            if uid != ch.solicitante_id and not any(p.usuario_id == uid for p in ch.participantes):
                ch.participantes.append(Participante(usuario_id=uid, papel="observador")); feito.append("observador incluído")
        if feito:
            registrar_evento(db, ch, "regra", f"regra “{r.nome}”: " + ", ".join(feito), None)
        if r.parar:
            break
    # 17/11/2026: demanda interna da equipe ("Demandas internas…", "Demanda do mês…") nasce Sempre planejado, sem SLA
    if (not ch.fixo_planejado and ch.solicitante and ch.solicitante.interno and _DEMANDA_INTERNA.search(ch.titulo or "")
            and status_ativo("planejado")):
        ch.fixo_planejado = True
        aplicar_sla(ch)
        if ch.status in (Status.novo, Status.em_atendimento):
            registrar_evento(db, ch, "status", f"{STATUS_LABEL[ch.status.value]} → {STATUS_LABEL['planejado']} (sempre planejado)", None)
            ch.status = Status.planejado
        registrar_evento(db, ch, "classificacao", "sempre planejado, sem SLA (demanda interna)", None)
        feito.append("sempre planejado")
    db.flush(); db.refresh(ch)
    return feito


_DEMANDA_INTERNA = re.compile(r"\bdemandas?\s+(?:internas?|do\s+m[eê]s)\b", re.I)


def avisar_equipe(db, ch: Chamado, quem_abriu: Usuario | None):
    """Novo chamado: avisa o técnico escolhido; sem técnico, o grupo; sem grupo, a coordenação."""
    if ch.tecnico:
        alvo, txt = [ch.tecnico], "Este chamado foi atribuído a você pelas regras de atendimento."
    elif ch.grupo:
        alvo, txt = ch.grupo.tecnicos, f"Novo chamado na fila do grupo <b>{escape(ch.grupo.nome)}</b>. Assuma pelo portal."
    else:
        alvo = db.query(Usuario).filter(Usuario.perfil.in_([Perfil.gestor, Perfil.coordenador]), Usuario.ativo == True).all()
        txt = "Novo chamado sem grupo de atendimento definido."
    msg = ch.mensagens[0].corpo if ch.mensagens else None
    notificar(ch, "Novo chamado", f"<b>{escape(ch.solicitante.nome)}</b> ({escape(ch.empresa.nome)}) abriu um chamado de prioridade "
              f"<b>{PRIORIDADE_LABEL[ch.prioridade]}</b>. {txt}", citacao=msg, para=[u for u in alvo if not quem_abriu or u.id != quem_abriu.id])


# ---------------- recorrências ----------------
# chave → (unidade, quantidade, rótulo); "d" = dias corridos, "m" = meses de calendário (dia 15 continua dia 15)
PERIODOS = {"diaria": ("d", 1, "Diária"), "semanal": ("d", 7, "Semanal"), "quinzenal": ("d", 15, "A cada 15 dias"),
            "30dias": ("d", 30, "A cada 30 dias"), "mensal": ("m", 1, "Mensal"), "bimestral": ("m", 2, "Bimestral"),
            "trimestral": ("m", 3, "Trimestral"), "quadrimestral": ("m", 4, "Quadrimestral"), "semestral": ("m", 6, "Semestral"),
            "anual": ("m", 12, "Anual"), "trienal": ("m", 36, "A cada 3 anos"), "quinquenal": ("m", 60, "A cada 5 anos")}
FUSO_BR = timedelta(hours=3)


def _mais_meses(d: datetime, n: int) -> datetime:
    import calendar
    m = d.month - 1 + n
    a, m = d.year + m // 12, m % 12 + 1
    return d.replace(year=a, month=m, day=min(d.day, calendar.monthrange(a, m)[1]))


def proxima(r: Recorrencia, apos: datetime) -> datetime:
    """Primeira data da série (a partir de r.inicio) depois de `apos`; no fim de semana passa para segunda (como o calendário do GLPI)."""
    un, n, _ = PERIODOS.get(r.periodicidade, PERIODOS["mensal"])
    base = r.inicio or r.proxima_execucao
    if un == "d":
        k = max(0, int((apos - base) / timedelta(days=n)))
        d = base + timedelta(days=n * k)
        while d <= apos:
            d += timedelta(days=n)
    else:
        k = max(0, ((apos.year - base.year) * 12 + apos.month - base.month) // n - 1)
        d = _mais_meses(base, n * k)
        while d <= apos:
            k += 1; d = _mais_meses(base, n * k)
    if r.dias_uteis:
        while (d - FUSO_BR).weekday() >= 5:
            d += timedelta(days=1)
    return d


def executar_recorrencias(so_id: int | None = None, dia_todo: bool = False):
    """dia_todo (rodada diária das 7h, Ações automáticas): gera de uma vez tudo o que vence até o fim do dia."""
    db = SessionLocal()
    try:
        agora = datetime.utcnow()
        limite = agora
        if dia_todo:
            loc = agora - FUSO_BR
            limite = loc.replace(hour=23, minute=59, second=59, microsecond=0) + FUSO_BR
        q = db.query(Recorrencia)
        q = q.filter(Recorrencia.id == so_id) if so_id else q.filter(Recorrencia.ativo == True, Recorrencia.proxima_execucao <= limite)
        for r in q.all():
            if r.fim and r.proxima_execucao > r.fim and not so_id:
                r.ativo = False; log.info("recorrência %s passou da data final e foi pausada", r.id); continue
            solicitante = r.solicitante or r.tecnico or db.query(Usuario).filter(Usuario.perfil == Perfil.gestor).first()
            ch = Chamado(empresa_id=r.empresa_id, solicitante_id=solicitante.id, tecnico_id=(r.tecnicos_ids or [None])[0], grupo_id=r.grupo_id,
                         categoria_id=r.categoria_id, recorrencia_id=r.id, titulo=r.titulo, origem="recorrencia", formulario_id=r.formulario_id,
                         tipo="requisicao", urgencia="media", impacto="baixa", prioridade="baixa",
                         status=Status.planejado if status_ativo("planejado") else Status.em_atendimento if r.tecnicos_ids else Status.novo,
                         fixo_planejado=status_ativo("planejado"),
                         checklist=json.dumps([{"item": l.strip(), "ok": False} for l in (r.checklist or "").splitlines() if l.strip()]))
            # 28/11/2026: rotina recorrente já nasce Sempre planejado, sem SLA de resposta nem de solução (não estoura)
            aplicar_sla(ch, r.categoria)
            db.add(ch); db.flush()
            if r.descricao:
                db.add(Mensagem(chamado_id=ch.id, autor_id=solicitante.id, corpo=r.descricao, canal="recorrencia"))
            db.add(Mensagem(chamado_id=ch.id, autor_id=solicitante.id, publica=False, canal="recorrencia",
                            corpo=f"Tarefa recorrente ({PERIODOS.get(r.periodicidade, ('', '', r.periodicidade))[2].lower()}) "
                                  f"gerada automaticamente para {r.empresa.nome}: {r.nome or r.titulo}."))
            for uid in r.tecnicos_ids[1:]:
                db.add(Participante(chamado_id=ch.id, usuario_id=uid, papel="tecnico"))
            for uid in r.observadores_ids:
                if uid != solicitante.id:
                    db.add(Participante(chamado_id=ch.id, usuario_id=uid, papel="observador"))
            registrar_evento(db, ch, "abertura", "gerado pela recorrência", None)
            aplicar_regras(db, ch)                           # grupo/técnico pelas regras de negócio, como no GLPI
            r.ultima_execucao = agora
            if r.ativo and (not so_id or r.proxima_execucao <= agora):     # "gerar agora" não pula a próxima agendada
                r.proxima_execucao = proxima(r, max(agora, r.proxima_execucao))   # a das 14h gerada às 7h vai para a próxima data
            log.info("recorrência %s gerou o chamado #%s", r.id, ch.id)
        db.commit()
    except Exception as e:
        db.rollback(); log.exception("recorrências: %s", e)
    finally:
        db.close()


def fechar_resolvidos():
    """Solucionado sem resposta do cliente vira Fechado após N horas (Ações automáticas; padrão 24 h)."""
    horas = int(cfg("automaticas")["fechar"].get("horas", 24))
    db = SessionLocal()
    try:
        limite = datetime.utcnow() - timedelta(hours=horas)
        for ch in db.query(Chamado).filter(Chamado.status == Status.resolvido, Chamado.resolvido_em <= limite).all():
            ch.status, ch.fechado_em = Status.fechado, datetime.utcnow()
            registrar_evento(db, ch, "status", f"Solucionado → Fechado (automático, {horas} h após a solução)", None)
            if ch.glpi_id:   # importado do GLPI: fecha em silêncio (o cliente já teve o atendimento lá)
                continue
            notificar(ch, "Chamado fechado", f"A solução não foi recusada em {horas} horas e o chamado foi <b>fechado automaticamente</b>. "
                      "Se precisar, abra um novo chamado citando este número.")
        db.commit()
    except Exception as e:
        db.rollback(); log.exception("fechar resolvidos: %s", e)
    finally:
        db.close()


def finalizar_pendentes():
    """Pendente sem retorno do cliente vira Solucionado (encerrado sem retorno) após N dias corridos (padrão 7).
    Conta de quando entrou no Pendente ou da virada (desde), o que for mais tarde; a Lia cobra o técnico antes (whatsapp.py)."""
    a = cfg("automaticas")["pendentes"]
    dias = int(a.get("dias", 7))
    desde = datetime.fromisoformat(a.get("desde") or "2000-01-01")
    db = SessionLocal()
    try:
        agora = datetime.utcnow()
        for ch in db.query(Chamado).filter(Chamado.status == Status.aguardando_cliente).all():
            if agora - max(ch.sla_pausado_em or ch.atualizado_em or agora, desde) < timedelta(days=dias):
                continue
            registrar_evento(db, ch, "status", f"Pendente → Solucionado (automático, {dias} dias sem retorno do cliente)", None)
            ch.solucao_tipo, ch.solucao_texto = "sem_retorno", f"Encerrado automaticamente: {dias} dias pendente sem retorno do cliente."
            ch.status, ch.resolvido_em = Status.resolvido, agora
            if ch.glpi_id:   # importado do GLPI: sem e-mail ao cliente
                continue
            notificar(ch, "Chamado finalizado", f"Aguardamos o seu retorno por {dias} dias e o chamado foi <b>finalizado sem retorno</b>. "
                      "Se ainda precisar, <b>recuse</b> a solução no portal e ele volta para atendimento.")
        db.commit()
    except Exception as e:
        db.rollback(); log.exception("finalizar pendentes: %s", e)
    finally:
        db.close()


# ---------------- licenças: alerta de vencimento ----------------
MARCOS_ALERTA = {30, 15, 7, 3, 0}   # 30, 15, 7 e 3 dias antes e no dia do vencimento (22/10/2026)

def alertar_licencas(forcar=False):
    """Uma vez por dia: avisa gestão e responsável nos marcos de 30, 15, 7, 3 dias e no dia do vencimento.
    "Avisar com antecedência de" (45/60/90) acrescenta um aviso a mais nesse dia. Vencidas são lembradas toda segunda-feira."""
    if not forcar and not cfg("email_envio")["eventos"].get("licencas", True):
        return 0
    db = SessionLocal()
    try:
        hoje = date.today()
        avisar = []
        for l in db.query(Licenca).filter(Licenca.ativo == True).all():
            d = l.dias_restantes
            janela = max(l.alerta_dias or 30, 0)
            if l.ultimo_alerta == hoje:
                continue
            if (forcar and d <= max(janela, 30)) or d in MARCOS_ALERTA or d == janela or (d < 0 and hoje.weekday() == 0):
                avisar.append(l)
        if not avisar:
            return 0
        avisar.sort(key=lambda l: l.vencimento)
        def tabela(ls):
            linhas = "".join(
                f"""<tr><td style="padding:8px 6px;border-bottom:1px solid {COR['linha']};font:13px {FONTE};color:{COR['tinta']}"><b>{escape(l.empresa.nome)}</b><br><span style="color:{COR['fraca']};font-size:12px">{escape(l.produto)}{(' · ' + escape(l.edicao)) if l.edicao else ''}</span></td>
<td style="padding:8px 6px;border-bottom:1px solid {COR['linha']};font:13px {FONTE};color:{COR['tinta']};white-space:nowrap">{l.vencimento.strftime('%d/%m/%Y')}</td>
<td style="padding:8px 6px;border-bottom:1px solid {COR['linha']};font:600 12px {FONTE};color:{'#c23b32' if l.dias_restantes <= 7 else '#b07d10'};white-space:nowrap">{escape(l.situacao[1])}</td></tr>"""
                for l in ls)
            return f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:14px"><tr>
<th align="left" style="padding:6px;font:600 11px {FONTE};letter-spacing:.08em;text-transform:uppercase;color:{COR['fraca']};border-bottom:1px solid {COR['linha']}">Cliente / produto</th>
<th align="left" style="padding:6px;font:600 11px {FONTE};letter-spacing:.08em;text-transform:uppercase;color:{COR['fraca']};border-bottom:1px solid {COR['linha']}">Vencimento</th>
<th align="left" style="padding:6px;font:600 11px {FONTE};letter-spacing:.08em;text-transform:uppercase;color:{COR['fraca']};border-bottom:1px solid {COR['linha']}">Situação</th></tr>{linhas}</table>"""
        gestao = db.query(Usuario).filter(Usuario.perfil.in_([Perfil.gestor, Perfil.coordenador]), Usuario.ativo == True).all()
        intro = f"{len(avisar)} licença(s) precisam de atenção. Renove com antecedência para o cliente não ficar sem proteção." + tabela(avisar)
        html = modelo_email("Licenças próximas do vencimento", intro, rotulo="Licenças", botao=("Abrir licenças", f"{APP_URL}/licencas"))
        for g in gestao:
            enviar_html(g.email, f"Licenças vencendo: {len(avisar)} para renovar", html, esperar=True)
        por_resp = {}
        for l in avisar:
            if l.responsavel_email:
                por_resp.setdefault(l.responsavel_email.strip().lower(), []).append(l)
        for email, ls in por_resp.items():
            if email in {g.email for g in gestao}:
                continue
            enviar_html(email, f"Licença vencendo: {ls[0].empresa.nome}",
                        modelo_email("Licença próxima do vencimento", "Fique atento à renovação:" + tabela(ls), rotulo="Licenças"), esperar=True)
        for l in avisar:
            l.ultimo_alerta = hoje
        db.commit()
        log.info("alerta de licenças: %s licença(s)", len(avisar))
        return len(avisar)
    except Exception as e:
        db.rollback(); log.exception("alerta de licenças: %s", e); return 0
    finally:
        db.close()


# ---------------- e-mail de entrada (Microsoft Graph) ----------------
GRAPH_ESCOPO = "offline_access https://graph.microsoft.com/Mail.ReadWrite https://graph.microsoft.com/Mail.Send https://graph.microsoft.com/User.Read"
_graph_cache: dict = {}   # token de acesso em uso (vale ~1 h): leitura da caixa e envios usam o mesmo
_graph_trava = threading.Lock()


def oauth_url_autorizar(conf: dict, estado: str) -> str:
    from urllib.parse import urlencode
    return (f"https://login.microsoftonline.com/{conf['tenant'] or 'organizations'}/oauth2/v2.0/authorize?" + urlencode({
        "client_id": conf["client_id"], "response_type": "code", "redirect_uri": f"{APP_URL}/admin/email/oauth/retorno",
        "response_mode": "query", "scope": GRAPH_ESCOPO, "state": estado, "prompt": "select_account"}))


def oauth_trocar_codigo(conf: dict, codigo: str) -> dict:
    r = httpx.post(f"https://login.microsoftonline.com/{conf['tenant'] or 'organizations'}/oauth2/v2.0/token", timeout=20, data={
        "client_id": conf["client_id"], "client_secret": conf["client_secret"], "grant_type": "authorization_code", "code": codigo,
        "redirect_uri": f"{APP_URL}/admin/email/oauth/retorno", "scope": GRAPH_ESCOPO})
    r.raise_for_status(); tok = r.json()
    eu = httpx.get("https://graph.microsoft.com/v1.0/me", headers={"Authorization": f"Bearer {tok['access_token']}"}, timeout=20).json()
    return {"refresh_token": tok.get("refresh_token", ""), "conta": eu.get("mail") or eu.get("userPrincipalName", "")}


def _graph_token():
    """Token do Graph, guardado até 5 min antes de vencer (os envios rodam em paralelo: um renova, os outros esperam)."""
    with _graph_trava:
        if _graph_cache.get("ate", 0) > time.time():
            return _graph_cache["tok"], _graph_cache["base"]
        tok, base = _graph_token_novo()
        if tok:
            _graph_cache.update(tok=tok, base=base, ate=time.time() + 50 * 60, rt=cfg("email_entrada").get("refresh_token"))
        return tok, base


def _graph_token_novo():
    """Token do Graph: OAuth delegado configurado na tela (preferido) ou credencial de aplicativo do .env."""
    conf = cfg("email_entrada")
    if conf.get("modo") == "oauth" and conf.get("refresh_token"):
        r = httpx.post(f"https://login.microsoftonline.com/{conf['tenant'] or 'organizations'}/oauth2/v2.0/token", timeout=20, data={
            "client_id": conf["client_id"], "client_secret": conf["client_secret"], "grant_type": "refresh_token",
            "refresh_token": conf["refresh_token"], "scope": GRAPH_ESCOPO})
        r.raise_for_status(); tok = r.json()
        if tok.get("refresh_token") and tok["refresh_token"] != conf["refresh_token"]:
            conf["refresh_token"] = tok["refresh_token"]; salvar_cfg("email_entrada", conf)
        return tok["access_token"], "https://graph.microsoft.com/v1.0/me"
    t = conf.get("tenant") or os.environ.get("GRAPH_TENANT_ID")
    c = conf.get("client_id") or os.environ.get("GRAPH_CLIENT_ID")
    sec = conf.get("client_secret") or os.environ.get("GRAPH_CLIENT_SECRET")
    caixa = conf.get("caixa") or os.environ.get("GRAPH_CAIXA")
    if not (t and c and sec and caixa) or conf.get("modo") == "oauth":
        return None, None
    r = httpx.post(f"https://login.microsoftonline.com/{t}/oauth2/v2.0/token", data={
        "client_id": c, "client_secret": sec, "grant_type": "client_credentials",
        "scope": "https://graph.microsoft.com/.default"}, timeout=20)
    r.raise_for_status()
    return r.json()["access_token"], f"https://graph.microsoft.com/v1.0/users/{caixa}"


def _anexos_email(db, base, h, m, msg):
    """Baixa os anexos do e-mail (Graph) para o chamado: arquivos e imagens coladas no corpo.
    Imagens pequenas no corpo (logos e ícones de assinatura, < 15 KB) ficam de fora."""
    if not m.get("hasAttachments") and "cid:" not in (m.get("body") or {}).get("content", ""):
        return
    import base64
    from models import Anexo
    try:
        r = httpx.get(f"{base}/messages/{m['id']}/attachments", headers=h, timeout=60)
        r.raise_for_status()
    except Exception as e:
        log.error("anexos do e-mail %s: %s", m.get("id"), e); return
    pasta = Path(os.environ.get("ANEXOS_DIR", "./data/anexos")) / str(msg.chamado_id)
    pasta.mkdir(parents=True, exist_ok=True)
    import mimetypes
    fora = []
    for a in r.json().get("value", []):
        tipo = a.get("@odata.type")
        nome_orig = (a.get("name") or "anexo").strip()
        try:
            if tipo == "#microsoft.graph.fileAttachment":
                dados = base64.b64decode(a["contentBytes"]) if a.get("contentBytes") else \
                    httpx.get(f"{base}/messages/{m['id']}/attachments/{a['id']}/$value", headers=h, timeout=120).raise_for_status().content
            elif tipo == "#microsoft.graph.itemAttachment":   # e-mail ou convite anexado: vira um .eml que abre no Outlook
                dados = httpx.get(f"{base}/messages/{m['id']}/attachments/{a['id']}/$value", headers=h, timeout=120).raise_for_status().content
                if not nome_orig.lower().endswith((".eml", ".msg", ".ics")): nome_orig += ".eml"
            else:   # referenceAttachment (link do OneDrive/SharePoint): não há arquivo para baixar
                fora.append(f"{nome_orig} (link de nuvem)"); continue
        except Exception as e:
            log.error("anexo %s do e-mail %s: %s", nome_orig, m.get("id"), e); fora.append(f"{nome_orig} (falha ao baixar)"); continue
        _gravar_anexo(db, msg, pasta, nome_orig, dados, a.get("contentType"), a.get("contentId"), a.get("isInline"), fora)
    if fora:   # o que não deu para trazer fica escrito no próprio acompanhamento, para ninguém achar que sumiu
        msg.corpo = ((msg.corpo or "") + "\n\nAnexos do e-mail que não entraram: " + "; ".join(fora)).strip()


def _gravar_anexo(db, msg, pasta, nome_orig, dados, mime, cid, inline, fora):
    """Grava um anexo de e-mail no chamado (Graph ou IMAP). Logos/ícones pequenos fora do texto ficam de fora."""
    import mimetypes
    from models import Anexo
    mime = mime or mimetypes.guess_type(nome_orig)[0]
    cid = (cid or "").strip("<>") or None
    no_texto = bool(cid and f"⟦imagem:{cid}⟧" in (msg.corpo or ""))
    if inline and not no_texto and len(dados) < 15 * 1024 and (mime or "").startswith("image/"):
        return   # logo/ícone que não aparece no texto
    if len(dados) > 25 * 1024 * 1024:
        fora.append(f"{nome_orig} (maior que 25 MB)"); return
    if "." not in nome_orig and mime and mimetypes.guess_extension(mime):
        nome_orig += mimetypes.guess_extension(mime)   # imagem colada sem nome (ex.: "image001")
    nome = re.sub(r"[^\w.\-]+", "_", nome_orig)[:120]
    caminho = pasta / f"{uuid.uuid4().hex}_{nome}"
    caminho.write_bytes(dados)
    an = Anexo(mensagem_id=msg.id, nome=nome_orig[:255], mime=(mime or None) and mime[:120], tamanho=len(dados), caminho=str(caminho),
               content_id=cid if no_texto else None)
    if an.visual == "audio": an.transcricao_estado = "pendente"   # transcricao.py
    db.add(an)


class _FonteGraph:
    """Caixa no Microsoft 365 (Graph)."""
    def __init__(self, base, h):
        self.base, self.h = base, h

    def mensagens(self):
        r = httpx.get(f"{self.base}/mailFolders/inbox/messages", headers={**self.h, "Prefer": 'outlook.body-content-type="text"'}, timeout=30, params={
            "$filter": "isRead eq false", "$top": "20", "$orderby": "receivedDateTime asc",
            "$select": "id,subject,from,toRecipients,ccRecipients,bodyPreview,body,internetMessageId,hasAttachments,internetMessageHeaders"})
        r.raise_for_status()
        return r.json().get("value", [])

    def lida(self, m):
        httpx.patch(f"{self.base}/messages/{m['id']}", headers=self.h, json={"isRead": True}, timeout=20).raise_for_status()

    def html(self, m):
        return httpx.get(f"{self.base}/messages/{m['id']}", headers=self.h, params={"$select": "body"}, timeout=30).json().get("body", {}).get("content", "")

    def anexos(self, db, m, msg):
        _anexos_email(db, self.base, self.h, m, msg)

    def fechar(self):
        pass


IMAP_HOST = os.environ.get("IMAP_HOST", "")


class _FonteImap:
    """Caixa em servidor próprio (IMAP, ex.: mail.onewayit.com.br). Lê os não lidos da INBOX sem marcar; marca \\Seen ao tratar.
    Entrega cada mensagem no mesmo formato do Graph, para a regra de chamados ser uma só."""
    def __init__(self):
        import imaplib
        porta = int(os.environ.get("IMAP_PORT", "993"))
        self.imap = imaplib.IMAP4_SSL(IMAP_HOST, porta, timeout=30) if porta == 993 else imaplib.IMAP4(IMAP_HOST, porta, timeout=30)
        if porta != 993:
            self.imap.starttls()
        self.imap.login(os.environ.get("IMAP_USER") or os.environ.get("SMTP_USER", ""), os.environ.get("IMAP_PASS") or os.environ.get("SMTP_PASS", ""))
        self.imap.select("INBOX")

    def mensagens(self):
        import email as _email
        from email import policy as _pol
        from email.utils import getaddresses, parseaddr
        typ, dados = self.imap.uid("SEARCH", None, "UNSEEN")
        out = []
        for uid in (dados[0].split() if dados and dados[0] else [])[:20]:
            typ, partes = self.imap.uid("FETCH", uid, "(BODY.PEEK[])")
            bruto = next((p[1] for p in partes if isinstance(p, tuple)), None)
            if not bruto:
                continue
            e = _email.message_from_bytes(bruto, policy=_pol.default)
            nome, end = parseaddr(str(e.get("From", "")))
            corpo = e.get_body(preferencelist=("plain",))
            html = e.get_body(preferencelist=("html",))
            texto = corpo.get_content() if corpo else ""
            if not texto and html:
                texto = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(style|script).*?</\1>|<br\s*/?>|</p>", "\n", html.get_content()))
                import html as _h; texto = _h.unescape(texto)
            anexos = [a for a in e.iter_attachments()]
            inline_img = [p for p in e.walk() if p.get("Content-ID") and p.get_content_maintype() == "image" and p not in anexos]
            out.append({"id": uid.decode(), "subject": str(e.get("Subject", "") or ""),
                        "from": {"emailAddress": {"address": end, "name": nome or end}},
                        "body": {"contentType": "text", "content": texto}, "bodyPreview": texto[:255],
                        "internetMessageId": str(e.get("Message-ID", "") or "") or None,
                        "hasAttachments": bool(anexos or inline_img),
                        "internetMessageHeaders": [{"name": k, "value": str(v)} for k, v in e.items()],
                        "_html": html.get_content() if html else "", "_partes": anexos + inline_img})
        return out

    def lida(self, m):
        self.imap.uid("STORE", m["id"].encode(), "+FLAGS", "(\\Seen)")

    def html(self, m):
        return m.get("_html", "")

    def anexos(self, db, m, msg):
        if not m.get("_partes"):
            return
        pasta = Path(os.environ.get("ANEXOS_DIR", "./data/anexos")) / str(msg.chamado_id)
        pasta.mkdir(parents=True, exist_ok=True)
        fora = []
        for p in m["_partes"]:
            try:
                dados = p.get_payload(decode=True) or b""
            except Exception:
                fora.append(f"{p.get_filename() or 'anexo'} (falha ao ler)"); continue
            nome = p.get_filename() or ("imagem" if p.get_content_maintype() == "image" else "anexo")
            if p.get_content_type() == "message/rfc822" and not nome.lower().endswith(".eml"):
                nome += ".eml"
            _gravar_anexo(db, msg, pasta, nome, dados, p.get_content_type(), p.get("Content-ID"),
                          (p.get_content_disposition() or "inline") == "inline", fora)
        if fora:
            msg.corpo = ((msg.corpo or "") + "\n\nAnexos do e-mail que não entraram: " + "; ".join(fora)).strip()

    def fechar(self):
        try: self.imap.logout()
        except Exception: pass


_RESPOSTA = re.compile(r"^\s*(re|res|resp|enc|fw|fwd|tr|rv|aw|wg)\s*(\[\d+\])?\s*:", re.I)


def e_resposta_ou_encaminhamento(assunto: str, hdrs: dict) -> bool:
    """RE:, RES:, ENC:, FW:, FWD: (e variações de outros idiomas) no assunto. O cabeçalho de resposta sozinho não conta
    (04/11/2026): quem clica em Responder num e-mail antigo e escreve um assunto novo está abrindo um pedido novo."""
    return bool(_RESPOSTA.match(assunto or ""))


def _assunto_base(assunto: str) -> str:
    """Assunto sem RES:/ENC:/[#número] e sem diferença de espaços e maiúsculas, para comparar com o título do chamado."""
    s = re.sub(r"\[#\d+\]", " ", assunto or "")
    while _RESPOSTA.match(s):
        s = _RESPOSTA.sub("", s, count=1)
    return " ".join(s.split()).casefold()[:200]


def chamado_respondido(db, assunto: str, hdrs: dict) -> Chamado | None:
    """E-mail que responde a um e-mail de chamado (In-Reply-To/References) COM O MESMO ASSUNTO do chamado: é resposta,
    mesmo sem RES: no assunto (Outlook de alguns clientes não põe o prefixo). Assunto diferente continua sendo pedido novo
    (regra de 04/11/2026)."""
    ids = set(re.findall(r"<[^<>\s]+>", f"{hdrs.get('in-reply-to', '')} {hdrs.get('references', '')}"))
    if not ids:
        return None
    from models import Mensagem
    achados = db.query(Chamado).filter(Chamado.email_thread.in_(ids)).all()
    achados += db.query(Chamado).join(Mensagem, Mensagem.chamado_id == Chamado.id).filter(Mensagem.email_message_id.in_(ids)).all()
    base = _assunto_base(assunto)
    return next((c for c in achados if base and _assunto_base(c.titulo) == base), None)


def auditar(tipo: str, acao: str, descricao: str = "", usuario=None, usuario_id=None, caminho="", metodo="", resultado=None,
            ip="", detalhe=None, email=""):
    """Grava uma linha em Auditoria › Acessos e alterações (nunca derruba a requisição se o banco falhar)."""
    from models import Auditoria
    db = SessionLocal()
    try:
        if usuario is None and usuario_id:
            usuario = db.get(Usuario, usuario_id)
        db.add(Auditoria(tipo=tipo, acao=acao[:60], descricao=(descricao or "")[:400], caminho=(caminho or "")[:300], metodo=metodo[:10],
                         resultado=resultado, ip=(ip or "")[:64], usuario_id=usuario.id if usuario else None,
                         usuario_nome=(usuario.nome if usuario else "")[:200], usuario_email=((usuario.email if usuario else email) or "")[:200],
                         detalhe=json.dumps(detalhe, ensure_ascii=False)[:6000] if detalhe else None))
        db.commit()
    except Exception as e:
        db.rollback(); log.error("auditoria falhou: %s", e)
    finally:
        db.close()


def limpar_auditoria(dias: int = 365):
    """Apaga da auditoria de acessos/alterações e da de e-mails o que passou de um ano."""
    from models import Auditoria, EnvioEmail
    db = SessionLocal()
    try:
        limite = datetime.utcnow() - timedelta(days=dias)
        a = db.query(Auditoria).filter(Auditoria.em < limite).delete(synchronize_session=False)
        e = db.query(EnvioEmail).filter(EnvioEmail.em < limite).delete(synchronize_session=False)
        db.commit()
        if a or e: log.info("auditoria: %s registro(s) de acesso/alteração e %s de e-mail com mais de %s dias apagados", a, e, dias)
    finally:
        db.close()


RETENCAO_EVIDENCIAS = 15   # dias: prints/arquivos anexados nas verificações de ambiente (pedido de 25/11/2026)


def limpar_evidencias_verificacao(dias: int = RETENCAO_EVIDENCIAS):
    """Apaga as evidências (anexos) das verificações de ambiente com mais de `dias` dias.
    As respostas do formulário e o registro no chamado ficam; a mensagem ganha a nota de que os arquivos expiraram."""
    from pathlib import Path
    from models import Anexo, Formulario
    db = SessionLocal()
    try:
        limite = datetime.utcnow() - timedelta(days=dias)
        msgs = (db.query(Mensagem).join(Chamado, Mensagem.chamado_id == Chamado.id).join(Formulario, Chamado.formulario_id == Formulario.id)
                .filter(Formulario.uso == "verificacao", Mensagem.canal == "formulario", Mensagem.criado_em < limite).all())
        n_arq = n_msg = 0
        hoje = (datetime.utcnow() - FUSO_BR).strftime("%d/%m/%Y")
        for m in msgs:
            anexos = db.query(Anexo).filter(Anexo.mensagem_id == m.id).all()
            if not anexos:
                continue
            for a in anexos:
                try: Path(a.caminho).unlink(missing_ok=True)
                except OSError as e: log.warning("evidência %s: não apagou o arquivo (%s)", a.id, e)
                db.delete(a); n_arq += 1
            m.corpo = (m.corpo or "") + f"\nEvidências apagadas em {hoje} (retenção de {dias} dias)."
            n_msg += 1
        db.commit()
        if n_arq: log.info("verificações: %s evidência(s) de %s verificação(ões) com mais de %s dias apagadas", n_arq, n_msg, dias)
        return n_arq
    finally:
        db.close()


def _aviso_remetente(para: str, assunto: str, titulo: str, texto: str):
    """Resposta automática ao remetente (sem cadastro, resposta/encaminhamento), com botão do WhatsApp."""
    corpo = texto_html(texto) + (f"<br><br><a href='{WHATSAPP_ATENDIMENTO}' style='display:inline-block;background:#25D366;color:#fff;"
                                 "padding:11px 20px;border-radius:8px;text-decoration:none;font-weight:700'>Falar no WhatsApp</a>")
    enviar_email(para, assunto if _RESPOSTA.match(assunto or "") else f"Re: {assunto}", titulo, corpo)


_MAILTO = re.compile(r"(\S*)\s?<mailto:([^>\s?]+)[^>\s]*>", re.I)


def _mailto_visivel(m) -> str:
    """"@Fulano<mailto:fulano@x>" vira "@Fulano (fulano@x)": o e-mail fica sempre visível no corpo (05/11/2026).
    Se o texto antes já é o próprio endereço ("fulano@x<mailto:fulano@x>"), só tira o mailto."""
    antes, end = m.group(1), unquote(m.group(2))
    return antes if end.lower() in antes.lower() else f"{antes} ({end})"
_ALT_IMAGEM = re.compile(r"\[[^\[\]]*(?:Descrição gerada automaticamente|Description automatically generated|conteúdo gerado por IA)[^\[\]]*\]\s*(?:<https?://[^>\s]+>)?", re.I)


def limpar_texto_email(t: str) -> str:
    """O Outlook, ao converter o e-mail em texto, deixa "@Fulano<mailto:fulano@x>" e a descrição das imagens da assinatura
    ("[Desenho de um círculo Descrição gerada automaticamente] <https://…>"): o mailto vira o endereço entre parênteses,
    a descrição da imagem sai, o resto fica como veio."""
    if not t:
        return t
    t = _ALT_IMAGEM.sub("", _MAILTO.sub(_mailto_visivel, t))
    t = re.sub(r"[ \t]+\n", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


_TOKEN_IMG = re.compile(r"⟦imagem:([^⟧]+)⟧")


def imagens_no_texto(texto: str, html: str) -> str:
    """O texto do Outlook troca cada imagem do corpo pela descrição entre colchetes ("[Logotipo Descrição gerada…]") ou por
    "[cid:…]". Com o HTML do mesmo e-mail, cada uma vira ⟦imagem:cid⟧, que a tela troca pela imagem (04/11/2026)."""
    if not texto:
        return texto
    texto = re.sub(r"\[cid:([^\]\s]+)\]", lambda m: f"⟦imagem:{m.group(1)}⟧", texto)
    norm = lambda x: re.sub(r"\s+", " ", unescape(x or "")).strip()
    for tag in re.findall(r"<img\b[^>]*>", html or "", re.I):
        cid = re.search(r'src\s*=\s*["\']cid:([^"\']+)["\']', tag, re.I)
        alt = re.search(r'alt\s*=\s*"([^"]*)"|alt\s*=\s*\'([^\']*)\'', tag, re.I)
        if not cid or not alt:
            continue
        a = norm(alt.group(1) or alt.group(2))
        if not a:
            continue
        padrao = r"\[" + r"\s+".join(map(re.escape, a.split(" "))) + r"\s*\](?:\s*<https?://[^>\s]+>)?"
        texto = re.sub(padrao, f"⟦imagem:{cid.group(1)}⟧", texto, count=1)
    return texto


def sem_imagens(texto: str) -> str:
    """Para e-mail e listas: o marcador da imagem vira [imagem]."""
    return _TOKEN_IMG.sub("[imagem]", texto or "")


CAIXAS_SAC = {"suporte@onewayit.com.br"}


def _observadores_do_email(db, ch: Chamado, m: dict, autor: Usuario) -> list[Usuario]:
    """Quem estava em Para/Cc do e-mail que abriu o chamado entra como observador (como no GLPI), para receber os avisos.
    Só quem já tem cadastro ativo e não é da OneWay IT (o time interno recebe pelos avisos da equipe); a caixa do SAC fica de fora."""
    from models import Participante
    enderecos = {(r.get("emailAddress") or {}).get("address", "").strip().lower()
                 for r in (m.get("toRecipients") or []) + (m.get("ccRecipients") or [])}
    enderecos -= CAIXAS_SAC | {autor.email.lower(), ""}
    saida = []
    for u in db.query(Usuario).filter(func.lower(Usuario.email).in_(enderecos), Usuario.ativo == True).all() if enderecos else []:
        if u.interno or u.id == autor.id:
            continue
        db.add(Participante(chamado_id=ch.id, usuario_id=u.id, papel="observador")); saida.append(u)
    if saida:
        db.flush(); db.refresh(ch)
    return saida


def ler_caixa_sac():
    """Lê e-mails não lidos da caixa do SAC (Microsoft 365 pelo Graph, ou servidor próprio por IMAP) e transforma em chamados ou acompanhamentos."""
    conf = cfg("email_entrada")
    if conf.get("modo") == "imap":
        if not IMAP_HOST:
            conf["ultimo_erro"] = "modo IMAP sem IMAP_HOST no .env"; salvar_cfg("email_entrada", conf); return
        try:
            fonte = _FonteImap()
            lista = fonte.mensagens()
        except Exception as e:
            conf["ultimo_erro"] = f"{datetime.now() - timedelta(hours=3):%d/%m %H:%M} · IMAP: {e}"[:300]; salvar_cfg("email_entrada", conf); return
        conf["conta"] = os.environ.get("IMAP_USER") or os.environ.get("SMTP_USER", "")
    else:
        try:
            token, base = _graph_token()
        except Exception as e:
            conf["ultimo_erro"] = f"{datetime.now():%d/%m %H:%M} · token: {e}"[:300]; salvar_cfg("email_entrada", conf); return
        if not token:
            aviso = ("caixa não conectada: clique em “Conectar com a Microsoft” e entre com a conta da caixa" if conf.get("modo") == "oauth"
                     else "faltam tenant, ID do aplicativo, segredo ou caixa")
            if conf.get("ativo") and conf.get("ultimo_erro") != aviso:
                conf["ultimo_erro"] = aviso; salvar_cfg("email_entrada", conf)
            return
        h = {"Authorization": f"Bearer {token}"}
        fonte = _FonteGraph(base, h)
        lista = fonte.mensagens()
    db = SessionLocal()
    try:
        for m in lista:
            remetente = (m.get("from") or {}).get("emailAddress", {}).get("address", "").lower()
            assunto = m.get("subject") or "(sem assunto)"
            hdrs = {x["name"].lower(): x["value"] for x in (m.get("internetMessageHeaders") or [])}
            if "multipart/report" in hdrs.get("content-type", "") or remetente.startswith(("microsoftexchange", "postmaster", "mailer-daemon")):
                try:
                    marcar_nao_entregue((m.get("body") or {}).get("content", ""), assunto)
                except Exception:
                    log.exception("caixa: aviso de não entrega")
            if "noreply" in remetente or "no-reply" in remetente or hdrs.get("auto-submitted", "no") != "no":
                fonte.lida(m); continue
            corpo = m.get("bodyPreview") or ""
            if (m.get("body") or {}).get("contentType") == "text":
                corpo = m["body"]["content"]
            if "[" in corpo:   # imagens no corpo: o HTML diz qual imagem é qual descrição
                try:
                    html_corpo = fonte.html(m)
                except Exception:
                    html_corpo = ""
                corpo = imagens_no_texto(corpo, html_corpo)
            corpo = limpar_texto_email(re.sub(r"\[cid:[^\]]+\]", "", corpo.split("\n-----")[0]))[:20000]

            def lida():   # marca antes de responder: se a marcação falhar, não manda o aviso de novo a cada leitura
                fonte.lida(m)
            usuario = db.query(Usuario).filter(Usuario.email == remetente).first()
            if not usuario:
                dominio = remetente.split("@")[-1]
                emp = next((e for e in db.query(Empresa).filter(Empresa.ativo == True).all()
                            if dominio in [d.strip().lower() for d in (e.dominios or "").split(",") if d.strip()]), None)
                if not emp:
                    lida(); log.info("caixa: %s sem cadastro, avisado", remetente)
                    _aviso_remetente(remetente, assunto, "Cadastro não encontrado", conf.get("msg_sem_cadastro") or PADROES["email_entrada"]["msg_sem_cadastro"])
                    continue
                nome = (m.get("from") or {}).get("emailAddress", {}).get("name") or remetente
                usuario = Usuario(empresa_id=emp.id, nome=nome_exibicao(nome, emp) or nome, email=remetente, senha_hash=hash_senha(uuid.uuid4().hex), perfil=Perfil.cliente)
                from models import PerfilAcesso
                usuario.perfis = db.query(PerfilAcesso).filter(PerfilAcesso.nome == "Cliente").all()
                usuario.login = sugerir_login(usuario, {l.lower() for (l,) in db.query(Usuario.login).filter(Usuario.login != None)})
                db.add(usuario); db.flush()
                email_boas_vindas(usuario)
            num = re.search(r"\[#(\d+)\]", assunto)
            ch = db.get(Chamado, int(num.group(1))) if num else None
            if not ch:
                ch = chamado_respondido(db, assunto, hdrs)   # resposta sem RES: no assunto (17/11/2026, chamado 48414)
            # respostas aos avisos ([#número]) só viram acompanhamento se a opção estiver ligada (padrão: desligada, aviso não se responde)
            vira_acompanhamento = bool(conf.get("respostas_acompanhamento") and ch and (ch.empresa_id == usuario.empresa_id or usuario.interno))
            if not vira_acompanhamento and conf.get("bloquear_respostas", True) and (num or ch or e_resposta_ou_encaminhamento(assunto, hdrs)):
                lida(); log.info("caixa: resposta/encaminhamento de %s (%s, chamado %s), não abriu chamado", remetente, assunto, ch.id if ch else "-")
                if ch:   # 17/11/2026: chamado já cadastrado → nada entra nele; o cliente é orientado a pedir notícias pelo WhatsApp
                    texto = (conf.get("msg_resposta_chamado") or PADROES["email_entrada"]["msg_resposta_chamado"]).replace("{numero}", str(ch.id))
                    _aviso_remetente(remetente, assunto, f"Chamado #{ch.id} já registrado", texto)
                else:
                    _aviso_remetente(remetente, assunto, "Mensagem não registrada", conf.get("msg_resposta") or PADROES["email_entrada"]["msg_resposta"])
                continue
            if vira_acompanhamento:
                msg = Mensagem(chamado_id=ch.id, autor_id=usuario.id, corpo=corpo, canal="email", email_message_id=m.get("internetMessageId"))
                db.add(msg); db.flush(); fonte.anexos(db, m, msg)
                if ch.status in (Status.aguardando_cliente, Status.resolvido) and not usuario.interno:
                    volta = Status.planejado if ch.fixo_planejado else Status.em_atendimento
                    registrar_evento(db, ch, "status", f"{ch.status_label} → {STATUS_LABEL[volta.value]} (resposta do cliente)", usuario)
                    ch.status = volta
                registrar_evento(db, ch, "mensagem", "acompanhamento por e-mail", usuario)
                notificar(ch, "Novo acompanhamento", f"<b>{escape(usuario.nome)}</b> respondeu por e-mail.", autor=usuario, citacao=corpo)
            else:
                ch = Chamado(empresa_id=usuario.empresa_id, solicitante_id=usuario.id, titulo=assunto[:200], origem="email",
                             tipo="incidente", urgencia="media", impacto="baixa", prioridade=calcular_prioridade("media", "baixa"),
                             email_thread=m.get("internetMessageId"), origem_dispositivo="E-mail")
                aplicar_sla(ch); db.add(ch); db.flush()
                msg = Mensagem(chamado_id=ch.id, autor_id=usuario.id, corpo=corpo, canal="email", email_message_id=m.get("internetMessageId"))
                db.add(msg); db.flush(); fonte.anexos(db, m, msg)
                registrar_evento(db, ch, "abertura", "aberto por e-mail", usuario)
                obs = []   # 11/11/2026: observadores do cliente só manuais (Participantes); Para/Cc do e-mail não entram mais sozinhos
                aplicar_regras(db, ch, usuario)
                avisar_equipe(db, ch, usuario)
                notificar(ch, "Chamado registrado", f"Recebemos sua solicitação por e-mail. Ela recebeu o número <b>#{ch.id}</b>."
                          + aviso_fora_do_expediente(ch.aberto_em, empresa_id=ch.empresa_id), publico=True, para=[usuario] + obs)
            fonte.lida(m)
        db.commit()
        conf = cfg("email_entrada"); conf["ultima_leitura"] = f"{datetime.now() - timedelta(hours=3):%d/%m/%Y %H:%M}"; conf["ultimo_erro"] = ""
        if conf.get("modo") == "imap": conf["conta"] = os.environ.get("IMAP_USER") or os.environ.get("SMTP_USER", "")
        salvar_cfg("email_entrada", conf)
    except Exception as e:
        db.rollback(); log.exception("caixa sac: %s", e)
        conf = cfg("email_entrada"); conf["ultimo_erro"] = f"{datetime.now() - timedelta(hours=3):%d/%m %H:%M} · {e}"[:300]; salvar_cfg("email_entrada", conf)
    finally:
        db.close(); fonte.fechar()


# ---------------- Matrix (opcional) ----------------
MATRIX_ON = os.environ.get("MATRIX_ENABLED", "false").lower() == "true"
MX = os.environ.get("MATRIX_INTERNAL_URL", "")
MX_NAME = os.environ.get("MATRIX_SERVER_NAME", "")
_bot = {"token": None}

def _mx_bot():
    if _bot["token"]:
        return _bot["token"]
    r = httpx.post(f"{MX}/_matrix/client/v3/login", json={"type": "m.login.password",
        "identifier": {"type": "m.id.user", "user": os.environ["MATRIX_BOT_USER"]},
        "password": os.environ["MATRIX_BOT_PASSWORD"], "initial_device_display_name": "central"}, timeout=20)
    r.raise_for_status(); _bot["token"] = r.json()["access_token"]; return _bot["token"]

def matrix_localpart(u: Usuario) -> str:
    return u.email.split("@")[0].lower().replace(".", "_")[:60] + f"_{u.id}"

def matrix_registrar(u: Usuario, senha: str):
    """Cria a conta Matrix do usuário com a mesma senha do portal (shared secret)."""
    if not MATRIX_ON:
        return
    try:
        local = matrix_localpart(u)
        nonce = httpx.get(f"{MX}/_synapse/admin/v1/register", timeout=20).json()["nonce"]
        mac = hmac.new(os.environ["MATRIX_REG_SECRET"].encode(), digestmod=hashlib.sha1)
        for part in (nonce, local, senha):
            mac.update(part.encode()); mac.update(b"\x00")
        mac.update(b"notadmin")
        r = httpx.post(f"{MX}/_synapse/admin/v1/register", json={"nonce": nonce, "username": local, "password": senha,
                       "displayname": u.nome, "admin": False, "mac": mac.hexdigest()}, timeout=20)
        if r.status_code in (200, 400):
            u.matrix_user = f"@{local}:{MX_NAME}"
    except Exception as e:
        log.error("matrix registrar: %s", e)

def matrix_sala(ch: Chamado):
    if not MATRIX_ON or ch.matrix_room:
        return
    try:
        tok = _mx_bot(); h = {"Authorization": f"Bearer {tok}"}
        convites = [u.matrix_user for u in (ch.solicitante, ch.tecnico) if u and u.matrix_user]
        r = httpx.post(f"{MX}/_matrix/client/v3/createRoom", headers=h, json={
            "name": f"Chamado #{ch.id} · {ch.titulo}", "room_alias_name": f"chamado-{ch.id}", "preset": "private_chat",
            "invite": convites, "initial_state": [{"type": "m.room.history_visibility", "state_key": "", "content": {"history_visibility": "shared"}}]}, timeout=30)
        if r.status_code == 400 and "M_ROOM_IN_USE" in r.text:
            a = quote(f"#chamado-{ch.id}:{MX_NAME}", safe="")
            ch.matrix_room = httpx.get(f"{MX}/_matrix/client/v3/directory/room/{a}", headers=h, timeout=20).json().get("room_id")
        else:
            r.raise_for_status(); ch.matrix_room = r.json()["room_id"]
    except Exception as e:
        log.error("matrix sala: %s", e)

def matrix_convidar(ch: Chamado, u: Usuario):
    if not (MATRIX_ON and ch.matrix_room and u.matrix_user):
        return
    try:
        httpx.post(f"{MX}/_matrix/client/v3/rooms/{ch.matrix_room}/invite", headers={"Authorization": f"Bearer {_mx_bot()}"},
                   json={"user_id": u.matrix_user}, timeout=20)
    except Exception as e:
        log.error("matrix convidar: %s", e)

def matrix_login(u: Usuario, senha: str):
    """Troca a senha do portal por um token Matrix para o chat embutido."""
    if not (MATRIX_ON and u.matrix_user):
        return None
    try:
        r = httpx.post(f"{MX}/_matrix/client/v3/login", json={"type": "m.login.password",
            "identifier": {"type": "m.id.user", "user": u.matrix_user}, "password": senha}, timeout=20)
        return r.json().get("access_token") if r.status_code == 200 else None
    except Exception:
        return None

def matrix_transcricao(ch: Chamado):
    if not (MATRIX_ON and ch.matrix_room):
        return []
    try:
        r = httpx.get(f"{MX}/_matrix/client/v3/rooms/{ch.matrix_room}/messages", params={"dir": "b", "limit": 500},
                      headers={"Authorization": f"Bearer {_mx_bot()}"}, timeout=30)
        out = []
        for e in reversed(r.json().get("chunk", [])):
            if e.get("type") == "m.room.message":
                out.append((datetime.utcfromtimestamp(e["origin_server_ts"] / 1000), e["sender"], e["content"].get("body", "")))
        return out
    except Exception as e:
        log.error("matrix transcrição: %s", e); return []
