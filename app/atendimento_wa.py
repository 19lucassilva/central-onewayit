"""Atendimento de clientes no WhatsApp: caixa de Conversas + Lia (assistente dos clientes) respondendo no número da Central.
A mesma Lia assina os avisos da equipe nos grupos (whatsapp.py) e a triagem dos chamados (tria.py).

Portado do módulo WhatsApp do Global Nutrição (Node/Express) para a Central (FastAPI/SQLAlchemy):

  Cliente WhatsApp ⇄ Evolution API (instância "central", a mesma dos avisos da equipe)
        │ webhook MESSAGES_UPSERT  → POST /webhook/whatsapp?token=…  (rede interna do Docker)
        ▼
  receber(m) → grava mensagem → estado da conversa: bot | aguardando | humano
        ▼
  processar(conversa, texto)  ← regras; IA (opcional) só classifica a intenção
        ▼
  enviar_cliente() → Evolution sendText → grava "out"

- bot = a Lia responde · aguardando = pediu a equipe (no expediente ela fica quieta; fora dele segue atendendo)
  · humano = a equipe assumiu, a Lia não fala.
- Resposta pelo próprio celular do número (fromMe) → a conversa vira "humano" sozinha.
- A IA nunca decide ação: só classifica (abrir, acompanhar, humano, saudacao, agradecimento, confirmar).
- Grupos e status são ignorados aqui: os avisos da equipe nos grupos continuam em whatsapp.py.
"""
import base64, json, logging, os, re, threading, time, unicodedata, uuid
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import or_

import services as S
import whatsapp as WA
from models import (STATUS_LABEL, Anexo, Chamado, ConversaWa, Empresa, Mensagem, MensagemWa, Perfil, SessionLocal, Status, Usuario)

log = logging.getLogger("central")
FUSO = timedelta(hours=3)

WEBHOOK_TOKEN = os.environ.get("WEBHOOK_TOKEN", "")
# a Evolution entrega o webhook pela rede interna do Docker (não precisa expor nada para fora)
WEBHOOK_URL = os.environ.get("WEBHOOK_URL_INTERNA", "http://oneway-central:8070/webhook/whatsapp").rstrip("/")
IA_URL = os.environ.get("IA_URL", "https://api.x.ai/v1/chat/completions")
IA_KEY = os.environ.get("IA_API_KEY", "")
IA_MODELO = os.environ.get("IA_MODELO", "grok-4.3")

MIDIAS_DIR = Path(os.environ.get("ANEXOS_DIR", "./data/anexos")) / "whatsapp"
FOTOS_DIR = MIDIAS_DIR / "fotos"
MAX_BYTES = int(os.environ.get("MIDIA_MAX_MB", "16")) * 1024 * 1024

PADRAO = {
    "lid_proprio": "39978109284357",   # código @lid do número da Central (é assim que chega quando a marcam num grupo)
    "responder_grupos": True,          # a Lia responde no grupo da equipe quando é marcada ou chamada pelo nome
    "bot_ativo": False,      # Lia respondendo os clientes (sem isso as conversas só chegam na caixa)
    "msg_boas_vindas": "Oi{, nome}! Tudo bem? Aqui é a *Lia*, da OneWay IT 😊",
    "msg_menu": "Me conta, em que posso te ajudar? Se for algum problema, pode descrever do seu jeito e, se você quiser, eu abro um chamado pra equipe. "
                "Também consigo ver como estão seus chamados ou chamar alguém da equipe.",
    "msg_pede_nome": "Ainda não tenho seu número aqui no cadastro. Como você se chama? (nome e sobrenome)",
    "msg_pede_empresa": "Prazer, {nome}! E você é de qual empresa?",
    "msg_descreva": "Claro! Me conta o que está acontecendo, do seu jeito mesmo (tipo: _a impressora do financeiro não está imprimindo_). "
                    "Se ajudar, pode mandar foto ou áudio também.",
    "msg_chamado_aberto": "Prontinho! Abri o chamado *#{numero}* ({titulo}) e a equipe já foi avisada. "
                          "Vou te dando notícias por aqui, e você também pode acompanhar em {link}",
    "msg_transferir": "Combinado! Vou chamar alguém da equipe pra falar com você, só um instante 🙂",
    "msg_fora_horario": "Só pra você saber: nossa equipe atende {expediente} e volta *{retorno}*. Seu pedido já ficou na fila. "
                        "Se quiser, me conta o problema e eu abro o chamado pra você.",
    "msg_agradecimento": "Imagina! Qualquer coisa, é só me chamar por aqui 😉",
}
ROTULO_MIDIA = {"image": "📷 Foto", "audio": "🎤 Áudio", "video": "🎬 Vídeo", "file": "📄 Documento", "sticker": "🏷️ Figurinha"}
PERMITIDOS = {
    "image/jpeg": ("image", "jpg"), "image/png": ("image", "png"), "image/webp": ("image", "webp"), "image/gif": ("image", "gif"),
    "audio/ogg": ("audio", "ogg"), "audio/opus": ("audio", "opus"), "audio/webm": ("audio", "webm"), "audio/mpeg": ("audio", "mp3"),
    "audio/mp4": ("audio", "m4a"), "audio/x-m4a": ("audio", "m4a"), "audio/aac": ("audio", "aac"), "audio/wav": ("audio", "wav"),
    "audio/x-wav": ("audio", "wav"), "audio/amr": ("audio", "amr"),
    "video/mp4": ("video", "mp4"), "video/3gpp": ("video", "3gp"), "video/quicktime": ("video", "mov"), "video/webm": ("video", "webm"),
    "application/pdf": ("file", "pdf"), "text/plain": ("file", "txt"), "text/csv": ("file", "csv"),
    "application/msword": ("file", "doc"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ("file", "docx"),
    "application/vnd.ms-excel": ("file", "xls"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ("file", "xlsx"),
    "application/vnd.ms-powerpoint": ("file", "ppt"),
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ("file", "pptx"),
    "application/zip": ("file", "zip"), "application/x-zip-compressed": ("file", "zip"),
}
_trava = threading.Lock()   # uma mensagem de cada vez no fluxo da Lia (evita duas respostas para mensagens seguidas)


def conf(db=None) -> dict:
    return {**PADRAO, **S.cfg("atendimento_wa", db)}


def salvar_conf(c: dict, db=None):
    S.salvar_cfg("atendimento_wa", {k: c[k] for k in PADRAO if k in c}, db)


# ---------------- telefone ----------------
def para_e164(tel) -> str | None:
    """(31) 99812-4410 → 5531998124410 · conta sem número (75844861063330@lid) fica como está: é para ela que a resposta vai."""
    if "@lid" in str(tel or ""):
        d = re.sub(r"\D", "", str(tel).split("@")[0].split(":")[0])
        return f"{d}@lid" if d else None
    d = re.sub(r"\D", "", str(tel or ""))
    if not d:
        return None
    if d.startswith("55") and len(d) in (12, 13):
        return d
    if len(d) in (10, 11):
        return "55" + d
    return d


def variantes(e164: str) -> list[str]:
    """O mesmo celular com e sem o 9º dígito (contas antigas do WhatsApp vêm sem ele)."""
    d = str(e164 or "")
    if "@lid" in d:
        return [d]
    if re.fullmatch(r"55\d{2}9[6-9]\d{7}", d):
        return [d, d[:4] + d[5:]]
    if re.fullmatch(r"55\d{2}[6-9]\d{7}", d):
        return [d, d[:4] + "9" + d[4:]]
    return [d] if d else []


def eh_lid(tel) -> bool:
    return "@lid" in str(tel or "")


def jid(e164: str) -> str:
    return e164 if eh_lid(e164) else f"{e164}@s.whatsapp.net"


def formatar_tel(tel) -> str:
    if eh_lid(tel):
        return "WhatsApp sem número visível"
    d = re.sub(r"\D", "", str(tel or ""))
    d = d[2:] if d.startswith("55") and len(d) > 11 else d
    if len(d) == 11: return f"({d[:2]}) {d[2:7]}-{d[7:]}"
    if len(d) == 10: return f"({d[:2]}) {d[2:6]}-{d[6:]}"
    return str(tel or "")


def telefones_do_usuario(u: Usuario) -> set[str]:
    """O campo telefone pode ter mais de um número: "31 99915-9045 / 31 8223-2176"."""
    return {v for t in re.split(r"[/;,|]| e ", u.telefone or "") for v in variantes(para_e164(t) or "")}


def usuario_pelo_telefone(db, e164: str) -> Usuario | None:
    if eh_lid(e164):
        return None   # conta sem número: a equipe liga pelo botão Contato, ou a Lia pelo cadastro
    alvo = set(variantes(e164))
    for u in db.query(Usuario).filter(Usuario.telefone != None, Usuario.telefone != "", Usuario.ativo == True,
                                      Usuario.excluido_em == None):
        if telefones_do_usuario(u) & alvo:
            return u
    return None


def equipe_falou_recentemente(e164: str, horas: int = 24) -> bool:
    """A equipe mandou mensagem pelo celular do número para este contato nas últimas horas? (histórico da Evolution)"""
    if not ativo():
        return False
    try:
        r = _post(f"/chat/findMessages/{WA.INSTANCIA}", {"where": {"key": {"remoteJid": jid(e164), "fromMe": True}}, "page": 1, "offset": 5}, 15)
        limite = time.time() - horas * 3600
        da_central = WA.enviadas_pela_central()        # Lia, avisos, comunicados e tela de Conversas não contam
        db = SessionLocal()
        try:
            for m in (r.get("messages") or {}).get("records") or []:
                wid = (m.get("key") or {}).get("id")
                if int(m.get("messageTimestamp") or 0) < limite or wid in da_central:
                    continue
                if wid and db.query(MensagemWa.id).filter(MensagemWa.wa_id == wid, MensagemWa.autor != "equipe").first():
                    continue
                if wid and db.query(MensagemWa.id).filter(MensagemWa.wa_id == wid).first() is None and _da_central_antigo(m):
                    continue
                return True
            return False
        finally:
            db.close()
    except Exception as e:
        log.warning("histórico do contato %s: %s", e164, e)
        return False


def _da_central_antigo(m: dict) -> bool:
    """Mensagens que a Central mandou antes de começar a guardar os ids: a Lia e os comunicados têm marcas próprias."""
    msg = m.get("message") or {}
    t = msg.get("conversation") or (msg.get("extendedTextMessage") or {}).get("text") or ""
    return bool(re.search(r"Sou a \*?Lia|Como posso ajudar\?|Chamado \*?#\d+\*? aberto|Me conte em uma mensagem|OneWay IT · atendimento\.onewayit|"
                          r"nosso atendimento( no feriado)?\*", t))


# ---------------- Evolution (conversas individuais) ----------------
def ativo() -> bool:
    return bool(WA.EVO_KEY)


def _post(caminho: str, corpo: dict, timeout=30) -> dict:
    r = httpx.post(f"{WA.EVO_URL}{caminho}", headers={"apikey": WA.EVO_KEY}, json=corpo, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"Evolution {r.status_code}: {r.text[:200]}")
    j = r.json() if r.content else {}
    if "/message/send" in caminho:
        WA.marcar_enviada(j)
    return j


def garantir_instancia() -> str:
    """Cria a instância "central" se ainda não existir e aponta o webhook para a Central. Devolve o que fez."""
    if not ativo():
        return "sem EVOLUTION_KEY"
    try:
        existe = any((i.get("name") or i.get("instance", {}).get("instanceName")) == WA.INSTANCIA
                     for i in WA._api("GET", "/instance/fetchInstances"))
    except Exception as e:
        return f"Evolution indisponível: {e}"
    feito = "instância já existia"
    if not existe:
        _post("/instance/create", {"instanceName": WA.INSTANCIA, "integration": "WHATSAPP-BAILEYS", "qrcode": False,
                                   "groupsIgnore": False, "alwaysOnline": False, "readMessages": False})
        feito = "instância criada"
    url = f"{WEBHOOK_URL}?token={WEBHOOK_TOKEN}" if WEBHOOK_TOKEN else WEBHOOK_URL
    _post(f"/webhook/set/{WA.INSTANCIA}", {"webhook": {"enabled": True, "url": url, "byEvents": False, "base64": True,
                                                        "events": ["MESSAGES_UPSERT"]}})
    return feito + " · webhook configurado"


def enviar_texto(e164: str, texto: str) -> dict:
    if not ativo():
        return {"ok": False, "erro": "WhatsApp não configurado (modo interno)"}
    try:
        r = _post(f"/message/sendText/{WA.INSTANCIA}", {"number": e164, "text": texto, "delay": 1200})
        return {"ok": True, "wa_id": (r.get("key") or {}).get("id")}
    except Exception as e:
        return {"ok": False, "erro": str(e)[:300]}


def enviar_midia(e164: str, tipo: str, mime: str, nome: str, b64: str, legenda: str = "") -> dict:
    if not ativo():
        return {"ok": False, "erro": "WhatsApp não configurado (modo interno)"}
    try:
        if tipo == "audio":
            r = _post(f"/message/sendWhatsAppAudio/{WA.INSTANCIA}", {"number": e164, "audio": b64, "encoding": True, "delay": 1200}, 60)
        else:
            r = _post(f"/message/sendMedia/{WA.INSTANCIA}", {
                "number": e164, "mediatype": "image" if tipo in ("image", "sticker") else "video" if tipo == "video" else "document",
                "mimetype": mime, "caption": legenda or None, "media": b64, "fileName": nome or "arquivo", "delay": 1200}, 60)
        return {"ok": True, "wa_id": (r.get("key") or {}).get("id")}
    except Exception as e:
        return {"ok": False, "erro": str(e)[:300]}


def baixar_midia(ref: dict) -> dict:
    """Mídia que chegou sem base64: passa a mensagem completa (com mediaKey) para a Evolution baixar."""
    r = _post(f"/chat/getBase64FromMediaMessage/{WA.INSTANCIA}", {"message": ref, "convertToMp4": False}, 60)
    if not r.get("base64"):
        raise RuntimeError("Evolution não devolveu o conteúdo da mídia")
    return {"base64": r["base64"], "mime": r.get("mimetype"), "nome": r.get("fileName")}


def foto_perfil(e164: str) -> Path | None:
    """Foto do contato, guardada por um dia (também a ausência dela)."""
    FOTOS_DIR.mkdir(parents=True, exist_ok=True)
    arq = FOTOS_DIR / f"{re.sub(r'[^0-9]', '', e164)}.jpg"
    sem = arq.with_suffix(".sem")
    recente = lambda p: p.exists() and time.time() - p.stat().st_mtime < 86400
    if recente(arq): return arq
    if recente(sem) or not ativo(): return arq if arq.exists() else None
    try:
        url = _post(f"/chat/fetchProfilePictureUrl/{WA.INSTANCIA}", {"number": e164}, 15).get("profilePictureUrl")
        if url:
            r = httpx.get(url, timeout=15)
            if r.status_code == 200:
                arq.write_bytes(r.content); sem.unlink(missing_ok=True)
                return arq
        sem.write_text("")
    except Exception as e:
        log.warning("foto wa: %s", e)
    return arq if arq.exists() else None


_MIDIAS = {"imageMessage": ("image", "image/jpeg", "[imagem]"), "audioMessage": ("audio", "audio/ogg", "[áudio]"),
           "videoMessage": ("video", "video/mp4", "[vídeo]"), "documentMessage": ("file", "application/pdf", "[arquivo]"),
           "stickerMessage": ("sticker", "image/webp", "[figurinha]")}


def _fone_vcard(vcard: str) -> str:
    """Telefone do vCard (prefere o waid do WhatsApp): "+55 31 99784-4092" → "(31) 99784-4092"."""
    m = re.search(r"waid=(\d+)", vcard or "") or re.search(r"TEL[^:]*:([+\d ()-]+)", vcard or "")
    if not m:
        return ""
    d = re.sub(r"\D", "", m.group(1))
    if d.startswith("55") and len(d) in (12, 13):
        d = d[2:]
    if len(d) == 11:
        return f"({d[:2]}) {d[2:7]}-{d[7:]}"
    if len(d) == 10:
        return f"({d[:2]}) {d[2:6]}-{d[6:]}"
    return m.group(1).strip()


def _contato_ou_local(msg: dict) -> str:
    """contactMessage / contactsArrayMessage / locationMessage → texto para a conversa (antes eram descartados)."""
    if msg.get("contactMessage"):
        c = msg["contactMessage"]
        fone = _fone_vcard(c.get("vcard"))
        return f"📇 Contato: {c.get('displayName') or 'sem nome'}" + (f" · {fone}" if fone else "")
    if msg.get("contactsArrayMessage"):
        lista = msg["contactsArrayMessage"].get("contacts") or []
        linhas = [f"• {c.get('displayName') or 'sem nome'}" + (f" · {_fone_vcard(c.get('vcard'))}" if _fone_vcard(c.get("vcard")) else "")
                  for c in lista]
        return f"📇 {len(lista)} contatos:\n" + "\n".join(linhas) if linhas else ""
    loc = msg.get("locationMessage") or msg.get("liveLocationMessage")
    if loc and loc.get("degreesLatitude") is not None:
        lat, lng = loc.get("degreesLatitude"), loc.get("degreesLongitude")
        nome = " · ".join(x for x in (loc.get("name"), loc.get("address")) if x)
        return f"📍 Localização{': ' + nome if nome else ''}\nhttps://maps.google.com/?q={lat},{lng}"
    return ""


def ler_webhook(body: dict) -> list[dict]:
    """Normaliza o webhook da Evolution: [{telefone, nome, texto, legenda, tipo, midia, wa_id, from_me, evento}].
    `texto` é o que o bot lê (mídia sem legenda vira "[áudio]"); `legenda` é o texto real. Grupos e status ficam de fora."""
    evento = str(body.get("event") or "").lower().replace("_", ".")
    d = body.get("data", body)
    out = []
    for m in d if isinstance(d, list) else [d]:
        if not isinstance(m, dict):
            continue
        key = m.get("key") or {}
        jid = key.get("remoteJid") or ""
        if jid.endswith("@lid"):   # conta nova: o número vem em senderPn / remoteJidAlt
            jid = next((x for x in (key.get("senderPn"), key.get("remoteJidAlt"), key.get("participantPn"))
                        if str(x or "").endswith("@s.whatsapp.net")), jid)
        if not jid or jid.endswith("@g.us") or jid == "status@broadcast" or jid.endswith("@newsletter") or jid.endswith("@broadcast"):
            continue
        telefone = jid.split(":")[0] if jid.endswith("@lid") else jid.split("@")[0].split(":")[0]
        msg = original = m.get("message") or {}
        b64 = msg.get("base64")
        for _ in range(3):
            dentro = msg.get("ephemeralMessage") or msg.get("viewOnceMessage") or msg.get("viewOnceMessageV2") or msg.get("documentWithCaptionMessage")
            if not (dentro or {}).get("message"):
                break
            msg = dentro["message"]
        legenda = (msg.get("conversation") or (msg.get("extendedTextMessage") or {}).get("text")
                   or (msg.get("buttonsResponseMessage") or {}).get("selectedDisplayText") or (msg.get("listResponseMessage") or {}).get("title") or "")
        tipo, midia, rot = "text", None, ""
        for k, (t, mime, r) in _MIDIAS.items():
            if msg.get(k):
                tipo, rot, legenda = t, r, msg[k].get("caption") or ""
                midia = {"tipo": t, "mime": msg[k].get("mimetype") or mime, "nome": msg[k].get("fileName"), "base64": b64,
                         "ref": None if b64 else {"key": {"id": key.get("id"), "fromMe": bool(key.get("fromMe")), "remoteJid": key.get("remoteJid")},
                                                  "message": original}}
                break
        if tipo == "text" and not legenda:
            legenda = _contato_ou_local(msg)          # cartão de contato e localização viram texto legível
        texto = legenda or rot
        if not texto:
            continue
        nome = m.get("pushName")
        if nome and re.fullmatch(r"\d+", nome):   # conta @lid sem nome: a Evolution põe o próprio código
            nome = None
        out.append({"telefone": telefone, "nome": nome, "texto": texto, "legenda": legenda, "tipo": tipo, "midia": midia,
                    "wa_id": key.get("id"), "from_me": bool(key.get("fromMe")), "evento": evento})
    return out


# ---------------- mídias ----------------
def limpar_mime(m) -> str:
    return str(m or "").split(";")[0].strip().lower()


def salvar_midia(dados: bytes, mime: str, nome: str | None = None, forcar_tipo: str | None = None) -> dict:
    m = limpar_mime(mime)
    if m not in PERMITIDOS:
        raise ValueError("Tipo de arquivo não permitido. Envie imagem, áudio, vídeo, PDF ou documento do Office.")
    if not dados:
        raise ValueError("Arquivo vazio.")
    if len(dados) > MAX_BYTES:
        raise ValueError(f"Arquivo acima de {MAX_BYTES // 1048576} MB.")
    MIDIAS_DIR.mkdir(parents=True, exist_ok=True)
    arquivo = f"{uuid.uuid4()}.{PERMITIDOS[m][1]}"
    (MIDIAS_DIR / arquivo).write_bytes(dados)
    nome = (re.sub(r'[\\/\0<>:"|?*\x00-\x1f]', "_", nome or "").strip()[:150]) or None
    return {"tipo": forcar_tipo or PERMITIDOS[m][0], "midia_mime": m, "midia_nome": nome, "midia_tamanho": len(dados), "midia_arquivo": arquivo}


def caminho_midia(arquivo: str | None) -> Path | None:
    if not re.fullmatch(r"[0-9a-f-]{36}\.[a-z0-9]{2,5}", str(arquivo or "")):
        return None
    p = MIDIAS_DIR / arquivo
    return p if p.exists() else None


def _b64(s: str) -> bytes:
    return base64.b64decode(re.sub(r"^data:[^;]+;base64,", "", s or ""))


# ---------------- conversas e mensagens ----------------
def conversa_por_telefone(db, tel: str, nome: str | None = None, do_whatsapp=False, criar=True) -> ConversaWa | None:
    e164 = para_e164(tel)
    if not e164:
        return None
    c = db.query(ConversaWa).filter(ConversaWa.telefone_e164.in_(variantes(e164))).order_by(ConversaWa.id).first()
    if c and do_whatsapp and c.telefone_e164 != e164:
        c.telefone_e164 = e164   # vale o número que o WhatsApp manda: é para ele que as respostas vão
    if not c:
        if not criar:
            return None
        u = usuario_pelo_telefone(db, e164)
        c = ConversaWa(telefone_e164=e164, nome_exibicao=(u.nome if u else nome), usuario_id=u.id if u else None, estado="bot")
        db.add(c); db.flush()
    elif not c.usuario_id:
        u = usuario_pelo_telefone(db, e164)
        if u:
            c.usuario_id, c.nome_exibicao = u.id, u.nome
    return c


def registrar(db, c: ConversaWa, direcao: str, autor: str, texto: str = "", tipo: str = "text", wa_id=None, status="enviado",
              autor_id=None, midia: dict | None = None) -> MensagemWa:
    md = midia or {}
    m = MensagemWa(conversa_id=c.id, direcao=direcao, autor=autor, autor_id=autor_id, texto=texto or "", tipo=tipo, wa_id=wa_id,
                   status=status, midia_mime=md.get("midia_mime"), midia_nome=md.get("midia_nome"), midia_tamanho=md.get("midia_tamanho"),
                   midia_arquivo=md.get("midia_arquivo"), criado_em=datetime.utcnow())
    db.add(m)
    previa = (ROTULO_MIDIA[tipo] + (f" · {texto}" if texto else "")) if tipo in ROTULO_MIDIA else (texto or "")
    if tipo != "system":
        c.ultima_mensagem, c.ultima_direcao = previa[:160], direcao
    c.ultima_em = m.criado_em
    if direcao == "in":
        c.nao_lidas = (c.nao_lidas or 0) + 1
    db.flush()
    return m


def mudar_estado(c: ConversaWa, estado: str, uid: int | None = None):
    c.estado = estado
    c.atendente_id = uid if estado == "humano" else None


def ler_bot(c: ConversaWa) -> dict:
    try: return json.loads(c.bot_estado or "{}")
    except ValueError: return {}


def gravar_bot(c: ConversaWa, st: dict):
    c.bot_estado = json.dumps(st or {}, ensure_ascii=False)


def nome_conversa(c: ConversaWa) -> str:
    return (c.usuario.nome if c.usuario else None) or c.nome_exibicao or formatar_tel(c.telefone_e164)


def resumo(c: ConversaWa) -> dict:
    return {"id": c.id, "nome": nome_conversa(c), "telefone": formatar_tel(c.telefone_e164), "e164": c.telefone_e164, "estado": c.estado,
            "nao_lidas": c.nao_lidas or 0, "ultima_mensagem": c.ultima_mensagem or "", "ultima_direcao": c.ultima_direcao,
            "ultima_em": (c.ultima_em or c.criado_em).isoformat() + "Z",
            "atendente": c.atendente.nome if c.atendente else None, "atendente_id": c.atendente_id,
            "empresa": c.usuario.empresa.nome if c.usuario and c.usuario.empresa else None}


def completa(db, c: ConversaWa) -> dict:
    msgs = db.query(MensagemWa).filter(MensagemWa.conversa_id == c.id).order_by(MensagemWa.criado_em, MensagemWa.id).all()
    autores = {u.id: u.nome for u in db.query(Usuario).filter(Usuario.id.in_({m.autor_id for m in msgs if m.autor_id} or {0}))}
    chamados = []
    if c.usuario_id:
        chamados = [{"id": ch.id, "titulo": ch.titulo, "status": STATUS_LABEL[ch.status.value], "aberto": ch.aberto}
                    for ch in db.query(Chamado).filter(Chamado.solicitante_id == c.usuario_id).order_by(Chamado.id.desc()).limit(8)]
    return {**resumo(c), "usuario_id": c.usuario_id, "chamados": chamados,
            "mensagens": [{"id": m.id, "direcao": m.direcao, "autor": m.autor, "autor_nome": autores.get(m.autor_id), "texto": m.texto,
                           "tipo": m.tipo, "status": m.status, "tem_arquivo": bool(m.midia_arquivo), "midia_nome": m.midia_nome,
                           "midia_mime": m.midia_mime, "criado_em": m.criado_em.isoformat() + "Z"} for m in msgs]}


def apagar_conversa(db, c: ConversaWa):
    for (arq,) in db.query(MensagemWa.midia_arquivo).filter(MensagemWa.conversa_id == c.id, MensagemWa.midia_arquivo != None):
        p = caminho_midia(arq)
        if p: p.unlink(missing_ok=True)
    db.query(MensagemWa).filter(MensagemWa.conversa_id == c.id).delete()
    db.delete(c)


def assinatura(nome: str | None) -> str:
    """Nome do técnico que vai no topo da mensagem para o cliente ("*Nicolas*:"), como no WhatsApp das plataformas de atendimento."""
    from models import nome_exibicao
    n = nome_exibicao(nome or "")
    return f"*{n}*:" if n else ""


def com_assinatura(nome: str | None, texto: str) -> str:
    a = assinatura(nome)
    return (a + ("\n" + texto if texto else "")) if a else texto


def enviar_cliente(db, c: ConversaWa, texto: str, autor="tria", uid=None, nome: str | None = None) -> dict:
    """nome: quem da equipe escreveu; vai assinado no WhatsApp do cliente (na Central a mensagem fica sem a assinatura)."""
    envio = enviar_texto(c.telefone_e164, com_assinatura(nome, texto) if nome else texto)
    registrar(db, c, "out", autor, texto, wa_id=envio.get("wa_id"), status="enviado" if envio["ok"] else "falha", autor_id=uid)
    return envio


# ---------------- entrada do webhook ----------------
def _preparar_midia(m: dict) -> tuple[dict | None, bool]:
    """(campos de mídia, precisa baixar depois)."""
    md = m.get("midia")
    if not md:
        return None, False
    if md.get("base64"):
        try:
            return salvar_midia(_b64(md["base64"]), md["mime"], md.get("nome"), "sticker" if md["tipo"] == "sticker" else None), False
        except Exception as e:
            log.warning("wa mídia não armazenada: %s", e)
    return {"midia_mime": limpar_mime(md.get("mime")), "midia_nome": md.get("nome")}, bool(md.get("ref"))


def _baixar_depois(msg_id: int, md: dict):
    try:
        b = baixar_midia(md["ref"])
        campos = salvar_midia(_b64(b["base64"]), b.get("mime") or md["mime"], md.get("nome") or b.get("nome"),
                              "sticker" if md["tipo"] == "sticker" else None)
    except Exception as e:
        log.warning("wa mensagem %s sem arquivo: %s", msg_id, e); return
    db = SessionLocal()
    try:
        m = db.get(MensagemWa, msg_id)
        if m and not m.midia_arquivo:
            m.midia_mime, m.midia_tamanho, m.midia_arquivo = campos["midia_mime"], campos["midia_tamanho"], campos["midia_arquivo"]
            m.midia_nome = m.midia_nome or campos["midia_nome"]
            db.commit()
            _anexar_ao_chamado(db, m)
    finally:
        db.close()


def processar_webhook(body: dict):
    """Chamado em segundo plano pela rota do webhook."""
    try:
        processar_grupo(body)
    except Exception:
        log.exception("webhook whatsapp (grupo)")
    for m in ler_webhook(body):
        try:
            if m["from_me"]:
                if m["evento"] != "send.message":
                    time.sleep(5)   # o eco do que a Central enviou pode chegar antes de ela gravar o wa_id
                    _do_celular(m)
            else:
                receber(m)
        except Exception:
            log.exception("webhook whatsapp")


def _do_celular(m: dict):
    """A equipe respondeu pelo celular do número: entra como equipe e a Lia para nessa conversa."""
    db = SessionLocal()
    try:
        if m["wa_id"] and db.query(MensagemWa.id).filter(MensagemWa.wa_id == m["wa_id"]).first():
            return
        c = conversa_por_telefone(db, m["telefone"], criar=False)
        if not c:   # o número é da empresa: conversa que a equipe começou pelo celular também entra, já com a equipe
            c = conversa_por_telefone(db, m["telefone"])
            mudar_estado(c, "humano")
        md, depois = _preparar_midia(m)
        msg = registrar(db, c, "out", "equipe", m["legenda"] if m["midia"] else m["texto"], tipo=m["tipo"], wa_id=m["wa_id"], midia=md)
        c.nao_lidas = 0
        if c.estado != "humano":
            mudar_estado(c, "humano")
            registrar(db, c, "out", "sistema", "Respondida pelo celular do número · a Lia parou nesta conversa", "system")
        db.commit()
        if depois: _baixar_depois(msg.id, m["midia"])
    finally:
        db.close()


def receber(m: dict):
    with _trava:
        db = SessionLocal()
        try:
            if m["wa_id"] and db.query(MensagemWa.id).filter(MensagemWa.wa_id == m["wa_id"]).first():
                return   # webhook repetido
            nova = conversa_por_telefone(db, m["telefone"], criar=False) is None
            c = conversa_por_telefone(db, m["telefone"], m.get("nome"), do_whatsapp=True)
            if nova and equipe_falou_recentemente(c.telefone_e164):
                mudar_estado(c, "humano")
                registrar(db, c, "out", "sistema", "A equipe já estava atendendo este contato pelo celular · a Lia não entra", "system")
            md, depois = _preparar_midia(m)
            msg = registrar(db, c, "in", "cliente", m["legenda"] if m["midia"] else m["texto"], tipo=m["tipo"], wa_id=m["wa_id"], midia=md)
            db.commit()
            if md and md.get("midia_arquivo"):
                _anexar_ao_chamado(db, msg)
            if depois:
                threading.Thread(target=_baixar_depois, args=(msg.id, m["midia"]), daemon=True).start()
            cf = conf(db)
            if not cf["bot_ativo"] or c.estado == "humano":
                return
            if c.estado == "aguardando" and equipe_no_horario(c):
                return   # no expediente, quem responde é a equipe
            if not m["midia"] and AUTO_RESPOSTA.search(norm(m["texto"])):
                registrar(db, c, "out", "sistema", "Resposta automática do WhatsApp do contato · a Lia não respondeu nem abriu chamado", "system")
                db.commit()
                return
            r = processar(db, c, m["texto"], tem_midia=bool(m["midia"]), msg=msg)
            for t in r["respostas"]:
                enviar_cliente(db, c, t)
            if r["transferir"] and c.estado != "aguardando":
                mudar_estado(c, "aguardando")
                registrar(db, c, "out", "sistema", "Conversa encaminhada para a equipe", "system")
            db.commit()
        except Exception:
            db.rollback(); log.exception("whatsapp: receber")
        finally:
            db.close()


def _anexar_ao_chamado(db, msg: MensagemWa):
    """Foto/áudio/documento mandado logo depois de abrir um chamado pela Lia (até 30 min) entra como anexo nele."""
    c = db.get(ConversaWa, msg.conversa_id)
    st = ler_bot(c) if c else {}
    if not (c and st.get("ultimo_chamado") and msg.direcao == "in" and msg.midia_arquivo):
        return
    if time.time() - st.get("ultimo_chamado_em", 0) > 1800:
        return
    ch = db.get(Chamado, st["ultimo_chamado"])
    p = caminho_midia(msg.midia_arquivo)
    if not ch or not p or not ch.aberto:
        return
    destino = Path(os.environ.get("ANEXOS_DIR", "./data/anexos")) / str(ch.id) / f"{uuid.uuid4().hex}_{p.name}"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(p.read_bytes())
    nota = Mensagem(chamado_id=ch.id, autor_id=c.usuario_id, corpo=msg.texto or f"{ROTULO_MIDIA.get(msg.tipo, 'Anexo')} enviado pelo WhatsApp",
                    canal="whatsapp")
    db.add(nota); db.flush()
    import transcricao as TR
    a = Anexo(mensagem_id=nota.id, nome=msg.midia_nome or p.name, mime=msg.midia_mime, tamanho=msg.midia_tamanho or 0, caminho=str(destino))
    TR.marcar(a); db.add(a)
    db.commit()


# ---------------- horário da equipe (expediente de Configuração › SLAs) ----------------
def _exp(c: ConversaWa | None):
    return S.expediente_empresa(c.usuario.empresa_id if c and c.usuario else None)


def equipe_no_horario(c: ConversaWa | None = None) -> bool:
    agora = datetime.utcnow()
    return S.somar_horas_uteis(agora, 0, _exp(c)) <= agora


def retorno_equipe(c: ConversaWa | None = None) -> str:
    agora = datetime.utcnow()
    volta = S.somar_horas_uteis(agora, 0, _exp(c)) - FUSO
    hoje = (agora - FUSO).date()
    dia = "hoje" if volta.date() == hoje else "amanhã" if volta.date() == hoje + timedelta(days=1) else S.DIAS_SEMANA[volta.weekday()]
    return f"{dia} às {volta:%H:%M}"


# ---------------- Lia (regras + IA só para classificar: Llama local no Ollama) ----------------
def norm(t) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", str(t or "").lower()) if unicodedata.category(ch) != "Mn")


INTENCOES = [
    ("humano", re.compile(r"(falar com (a|o|um|uma|alguem)|atendente|humano|pessoa de verdade|tecnico|analista|ligar|me liga)")),
    ("acompanhar", re.compile(r"(acompanh|andamento|status|meus chamados|meu chamado|chamados? (em )?aberto|ja (esta )?aberto|que (eu )?abri|novidade|previsao|"
                              r"saber (de|do|dos|sobre)|^(saber|ver|consultar)\b|\baberto$|como esta o chamado|chamado\s*#?\d+|#\d+|protocolo)")),
    ("abrir", re.compile(r"(abrir|novo chamado|problema|erro|nao (esta )?funciona|parou|travou|travando|lento|lentidao|caiu|sem (internet|rede|acesso|email|e-mail)|"
                         r"impressora|senha|bloque|nao consigo|nao abre|nao liga|virus|suporte|ajuda|instalar|configurar|defeito|quebr|pc|computador|notebook)")),
    ("negar", re.compile(r"^(nao|n|nada|agora nao|nao precisa|era so isso|so isso|deixa)\b[\s!.,]*(obrigad\w*|valeu|por enquanto|nao)?[\s!.]*$")),
    ("confirmar", re.compile(r"^(ok|confirmo|sim|isso|pode ser|pode|quero|perfeito|beleza|show|claro|por favor|👍)")),
    ("saudacao", re.compile(r"^(oi|ola|opa|bom dia|boa tarde|boa noite|e ai|hey|tudo bem)")),
    ("agradecimento", re.compile(r"(obrigad|valeu|brigad|grat[oa])")),
]
SO_AGRADECE = re.compile(r"(obrigad|valeu|brigad|grat[oa])")
PEDIDO = re.compile(r"(abrir|chamado|problema|erro|funciona|parou|travou|senha|acompanh|status)")
# pedido explícito de registro ("abre um chamado", "quero abrir uma OS"): só assim a Lia abre chamado sem perguntar
PEDE_CHAMADO = re.compile(r"((abr|registr|cri|ger|fa[zc]|lanc|coloc)\w*|novo|nova|quero|preciso de|pode|manda)\s+(um\s+|uma\s+|o\s+|a\s+|outro\s+|outra\s+)?"
                          r"(chamado|ticket|protocolo|os|ordem de servico|solicitacao)\b|\bchamado novo\b")
# "sim, pode abrir", "abre", "pode registrar": resposta à pergunta "quer que eu abra um chamado?"
ACEITA_CHAMADO = re.compile(r"^(sim|ok|isso|claro|quero|por favor|pode)?[\s,!.]*(pode\s+)?(abrir|abre|abra|registrar|registra|registre)\b")
# resposta automática de WhatsApp Business ("Fulano agradece seu contato. Como podemos ajudar?"): não é pedido, a Lia não responde
AUTO_RESPOSTA = re.compile(r"(agradece (o |pelo |seu |o seu )?contato|(obrigad[oa]|agradecemos) (por|pelo|o) (entrar em |seu )?contato|como podemos (te |lhe )?ajudar|"
                           r"(mensagem|resposta) automatica|(retornaremos|responderemos|entraremos em contato) (o mais breve|em breve|assim que)|"
                           r"no momento (nao )?(estamos|podemos|conseguimos)|estamos (ausentes|fora do (nosso )?horario)|fora do (nosso )?horario de atendimento)")
NAO_NOME = set(("domingo segunda terca quarta quinta sexta sabado feira hoje amanha ontem semana mes manha tarde noite dia "
                "oi ola bom boa tudo bem sim nao ok obrigado obrigada quero queria gostaria preciso pode posso tem voce como qual quando onde "
                "chamado chamados abrir problema erro computador impressora internet senha email suporte ajuda "
                "falar atendente equipe tecnico valor preco").split())


def pareceNome(texto: str) -> bool:
    t = re.sub(r"\s+", " ", str(texto or "").strip())
    if not t or len(t) > 60 or not t[0].isalpha() or not all(ch.isalpha() or ch in " '’.-" for ch in t):
        return False   # números, emoji, pontuação: não é nome
    p = norm(t).split(" ")
    return 2 <= len(p) <= 6 and not any(x in NAO_NOME for x in p)


def detectar_regra(texto: str) -> str | None:
    n = norm(texto).strip()
    if SO_AGRADECE.search(n) and not PEDIDO.search(n):
        return "agradecimento"
    for nome, re_ in INTENCOES:
        if re_.search(n):
            return nome
    return None


INTENCOES_IA = ("abrir", "acompanhar", "humano", "confirmar", "negar", "saudacao", "agradecimento", "outro")
PROMPT_IA = """Você classifica a mensagem de um cliente no WhatsApp do suporte de TI da OneWay IT. Escolha UMA intenção:
- abrir: relata um problema, defeito, pedido ou solicitação de TI (computador, impressora, internet, wifi, e-mail, sistema, senha, acesso, instalação).
- acompanhar: quer saber o andamento, status ou novidade de um chamado/atendimento que já existe.
- humano: quer falar com uma pessoa, atendente, técnico; pede ligação ou retorno por telefone.
- confirmar: responde que sim, concorda, aceita (sim, pode, ok, isso, claro, beleza).
- negar: responde que não, recusa, não precisa.
- saudacao: só cumprimenta (oi, olá, bom dia, boa tarde) sem pedir nada.
- agradecimento: só agradece ou encerra (obrigado, valeu).
- outro: qualquer outra coisa (preço, comercial, assunto fora do suporte).
Exemplos:
"o sistema não abre" -> abrir
"preciso instalar o office" -> abrir
"e aí, resolveram meu chamado?" -> acompanhar
"posso falar com o técnico?" -> humano
"me liga" -> humano
"pode sim" -> confirmar
"não, obrigado" -> negar
"quanto custa um notebook?" -> outro"""
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434")
OLLAMA_MODELO = os.environ.get("OLLAMA_MODELO", "llama3.2:3b")


def _ia_ollama(texto: str, contexto: str) -> str | None:
    """IA local (Ollama, só CPU): saída presa às intenções válidas por JSON schema."""
    if not OLLAMA_URL:
        return None
    r = httpx.post(f"{OLLAMA_URL}/api/chat", timeout=25, json={
        "model": OLLAMA_MODELO, "stream": False, "keep_alive": -1, "options": {"temperature": 0, "num_predict": 20},
        "format": {"type": "object", "properties": {"intencao": {"type": "string", "enum": list(INTENCOES_IA)}}, "required": ["intencao"]},
        "messages": [{"role": "system", "content": PROMPT_IA},
                     {"role": "user", "content": f"Contexto: {contexto or 'sem contexto'}\nMensagem: {texto}"}]})
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"]).get("intencao")


def _ia_externa(texto: str, contexto: str) -> str | None:
    if not IA_KEY:
        return None
    r = httpx.post(IA_URL, headers={"Authorization": f"Bearer {IA_KEY}"}, timeout=15, json={
        "model": IA_MODELO, "temperature": 0, "messages": [
            {"role": "system", "content": PROMPT_IA + "\nResponda APENAS com a palavra da intenção."},
            {"role": "user", "content": f"Contexto: {contexto or 'sem contexto'}\nMensagem: {texto}"}]})
    return norm(r.json()["choices"][0]["message"]["content"])


def detectar_ia(texto: str, contexto: str = "") -> str | None:
    """Primeiro o Llama local; se ele falhar, a API externa (se configurada)."""
    for f in (_ia_ollama, _ia_externa):
        try:
            t = f(texto, contexto)
        except Exception:
            continue
        if t:
            return next((i for i in INTENCOES_IA[:-1] if i in t), None)
    return None


def aquecer_ia():
    """Carrega o modelo na memória (a 1ª resposta após reiniciar leva ~10 s)."""
    try:
        _ia_ollama("oi", "aquecimento")
    except Exception:
        pass


def _f(modelo: str, **v) -> str:
    """{nome} troca pelo valor; {, nome} vira ", Fulano" (ou some, se vazio)."""
    def sub(mt):
        pre, k = mt.group(1) or "", mt.group(2)
        val = str(v.get(k) or "")
        return (pre + val) if val else ""
    return re.sub(r"\{(, |\s)?(\w+)\}", sub, modelo)


def _primeiro(nome) -> str:
    return (str(nome or "").strip().split() or [""])[0].title()


def _transferir(c: ConversaWa, cf: dict, respostas: list) -> dict:
    respostas.append(cf["msg_transferir"])
    if not equipe_no_horario(c):
        respostas.append(_f(cf["msg_fora_horario"], expediente=S.texto_expediente(_exp(c)), retorno=retorno_equipe(c)))
    return {"respostas": respostas, "transferir": True}


def _lista_chamados(db, u: Usuario) -> str:
    q = db.query(Chamado).filter(Chamado.status.notin_([Status.fechado]))
    q = q.filter(Chamado.empresa_id == u.empresa_id) if u.ve_empresa else q.filter(Chamado.solicitante_id == u.id)
    lista = q.order_by(Chamado.id.desc()).limit(8).all()
    if not lista:
        return "Por aqui não tem nenhum chamado seu em aberto 🙂 Quer abrir um? É só me contar o que está acontecendo."
    linhas = [f"*#{ch.id}* · {ch.titulo[:60]} — _{STATUS_LABEL[ch.status.value]}_" + (f" · {ch.tecnico.nome.split()[0]}" if ch.tecnico else "")
              for ch in lista]
    return (("Esse é o chamado que está em aberto:" if len(lista) == 1 else "Esses são os chamados que estão em aberto:") + "\n\n" + "\n".join(linhas)
            + "\n\nQuer saber mais de algum? É só me falar o número (ex.: *#" + str(lista[0].id) + "*).")


def _detalhe_chamado(db, u: Usuario, cid: int) -> str:
    ch = db.get(Chamado, cid)
    if not ch or not (ch.solicitante_id == u.id or (u.ve_empresa and ch.empresa_id == u.empresa_id)):
        return f"Hmm, não achei o chamado #{cid} entre os seus. Confere o número pra mim? Se preferir, fala _meus chamados_ que eu te mostro a lista."
    ult = next((m for m in reversed(ch.mensagens) if m.publica), None)
    txt = f"*Chamado #{ch.id}* · {ch.titulo}\nSituação: *{STATUS_LABEL[ch.status.value]}*"
    if ch.tecnico: txt += f"\nTécnico: {ch.tecnico.nome}"
    if ult and ult.corpo: txt += f"\nÚltima atualização ({(ult.criado_em - FUSO):%d/%m %H:%M}): {S.limpar_texto_email(ult.corpo)[:300]}"
    return txt + f"\n\n{S.APP_URL}/chamados/{ch.id}"


SAUDACAO_INICIO = re.compile(r"^\s*(oi+|ol[aá]|opa|bom dia|boa tarde|boa noite|e a[ií]|tudo bem\??)[\s,!.?]*(tudo bem\??[\s,!.]*)?", re.I)


def _cumprimento(texto: str, u: Usuario) -> str:
    """'Bom dia, Fulano! ' quando a pessoa começou a mensagem cumprimentando."""
    m = SAUDACAO_INICIO.match(texto or "")
    if not m:
        return ""
    t = norm(m.group(1))
    ola = "Bom dia" if "bom dia" in t else "Boa tarde" if "boa tarde" in t else "Boa noite" if "boa noite" in t else "Oi"
    return f"{ola}, {_primeiro(u.nome)}! " if u and u.nome else f"{ola}! "


def _abrir_chamado(db, c: ConversaWa, u: Usuario, texto: str) -> Chamado:
    titulo = re.sub(r"\s+", " ", SAUDACAO_INICIO.sub("", texto, count=1) or texto).strip()
    titulo = titulo[:1].upper() + titulo[1:]
    titulo = (titulo[:77] + "...") if len(titulo) > 80 else titulo
    ch = Chamado(empresa_id=u.empresa_id, solicitante_id=u.id, titulo=titulo or "Solicitação pelo WhatsApp", origem="whatsapp",
                 tipo="incidente", urgencia="media", impacto="baixa", prioridade=S.calcular_prioridade("media", "baixa"),
                 origem_dispositivo=f"WhatsApp {formatar_tel(c.telefone_e164)}")
    S.aplicar_sla(ch); db.add(ch); db.flush()
    db.add(Mensagem(chamado_id=ch.id, autor_id=u.id, corpo=texto.strip(), canal="whatsapp")); db.flush()
    S.registrar_evento(db, ch, "abertura", "aberto pelo WhatsApp (Lia)", u)
    db.flush(); db.refresh(ch)
    S.aplicar_regras(db, ch, u)
    try:
        S.notificar(ch, "Chamado registrado", f"Recebemos sua solicitação pelo WhatsApp e ela recebeu o número <b>#{ch.id}</b>."
                    + S.aviso_fora_do_expediente(ch.aberto_em, empresa_id=ch.empresa_id), citacao=texto, para=[u])
        S.avisar_equipe(db, ch, u)
    except Exception:
        log.exception("whatsapp: aviso do chamado %s", ch.id)
    return ch


def _empresa_por_nome(db, texto: str) -> Empresa | None:
    n = norm(texto).strip()
    if len(n) < 2:
        return None
    emps = db.query(Empresa).filter(Empresa.ativo == True).all()
    exata = [e for e in emps if norm(e.nome).strip() == n]
    if exata: return exata[0]
    parecidas = [e for e in emps if n in norm(e.nome) or norm(e.nome) in n]
    return parecidas[0] if len(parecidas) == 1 else None


def _contato_existente(db, emp: Empresa, nome: str) -> Usuario | None:
    """Contato já cadastrado na empresa com o mesmo nome (primeiro nome e sobrenome batem): evita cadastro duplicado."""
    from models import nome_pessoa
    p = [x for x in norm(nome).split() if len(x) > 2 or x in ("da", "de")]
    p = [x for x in p if x not in ("da", "de", "do", "dos", "das")]
    if len(p) < 2:
        return None
    achados = [u for u in db.query(Usuario).filter(Usuario.empresa_id == emp.id, Usuario.ativo == True, Usuario.excluido_em == None)
               if p[0] == (norm(nome_pessoa(u.nome)).split() or [""])[0] and any(x in norm(nome_pessoa(u.nome)).split()[1:] for x in p[1:])]
    return achados[0] if len(achados) == 1 else None


def _pre_cadastrar(db, c: ConversaWa, nome: str, emp: Empresa) -> Usuario:
    u = Usuario(nome=nome.title()[:120], email=f"wa{re.sub(r'[^0-9]', '', c.telefone_e164)}@whatsapp.local",
                telefone=None if eh_lid(c.telefone_e164) else formatar_tel(c.telefone_e164),
                empresa_id=emp.id, perfil=Perfil.cliente, ativo=True, senha_hash=S.hash_senha(uuid.uuid4().hex))
    db.add(u); db.flush()
    c.usuario_id, c.nome_exibicao = u.id, u.nome
    return u


def processar(db, c: ConversaWa, texto: str, tem_midia=False, msg=None) -> dict:
    cf = conf(db)
    st = ler_bot(c)
    passo = st.get("passo")
    n = norm(texto).strip()
    respostas: list[str] = []
    u = c.usuario

    def fim(**extra):
        gravar_bot(c, st)
        return {"respostas": respostas, "transferir": False, **extra}

    # mídia logo depois de abrir o chamado: já foi anexada, só confirma
    if tem_midia and not passo and st.get("ultimo_chamado") and time.time() - st.get("ultimo_chamado_em", 0) < 1800:
        respostas.append(f"Recebi! Já coloquei no chamado *#{st['ultimo_chamado']}* 📎")
        return fim()

    intencao = detectar_regra(texto)
    if intencao == "humano":
        st["passo"] = None
        gravar_bot(c, st)
        return _transferir(c, cf, respostas)

    # ---- pré-cadastro (número que não está em nenhum usuário) ----
    if not u:
        if passo == "nome":
            if pareceNome(texto):
                st.update(passo="empresa", nome=texto.strip(), tentativas=0)
                respostas.append(_f(cf["msg_pede_empresa"], nome=_primeiro(texto)))
            else:
                st["tentativas"] = st.get("tentativas", 0) + 1
                if st["tentativas"] >= 3:
                    st["passo"] = None; gravar_bot(c, st)
                    return _transferir(c, cf, respostas)
                respostas.append("Desculpa, não peguei seu nome 😅 Pode me dizer seu nome e sobrenome?")
            return fim()
        if passo == "empresa":
            emp = _empresa_por_nome(db, texto)
            if emp:
                u = _contato_existente(db, emp, st.get("nome") or "") or _pre_cadastrar(db, c, st.get("nome") or c.nome_exibicao or "Cliente", emp)
                c.usuario_id, c.nome_exibicao = u.id, u.nome
                if not u.telefone and not eh_lid(c.telefone_e164):
                    u.telefone = formatar_tel(c.telefone_e164)
                st.update(passo=None, tentativas=0)
                respostas.append(f"Pronto, {_primeiro(u.nome)}! Anotei aqui que você é da *{emp.nome}* ✅\n\n" + cf["msg_menu"])
                return fim()
            st["tentativas"] = st.get("tentativas", 0) + 1
            if st["tentativas"] >= 2:
                st["passo"] = None
                c.nome_exibicao = f"{st.get('nome') or c.nome_exibicao or ''} · {texto.strip()[:40]}".strip(" ·")
                respostas.append("Não achei essa empresa aqui no cadastro, mas sem problema: alguém da equipe vai terminar isso com você por aqui.")
                gravar_bot(c, st)
                return _transferir(c, cf, respostas)
            respostas.append("Hmm, não achei essa empresa 🤔 Pode escrever o nome como ela é mais conhecida?")
            return fim()
        respostas.append(_f(cf["msg_boas_vindas"], nome="", app=S.APP_NOME))
        respostas.append(cf["msg_pede_nome"])
        st.update(passo="nome", tentativas=0)
        return fim()

    # ---- cliente identificado ----
    if passo == "descrever":
        if tem_midia and not (msg and msg.texto):
            respostas.append("Recebi! Agora me escreve rapidinho o que está acontecendo, pra eu abrir o chamado.")
            return fim()
        if len(n) < 6 or n in ("1", "2", "3"):
            respostas.append("Me conta um pouquinho mais? O que exatamente está acontecendo? 🙂")
            return fim()
        if not st.pop("pediu", True):   # ainda não pediu chamado: pergunta antes de registrar
            st.update(passo="oferta_registro", pendente=texto.strip()[:3000])
            respostas.append("Entendi! Quer que eu abra um chamado pra equipe cuidar disso?")
            return fim()
        ch = _abrir_chamado(db, c, u, texto)
        st.update(passo=None, ultimo_chamado=ch.id, ultimo_chamado_em=time.time())
        respostas.append(_f(cf["msg_chamado_aberto"], numero=ch.id, titulo=ch.titulo, link=f"{S.APP_URL}/chamados/{ch.id}"))
        if not equipe_no_horario(c):
            respostas.append(f"Agora estamos fora do expediente ({S.texto_expediente(_exp(c))}), então a equipe pega ele *{retorno_equipe(c)}*.")
        return fim()

    if passo == "oferta_registro":   # a Lia perguntou se a pessoa quer o chamado
        pendente = st.pop("pendente", "") or ""
        aceitou = intencao == "confirmar" or ACEITA_CHAMADO.search(n)
        if aceitou or PEDE_CHAMADO.search(n):
            desc = pendente if aceitou else (pendente + "\n" + texto.strip()).strip()
            if len(norm(desc).strip()) < 6:
                st["passo"] = "descrever"
                respostas.append(cf["msg_descreva"])
                return fim()
            ch = _abrir_chamado(db, c, u, desc)
            st.update(passo=None, ultimo_chamado=ch.id, ultimo_chamado_em=time.time())
            respostas.append(_f(cf["msg_chamado_aberto"], numero=ch.id, titulo=ch.titulo, link=f"{S.APP_URL}/chamados/{ch.id}"))
            if not equipe_no_horario(c):
                respostas.append(f"Agora estamos fora do expediente ({S.texto_expediente(_exp(c))}), então a equipe pega ele *{retorno_equipe(c)}*.")
            return fim()
        if intencao == "negar":
            st["passo"] = None
            respostas.append("Tudo bem, não abri nada 🙂 Se precisar, é só me chamar.")
            return fim()
        st["passo"] = passo = None   # mudou de assunto: segue o fluxo normal

    num = re.search(r"(?:#|chamado\s*n?[ºo°]?\s*)(\d{1,7})", n) or (re.fullmatch(r"(\d{3,7})", n) if passo == "lista" else None)
    if num:
        st["passo"] = None
        respostas.append(_detalhe_chamado(db, u, int(num.group(1))))
        return fim()

    opcao = n if n in ("1", "2", "3") else None
    if not intencao and not opcao:
        intencao = detectar_ia(texto, f"passo: {passo or 'menu'}")
    if opcao == "1" or intencao == "abrir":
        pediu = opcao == "1" or bool(PEDE_CHAMADO.search(n))
        if pediu and len(n) >= 25 and not opcao:   # pediu o chamado e já descreveu o problema
            ch = _abrir_chamado(db, c, u, texto)
            st.update(passo=None, ultimo_chamado=ch.id, ultimo_chamado_em=time.time(), cumprimentou=True, cumprimentou_em=time.time())
            oi, txt = _cumprimento(texto, u), _f(cf["msg_chamado_aberto"], numero=ch.id, titulo=ch.titulo, link=f"{S.APP_URL}/chamados/{ch.id}")
            respostas.append(oi + (txt.replace("Prontinho! Abri", "Já abri", 1) if oi else txt))
            return fim()
        if pediu or len(n) < 25:
            st.update(passo="descrever", pediu=pediu)
            respostas.append(cf["msg_descreva"])
            return fim()
        # contou um problema, mas não pediu chamado: só registra se a pessoa disser que quer
        st.update(passo="oferta_registro", pendente=texto.strip()[:3000], cumprimentou=True, cumprimentou_em=time.time())
        respostas.append(_cumprimento(texto, u) + "Entendi! Quer que eu abra um chamado pra equipe cuidar disso?")
        return fim()
    if opcao == "2" or intencao == "acompanhar":
        txt = _lista_chamados(db, u)
        st["passo"] = "oferta_abrir" if txt.startswith("Por aqui não tem") else "lista"
        respostas.append(txt)
        return fim()
    if passo in ("oferta_abrir", "pergunta") and intencao == "confirmar":
        st.update(passo="descrever", pediu=True)
        respostas.append("Beleza! Me conta o que está acontecendo 🙂")
        return fim()
    if intencao == "negar":
        st["passo"] = None
        respostas.append("Tudo bem! Se precisar de qualquer coisa, é só me chamar 😉")
        return fim()
    if opcao == "3":
        st["passo"] = None; gravar_bot(c, st)
        return _transferir(c, cf, respostas)
    if intencao == "agradecimento":
        st["passo"] = None
        respostas.append(cf["msg_agradecimento"])
        return fim()
    # saudação, "ok" ou algo que não entendi: conversa, sem menu numerado
    st["passo"] = None
    if intencao == "confirmar":
        respostas.append("Combinado! Precisando de algo, é só falar 🙂")
        return fim()
    recente = time.time() - st.get("cumprimentou_em", 0) < 6 * 3600
    if intencao == "saudacao" or not recente:
        if recente:
            respostas.append(f"Oi de novo, {_primeiro(u.nome)}! 😊 Em que posso te ajudar?")
        else:
            ola = _f(cf["msg_boas_vindas"], nome=_primeiro(u.nome), app=S.APP_NOME)
            if re.search(r"tudo (bem|bom|certo|joia)|como vai|beleza", n):   # o cliente já perguntou: responde em vez de perguntar de volta
                ola = ola.replace("Tudo bem?", "Tudo ótimo por aqui, obrigada!") if "Tudo bem?" in ola else ola + " Tudo ótimo por aqui, obrigada!"
            respostas.append(ola + "\n\n" + cf["msg_menu"])
        st["cumprimentou"], st["cumprimentou_em"] = True, time.time()
        return fim()
    st["passo"] = "pergunta"
    respostas.append("Desculpa, acho que não entendi direito 😅 Você quer abrir um chamado, saber de algum que já está aberto "
                     "ou falar com alguém da equipe?")
    return fim()


# ---------------- Lia no grupo da equipe ----------------
def processar_grupo(body: dict):
    """Mensagem num grupo que marca o número da Central (ou começa com "Lia"): ela responde ali mesmo."""
    cf = conf()
    if not cf.get("responder_grupos", True):
        return
    d = body.get("data", body)
    for m in d if isinstance(d, list) else [d]:
        if not isinstance(m, dict):
            continue
        key = m.get("key") or {}
        grupo = key.get("remoteJid") or ""
        if not grupo.endswith("@g.us") or key.get("fromMe"):
            continue
        msg = m.get("message") or {}
        ext = msg.get("extendedTextMessage") or {}
        texto = msg.get("conversation") or ext.get("text") or ""
        if not texto:
            continue
        ctx = m.get("contextInfo") or ext.get("contextInfo") or {}
        mencoes = {str(j).split("@")[0].split(":")[0] for j in ctx.get("mentionedJid") or []}
        proprios = {WA.numero_conectado() or "", str(cf.get("lid_proprio") or "")} - {""}
        limpo = re.sub(r"@\d+", "", texto).strip()
        pelo_nome = re.match(r"(ol[aá]|oi|e a[ií])?[\s,!]*lia\b", limpo, re.I)
        if not (mencoes & proprios or pelo_nome):
            continue
        if pelo_nome:
            limpo = limpo[pelo_nome.end():].strip(" ,!?:")
        rem = next((x for x in (key.get("participantAlt"), key.get("participantPn"), key.get("participant"))
                    if str(x or "").endswith("@s.whatsapp.net")), "")
        tel = rem.split("@")[0].split(":")[0]
        resposta = responder_equipe(limpo, tel, m.get("pushName"))
        WA.enviar(grupo, (f"@{tel} " if tel else "") + resposta, [tel] if tel else [])


def _prazo(dt) -> str:
    if not dt:
        return ""
    txt = f"{(dt - FUSO):%d/%m %H:%M}"
    return txt + (" ⚠️ *vencido*" if dt < datetime.utcnow() else "")


def responder_equipe(texto: str, tel: str, nome_wa: str | None = None) -> str:
    db = SessionLocal()
    try:
        u = usuario_pelo_telefone(db, para_e164(tel)) if tel else None
        nome = _primeiro(u.nome) if u else (nome_wa or "").split()[0] if nome_wa else ""
        t = norm(texto)
        abertos = (Status.novo, Status.em_atendimento, Status.planejado, Status.aguardando_cliente)
        base = db.query(Chamado).filter(Chamado.excluido_em == None)
        n = re.search(r"#\s*(\d+)|chamado\s*(\d+)|^(\d+)$", t)
        if n:
            cid = int(next(x for x in n.groups() if x))
            ch = base.filter(Chamado.id == cid).first()
            if not ch:
                return f"Não encontrei o chamado #{cid}."
            txt = f"*Chamado #{ch.id}* · {ch.titulo}\nCliente: {ch.solicitante.nome}" + (f" · {ch.empresa.nome}" if ch.empresa else "")
            txt += f"\nSituação: *{STATUS_LABEL[ch.status.value]}* · Técnico: {ch.tecnico.nome if ch.tecnico else '_sem técnico_'}"
            if ch.status in abertos and ch.sla_solucao_em:
                txt += f"\nPrazo de solução: {_prazo(ch.sla_solucao_em)}"
            ult = ch.mensagens[-1] if ch.mensagens else None
            if ult and ult.corpo:
                txt += f"\nÚltima mensagem ({(ult.criado_em - FUSO):%d/%m %H:%M}): {re.sub(r"⟦[^⟧]*⟧", "[imagem]", S.limpar_texto_email(ult.corpo))[:250]}"
            return txt + f"\n\n{S.APP_URL}/chamados/{ch.id}"
        if re.search(r"\bmeus\b|\bminha fila\b|comigo", t):
            if not u:
                return "Não achei seu celular no cadastro da Central. Confira o telefone no seu usuário."
            lista = base.filter(Chamado.tecnico_id == u.id, Chamado.status.in_(abertos)).order_by(Chamado.sla_solucao_em.asc().nullslast()).limit(10).all()
            if not lista:
                return f"{nome}, você não tem chamados em aberto. 🎉"
            return f"Seus chamados em aberto, {nome}:\n\n" + "\n".join(
                f"*#{c.id}* · {c.titulo[:50]} — _{STATUS_LABEL[c.status.value]}_" + (f" · prazo {_prazo(c.sla_solucao_em)}" if c.sla_solucao_em else "")
                for c in lista)
        if re.search(r"fila|sem tecnico|abertos|em aberto|pendentes|resumo|como esta", t):
            todos = base.filter(Chamado.status.in_(abertos)).all()
            sem = sorted([c for c in todos if not c.tecnico_id], key=lambda c: c.id)
            vencidos = [c for c in todos if c.sla_solucao_em and c.sla_solucao_em < datetime.utcnow() and c.status != Status.aguardando_cliente]
            txt = f"*Fila agora:* {len(todos)} chamado{'s' if len(todos) != 1 else ''} em aberto · {len(sem)} sem técnico · {len(vencidos)} com SLA vencido"
            if sem:
                txt += "\n\n*Sem técnico:*\n" + "\n".join(f"*#{c.id}* · {c.titulo[:50]} ({c.empresa.nome if c.empresa else ''})" for c in sem[:10])
            if vencidos:
                txt += "\n\n*SLA vencido:*\n" + "\n".join(f"*#{c.id}* · {c.titulo[:50]} · {c.tecnico.nome.split()[0] if c.tecnico else 'sem técnico'}" for c in vencidos[:10])
            return txt
        return (f"Oi{', ' + nome if nome else ''}! 👋 Sou a *Lia*, a assistente da Central de Atendimento da OneWay IT.\n\n"
                "Aqui no grupo eu aviso os *chamados novos*, as *atribuições* e o *SLA* perto de vencer. "
                "No WhatsApp da Central eu atendo os clientes: abro chamados, conto o andamento e chamo vocês quando precisam de alguém.\n\n"
                "Me marque aqui com:\n• *#313* · resumo de um chamado\n• *fila* · chamados em aberto, sem técnico e com SLA vencido\n• *meus* · seus chamados em aberto")
    finally:
        db.close()
