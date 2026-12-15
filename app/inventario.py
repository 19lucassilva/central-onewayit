"""Inventário de máquinas: GLPI Agent (protocolo JSON nativo) e sincronização com o OCS atual (somente leitura)."""
import gzip, json, logging, os, zlib
from datetime import datetime, timedelta

from models import Empresa, Maquina, SessionLocal

log = logging.getLogger("central")
NOTEBOOK = {"laptop", "notebook", "portable", "sub notebook", "hand held", "convertible", "detachable", "tablet", "docking station"}


# ---------------- GLPI Agent ----------------
def decodificar(corpo: bytes, content_type: str) -> dict:
    ct = (content_type or "").lower()
    if "zlib" in ct:
        corpo = zlib.decompress(corpo)
    elif "gzip" in ct:
        corpo = gzip.decompress(corpo)
    elif corpo[:2] == b"\x1f\x8b":
        corpo = gzip.decompress(corpo)
    elif corpo[:1] == b"x":
        try:
            corpo = zlib.decompress(corpo)
        except zlib.error:
            pass
    return json.loads(corpo.decode("utf-8", "replace"))


def _lista(v):
    return v if isinstance(v, list) else ([v] if isinstance(v, dict) else [])


def _tipo(so: str, chassis: str) -> str:
    if "server" in (so or "").lower():
        return "servidor"
    if (chassis or "").strip().lower() in NOTEBOOK:
        return "notebook"
    return "estacao"


def gravar_inventario_agente(db, empresa: Empresa | None, msg: dict) -> Maquina:
    c = msg.get("content") or {}
    hw, bios, so = c.get("hardware") or {}, c.get("bios") or {}, c.get("operatingsystem") or {}
    deviceid = msg.get("deviceid") or hw.get("uuid") or hw.get("name")
    tag = (msg.get("tag") or (c.get("accountinfo") or {}).get("keyvalue") or "").strip().upper() or None
    serial = (bios.get("ssn") or "").strip() or None
    m = db.query(Maquina).filter(Maquina.deviceid == deviceid).first()
    if not m and serial and serial.lower() not in ("default string", "to be filled by o.e.m.", "system serial number"):
        m = db.query(Maquina).filter(Maquina.serial == serial).first()
    if not m and empresa:
        m = db.query(Maquina).filter(Maquina.empresa_id == empresa.id, Maquina.nome == hw.get("name")).first()
    if not m:
        m = Maquina(nome=hw.get("name") or deviceid); db.add(m)
    if empresa and not m.empresa_id:
        m.empresa_id = empresa.id
    elif not m.empresa_id and tag:
        m.empresa_id = empresa_por_tag(db).get(tag)
    redes = [n for n in _lista(c.get("networks")) if n.get("ipaddress") and not n.get("virtualdev") and not str(n.get("ipaddress")).startswith("127.")]
    discos = _lista(c.get("drives"))
    remoto = {str(r.get("type", "")).lower(): str(r.get("id", "")) for r in _lista(c.get("remote_mgmt"))}
    av = [a for a in _lista(c.get("antivirus")) if a.get("name")]
    cpus = _lista(c.get("cpus"))
    m.origem, m.deviceid, m.tag = "agente", deviceid, tag or m.tag
    m.nome = hw.get("name") or m.nome
    m.fabricante, m.modelo, m.serial = bios.get("smanufacturer") or bios.get("mmanufacturer"), bios.get("smodel") or bios.get("mmodel"), serial
    m.so = so.get("full_name") or so.get("name")
    m.so_versao = so.get("version") or so.get("display_version")
    m.cpu = cpus[0].get("name") if cpus else hw.get("processort")
    m.ram_mb = int(hw.get("memory") or 0) or sum(int(x.get("capacity") or 0) for x in _lista(c.get("memories"))) or None
    m.disco_gb = round(sum(float(d.get("total") or 0) for d in discos if d.get("type") in (None, "", "Local Disk", "fixed") or str(d.get("letter", "")).endswith(":")) / 1024) or None
    m.ip = ", ".join(sorted({str(n["ipaddress"]) for n in redes if ":" not in str(n["ipaddress"])}))[:200] or None
    m.mac = ", ".join(sorted({str(n.get("macaddr")) for n in redes if n.get("macaddr")}))[:200] or None
    m.usuario = hw.get("lastloggeduser") or next((u.get("login") for u in _lista(c.get("users")) if u.get("login")), None)
    m.dominio = so.get("dns_domain") or hw.get("workgroup")
    m.tipo = _tipo(m.so, hw.get("chassis_type") or (c.get("hardware") or {}).get("chassis_type"))
    m.antivirus = ", ".join(f"{a['name']}{'' if a.get('enabled', True) else ' (desligado)'}" for a in av)[:200] or None
    if remoto.get("rustdesk"): m.rustdesk_id = remoto["rustdesk"].replace(" ", "")
    if remoto.get("anydesk"): m.anydesk_id = remoto["anydesk"].replace(" ", "")
    if remoto.get("teamviewer"): m.teamviewer_id = remoto["teamviewer"]
    m.ultimo_inventario, m.ativo = datetime.utcnow(), True
    m.dados = json.dumps({
        "discos": [{"letra": d.get("letter") or d.get("volumn"), "sistema": d.get("filesystem"), "total_mb": d.get("total"), "livre_mb": d.get("free")} for d in discos],
        "rede": [{"descricao": n.get("description"), "ip": n.get("ipaddress"), "mac": n.get("macaddr"), "status": n.get("status")} for n in redes],
        "monitores": [{"fabricante": x.get("manufacturer"), "modelo": x.get("caption"), "serial": x.get("serial")} for x in _lista(c.get("monitors"))],
        "remoto": remoto,
    }, ensure_ascii=False)
    m.softwares = json.dumps(sorted([[s.get("name"), s.get("version") or "", s.get("publisher") or ""] for s in _lista(c.get("softwares")) if s.get("name")],
                                    key=lambda x: x[0].lower()), ensure_ascii=False)
    return m


def resposta_contato(msg: dict) -> dict:
    """CONTACT do GLPI Agent: só a tarefa de inventário é aceita; volta em 12 h."""
    outras = [t for t in (msg.get("enabled-tasks") or []) if t != "inventory"]
    r = {"status": "ok", "expiration": 12, "tasks": {"inventory": {"server": "glpi", "version": "10.0.0"}}}
    if outras:
        r["disabled"] = outras
    return r


# ---------------- OCS (transição) ----------------
OCS_ON = bool(os.environ.get("OCS_DB_HOST") and os.environ.get("OCS_DB_PASS"))


def _ocs():
    import pymysql
    return pymysql.connect(host=os.environ["OCS_DB_HOST"], port=int(os.environ.get("OCS_DB_PORT", "3306")),
                           user=os.environ.get("OCS_DB_USER", "ocs_ro"), password=os.environ["OCS_DB_PASS"],
                           database=os.environ.get("OCS_DB_NAME", "ocsweb"), charset="utf8mb4", connect_timeout=10,
                           read_timeout=120, cursorclass=pymysql.cursors.DictCursor)


def empresa_por_tag(db) -> dict:
    mapa = {}
    for e in db.query(Empresa).filter(Empresa.ativo == True).all():
        for t in e.tags:
            mapa[t] = e.id
    return mapa


def sincronizar_ocs() -> dict:
    """Copia o hardware do OCS para a Central (só leitura no OCS). Máquinas que também mandam GLPI Agent não são sobrescritas."""
    if not OCS_ON:
        return {"ok": False, "erro": "OCS não configurado"}
    db = SessionLocal()
    try:
        con = _ocs()
        with con.cursor() as cur:
            cur.execute("""SELECT h.ID, h.NAME, h.USERID, h.OSNAME, h.OSVERSION, h.MEMORY, h.PROCESSORT, h.IPADDR,
                                  h.LASTDATE, h.WORKGROUP, a.TAG, b.SMANUFACTURER, b.SMODEL, b.SSN, b.TYPE AS CHASSIS
                           FROM hardware h LEFT JOIN accountinfo a ON a.HARDWARE_ID = h.ID LEFT JOIN bios b ON b.HARDWARE_ID = h.ID""")
            linhas = cur.fetchall()
        con.close()
        tags = empresa_por_tag(db)
        existentes = {m.ocs_id: m for m in db.query(Maquina).filter(Maquina.ocs_id != None).all()}
        novos = atual = 0
        for r in linhas:
            m = existentes.get(r["ID"])
            if m and m.origem == "agente":
                continue   # o GLPI Agent é a fonte mais nova
            if not m:
                m = Maquina(ocs_id=r["ID"], origem="ocs"); db.add(m); novos += 1
            else:
                atual += 1
            tag = (r["TAG"] or "").strip().upper() or None
            m.nome, m.tag = r["NAME"] or f"OCS-{r['ID']}", tag
            m.empresa_id = tags.get(tag) or m.empresa_id
            m.so = " ".join(x for x in (r["OSNAME"], r["OSVERSION"]) if x)[:160] or None
            m.cpu, m.ram_mb, m.ip = r["PROCESSORT"], r["MEMORY"] or None, r["IPADDR"]
            m.usuario, m.dominio = r["USERID"], r["WORKGROUP"]
            m.fabricante, m.modelo, m.serial = r["SMANUFACTURER"], r["SMODEL"], r["SSN"]
            m.tipo = _tipo(r["OSNAME"], r["CHASSIS"])
            m.ultimo_inventario = r["LASTDATE"] + timedelta(hours=3) if r["LASTDATE"] else None   # OCS grava em horário de Brasília
        db.commit()
        log.info("OCS: %s máquinas (%s novas, %s atualizadas)", len(linhas), novos, atual)
        return {"ok": True, "total": len(linhas), "novas": novos, "atualizadas": atual}
    except Exception as e:
        db.rollback(); log.exception("sincronizar OCS: %s", e)
        return {"ok": False, "erro": str(e)}
    finally:
        db.close()


def ocs_detalhe(ocs_id: int) -> dict:
    """Discos, rede, monitores e programas direto do OCS (consulta sob demanda)."""
    if not OCS_ON or not ocs_id:
        return {}
    try:
        con = _ocs(); out = {}
        with con.cursor() as cur:
            def q(sql):
                try:
                    cur.execute(sql, (ocs_id,)); return cur.fetchall()
                except Exception:
                    return []
            out["discos"] = [{"letra": d["LETTER"] or d["VOLUMN"], "sistema": d["FILESYSTEM"], "total_mb": d["TOTAL"], "livre_mb": d["FREE"]}
                             for d in q("SELECT LETTER, VOLUMN, FILESYSTEM, TOTAL, FREE FROM drives WHERE HARDWARE_ID = %s ORDER BY LETTER")]
            out["rede"] = [{"descricao": n["DESCRIPTION"], "ip": n["IPADDRESS"], "mac": n["MACADDR"], "status": n["STATUS"]}
                           for n in q("SELECT DESCRIPTION, IPADDRESS, MACADDR, STATUS FROM networks WHERE HARDWARE_ID = %s")]
            out["monitores"] = [{"fabricante": x["MANUFACTURER"], "modelo": x["CAPTION"], "serial": x["SERIAL"]}
                                for x in q("SELECT MANUFACTURER, CAPTION, SERIAL FROM monitors WHERE HARDWARE_ID = %s")]
            sw = q("""SELECT n.NAME AS nome, v.VERSION AS versao, p.PUBLISHER AS editor FROM software s
                      JOIN software_name n ON n.ID = s.NAME_ID LEFT JOIN software_version v ON v.ID = s.VERSION_ID
                      LEFT JOIN software_publisher p ON p.ID = s.PUBLISHER_ID WHERE s.HARDWARE_ID = %s ORDER BY n.NAME""")
            if not sw:
                sw = q("SELECT NAME AS nome, VERSION AS versao, PUBLISHER AS editor FROM softwares WHERE HARDWARE_ID = %s ORDER BY NAME")
            out["softwares"] = [[s["nome"], s["versao"] or "", s["editor"] or ""] for s in sw]
        con.close()
        return out
    except Exception as e:
        log.error("OCS detalhe %s: %s", ocs_id, e)
        return {"erro": str(e)}


def tags_sem_empresa(db) -> list:
    from sqlalchemy import func
    return db.query(Maquina.tag, func.count(Maquina.id)).filter(Maquina.empresa_id == None, Maquina.tag != None) \
             .group_by(Maquina.tag).order_by(func.count(Maquina.id).desc()).all()


def religar_tags(db):
    """Depois de mudar as TAGs de uma empresa, liga as máquinas soltas a ela."""
    tags = empresa_por_tag(db)
    for m in db.query(Maquina).filter(Maquina.empresa_id == None, Maquina.tag != None).all():
        if m.tag in tags:
            m.empresa_id = tags[m.tag]


# ---------------- RustDesk ----------------
def rustdesk_config() -> dict:
    host = os.environ.get("RUSTDESK_HOST", "")
    chave = os.environ.get("RUSTDESK_KEY", "")
    arq = os.environ.get("RUSTDESK_KEY_FILE", "/rustdesk/id_ed25519.pub")
    if not chave and os.path.exists(arq):
        chave = open(arq).read().strip()
    return {"host": host, "chave": chave, "ok": bool(host and chave)}
