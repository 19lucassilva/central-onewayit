"""Avisos da equipe no WhatsApp pela Evolution API (docker à parte em /opt/evolution, rede servicedesk_default).

Chamado novo → grupo da equipe; SLA em 75% e SLA estourado → grupo da equipe com @ do técnico; resumo diário dos
estourados → grupo da gestão. Tudo passa pela fila AvisoWhatsapp: um aviso por chamado e tipo, enviado com intervalo
entre mensagens e guardado enquanto o WhatsApp estiver desconectado. Configuração › Notificações › WhatsApp.
"""
import logging, os, re, time, unicodedata
from datetime import datetime, timedelta

import httpx

import services as S
from models import AvisoWhatsapp, Categoria, Chamado, Grupo, PRIORIDADE_LABEL, SessionLocal, Status

log = logging.getLogger("central")
EVO_URL = os.environ.get("EVOLUTION_URL", "http://evolution-api:8080").rstrip("/")
EVO_KEY = os.environ.get("EVOLUTION_KEY", "")
INSTANCIA = "central"
CORRENDO = (Status.novo, Status.em_atendimento)   # Pendente e Em atendimento (planejado) ficam de fora: SLA parado
PARADOS = (Status.planejado, Status.aguardando_cliente)

PADRAO = {"ativo": False, "ativado_em": "", "limite": 75, "limite_resposta": 50, "comercial_ini": 8, "comercial_fim": 18, "segurar_fora_expediente": True, "intervalo": 4,
          "eventos": {"novo": True, "sla75": True, "resp50": True, "estouro": True, "resumo": True, "fechamento": True, "pendente": True,
                      "lembrete_fechamento": True, "atribuicao": True},
          "grupos": {},              # id do grupo da Central → nome do grupo no WhatsApp ("nenhum" = sem aviso)
          "padrao": "",              # grupo do WhatsApp para equipes sem grupo próprio
          "resumo_grupo": "",        # grupo da operação: resumo diário e avisos de SLA de todas as equipes
          "resumo_hora": "08:30",
          "cobrar_pendente_dias": [2, 5],   # dias corridos no Pendente em que a Lia cobra o técnico
          "lembrete_fechamento_horas": [8, 11],   # dia do prazo das horas do mês: lembra quem não confirmou
          "sincronizado_em": "", "sinc_resumo": "", "sinc_por": ""}   # último "Sincronizar" da tela


def conf(db=None) -> dict:
    c = {**PADRAO, **S.cfg("whatsapp", db)}
    c["eventos"] = {**PADRAO["eventos"], **c.get("eventos", {})}
    return c


# ---------------- Evolution API ----------------
def _api(metodo: str, caminho: str, **kw):
    r = httpx.request(metodo, f"{EVO_URL}{caminho}", headers={"apikey": EVO_KEY}, timeout=20, **kw)
    r.raise_for_status()
    j = r.json() if r.content else {}
    if "/message/send" in caminho:
        marcar_enviada(j)
    return j


CHAVE_ENVIADAS = "wa_enviadas_central"


def marcar_enviada(resp) -> None:
    """Guarda o id de cada mensagem que a própria Central mandou (Lia, avisos, comunicados, tela de Conversas).
    Assim, quando o contato escreve, dá para saber se alguém da equipe falou com ele pelo celular ou se foi a Central."""
    try:
        wid = ((resp or {}).get("key") or {}).get("id")
        if not wid:
            return
        ids = S.cfg(CHAVE_ENVIADAS).get("ids") or []
        S.salvar_cfg(CHAVE_ENVIADAS, {"ids": (ids + [wid])[-800:]})
    except Exception as e:
        log.warning("guardar id enviado: %s", e)


def enviadas_pela_central() -> set:
    return set(S.cfg(CHAVE_ENVIADAS).get("ids") or [])


def estado() -> str:
    """open · connecting · close · indisponivel (Evolution fora do ar)."""
    try:
        return _api("GET", f"/instance/connectionState/{INSTANCIA}").get("instance", {}).get("state", "close")
    except Exception:
        return "indisponivel"


def numero_conectado() -> str:
    try:
        for i in _api("GET", "/instance/fetchInstances", params={"instanceName": INSTANCIA}):
            return (i.get("ownerJid") or "").split("@")[0]
    except Exception:
        pass
    return ""


def qrcode() -> str:
    """Imagem do QR code (data:image/png;base64,…) para ler no WhatsApp do chip."""
    return _api("GET", f"/instance/connect/{INSTANCIA}").get("base64", "")


def desconectar():
    _api("DELETE", f"/instance/logout/{INSTANCIA}")


_grupos_cache: list = [None, []]


def grupos_whatsapp(forcar: bool = False) -> list[dict]:
    """Grupos de que o número participa: [{"id": "…@g.us", "nome": "Operação Cliente X"}]. Guardado por 5 min."""
    if not forcar and _grupos_cache[0] and (datetime.utcnow() - _grupos_cache[0]).total_seconds() < 300:
        return _grupos_cache[1]
    try:
        itens = _api("GET", f"/group/fetchAllGroups/{INSTANCIA}", params={"getParticipants": "false"})
        _grupos_cache[:] = [datetime.utcnow(), sorted(({"id": g["id"], "nome": g.get("subject") or g["id"]} for g in itens),
                                                       key=lambda g: g["nome"].lower())]
    except Exception as e:
        log.warning("WhatsApp: não foi possível listar os grupos: %s", e)
    return _grupos_cache[1]


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _chave(nome: str) -> str:
    """Nome do grupo para comparar: sem acento, caixa e o prefixo "OneWay -" ("OneWay - Operação Cliente X" = "Operação Cliente X")."""
    return re.sub(r"^via ?3 ", "", _norm(nome))


def grupo_real(nome: str) -> str:
    """Nome exato do grupo no WhatsApp que corresponde ao digitado (ou "" se o número não está nele)."""
    alvo = _chave(nome)
    return next((g["nome"] for g in grupos_whatsapp() if _chave(g["nome"]) == alvo), "") if alvo else ""


def jid_do_grupo(nome: str) -> str:
    """Nome do grupo (como está no WhatsApp) → JID. Aceita o JID direto."""
    if not nome:
        return ""
    if nome.endswith("@g.us"):
        return nome
    alvo = _chave(nome)
    return next((g["id"] for g in grupos_whatsapp() if _chave(g["nome"]) == alvo), "")


def info_grupos() -> list[dict]:
    """Grupos do número com participantes e se a Lia é admin/dona (para a tela de grupos)."""
    eu, out = numero_conectado(), []
    try:
        itens = _api("GET", f"/group/fetchAllGroups/{INSTANCIA}", params={"getParticipants": "true"})
    except Exception as e:
        log.warning("WhatsApp: não foi possível listar os grupos: %s", e)
        return []
    for g in itens:
        ps = g.get("participants") or []
        minha = next((p for p in ps if (p.get("phoneNumber") or p.get("id", "")).split("@")[0] == eu), {})
        out.append({"id": g["id"], "nome": g.get("subject") or g["id"], "participantes": len(ps), "admin": bool(minha.get("admin")),
                    "dona": minha.get("admin") == "superadmin", "so_admins": bool(g.get("announce"))})
    return sorted(out, key=lambda g: g["nome"].lower())


def criar_grupo(nome: str, numeros: list[str], admins: list[str], descricao: str = "") -> str:
    """Cria o grupo com a Lia como dona (sempre pode enviar) e promove a admin quem foi marcado. Devolve o JID."""
    nums = [numero_whatsapp(n) for n in numeros if n]
    r = _api("POST", f"/group/create/{INSTANCIA}", json={"subject": nome[:100], "description": descricao, "participants": nums})
    jid = r.get("id") or (r.get("groupMetadata") or {}).get("id", "")
    adm = [numero_whatsapp(n) for n in admins if n and n in numeros]
    if jid and adm:
        try:
            _api("POST", f"/group/updateParticipant/{INSTANCIA}", params={"groupJid": jid}, json={"action": "promote", "participants": adm})
        except Exception as e:
            log.warning("WhatsApp: grupo %s criado, mas não promoveu os admins: %s", nome, e)
    _grupos_cache[0] = None
    return jid


def apagar_grupo(jid: str):
    """O WhatsApp não apaga grupo: a Lia (admin) tira todos os participantes e sai; o grupo deixa de existir para eles."""
    g = _api("GET", f"/group/findGroupInfos/{INSTANCIA}", params={"groupJid": jid})
    eu = numero_conectado()
    outros = [p["id"] for p in g.get("participants", []) if (p.get("phoneNumber") or p.get("id", "")).split("@")[0] != eu]
    if outros:
        _api("POST", f"/group/updateParticipant/{INSTANCIA}", params={"groupJid": jid}, json={"action": "remove", "participants": outros})
    _api("DELETE", f"/group/leaveGroup/{INSTANCIA}", params={"groupJid": jid})
    _grupos_cache[0] = None


_bloqueio: dict = {}


def bloqueio(jid: str) -> str:
    """Motivo de o número não conseguir escrever no grupo ("" = pode). Grupo "só administradores enviam" e a Lia
    não é admin: o WhatsApp aceita o envio e descarta a mensagem sem erro. Guardado por 5 min."""
    if not jid.endswith("@g.us"):
        return ""
    hit = _bloqueio.get(jid)
    if hit and (datetime.utcnow() - hit[0]).total_seconds() < 300:
        return hit[1]
    motivo = ""
    try:
        g = _api("GET", f"/group/findGroupInfos/{INSTANCIA}", params={"groupJid": jid})
        eu = numero_conectado()
        if g.get("announce") and not any((p.get("phoneNumber") or p.get("id", "")).split("@")[0] == eu and p.get("admin")
                                          for p in g.get("participants", [])):
            motivo = f"o grupo “{g.get('subject')}” só deixa administradores enviarem: torne o número da Lia administrador"
    except Exception as e:
        log.warning("WhatsApp: não consegui ler o grupo %s: %s", jid, e)
    _bloqueio[jid] = (datetime.utcnow(), motivo)
    return motivo


def enviar(jid: str, texto: str, mencoes: list[str] | None = None):
    motivo = "cópia interna (MODO_COPIA): não envia WhatsApp" if S.MODO_COPIA else bloqueio(jid)
    if motivo:
        raise RuntimeError(motivo)
    corpo = {"number": jid, "text": texto}
    if mencoes:
        corpo["mentioned"] = mencoes
    _api("POST", f"/message/sendText/{INSTANCIA}", json=corpo)


def sincronizar(db, u=None) -> dict:
    """Botão "Sincronizar" (Notificações › WhatsApp): confere a conexão, relê os grupos do número, confere o vínculo
    de cada equipe e manda na hora o que estiver na fila. Guarda quando foi e o resultado para mostrar na tela."""
    c = conf(db)
    est = estado()
    grupos = grupos_whatsapp(forcar=True) if est == "open" else []
    if grupos:   # acerta para o nome exato do WhatsApp o que foi digitado sem o "OneWay -"
        for k, v in list(c["grupos"].items()):
            if v and _norm(v) != "nenhum" and grupo_real(v):
                c["grupos"][k] = grupo_real(v)
        for k in ("padrao", "resumo_grupo"):
            if c[k] and grupo_real(c[k]):
                c[k] = grupo_real(c[k])
    nomes = {_chave(g["nome"]) for g in grupos}
    ligados = [v for v in c["grupos"].values() if v and _norm(v) != "nenhum"]
    achados = sum(1 for v in ligados if _chave(v) in nomes)
    _bloqueio.clear()
    travados = [g["nome"] for g in grupos if bloqueio(g["id"])]
    antes = db.query(AvisoWhatsapp).filter(AvisoWhatsapp.enviado_em == None).count()
    if est == "open" and c["ativo"]:
        enviar_fila(db, c)
    depois = db.query(AvisoWhatsapp).filter(AvisoWhatsapp.enviado_em == None).count()
    rot = {"open": "conectado", "connecting": "conectando", "close": "desconectado", "indisponivel": "Evolution fora do ar"}.get(est, est)
    resumo = (f"{rot} · {len(grupos)} grupo{'s' if len(grupos) != 1 else ''} no WhatsApp · {achados} de {len(ligados)} equipes ligadas"
              + (f" · {antes - depois} aviso(s) enviado(s)" if antes != depois else "") + (f" · {depois} na fila" if depois else "")
              + (f" · sem permissão para enviar em: {', '.join(travados)} (torne o número administrador)" if travados else ""))
    c["sincronizado_em"] = datetime.utcnow().isoformat(timespec="seconds")
    c["sinc_resumo"], c["sinc_por"] = resumo, (u.nome_pessoa if u else "")
    S.salvar_cfg("whatsapp", c, db)
    return {"ok": est == "open", "resumo": resumo}


# ---------------- texto dos avisos ----------------
TEXTO_APRESENTACAO = ("👋 Olá, equipe! Eu sou a *Lia*, a assistente da Central de Atendimento da OneWay IT.\n\n"
                      "Vou avisar aqui os *chamados novos* desta equipe e quando o *SLA* de algum estiver perto de vencer "
                      "ou vencer, marcando o técnico responsável.\n\nBom trabalho! 💪")

def numero(tel: str | None) -> str:
    """Telefone do cadastro → número do WhatsApp com DDI (31 99999-9999 → 5531999999999)."""
    d = re.sub(r"\D", "", tel or "")
    if len(d) in (10, 11):
        d = "55" + d
    return d if len(d) >= 12 else ""


_jids: dict = {}


def numero_whatsapp(n: str) -> str:
    """Número como o WhatsApp registrou: celulares antigos de MG ficam sem o 9 (5531971896302 → 553171896302).
    Pergunta à Evolution uma vez por número; se não der, usa o do cadastro."""
    if not n or n in _jids:
        return _jids.get(n, n)
    try:
        r = _api("POST", f"/chat/whatsappNumbers/{INSTANCIA}", json={"numbers": [n]})
        if r and r[0].get("exists") and r[0].get("jid"):
            _jids[n] = r[0]["jid"].split("@")[0]
            return _jids[n]
    except Exception as e:
        log.warning("WhatsApp: não consegui conferir o número %s: %s", n, e)
    return n


def _quem(u) -> tuple[str, list[str]]:
    """"@5531…" para marcar no grupo (o WhatsApp mostra o nome), ou só o nome se o técnico não tiver celular no cadastro."""
    if not u:
        return "_sem técnico_", []
    n = numero_whatsapp(numero(u.telefone))
    return (f"@{n}", [n]) if n else (u.nome_pessoa, [])


def _hora(dt: datetime) -> str:
    return (dt - S.FUSO_BR).strftime("%d/%m %H:%M") if dt else "—"


def _duracao(minutos: int) -> str:
    h, m = divmod(max(0, int(minutos)), 60)
    return f"{h}h{m:02d}" if h else f"{m} min"


def _cabeca(ch: Chamado) -> str:
    sol = ch.solicitante.nome_pessoa if ch.solicitante else "—"
    return f"*Cliente:* {ch.empresa.nome if ch.empresa else '—'}\n*Solicitante:* {sol}\n*Assunto:* {ch.titulo}"


def texto_novo(ch: Chamado) -> tuple[str, list[str]]:
    quem, men = _quem(ch.tecnico)
    return (f"🆕 *Novo chamado #{ch.id}*\n{_cabeca(ch)}\n*Prioridade:* {PRIORIDADE_LABEL.get(ch.prioridade, ch.prioridade)}"
            f" · *Solução até:* {_hora(ch.sla_solucao_em)}\n*Técnico:* {quem}\n{S.APP_URL}/chamados/{ch.id}", men)


def _tecnico(ch: Chamado, marcar: bool) -> tuple[str, list[str]]:
    """Grupo da equipe: @ do técnico (ele é notificado). Grupo da operação: só o nome, sem notificar o técnico."""
    if marcar or not ch.tecnico:
        return _quem(ch.tecnico)
    return f"*{ch.tecnico.nome_pessoa}*", []


def texto_sla75(ch: Chamado, resta: int, marcar: bool = True) -> tuple[str, list[str]]:
    quem, men = _tecnico(ch, marcar)
    return (f"⚠️ *SLA perto de vencer · chamado #{ch.id}*\n{_cabeca(ch)}\nRestam *{_duracao(resta)} úteis* "
            f"(vence {_hora(ch.sla_solucao_em)})\n*Técnico:* {quem}\n{S.APP_URL}/chamados/{ch.id}", men)


def texto_resp50(ch: Chamado, resta: int, marcar: bool = True) -> tuple[str, list[str]]:
    quem, men = _tecnico(ch, marcar)
    return (f"⏱️ *Primeira resposta perto de vencer · chamado #{ch.id}*\n{_cabeca(ch)}\nO cliente ainda não teve retorno. Restam *{_duracao(resta)} úteis* "
            f"para responder (vence {_hora(ch.sla_resposta_em)})\n*Técnico:* {quem}\n{S.APP_URL}/chamados/{ch.id}", men)


def texto_estouro(ch: Chamado, marcar: bool = True) -> tuple[str, list[str]]:
    quem, men = _tecnico(ch, marcar)
    return (f"🔴 *SLA estourado · chamado #{ch.id}*\n{_cabeca(ch)}\nVenceu em *{_hora(ch.sla_solucao_em)}*\n"
            f"*Técnico:* {quem}\n{S.APP_URL}/chamados/{ch.id}", men)


def texto_atribuicao(ch: Chamado, autor=None, motivo: str = "") -> tuple[str, list[str]]:
    eu = ch.tecnico_id and ch.tecnico_id == getattr(autor, "id", None)   # assumiu para si: aparece o nome, sem @
    quem, men = (f"*{ch.tecnico.nome_pessoa}*", []) if eu else _quem(ch.tecnico)
    titulo = f"chegou para a equipe {ch.grupo.nome}" if ch.grupo else "atribuído"
    por = f"\n*Encaminhado por:* {autor.nome_pessoa}" if autor else ""
    if motivo:   # Lia atribuiu sozinha (ninguém assumiu a tempo)
        titulo, por = "atribuído pela Lia", f"\n*Motivo:* {motivo}. Assuma o atendimento ou repasse."
    return (f"📥 *Chamado #{ch.id} {titulo}*\n{_cabeca(ch)}\n*Prioridade:* {PRIORIDADE_LABEL.get(ch.prioridade, ch.prioridade)}"
            f" · *Solução até:* {_hora(ch.sla_solucao_em)}\n*Técnico:* {quem}{por}\n{S.APP_URL}/chamados/{ch.id}", men)


def avisar_atribuicao(db, ch: Chamado, autor=None, grupo: bool = False, motivo: str = ""):
    """Equipe ou técnico definido na tela (um a um ou em massa): aviso no grupo do WhatsApp da equipe, com @ do técnico.
    Quem assumiu para si não é avisado; trocar para a equipe que já recebeu o "novo" não repete; fora do expediente espera,
    e o aviso que ainda estava na fila (novo ou atribuição anterior) é trocado por este, que é o da equipe atual."""
    try:
        c = conf(db)
        if not c["ativo"] or not c["eventos"].get("atribuicao") or ch.status not in CORRENDO + PARADOS:
            return
        if not grupo and ch.tecnico_id == getattr(autor, "id", None):
            return
        destino = _destino(ch, c)
        if not destino:
            return
        avisos = db.query(AvisoWhatsapp).filter(AvisoWhatsapp.chamado_id == ch.id,
                                                (AvisoWhatsapp.tipo == "novo") | AvisoWhatsapp.tipo.like("atrib-%")).all()
        if grupo and any(a.tipo == "novo" and a.destino == destino for a in avisos):
            return
        agora = datetime.utcnow()
        for a in avisos:
            if a.enviado_em is None:
                a.enviado_em, a.erro = agora, "dispensado (substituído pelo aviso de atribuição)"
        apos = None
        if c["segurar_fora_expediente"]:
            inicio = S.somar_horas_uteis(agora, 0, S.expediente_empresa(ch.empresa_id))
            apos = inicio if inicio > agora + timedelta(minutes=1) else None
        n = sum(a.tipo.startswith("atrib-") for a in avisos) + 1
        _enfileirar(db, ch.id, f"atrib-{n}", destino, *texto_atribuicao(ch, autor, motivo), apos=apos)
    except Exception:
        log.exception("WhatsApp: aviso de atribuição do chamado %s", ch.id)


# ---------------- geração e envio ----------------
def _destino(ch: Chamado, c: dict) -> str:
    """Grupo do WhatsApp da equipe do chamado; "nenhum" = essa equipe não recebe aviso (ex.: um cliente sem grupo)."""
    nome = c["grupos"].get(str(ch.grupo_id or ""), "")
    return "" if _norm(nome) == "nenhum" else jid_do_grupo(nome or c["padrao"])


def _avisar_sla(db, ch: Chamado, c: dict, tipo: str, ja: set, *args):
    """SLA perto de vencer / estourado: no grupo da equipe com @ do técnico e uma cópia no grupo da operação (só o nome).
    Equipe "nenhum" (ex.: um cliente sem grupo) não recebe no grupo dela, mas a cópia da operação sai igual."""
    gerar = {"sla75": texto_sla75, "resp50": texto_resp50}.get(tipo, texto_estouro)
    equipe = _destino(ch, c)
    op = jid_do_grupo(c["resumo_grupo"]) if c["resumo_grupo"] else ""
    if equipe and (ch.id, tipo) not in ja:
        _enfileirar(db, ch.id, tipo, equipe, *gerar(ch, *args))
    if op and op != equipe and (ch.id, f"{tipo}-op") not in ja:
        _enfileirar(db, ch.id, f"{tipo}-op", op, *gerar(ch, *args, marcar=False))


def _solucao_total(ch: Chamado) -> int:
    """Prazo de solução em minutos úteis (o da categoria ou o da prioridade), para saber quando chega a 75%."""
    tabela = S.cfg("sla")
    sol = tabela.get(ch.prioridade or "media", tabela["media"])[1]
    cat = ch.categoria
    return (cat.sla_solucao_min if cat and cat.sla_solucao_min else sol) or 0


def _resposta_total(ch: Chamado) -> int:
    """Prazo de primeira resposta em minutos úteis (o da categoria ou o da prioridade)."""
    tabela = S.cfg("sla")
    resp = tabela.get(ch.prioridade or "media", tabela["media"])[0]
    cat = ch.categoria
    return (cat.sla_resposta_min if cat and cat.sla_resposta_min else resp) or 0


def _enfileirar(db, ch_id: int, tipo: str, destino: str, texto: str, mencoes: list[str], apos: datetime | None = None):
    if not destino:
        return
    if db.query(AvisoWhatsapp.id).filter(AvisoWhatsapp.chamado_id == ch_id, AvisoWhatsapp.tipo == tipo).first():
        return
    db.add(AvisoWhatsapp(chamado_id=ch_id, tipo=tipo, destino=destino, texto=texto, mencoes=",".join(mencoes), enviar_apos=apos))
    db.flush()


def gerar_avisos():
    """A cada minuto: chamados novos e SLAs em 75% / estourados desde que os avisos foram ligados."""
    db = SessionLocal()
    try:
        c = conf(db)
        if not c["ativo"] or estado() == "indisponivel":
            return
        agora = datetime.utcnow()
        desde = datetime.fromisoformat(c["ativado_em"]) if c["ativado_em"] else agora
        if desde > agora:   # ligado com data de início (ex.: virada em 01/11): até lá não gera nada
            return
        ja = {(a, t) for a, t in db.query(AvisoWhatsapp.chamado_id, AvisoWhatsapp.tipo).filter(AvisoWhatsapp.criado_em >= desde - timedelta(days=60))}
        if c["eventos"]["novo"]:
            q = db.query(Chamado).filter(Chamado.aberto_em >= max(desde, agora - timedelta(days=1)), Chamado.recorrencia_id == None,
                                         Chamado.glpi_id == None,   # importado do GLPI não avisa
                                         Chamado.status.in_(CORRENDO + PARADOS))
            for ch in q:
                if (ch.id, "novo") in ja:
                    continue
                apos = None
                if c["segurar_fora_expediente"]:
                    inicio = S.somar_horas_uteis(agora, 0, S.expediente_empresa(ch.empresa_id))
                    apos = inicio if inicio > agora + timedelta(minutes=1) else None
                _enfileirar(db, ch.id, "novo", _destino(ch, c), *texto_novo(ch), apos=apos)
        comercial = horario_comercial(c, agora)
        so_empresas = set() if comercial else _empresas_trabalhando(c, agora)   # feriado: só os clientes que trabalham hoje
        if (c["eventos"]["sla75"] or c["eventos"]["estouro"]) and (comercial or so_empresas):
            q = db.query(Chamado).filter(Chamado.status.in_(CORRENDO), Chamado.sla_pausado_em == None,
                                         Chamado.sla_solucao_em != None, Chamado.sla_solucao_em > desde, Chamado.recorrencia_id == None,
                                         Chamado.glpi_id == None)
            for ch in q:
                if not comercial and ch.empresa_id not in so_empresas:
                    continue
                if ch.sla_solucao_em <= agora:
                    if c["eventos"]["estouro"]:
                        _avisar_sla(db, ch, c, "estouro", ja)
                    continue
                if not c["eventos"]["sla75"] or {(ch.id, "sla75"), (ch.id, "sla75-op")} <= ja:
                    continue
                total = _solucao_total(ch)
                resta = S.minutos_uteis_entre(agora, ch.sla_solucao_em, S.expediente_empresa(ch.empresa_id))
                if total and resta <= total * (100 - int(c["limite"])) / 100:
                    _avisar_sla(db, ch, c, "sla75", ja, resta)
        if c["eventos"].get("resp50") and (comercial or so_empresas):   # 28/11/2026: primeira resposta chegando a 50% do prazo, ainda sem resposta da equipe
            q = db.query(Chamado).filter(Chamado.status.in_(CORRENDO), Chamado.sla_pausado_em == None, Chamado.primeira_resposta_em == None,
                                         Chamado.sla_resposta_em != None, Chamado.sla_resposta_em > agora, Chamado.aberto_em > desde,
                                         Chamado.recorrencia_id == None, Chamado.glpi_id == None)
            for ch in q:
                if not comercial and ch.empresa_id not in so_empresas:
                    continue
                if {(ch.id, "resp50"), (ch.id, "resp50-op")} <= ja:
                    continue
                total = _resposta_total(ch)
                resta = S.minutos_uteis_entre(agora, ch.sla_resposta_em, S.expediente_empresa(ch.empresa_id))
                if total and resta <= total * (100 - int(c.get("limite_resposta", 50))) / 100:
                    _avisar_sla(db, ch, c, "resp50", ja, resta)
        if c["eventos"]["resumo"] and c["resumo_grupo"]:
            loc = agora - S.FUSO_BR
            if loc.weekday() < 5 and loc.strftime("%H:%M") >= c["resumo_hora"]:
                tipo = f"resumo-{loc:%Y-%m-%d}"
                if not db.query(AvisoWhatsapp.id).filter(AvisoWhatsapp.chamado_id == 0, AvisoWhatsapp.tipo == tipo).first():
                    texto = texto_resumo(db, loc, desde)
                    if texto:
                        _enfileirar(db, 0, tipo, jid_do_grupo(c["resumo_grupo"]), texto, [])
                    else:   # nada estourado: marca o dia como feito
                        db.add(AvisoWhatsapp(chamado_id=0, tipo=tipo, enviado_em=agora, erro="nenhum estourado"))
        if c["eventos"]["fechamento"]:
            avisar_fechamentos(db, c)
        if c["eventos"]["lembrete_fechamento"]:
            lembrar_fechamento(db, c)
            if comercial:
                lembrar_extras(db)
        if c["eventos"]["pendente"]:
            cobrar_pendentes(db, c, agora)
        db.commit()
        enviar_fila(db, c)
    except Exception:
        log.exception("WhatsApp: falha ao gerar avisos")
        db.rollback()
    finally:
        db.close()


def _hm(minutos: int) -> str:
    h, m = divmod(int(minutos or 0), 60)
    return f"{h}h{m:02d}"


def avisar_fechamentos(db, c: dict | None = None):
    """Fechamento de horas (horas extras dia 28 ao meio-dia, fev 26; horas do mês dia 2): passou o prazo, manda o resumo
    da equipe no WhatsApp particular de quem está em Fechamento › whatsapp_ids (gestão). Um por fechamento e pessoa."""
    import fechamento as FECH
    from models import FechamentoHoras, Usuario
    fc, agora = FECH.conf(db), FECH.agora_local()
    for x in FECH.ciclos(fc, agora - timedelta(days=2)):   # o que venceu nos últimos 2 dias
        if x["prazo"] > agora:
            continue
        destinos = [(f"u{uid}", numero_whatsapp(numero(u.telefone))) for uid in fc["whatsapp_ids"] if (u := db.get(Usuario, uid)) and u.ativo]
        destinos = [(k, n) for k, n in destinos if n and not db.query(AvisoWhatsapp.id).filter(
            AvisoWhatsapp.chamado_id == 0, AvisoWhatsapp.tipo == f"fech-{x['tipo']}-{x['competencia']}-{k}").first()]
        if not destinos:
            continue
        equipe = FECH.equipe(db)
        feitos = {f.usuario_id for f in db.query(FechamentoHoras).filter(FechamentoHoras.tipo == x["tipo"], FechamentoHoras.competencia == x["competencia"])}
        texto = texto_fechamento(db, x, equipe, feitos)
        for k, n in destinos:
            _enfileirar(db, 0, f"fech-{x['tipo']}-{x['competencia']}-{k}", n, texto, [])


def lembrar_fechamento(db, c: dict):
    """Dia do prazo das horas do mês (dia 2, até 12h): lembra no WhatsApp particular quem da equipe ainda não confirmou.
    Um lembrete por horário (8h e 11h); se o das 8h não saiu a tempo, vai só o mais recente."""
    import fechamento as FECH
    from models import FechamentoHoras
    fc, agora = FECH.conf(db), FECH.agora_local()
    x = next(x for x in FECH.ciclos(fc, agora) if x["tipo"] == "mensal")
    if not x["liberado"] or agora.date() != x["prazo"].date() or agora >= x["prazo"]:
        return
    horas = [h for h in c["lembrete_fechamento_horas"] if agora.hour >= int(h) and int(h) < x["prazo"].hour]
    if not horas:
        return
    h = max(horas)
    feitos = {f.usuario_id for f in db.query(FechamentoHoras).filter(FechamentoHoras.tipo == "mensal", FechamentoHoras.competencia == x["competencia"])}
    y, m = map(int, x["competencia"].split("-"))
    for p in FECH.equipe(db):
        n = numero_whatsapp(numero(p.telefone))
        if p.id in feitos or not n:
            continue
        mins = sum(t.minutos for t in FECH.tarefas(db, p.id, x))
        texto = (f"⏰ *Fechamento das horas de {FECH.MESES[m - 1]}/{y}*\n{p.nome_pessoa.split()[0]}, você ainda não confirmou as suas horas do mês.\n"
                 f"Prazo: *hoje, {x['prazo']:%d/%m}, até as {x['prazo'].hour}h*. Lançadas no período: *{_hm(mins)}*.\n"
                 f"Confira e confirme em {S.APP_URL}/fechamento")
        _enfileirar(db, 0, f"lemb-{x['competencia']}-{h}-u{p.id}", n, texto, [])


def lembrar_extras(db):
    """Horas extras pendentes: enquanto o fechamento das horas extras está na janela de alerta (ou liberado pela gestão) e o
    técnico não confirmou, lembra no WhatsApp particular dele de hora em hora, no horário comercial (dias úteis, 8h às 18h), até confirmar."""
    import fechamento as FECH
    from models import FechamentoHoras
    fc, agora = FECH.conf(db), FECH.agora_local()
    if not (fc["expediente_ini"] <= agora.hour <= fc["expediente_fim"]):
        return
    for p in FECH.equipe(db):
        n = numero_whatsapp(numero(p.telefone))
        x = next((x for x in FECH.ciclos_de(db, p) if x["tipo"] == "extras"), None)
        if not (n and x and x["aberto"] and x["em_alerta"]) or FECH.teste(p):
            continue
        if db.query(FechamentoHoras.id).filter(FechamentoHoras.usuario_id == p.id, FechamentoHoras.tipo == "extras",
                                               FechamentoHoras.competencia == x["competencia"]).first():
            continue
        y, m = map(int, x["competencia"].split("-"))
        mins = sum(t.minutos for t in FECH.tarefas(db, p.id, x))
        quando = "hoje" if x["faltam_dias"] == 0 else "amanhã" if x["faltam_dias"] == 1 else f"{x['prazo']:%d/%m}"
        texto = (f"⏰ *Fechamento das horas extras de {FECH.MESES[m - 1]}/{y}*\n{p.nome_pessoa.split()[0]}, você ainda não confirmou as suas horas extras.\n"
                 f"Prazo: *{quando}, até as {x['prazo']:%H:%M}*. Lançadas no período: *{_hm(mins)}*.\n"
                 f"Termine os lançamentos e confirme em {S.APP_URL}/fechamento (este lembrete se repete de hora em hora até a confirmação).")
        _enfileirar(db, 0, f"lembhe-{x['competencia']}-{agora:%Y%m%d%H}-u{p.id}", n, texto, [])


def texto_pendente(ch: Chamado, dias: int, fim: datetime) -> tuple[str, list[str]]:
    quem, men = _quem(ch.tecnico)
    return (f"⏳ *Chamado pendente há {dias} dias · #{ch.id}*\n{_cabeca(ch)}\nAguardando retorno para dar continuidade à tratativa. Verifique o andamento e registre a atualização no chamado.\n"
            f"Sem retorno, ele é *finalizado em {_hora(fim)[:5]}*.\n*Técnico:* {quem}\n{S.APP_URL}/chamados/{ch.id}", men)


def cobrar_pendentes(db, c: dict, agora: datetime):
    """Pendente parado: a Lia cobra o técnico no grupo da equipe (com @) no 2º e no 5º dia; no 7º o chamado é
    finalizado sem retorno (services.finalizar_pendentes). Conta da entrada no Pendente ou da virada, o que for mais tarde."""
    a = S.cfg("automaticas", db)["pendentes"]
    if not a.get("ativo"):
        return
    desde = datetime.fromisoformat(a.get("desde") or "2000-01-01")
    total = int(a.get("dias", 7))
    for ch in db.query(Chamado).filter(Chamado.status == Status.aguardando_cliente, Chamado.sla_pausado_em != None):
        base = max(ch.sla_pausado_em, desde)
        passou = (agora - base).days
        dias = max((int(d) for d in c["cobrar_pendente_dias"] if int(d) <= passou and int(d) < total), default=0)
        if not dias:
            continue
        tipo = f"pend{dias}-{base:%y%m%d%H%M}"   # nova entrada no Pendente = nova cobrança
        if db.query(AvisoWhatsapp.id).filter(AvisoWhatsapp.chamado_id == ch.id, AvisoWhatsapp.tipo == tipo).first():
            continue
        inicio = S.somar_horas_uteis(agora, 0, S.expediente_empresa(ch.empresa_id))   # fora do expediente: segura até o início
        _enfileirar(db, ch.id, tipo, _destino(ch, c), *texto_pendente(ch, dias, base + timedelta(days=total)),
                    apos=inicio if inicio > agora + timedelta(minutes=1) else None)


def texto_fechamento(db, x: dict, equipe: list, feitos: set) -> str:
    import fechamento as FECH
    y, m = map(int, x["competencia"].split("-"))
    mes = f"{FECH.MESES[m - 1]}/{y}"
    linhas, total, sem = [], 0, []
    for p in equipe:
        mins = sum(t.minutos for t in FECH.tarefas(db, p.id, x))
        total += mins
        if mins or x["tipo"] == "mensal":
            linhas.append(f"• {p.nome_pessoa}: *{_hm(mins)}* {'✅' if p.id in feitos else '⏳ não confirmou'}")
        elif p.id not in feitos:
            sem.append(p.nome_pessoa)
    prazo = f"{x['prazo']:%d/%m} às {x['prazo'].hour}h"
    if x["tipo"] == "extras":
        prox = FECH.MESES[m % 12]
        cab = (f"📊 *Fechamento das horas extras · {mes}*\nPeríodo: {x['inicio']:%d/%m} às {x['inicio'].hour}h até {x['fim']:%d/%m} às {x['fim'].hour}h"
               f" · prazo {prazo}")
        rod = f"Horas extras lançadas a partir das {x['fim'].hour}h de {x['fim']:%d/%m} entram no fechamento de {prox}."
    else:
        cab = f"📊 *Horas do mês fechadas · {mes}*\nPeríodo: {x['de']:%d/%m} a {x['ate']:%d/%m} · prazo {prazo}"
        rod = ""
    corpo = "\n".join(linhas) or "Ninguém lançou horas extras no período."
    resumo = f"*Total:* {_hm(total)} · {len(feitos & {p.id for p in equipe})} de {len(equipe)} confirmaram"
    falta = f"\nSem horas e sem confirmar: {', '.join(sem)}" if sem else ""
    return "\n".join(t for t in (cab, "", corpo, "", resumo + falta, rod, f"{S.APP_URL}/fechamento") if t is not None).replace("\n\n\n", "\n\n")


def texto_resumo(db, loc: datetime, desde: datetime | None = None) -> str:
    """SLAs estourados em aberto, só dos chamados abertos na Central desde que os avisos foram ligados (sem os do GLPI)."""
    est = (db.query(Chamado).filter(Chamado.status.in_(CORRENDO), Chamado.sla_pausado_em == None,
                                    Chamado.glpi_id == None, Chamado.recorrencia_id == None, Chamado.aberto_em >= (desde or datetime.min),
                                    Chamado.sla_solucao_em != None, Chamado.sla_solucao_em <= datetime.utcnow())
           .order_by(Chamado.sla_solucao_em).all())
    if not est:
        return ""
    linhas = [f"• #{ch.id} {ch.empresa.nome if ch.empresa else '—'} · {ch.solicitante.nome_pessoa if ch.solicitante else '—'}: {ch.titulo[:60]} "
              f"({ch.tecnico.nome_pessoa if ch.tecnico else 'sem técnico'}), venceu {_hora(ch.sla_solucao_em)}" for ch in est[:30]]
    mais = f"\n…e mais {len(est) - 30}." if len(est) > 30 else ""
    return (f"📋 *SLAs estourados em aberto · {loc:%d/%m}*\n{len(est)} chamado{'s' if len(est) > 1 else ''}:\n"
            + "\n".join(linhas) + mais + f"\n{S.APP_URL}/painel")


def _ainda_vale(db, a: AvisoWhatsapp) -> bool:
    """Aviso que esperou na fila: só sai se ainda fizer sentido (ex.: chamado novo que já foi assumido não avisa)."""
    if a.chamado_id == 0:
        return True
    ch = db.get(Chamado, a.chamado_id)
    if a.tipo.startswith("atrib-"):   # atribuição: enquanto o chamado estiver aberto
        return ch is not None and ch.status in CORRENDO + PARADOS
    if a.tipo.startswith("pend"):   # cobrança de Pendente: só se continua Pendente
        return ch is not None and ch.status == Status.aguardando_cliente
    if not ch or ch.status not in CORRENDO + (PARADOS if a.tipo == "novo" else ()):
        return False
    if a.tipo == "novo":
        return not (a.enviar_apos and ch.tecnico_id and ch.status != Status.novo)
    return not ch.sla_pausado_em


def horario_comercial(c: dict, agora: datetime | None = None, empresa_id: int | None = None) -> bool:
    """28/11/2026: alerta no WhatsApp só sai de segunda a sexta, das 8h às 18h (horário de Brasília), fora dos feriados.
    Com empresa_id, o feriado em que essa empresa trabalha (fechamento.TRABALHA_NO_FERIADO) conta como dia útil (08/12/2026)."""
    from fechamento import FERIADOS, feriado
    loc = (agora or datetime.utcnow()) - S.FUSO_BR
    dia = not feriado(loc.date(), empresa_id) if empresa_id else loc.date() not in FERIADOS
    return loc.weekday() < 5 and dia and int(c.get("comercial_ini", 8)) <= loc.hour < int(c.get("comercial_fim", 18))


def _empresas_trabalhando(c: dict, agora: datetime | None = None) -> set:
    """Num feriado, as empresas que trabalham hoje e estão no horário comercial (vazio em dia útil comum)."""
    from fechamento import TRABALHA_NO_FERIADO
    loc = (agora or datetime.utcnow()) - S.FUSO_BR
    return {e for e in TRABALHA_NO_FERIADO.get(loc.date(), ()) if horario_comercial(c, agora, e)}


def enviar_fila(db, c: dict):
    comercial = horario_comercial(c)
    so_empresas = set() if comercial else _empresas_trabalhando(c)   # feriado: sai só o aviso de chamado de quem trabalha hoje
    if estado() != "open" or not (comercial or so_empresas):   # fora do horário comercial a fila espera o próximo dia útil
        return
    agora = datetime.utcnow()
    q = db.query(AvisoWhatsapp).filter(AvisoWhatsapp.enviado_em == None, AvisoWhatsapp.tentativas < 5,
                                       (AvisoWhatsapp.enviar_apos == None) | (AvisoWhatsapp.enviar_apos <= agora))
    if not comercial:
        q = q.filter(AvisoWhatsapp.chamado_id.in_(db.query(Chamado.id).filter(Chamado.empresa_id.in_(so_empresas))))
    fila = q.order_by(AvisoWhatsapp.criado_em).limit(20).all()
    for i, a in enumerate(fila):
        if not _ainda_vale(db, a):
            a.enviado_em, a.erro = agora, "dispensado (chamado mudou)"
            db.commit(); continue
        if i:
            time.sleep(max(2, int(c["intervalo"])))
        try:
            enviar(a.destino, a.texto, [m for m in (a.mencoes or "").split(",") if m])
            a.enviado_em, a.erro = datetime.utcnow(), None
        except Exception as e:
            a.tentativas = (a.tentativas or 0) + 1
            a.erro = str(e)[:300]
            log.warning("WhatsApp: aviso %s não enviado: %s", a.id, e)
        db.commit()
