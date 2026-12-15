"""OneWay Monitor (monitor.onewayit.com.br): servidor, containers e endereços acompanhados minuto a minuto, com alerta por e-mail.

Roda com network_mode host (enxerga 127.0.0.1 das outras aplicações) e lê o Docker pelo socket.
Banco: SQLite em /data/monitor.db. Acesso: e-mail da equipe + código de 6 dígitos (10 minutos)."""
import hashlib
import json
import logging
import os
import secrets
import smtplib
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

import docker
import httpx
import psutil
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

log = logging.getLogger("monitor")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for _n in ("apscheduler", "httpx"):
    logging.getLogger(_n).setLevel(logging.WARNING)

DB = os.environ.get("MONITOR_DB", "/data/monitor.db")
HOSTFS = os.environ.get("HOSTFS", "/hostfs")
SERVIDOR = os.environ.get("SERVIDOR_NOME", "Servidor OneWay")
URL = os.environ.get("MONITOR_URL", "https://monitor.onewayit.com.br")
FUSO = timezone(timedelta(hours=-3))
COLETA_S = 60
RETENCAO_DIAS = 7

PADRAO_CONF = {
    "cpu_host": 85, "mem_host": 90, "disco_host": 85,       # % no servidor, por 5 minutos seguidos (disco: na hora)
    "cpu_container": 90, "mem_container": 90,               # % do limite (ou da máquina) por 5 minutos
    "lentidao_ms": 4000,                                     # checagem HTTP acima disso conta como lenta
    "falhas_http": 2,                                        # checagens seguidas com erro para abrir alerta
    "minutos_recurso": 5,
    "emails": ["lucas@onewayit.com.br", "elcio@onewayit.com.br"],
    "avisar_normalizou": True,
}
EQUIPE = [("lucas@onewayit.com.br", "Lucas Silva", 1), ("elcio@onewayit.com.br", "Élcio Peixotto", 1),
          ("felipe@onewayit.com.br", "Felipe Bitarães", 0), ("gabriel@onewayit.com.br", "Gabriel Silva", 0)]
CHECAGENS_INICIAIS = [
    ("Central de Atendimento", "https://atendimento.onewayit.com.br/entrar", 200),
    ("GLPI (aviso de mudança)", "https://suporte.onewayit.com.br/_oneway/", 200),
    ("Financeiro", "https://financeiro.onewayit.com.br/", 0),
    ("Site OneWay IT", "https://onewayit.com.br/", 0),
    ("Central (local)", "http://127.0.0.1:3030/entrar", 200),
    ("Evolution API (WhatsApp)", "http://127.0.0.1:8082/", 0),
]
APELIDOS = {"oneway-central": "Central de Atendimento", "oneway-central-postgres": "Banco da Central",
            "oneway-central-evolution": "WhatsApp (Evolution)", "oneway-central-evolution-db": "Banco do WhatsApp",
            "fin-oneway-app": "Financeiro", "fin-oneway-db": "Banco do Financeiro", "oneway-monitor": "Monitor"}

app = FastAPI(title="OneWay Monitor", docs_url=None, redoc_url=None, openapi_url=None)
_trava = threading.Lock()
_ultimo: dict = {"host": {}, "containers": [], "em": None}
_rede_ant: dict = {}
_contagem: dict = {}   # chave de alerta -> ciclos seguidos com problema


# ---------------- banco ----------------
@contextmanager
def banco():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def iniciar_banco():
    with banco() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS usuario (email TEXT PRIMARY KEY, nome TEXT, admin INTEGER DEFAULT 0, ativo INTEGER DEFAULT 1,
            criado_em TEXT, ultimo_acesso TEXT);
        CREATE TABLE IF NOT EXISTS codigo (email TEXT PRIMARY KEY, hash TEXT, expira REAL, tentativas INTEGER DEFAULT 0, pedido_em REAL);
        CREATE TABLE IF NOT EXISTS sessao (token TEXT PRIMARY KEY, email TEXT, criada REAL, visto REAL, ip TEXT);
        CREATE TABLE IF NOT EXISTS acesso (id INTEGER PRIMARY KEY, email TEXT, ip TEXT, sucesso INTEGER, detalhe TEXT, em TEXT);
        CREATE TABLE IF NOT EXISTS acao (id INTEGER PRIMARY KEY, email TEXT, container TEXT, acao TEXT, resultado TEXT, em TEXT);
        CREATE TABLE IF NOT EXISTS conf (chave TEXT PRIMARY KEY, valor TEXT);
        CREATE TABLE IF NOT EXISTS amostra_host (ts INTEGER PRIMARY KEY, cpu REAL, mem REAL, disco REAL, carga REAL, rx REAL, tx REAL);
        CREATE TABLE IF NOT EXISTS amostra_container (ts INTEGER, nome TEXT, cpu REAL, mem REAL, mem_bytes REAL, rx REAL, tx REAL, ok INTEGER);
        CREATE INDEX IF NOT EXISTS ix_ac ON amostra_container(nome, ts);
        CREATE TABLE IF NOT EXISTS checagem (id INTEGER PRIMARY KEY, nome TEXT, url TEXT, esperado INTEGER DEFAULT 0, ativo INTEGER DEFAULT 1,
            ultimo_status INTEGER, ultimo_ms REAL, ultimo_erro TEXT, ultimo_em TEXT);
        CREATE TABLE IF NOT EXISTS amostra_http (ts INTEGER, checagem_id INTEGER, ok INTEGER, ms REAL, status INTEGER);
        CREATE INDEX IF NOT EXISTS ix_ah ON amostra_http(checagem_id, ts);
        CREATE TABLE IF NOT EXISTS alerta (id INTEGER PRIMARY KEY, chave TEXT, tipo TEXT, titulo TEXT, detalhe TEXT, aberto_em TEXT,
            fechado_em TEXT, reconhecido_por TEXT, reconhecido_em TEXT);
        CREATE INDEX IF NOT EXISTS ix_alerta ON alerta(chave, fechado_em);
        """)
        if not c.execute("SELECT 1 FROM usuario").fetchone():
            for e, n, a in EQUIPE:
                c.execute("INSERT INTO usuario(email,nome,admin,criado_em) VALUES(?,?,?,?)", (e, n, a, agora_txt()))
        if not c.execute("SELECT 1 FROM checagem").fetchone():
            for n, u, e in CHECAGENS_INICIAIS:
                c.execute("INSERT INTO checagem(nome,url,esperado) VALUES(?,?,?)", (n, u, e))


def agora_txt() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def conf() -> dict:
    with banco() as c:
        r = c.execute("SELECT valor FROM conf WHERE chave='geral'").fetchone()
    return {**PADRAO_CONF, **(json.loads(r["valor"]) if r else {})}


def salvar_conf(v: dict):
    with banco() as c:
        c.execute("INSERT OR REPLACE INTO conf(chave,valor) VALUES('geral',?)", (json.dumps(v, ensure_ascii=False),))


# ---------------- e-mail ----------------
def enviar_email(para: list[str], assunto: str, titulo: str, corpo_html: str, cor="#0076CE"):
    host, porta = os.environ.get("SMTP_HOST"), int(os.environ.get("SMTP_PORT") or 587)
    if not host or not para:
        log.warning("e-mail não enviado (sem SMTP ou destinatário): %s", assunto)
        return
    rem = os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER")
    html = f"""<!doctype html><html><body style="margin:0;background:#F5F7FA;font-family:Poppins,Arial,sans-serif">
<table width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:24px 12px">
<table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;background:#fff;border:1px solid #E3E6EA;border-radius:12px;overflow:hidden">
<tr><td style="height:4px;background:{cor};font-size:0">&nbsp;</td></tr>
<tr><td style="padding:20px 28px;border-bottom:1px solid #E3E6EA"><img src="{URL}/static/ow-logo.png" height="44" alt="OneWay IT" style="display:block;height:44px">
</td></tr><tr><td style="padding:22px 28px"><div style="font:600 11px Arial;letter-spacing:.09em;text-transform:uppercase;color:{cor}">OneWay Monitor</div>
<h1 style="margin:6px 0 10px;font:700 19px Arial;color:#2B2B2B">{titulo}</h1><div style="font:14px/1.6 Arial;color:#4a4a4a">{corpo_html}</div>
<p style="margin:20px 0 0"><a href="{URL}" style="display:inline-block;background:#0076CE;color:#fff;padding:10px 18px;border-radius:8px;text-decoration:none;font:700 13px Arial">Abrir o monitor</a></p>
</td></tr><tr><td style="padding:14px 28px;background:#F5F7FA;border-top:1px solid #E3E6EA;font:11px Arial;color:#6B6B6B">monitor.onewayit.com.br · OneWay IT Tecnologia</td></tr>
</table></td></tr></table></body></html>"""
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = formataddr(("OneWay Monitor", rem)), ", ".join(para), assunto
    m["Message-ID"] = make_msgid(domain=rem.split("@")[-1])
    m.set_content(f"{titulo}\n\n" + corpo_html.replace("<br>", "\n"))
    m.add_alternative(html, subtype="html")
    with smtplib.SMTP(host, porta, timeout=30) as s:
        s.ehlo()
        if porta != 25:
            s.starttls(); s.ehlo()
        if os.environ.get("SMTP_USER"):
            s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASS", ""))
        s.send_message(m)


def email_async(*a, **k):
    def run():
        try:
            enviar_email(*a, **k)
        except Exception:
            log.exception("falha ao enviar e-mail")
    threading.Thread(target=run, daemon=True).start()


# ---------------- coleta ----------------
_doc = None


def dk():
    global _doc
    if _doc is None:
        _doc = docker.DockerClient(base_url="unix:///var/run/docker.sock", timeout=20)
    return _doc


def _stats(ct) -> dict:
    nome = ct.name
    base = {"nome": nome, "apelido": APELIDOS.get(nome, ""), "imagem": (ct.image.tags or [ct.image.short_id])[0] if ct.image else "",
            "estado": ct.status, "saude": (ct.attrs.get("State", {}).get("Health") or {}).get("Status"),
            "iniciado": ct.attrs.get("State", {}).get("StartedAt"), "reinicios": ct.attrs.get("RestartCount", 0),
            "compose": (ct.labels or {}).get("com.docker.compose.project", ""), "cpu_pct": None, "mem_pct": None, "mem_bytes": None,
            "mem_limite": None, "rede_rx_bps": None, "rede_tx_bps": None, "disco_le": None, "disco_esc": None}
    if ct.status != "running":
        return base
    try:
        s = ct.stats(stream=False)
        cpu, pre = s["cpu_stats"], s["precpu_stats"]
        d_cpu = cpu["cpu_usage"]["total_usage"] - pre.get("cpu_usage", {}).get("total_usage", 0)
        d_sys = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
        ncpu = cpu.get("online_cpus") or len(cpu["cpu_usage"].get("percpu_usage") or [1])
        base["cpu_pct"] = round(d_cpu / d_sys * ncpu * 100, 2) if d_sys > 0 else 0.0
        m = s.get("memory_stats", {})
        uso = m.get("usage", 0) - (m.get("stats", {}).get("inactive_file") or m.get("stats", {}).get("total_inactive_file") or 0)
        lim = m.get("limit") or psutil.virtual_memory().total
        base.update(mem_bytes=uso, mem_limite=lim, mem_pct=round(uso / lim * 100, 2) if lim else None)
        rx = sum(v.get("rx_bytes", 0) for v in (s.get("networks") or {}).values())
        tx = sum(v.get("tx_bytes", 0) for v in (s.get("networks") or {}).values())
        agora = time.time()
        ant = _rede_ant.get(nome)
        if ant and agora > ant[0]:
            base["rede_rx_bps"] = max(0, (rx - ant[1]) / (agora - ant[0]))
            base["rede_tx_bps"] = max(0, (tx - ant[2]) / (agora - ant[0]))
        _rede_ant[nome] = (agora, rx, tx)
        io = (s.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []
        base["disco_le"] = sum(x.get("value", 0) for x in io if x.get("op", "").lower() == "read")
        base["disco_esc"] = sum(x.get("value", 0) for x in io if x.get("op", "").lower() == "write")
    except Exception as e:
        log.warning("stats %s: %s", nome, e)
    return base


def coletar():
    ts = int(time.time())
    vm = psutil.virtual_memory()
    try:
        disco = psutil.disk_usage(HOSTFS)
    except Exception:
        disco = psutil.disk_usage("/")
    pn = psutil.net_io_counters(pernic=True)   # só placas reais (sem lo, docker0, br-*, veth*)
    reais = [v for k, v in pn.items() if not k.startswith(("lo", "docker", "br-", "veth"))]
    net = type("N", (), {"bytes_recv": sum(v.bytes_recv for v in reais), "bytes_sent": sum(v.bytes_sent for v in reais)})
    ant = _rede_ant.get("__host")
    rx = tx = None
    if ant:
        rx, tx = (net.bytes_recv - ant[1]) / (ts - ant[0] or 1), (net.bytes_sent - ant[2]) / (ts - ant[0] or 1)
    _rede_ant["__host"] = (ts, net.bytes_recv, net.bytes_sent)
    with open("/proc/uptime") as f:
        uptime = float(f.read().split()[0])
    host = {"cpu_pct": psutil.cpu_percent(interval=1), "mem_pct": vm.percent, "mem_total": vm.total, "mem_usada": vm.total - vm.available,
            "disco_pct": disco.percent, "disco_total": disco.total, "disco_usado": disco.used, "carga": os.getloadavg()[0],
            "ncpu": psutil.cpu_count(), "uptime_s": uptime, "rede_rx_bps": rx, "rede_tx_bps": tx}
    try:
        cts = dk().containers.list(all=True)
        with ThreadPoolExecutor(8) as ex:
            conts = list(ex.map(_stats, cts))
    except Exception as e:
        log.error("docker: %s", e)
        conts = []
    conts.sort(key=lambda x: x["nome"])
    with _trava:
        _ultimo.update(host=host, containers=conts, em=agora_txt())
    with banco() as c:
        c.execute("INSERT OR REPLACE INTO amostra_host VALUES(?,?,?,?,?,?,?)",
                  (ts, host["cpu_pct"], host["mem_pct"], host["disco_pct"], host["carga"], rx, tx))
        c.executemany("INSERT INTO amostra_container VALUES(?,?,?,?,?,?,?,?)",
                      [(ts, x["nome"], x["cpu_pct"], x["mem_pct"], x["mem_bytes"], x["rede_rx_bps"], x["rede_tx_bps"],
                        int(x["estado"] == "running" and x["saude"] in (None, "healthy", "starting"))) for x in conts])
    avaliar_recursos(host, conts)


def checar_um(ch) -> dict:
    t0 = time.time()
    try:
        r = httpx.get(ch["url"], timeout=15, follow_redirects=True, verify=True, headers={"User-Agent": "OneWay-Monitor/1.0"})
        ms = (time.time() - t0) * 1000
        ok = (r.status_code == ch["esperado"]) if ch["esperado"] else r.status_code < 400
        return {"id": ch["id"], "ok": ok, "ms": ms, "status": r.status_code, "erro": None if ok else f"HTTP {r.status_code}"}
    except Exception as e:
        return {"id": ch["id"], "ok": False, "ms": (time.time() - t0) * 1000, "status": None, "erro": type(e).__name__ + ": " + str(e)[:160]}


def checar_http():
    with banco() as c:
        chs = [dict(r) for r in c.execute("SELECT * FROM checagem WHERE ativo=1")]
    if not chs:
        return
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(checar_um, chs))
    ts = int(time.time())
    with banco() as c:
        for r in res:
            c.execute("UPDATE checagem SET ultimo_status=?, ultimo_ms=?, ultimo_erro=?, ultimo_em=? WHERE id=?",
                      (r["status"], r["ms"], r["erro"], agora_txt(), r["id"]))
            c.execute("INSERT INTO amostra_http VALUES(?,?,?,?,?)", (ts, r["id"], int(r["ok"]), r["ms"], r["status"]))
    cf = conf()
    nomes = {x["id"]: x for x in chs}
    for r in res:
        ch = nomes[r["id"]]
        problema = None
        if not r["ok"]:
            problema = f"{ch['url']} respondeu com erro: {r['erro']}"
        situacao(f"http:{r['id']}", "http", f"Fora do ar: {ch['nome']}", problema, int(cf["falhas_http"]))
        lento = r["ok"] and r["ms"] > float(cf["lentidao_ms"])
        situacao(f"lento:{r['id']}", "lentidao", f"Lentidão: {ch['nome']}",
                 f"{ch['url']} levou {r['ms']:.0f} ms (limite {cf['lentidao_ms']} ms)" if lento else None, 3)


def avaliar_recursos(host, conts):
    cf = conf()
    n = int(cf["minutos_recurso"])
    situacao("host:cpu", "recurso", "CPU do servidor alta",
             f"CPU em {host['cpu_pct']:.0f}% (limite {cf['cpu_host']}%)" if host["cpu_pct"] >= float(cf["cpu_host"]) else None, n)
    situacao("host:mem", "recurso", "Memória do servidor alta",
             f"Memória em {host['mem_pct']:.0f}% (limite {cf['mem_host']}%)" if host["mem_pct"] >= float(cf["mem_host"]) else None, n)
    situacao("host:disco", "recurso", "Disco do servidor quase cheio",
             f"Disco em {host['disco_pct']:.0f}% (limite {cf['disco_host']}%)" if host["disco_pct"] >= float(cf["disco_host"]) else None, 1)
    for x in conts:
        nome = x["apelido"] or x["nome"]
        parado = x["estado"] != "running"
        doente = x["saude"] == "unhealthy"
        situacao(f"ct:{x['nome']}", "container", f"Container parado: {nome}" if parado else f"Container com problema: {nome}",
                 f"{x['nome']} está {x['estado']}" if parado else (f"{x['nome']} está unhealthy" if doente else None), 2)
        alto = x["cpu_pct"] is not None and x["cpu_pct"] >= float(cf["cpu_container"])
        situacao(f"ctcpu:{x['nome']}", "recurso", f"CPU alta: {nome}", f"{x['nome']} usando {x['cpu_pct']:.0f}% de CPU" if alto else None, n)
        mem = x["mem_pct"] is not None and x["mem_limite"] and x["mem_limite"] < psutil.virtual_memory().total and x["mem_pct"] >= float(cf["mem_container"])
        situacao(f"ctmem:{x['nome']}", "recurso", f"Memória no limite: {nome}", f"{x['nome']} em {x['mem_pct']:.0f}% do limite" if mem else None, n)


def situacao(chave: str, tipo: str, titulo: str, problema: str | None, ciclos: int):
    """Abre o alerta depois de `ciclos` coletas seguidas com problema; fecha quando normaliza. Avisa por e-mail nos dois casos."""
    with banco() as c:
        aberto = c.execute("SELECT * FROM alerta WHERE chave=? AND fechado_em IS NULL", (chave,)).fetchone()
        if problema:
            _contagem[chave] = _contagem.get(chave, 0) + 1
            if not aberto and _contagem[chave] >= ciclos:
                c.execute("INSERT INTO alerta(chave,tipo,titulo,detalhe,aberto_em) VALUES(?,?,?,?,?)", (chave, tipo, titulo, problema, agora_txt()))
                cf = conf()
                email_async(cf["emails"], f"[ALERTA] {titulo}", titulo,
                            f"{problema}<br><br>Detectado em {datetime.now(FUSO):%d/%m/%Y %H:%M} (horário de Brasília) no {SERVIDOR}.", cor="#E0463A")
                log.warning("alerta aberto: %s · %s", titulo, problema)
        else:
            _contagem.pop(chave, None)
            if aberto:
                c.execute("UPDATE alerta SET fechado_em=? WHERE id=?", (agora_txt(), aberto["id"]))
                cf = conf()
                if cf.get("avisar_normalizou"):
                    dur = datetime.now(timezone.utc) - datetime.fromisoformat(aberto["aberto_em"])
                    email_async(cf["emails"], f"[NORMALIZADO] {aberto['titulo']}", f"Normalizado: {aberto['titulo']}",
                                f"Voltou ao normal depois de {fmt_dur(dur.total_seconds())}.<br>Problema registrado: {aberto['detalhe']}", cor="#22A06B")
                log.info("alerta fechado: %s", aberto["titulo"])


def fmt_dur(s: float) -> str:
    s = int(s)
    if s < 3600:
        return f"{max(1, s // 60)} min"
    if s < 86400:
        return f"{s // 3600} h {s % 3600 // 60} min"
    return f"{s // 86400} d {s % 86400 // 3600} h"


def limpar():
    corte = int(time.time()) - RETENCAO_DIAS * 86400
    with banco() as c:
        for t in ("amostra_host", "amostra_container", "amostra_http"):
            c.execute(f"DELETE FROM {t} WHERE ts < ?", (corte,))
        c.execute("DELETE FROM sessao WHERE visto < ?", (time.time() - 30 * 86400,))
        c.execute("DELETE FROM alerta WHERE fechado_em IS NOT NULL AND fechado_em < ?", ((datetime.now(timezone.utc) - timedelta(days=90)).isoformat(),))


# ---------------- acesso ----------------
def _hash(cod: str) -> str:
    return hashlib.sha256((cod + os.environ.get("SECRET_KEY", "")).encode()).hexdigest()


def _ip(req: Request) -> str:
    return req.headers.get("cf-connecting-ip") or req.headers.get("x-forwarded-for", "").split(",")[0].strip() or (req.client.host if req.client else "")


def usuario(req: Request) -> dict:
    tok = req.cookies.get("mon_sessao")
    if not tok:
        raise HTTPException(401)
    with banco() as c:
        s = c.execute("SELECT s.*, u.nome, u.admin FROM sessao s JOIN usuario u ON u.email=s.email AND u.ativo=1 WHERE token=?",
                      (hashlib.sha256(tok.encode()).hexdigest(),)).fetchone()
        if not s or time.time() - s["visto"] > 14 * 86400:
            raise HTTPException(401)
        c.execute("UPDATE sessao SET visto=? WHERE token=?", (time.time(), s["token"]))
        c.execute("UPDATE usuario SET ultimo_acesso=? WHERE email=?", (agora_txt(), s["email"]))
    return {"email": s["email"], "nome": s["nome"], "admin": bool(s["admin"])}


def admin(u: dict = Depends(usuario)) -> dict:
    if not u["admin"]:
        raise HTTPException(403, "Só administradores")
    return u


@app.post("/api/solicitar-codigo")
async def solicitar_codigo(req: Request):
    email = str((await req.json()).get("email", "")).strip().lower()
    with banco() as c:
        u = c.execute("SELECT * FROM usuario WHERE email=? AND ativo=1", (email,)).fetchone()
        ant = c.execute("SELECT pedido_em FROM codigo WHERE email=?", (email,)).fetchone()
        if u and not (ant and time.time() - ant["pedido_em"] < 45):
            cod = f"{secrets.randbelow(10**6):06d}"
            c.execute("INSERT OR REPLACE INTO codigo VALUES(?,?,?,?,?)", (email, _hash(cod), time.time() + 600, 0, time.time()))
            email_async([email], f"Seu código de acesso: {cod}", "Código de acesso ao monitor",
                         f"Olá, {u['nome'].split()[0]}! Seu código é<br><br><span style='font:700 30px monospace;letter-spacing:6px;color:#0076CE'>{cod}</span>"
                         "<br><br>Ele vale por 10 minutos. Se não foi você que pediu, ignore este e-mail.")
        c.execute("INSERT INTO acesso(email,ip,sucesso,detalhe,em) VALUES(?,?,?,?,?)",
                  (email, _ip(req), 0, "código pedido" if u else "e-mail sem acesso", agora_txt()))
    return {"ok": True}   # mesma resposta para quem não tem acesso


@app.post("/api/entrar")
async def entrar(req: Request, resp: Response):
    d = await req.json()
    email, cod = str(d.get("email", "")).strip().lower(), str(d.get("codigo", "")).strip()
    with banco() as c:
        r = c.execute("SELECT * FROM codigo WHERE email=?", (email,)).fetchone()
        ok = bool(r and r["expira"] > time.time() and r["tentativas"] < 5 and secrets.compare_digest(r["hash"], _hash(cod)))
        if r and not ok:
            c.execute("UPDATE codigo SET tentativas=tentativas+1 WHERE email=?", (email,))
        c.execute("INSERT INTO acesso(email,ip,sucesso,detalhe,em) VALUES(?,?,?,?,?)",
                  (email, _ip(req), int(ok), "entrou" if ok else "código inválido", agora_txt()))
        if not ok:
            raise HTTPException(400, "Código inválido ou expirado")
        c.execute("DELETE FROM codigo WHERE email=?", (email,))
        tok = secrets.token_urlsafe(32)
        c.execute("INSERT INTO sessao VALUES(?,?,?,?,?)", (hashlib.sha256(tok.encode()).hexdigest(), email, time.time(), time.time(), _ip(req)))
    resp.set_cookie("mon_sessao", tok, max_age=14 * 86400, httponly=True, secure=True, samesite="lax")
    return {"ok": True}


@app.post("/api/sair")
def sair(req: Request, resp: Response):
    tok = req.cookies.get("mon_sessao")
    if tok:
        with banco() as c:
            c.execute("DELETE FROM sessao WHERE token=?", (hashlib.sha256(tok.encode()).hexdigest(),))
    resp.delete_cookie("mon_sessao")
    return {"ok": True}


@app.get("/api/eu")
def eu(u: dict = Depends(usuario)):
    return {**u, "servidor": SERVIDOR}


# ---------------- dados ----------------
PERIODOS = {"1h": (3600, 60), "6h": (6 * 3600, 300), "24h": (86400, 900), "7d": (7 * 86400, 3600)}


@app.get("/api/visao")
def visao(u: dict = Depends(usuario)):
    with _trava:
        ult = json.loads(json.dumps(_ultimo))
    with banco() as c:
        http = [dict(r) for r in c.execute("SELECT * FROM checagem ORDER BY nome")]
        corte = int(time.time()) - 86400
        for h in http:
            r = c.execute("SELECT AVG(ok)*100 d FROM amostra_http WHERE checagem_id=? AND ts>=?", (h["id"], corte)).fetchone()
            h["disponibilidade_24h"] = r["d"]
        alertas = [dict(r) for r in c.execute("SELECT * FROM alerta WHERE fechado_em IS NULL ORDER BY aberto_em DESC")]
    return {**ult, "http": http, "alertas": alertas}


@app.get("/api/host/historico")
def host_hist(periodo: str = "6h", u: dict = Depends(usuario)):
    dur, passo = PERIODOS.get(periodo, PERIODOS["6h"])
    with banco() as c:
        rows = c.execute(f"SELECT (ts/{passo})*{passo} t, AVG(cpu) cpu, AVG(mem) mem, AVG(disco) disco, AVG(rx) rx, AVG(tx) tx "
                         "FROM amostra_host WHERE ts>=? GROUP BY t ORDER BY t", (int(time.time()) - dur,)).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/containers/{nome}")
def container(nome: str, u: dict = Depends(usuario)):
    with _trava:
        x = next((c for c in _ultimo["containers"] if c["nome"] == nome), None)
    if not x:
        raise HTTPException(404)
    try:
        ct = dk().containers.get(nome)
        a = ct.attrs
        x = {**x, "criado": a.get("Created"), "comando": " ".join(a.get("Config", {}).get("Cmd") or []),
             "volumes": [{"origem": m.get("Source") or m.get("Name"), "destino": m.get("Destination"), "modo": "rw" if m.get("RW") else "ro"}
                         for m in a.get("Mounts", [])],
             "portas": [f"{(v or [{}])[0].get('HostIp', '')}:{(v or [{}])[0].get('HostPort', '')} → {k}" if v else k
                        for k, v in (a.get("NetworkSettings", {}).get("Ports") or {}).items()],
             "politica_reinicio": (a.get("HostConfig", {}).get("RestartPolicy") or {}).get("Name")}
    except Exception:
        pass
    return x


@app.get("/api/containers/{nome}/historico")
def container_hist(nome: str, periodo: str = "6h", u: dict = Depends(usuario)):
    dur, passo = PERIODOS.get(periodo, PERIODOS["6h"])
    with banco() as c:
        rows = c.execute(f"SELECT (ts/{passo})*{passo} t, AVG(cpu) cpu, AVG(mem) mem, AVG(rx) rx, AVG(tx) tx, AVG(ok)*100 disp "
                         "FROM amostra_container WHERE nome=? AND ts>=? GROUP BY t ORDER BY t", (nome, int(time.time()) - dur)).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/containers/{nome}/logs")
def container_logs(nome: str, linhas: int = 200, u: dict = Depends(usuario)):
    try:
        txt = dk().containers.get(nome).logs(tail=max(10, min(linhas, 2000)), timestamps=True).decode("utf-8", "replace")
    except docker.errors.NotFound:
        raise HTTPException(404)
    return {"logs": txt}


@app.post("/api/containers/{nome}/acao")
async def container_acao(nome: str, req: Request, u: dict = Depends(admin)):
    acao = (await req.json()).get("acao")
    if acao not in ("restart", "start", "stop"):
        raise HTTPException(400)
    if nome == "oneway-monitor" and acao == "stop":
        raise HTTPException(400, "O monitor não pode parar a si mesmo")
    try:
        ct = dk().containers.get(nome)
        getattr(ct, acao)(**({"timeout": 30} if acao != "start" else {}))
        res = "ok"
    except Exception as e:
        res = f"erro: {e}"
    with banco() as c:
        c.execute("INSERT INTO acao(email,container,acao,resultado,em) VALUES(?,?,?,?,?)", (u["email"], nome, acao, res, agora_txt()))
    if res != "ok":
        raise HTTPException(500, res)
    threading.Thread(target=coletar, daemon=True).start()
    return {"ok": True}


@app.get("/api/checagens")
def checagens(u: dict = Depends(usuario)):
    with banco() as c:
        return [dict(r) for r in c.execute("SELECT * FROM checagem ORDER BY nome")]


@app.post("/api/checagens")
async def checagem_salvar(req: Request, u: dict = Depends(admin)):
    d = await req.json()
    nome, url = str(d.get("nome", "")).strip()[:80], str(d.get("url", "")).strip()[:300]
    if not nome or not url.startswith(("http://", "https://")):
        raise HTTPException(400, "Informe nome e endereço começando com http:// ou https://")
    esperado, ativo = int(d.get("esperado") or 0), int(bool(d.get("ativo", True)))
    with banco() as c:
        if d.get("id"):
            c.execute("UPDATE checagem SET nome=?, url=?, esperado=?, ativo=? WHERE id=?", (nome, url, esperado, ativo, int(d["id"])))
        else:
            c.execute("INSERT INTO checagem(nome,url,esperado,ativo) VALUES(?,?,?,?)", (nome, url, esperado, ativo))
    threading.Thread(target=checar_http, daemon=True).start()
    return {"ok": True}


@app.delete("/api/checagens/{cid}")
def checagem_apagar(cid: int, u: dict = Depends(admin)):
    with banco() as c:
        c.execute("DELETE FROM checagem WHERE id=?", (cid,))
        c.execute("DELETE FROM amostra_http WHERE checagem_id=?", (cid,))
        c.execute("UPDATE alerta SET fechado_em=? WHERE chave IN (?,?) AND fechado_em IS NULL", (agora_txt(), f"http:{cid}", f"lento:{cid}"))
    return {"ok": True}


@app.get("/api/checagens/{cid}/historico")
def checagem_hist(cid: int, periodo: str = "24h", u: dict = Depends(usuario)):
    dur, passo = PERIODOS.get(periodo, PERIODOS["24h"])
    with banco() as c:
        rows = c.execute(f"SELECT (ts/{passo})*{passo} t, AVG(ms) ms, AVG(ok)*100 disp FROM amostra_http WHERE checagem_id=? AND ts>=? GROUP BY t ORDER BY t",
                         (cid, int(time.time()) - dur)).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/alertas")
def alertas(u: dict = Depends(usuario)):
    with banco() as c:
        return [dict(r) for r in c.execute("SELECT * FROM alerta ORDER BY fechado_em IS NOT NULL, aberto_em DESC LIMIT 300")]


@app.post("/api/alertas/{aid}/reconhecer")
def reconhecer(aid: int, u: dict = Depends(usuario)):
    with banco() as c:
        c.execute("UPDATE alerta SET reconhecido_por=?, reconhecido_em=? WHERE id=?", (u["nome"], agora_txt(), aid))
    return {"ok": True}


@app.post("/api/alertas/testar-email")
def testar_email(u: dict = Depends(admin)):
    cf = conf()
    try:
        enviar_email(cf["emails"], "[TESTE] Alerta do OneWay Monitor", "E-mail de alerta funcionando",
                     f"Teste pedido por {u['nome']}. É assim que os alertas chegam.")
    except Exception as e:
        raise HTTPException(500, f"Falha no envio: {e}")
    return {"ok": True, "para": cf["emails"]}


@app.get("/api/config")
def ver_config(u: dict = Depends(usuario)):
    return {**conf(), "coleta_s": COLETA_S, "retencao_dias": RETENCAO_DIAS}


@app.post("/api/config")
async def gravar_config(req: Request, u: dict = Depends(admin)):
    d, atual = await req.json(), conf()
    for k, v in PADRAO_CONF.items():
        if k in d:
            if k == "emails":
                atual[k] = [e.strip().lower() for e in (d[k] if isinstance(d[k], list) else str(d[k]).replace(";", ",").replace("\n", ",").split(","))
                            if "@" in e]
            elif isinstance(v, bool):
                atual[k] = bool(d[k])
            else:
                atual[k] = float(d[k])
    salvar_conf(atual)
    return atual


@app.get("/api/usuarios")
def usuarios(u: dict = Depends(admin)):
    with banco() as c:
        us = [dict(r) for r in c.execute("SELECT * FROM usuario ORDER BY nome")]
        online = {r["email"] for r in c.execute("SELECT email FROM sessao WHERE visto > ?", (time.time() - 300,))}
    for x in us:
        x["online"] = x["email"] in online
    return us


@app.post("/api/usuarios")
async def usuario_salvar(req: Request, u: dict = Depends(admin)):
    d = await req.json()
    email = str(d.get("email", "")).strip().lower()
    if "@" not in email:
        raise HTTPException(400, "E-mail inválido")
    with banco() as c:
        c.execute("INSERT INTO usuario(email,nome,admin,ativo,criado_em) VALUES(?,?,?,?,?) ON CONFLICT(email) DO UPDATE SET nome=excluded.nome, "
                  "admin=excluded.admin, ativo=excluded.ativo", (email, str(d.get("nome") or email)[:80], int(bool(d.get("admin"))),
                                                              int(bool(d.get("ativo", True))), agora_txt()))
        if not d.get("ativo", True):
            c.execute("DELETE FROM sessao WHERE email=?", (email,))
    return {"ok": True}


@app.get("/api/acessos")
def acessos(u: dict = Depends(admin)):
    with banco() as c:
        return [dict(r) for r in c.execute("SELECT * FROM acesso ORDER BY id DESC LIMIT 300")]


@app.get("/api/acoes")
def acoes(u: dict = Depends(admin)):
    with banco() as c:
        return [dict(r) for r in c.execute("SELECT * FROM acao ORDER BY id DESC LIMIT 200")]


@app.get("/saude")
def saude():
    return {"ok": True, "coleta": _ultimo.get("em")}


app.mount("/static", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static")), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(os.path.dirname(__file__), "static", "index.html"), headers={"Cache-Control": "no-cache"})


@app.on_event("startup")
def iniciar():
    iniciar_banco()
    s = BackgroundScheduler(timezone="UTC")
    s.add_job(coletar, "interval", seconds=COLETA_S, id="coleta", max_instances=1, coalesce=True, next_run_time=datetime.now(timezone.utc) + timedelta(seconds=3))
    s.add_job(checar_http, "interval", seconds=60, id="http", max_instances=1, coalesce=True, next_run_time=datetime.now(timezone.utc) + timedelta(seconds=8))
    s.add_job(limpar, "cron", hour=7, minute=10, id="limpeza")
    s.start()
    app.state.sched = s
