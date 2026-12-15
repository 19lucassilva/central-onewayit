"""T.R.I.A. · triagem automática na abertura do chamado (28/11/2026).

Categoria: aprende com os chamados já classificados (título + texto da abertura) e sugere a categoria mais provável,
dando peso ao que aquele cliente costuma abrir. Roda no próprio servidor, como a transcrição: nada sai da OneWay IT.
Só aplica quando a confiança passa do limite (Config "tria": "confianca"); abaixo disso o chamado segue sem categoria.

Prioridade: sobe (nunca desce) quando o texto indica que o trabalho parou: "urgente", "fora do ar", "parado", "ninguém
consegue", "servidor"... A prioridade nova recalcula o SLA.

Atribuição (30/11/2026): chamado Novo que ninguém assumiu vai para o técnico da equipe que mais atendeu aquele assunto
(tarefas lançadas nos últimos 12 meses na mesma categoria, nas categorias irmãs e no mesmo cliente), sem sobrecarregar:
só concorre quem tem no máximo FOLGA chamados abertos a mais que o menos carregado. Sem histórico = menos chamados abertos.
Quando: em 40% do prazo de primeira resposta (antes do aviso de 50%, que já sai com @ do técnico), no máximo em 2 horas
úteis (Config "tria": "atribuir_min"). A Tria avisa no grupo do WhatsApp com @ do técnico."""
import logging
import math
import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta

log = logging.getLogger("central")

PADRAO = {"ativo": True, "categoria": True, "prioridade": True, "atribuir": True, "confianca": 0.85, "atribuir_min": 120,
          "atribuir_pct": 40, "folga": 5, "meses": 18}

STOP = set("""de da do das dos e o a os as um uma uns umas para pra por com sem no na nos nas em ao aos que se nao sim
favor bom dia boa tarde noite ola oi prezados prezado prezada senhores pessoal obrigado obrigada att atenciosamente
grato grata segue seguem abaixo acima ser esta este esse essa isso isto meu minha meus minhas seu sua seus suas
mais mas mesmo ja foi sao tem ter tenho temos pode poderia podem preciso precisamos gostaria solicito solicitamos
fazer feito hoje ontem amanha agora assim tambem como quando onde qual quais ate apos sobre ow tecnologia www com br
http https mailto email enviado iphone outlook cid image png jpg""".split())

# texto que indica trabalho parado → prioridade mínima (só sobe)
URGENTE = [(re.compile(p), n) for p, n in [
    (r"\b(urgente|urgencia|emergencia|critico)\b", "alta"),
    (r"\b(fora do ar|caiu|caido|inoperante|parad[oa]s?|travad[oa] total)\b", "alta"),
    (r"\bsem (internet|rede|acesso|sistema|conexao)\b", "alta"),
    (r"\b(nao consigo|ninguem consegue|impossibilitad[oa]|impedid[oa]) (trabalhar|acessar|entrar|logar)\b", "alta"),
    (r"\b(todos|todas|ninguem|empresa toda|escritorio todo|setor todo)\b.{0,40}\b(sem|nao|parad|fora)\b", "critica"),
    (r"\b(servidor|firewall|link|banco de dados)\b.{0,30}\b(fora|caiu|parad|nao responde|inacessivel)\b", "critica"),
    (r"\b(ransomware|virus|invadid[oa]|hacker|sequestr)\b", "critica"),
]]
PESO_NATIVO = 4
PESO_NOME = 8
GENERICAS = {164, 168, 169}   # Verificação de ambiente, Reunião e gestão do cliente, Registro administrativo (rotinas e balaios)
ORDEM = {"baixa": 0, "media": 1, "alta": 2, "critica": 3}


def conf(db=None) -> dict:
    import services as S
    return {**PADRAO, **{k: v for k, v in (S.cfg("tria", db) or {}).items() if k in PADRAO}}


def normalizar(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def tokens(t: str) -> list[str]:
    t = normalizar(t)
    t = re.sub(r"\S+@\S+|https?://\S+", " ", t)
    return [w for w in re.findall(r"[a-z][a-z0-9]{2,}", t) if w not in STOP and len(w) <= 25]


def texto_do(ch, corpo: str | None = None) -> str:
    if corpo is None:
        corpo = ch.mensagens[0].corpo if ch.mensagens else ""
    corpo = re.split(r"\n\s*(de:|from:|enviado:|-----)", corpo or "", maxsplit=1, flags=re.I)[0]   # sem a conversa citada
    return f"{ch.titulo or ''} {ch.titulo or ''} {corpo[:1500]}"   # o título pesa em dobro


# ---------------- modelo (Naive Bayes multinomial, com o histórico do cliente) ----------------
_modelo: dict = {}
_trava = threading.Lock()


def treinar(db, meses: int = 18, ate: datetime | None = None) -> dict:
    from models import Categoria, Chamado, Mensagem
    desde = datetime.utcnow() - timedelta(days=30 * meses)
    ativas = {c.id for c in db.query(Categoria).filter(Categoria.ativo == True)}
    primeiros = (db.query(Mensagem.chamado_id, Mensagem.corpo).distinct(Mensagem.chamado_id)
                 .order_by(Mensagem.chamado_id, Mensagem.id))
    linhas = (db.query(Chamado.id, Chamado.titulo, Chamado.categoria_id, Chamado.empresa_id)
              .filter(Chamado.categoria_id.in_(ativas or [0]), Chamado.recorrencia_id == None, Chamado.excluido_em == None,
                      Chamado.aberto_em >= desde, Chamado.aberto_em < (ate or datetime.utcnow())).all())
    ids = {l.id for l in linhas}
    corpo = {cid: c for cid, c in primeiros.filter(Mensagem.chamado_id.in_(ids or [0]))} if ids else {}
    pal = defaultdict(Counter); total = Counter(); docs = Counter(); emp = defaultdict(Counter)
    nativos = {l.id for l in db.query(Chamado.id).filter(Chamado.id.in_(ids or [0]), Chamado.glpi_id == None)}
    for l in linhas:
        class _C: pass
        x = _C(); x.titulo = l.titulo
        tk = tokens(texto_do(x, corpo.get(l.id, "")))
        if not tk:
            continue
        peso = PESO_NATIVO if l.id in nativos else 1   # classificação feita na Central (árvore atual) vale mais que a do GLPI
        for w, k in Counter(tk).items():
            pal[l.categoria_id][w] += k * peso
        total[l.categoria_id] += len(tk) * peso; docs[l.categoria_id] += peso
        emp[l.empresa_id][l.categoria_id] += peso
    for cat in db.query(Categoria).filter(Categoria.id.in_(set(docs))):   # o próprio nome da categoria ensina (Lentidão, Impressora…)
        tk = tokens(f"{cat.nome} {cat.descricao or ''}")
        for w in tk:
            pal[cat.id][w] += PESO_NOME
        total[cat.id] += PESO_NOME * len(tk)
    for cid in list(docs):   # categorias "balaio" do GLPI (registro administrativo, reunião…) não são sugeridas
        if cid in GENERICAS:
            del docs[cid]
    vocab = {w for c in pal.values() for w in c}
    m = {"pal": pal, "total": total, "docs": docs, "emp": emp, "V": len(vocab) or 1, "N": sum(docs.values()) or 1,
         "quando": time.time(), "amostras": sum(docs.values())}
    log.info("Tria: modelo de categorias treinado com %s chamados e %s categorias", m["amostras"], len(docs))
    return m


def modelo(db):
    global _modelo
    with _trava:
        if not _modelo or time.time() - _modelo["quando"] > 24 * 3600:
            _modelo = treinar(db, conf(db)["meses"])
        return _modelo


def prever(m: dict, texto: str, empresa_id: int | None) -> list[tuple[int, float]]:
    """[(categoria_id, probabilidade)] da mais provável para a menos."""
    tk = tokens(texto)
    if not tk or not m["docs"]:
        return []
    cont = Counter(tk)
    do_cli = m["emp"].get(empresa_id) or Counter()
    n_cli = sum(do_cli.values())
    pont = {}
    for c, nd in m["docs"].items():
        # prior: mistura do geral com o que este cliente costuma abrir (o cliente pesa mais quando tem histórico)
        geral = nd / m["N"]
        cli = (do_cli.get(c, 0) + 0.1) / (n_cli + 0.1 * len(m["docs"])) if n_cli else geral
        s = math.log(0.3 * geral + 0.7 * cli)
        pc, tc = m["pal"][c], m["total"][c] + m["V"]
        for w, k in cont.items():
            s += k * math.log((pc.get(w, 0) + 1) / tc)
        pont[c] = s
    mx = max(pont.values())
    ex = {c: math.exp((s - mx) / max(1.0, len(tk) ** 0.5)) for c, s in pont.items()}   # suaviza: texto longo não vira 100%
    soma = sum(ex.values())
    return sorted(((c, v / soma) for c, v in ex.items()), key=lambda x: -x[1])


def prioridade_do_texto(texto: str) -> str | None:
    t = normalizar(texto)
    achou = [n for rx, n in URGENTE if rx.search(t)]
    return max(achou, key=ORDEM.get) if achou else None


def sugestoes(db, ch, n: int = 3) -> list[dict]:
    """As categorias mais prováveis para o técnico escolher com um clique (chamado ainda sem categoria)."""
    from models import Categoria
    try:
        out = []
        for cid, prob in prever(modelo(db), texto_do(ch), ch.empresa_id)[:n]:
            cat = db.get(Categoria, cid)
            if cat and cat.ativo and prob >= 0.05:
                out.append({"id": cid, "nome": cat.nome, "caminho": cat.caminho, "prob": prob})
        return out
    except Exception:
        log.exception("Tria: sugestões do chamado %s", ch.id)
        return []


# ---------------- na abertura ----------------
def triar(db, ch) -> list[str]:
    """Chamado novo (fora recorrência): categoria e prioridade pela Tria. Devolve o que mudou (vai para o histórico)."""
    import services as S
    from models import Categoria, PRIORIDADE_LABEL
    c = conf(db)
    if not c["ativo"] or ch.recorrencia_id or ch.glpi_id:
        return []
    feito = []
    try:
        texto = texto_do(ch)
        mudou_sla = False
        if c["categoria"] and not ch.categoria_id:
            prev = prever(modelo(db), texto, ch.empresa_id)
            if prev and prev[0][1] >= float(c["confianca"]):
                cat = db.get(Categoria, prev[0][0])
                if cat and cat.ativo:
                    ch.categoria_id = cat.id
                    if cat.tipo: ch.tipo = cat.tipo
                    mudou_sla = True
                    feito.append(f"categoria {cat.caminho} ({prev[0][1]:.0%} de confiança)")
            elif prev:
                log.info("Tria: chamado %s sem categoria (melhor palpite %s com %.0f%%)", ch.id, prev[0][0], prev[0][1] * 100)
        if c["prioridade"] and (p := prioridade_do_texto(texto)) and ORDEM[p] > ORDEM.get(ch.prioridade or "media", 1):
            antes = ch.prioridade
            ch.prioridade = p
            mudou_sla = True
            feito.append(f"prioridade {PRIORIDADE_LABEL.get(antes, antes)} → {PRIORIDADE_LABEL[p]} (o texto indica trabalho parado)")
        if mudou_sla:
            db.flush(); db.refresh(ch)
            S.aplicar_sla(ch, ch.categoria)
        if feito:
            S.registrar_evento(db, ch, "classificacao", "T.R.I.A.: " + "; ".join(feito), None)
    except Exception:
        log.exception("Tria: falha na triagem do chamado %s", ch.id)
    return feito


# ---------------- ninguém assumiu em 2h úteis ----------------
def _carga(db) -> Counter:
    from models import Chamado, Status
    abertos = (Status.novo, Status.em_atendimento, Status.planejado, Status.aguardando_cliente)
    return Counter(t for (t,) in db.query(Chamado.tecnico_id).filter(Chamado.tecnico_id != None, Chamado.excluido_em == None,
                                                                      Chamado.status.in_(abertos)))


def candidatos(db, ch) -> list:
    """Técnicos que podem receber: os da equipe do chamado (ou toda a equipe que fecha horas), fora os gestores isentos."""
    import fechamento as FECH
    isentos = set(FECH.conf(db)["isentos"])
    if ch.grupo and ch.grupo.ativo:
        gente = [u for u in ch.grupo.tecnicos if u.ativo and u.interno and u.pode("atender") and u.id not in isentos]
        if gente:
            return gente
    return FECH.equipe(db)


def _categoria_provavel(db, ch) -> int | None:
    """A categoria do chamado ou, sem ela, a mais provável pela T.R.I.A. (só para escolher o técnico, não classifica)."""
    if ch.categoria_id:
        return ch.categoria_id
    try:
        p = prever(modelo(db), texto_do(ch), ch.empresa_id)
        return p[0][0] if p else None
    except Exception:
        return None


def experiencia(db, ch, gente: list, cat_id: int | None) -> dict:
    """Pontos de cada técnico no assunto: chamados (distintos) com tarefa dele nos últimos 12 meses.
    Mesma categoria = 3, categoria irmã (mesmo pai) = 1, mesmo cliente = 0,5 (até 6)."""
    from sqlalchemy import func
    from models import Categoria, Chamado, Tarefa
    ids = [u.id for u in gente]
    pontos = Counter()
    if not ids:
        return pontos
    desde = datetime.utcnow() - timedelta(days=365)
    base = (db.query(Tarefa.tecnico_id, func.count(func.distinct(Chamado.id))).join(Chamado, Chamado.id == Tarefa.chamado_id)
            .filter(Tarefa.tecnico_id.in_(ids), Tarefa.inicio >= desde, Chamado.id != ch.id, Chamado.excluido_em == None))
    if cat_id:
        for t, n in base.filter(Chamado.categoria_id == cat_id).group_by(Tarefa.tecnico_id):
            pontos[t] += 3 * n
        cat = db.get(Categoria, cat_id)
        if cat and cat.pai_id:
            irmas = [c for (c,) in db.query(Categoria.id).filter(Categoria.pai_id == cat.pai_id, Categoria.id != cat_id)]
            if irmas:
                for t, n in base.filter(Chamado.categoria_id.in_(irmas)).group_by(Tarefa.tecnico_id):
                    pontos[t] += n
    if ch.empresa_id:   # conhecer o cliente ajuda, mas não passa na frente de quem conhece o assunto (máx. 6 pontos)
        for t, n in base.filter(Chamado.empresa_id == ch.empresa_id).group_by(Tarefa.tecnico_id):
            pontos[t] += min(6, 0.5 * n)
    return pontos


def escolher(db, ch, gente: list, carga: Counter, folga: int = 5) -> tuple:
    """(técnico, motivo): quem mais conhece o assunto entre os que não estão sobrecarregados; empate = menos chamados."""
    from models import Categoria
    menor = min(carga[u.id] for u in gente)
    livres = [u for u in gente if carga[u.id] <= menor + folga]
    cat_id = _categoria_provavel(db, ch)
    pts = experiencia(db, ch, livres, cat_id)
    t = max(livres, key=lambda u: (pts[u.id], -carga[u.id], -u.id))
    if pts[t.id] > 0:
        cat = db.get(Categoria, cat_id) if cat_id else None
        assunto = f"em {cat.nome}" if cat else "com este cliente"
        return t, f"mais experiência {assunto} na equipe ({carga[t.id]} chamados abertos)"
    return t, f"menos chamados abertos na equipe ({carga[t.id]})"


def prazo_atribuir(ch, c: dict) -> int:
    """Minutos úteis sem técnico até a T.R.I.A. atribuir: 40% do prazo de primeira resposta, no máximo atribuir_min."""
    import whatsapp as WA
    resp = WA._resposta_total(ch) or int(c["atribuir_min"])
    return max(10, min(int(c["atribuir_min"]), resp * int(c["atribuir_pct"]) // 100))


def atribuir_parados():
    """A cada minuto: chamado Novo sem técnico há mais que prazo_atribuir (no horário do cliente) vai para quem mais conhece
    o assunto na equipe (escolher). Avisa no grupo do WhatsApp da equipe com @."""
    import services as S
    import whatsapp as WA
    from models import Chamado, SessionLocal, Status
    db = SessionLocal()
    try:
        c = conf(db)
        if not (c["ativo"] and c["atribuir"]):
            return
        agora = datetime.utcnow()
        q = db.query(Chamado).filter(Chamado.status == Status.novo, Chamado.tecnico_id == None, Chamado.excluido_em == None,
                                     Chamado.glpi_id == None, Chamado.recorrencia_id == None,
                                     Chamado.aberto_em >= agora - timedelta(days=7))
        carga = None
        for ch in q.order_by(Chamado.aberto_em).all():
            espera = prazo_atribuir(ch, c)
            if S.somar_horas_uteis(ch.aberto_em, espera, S.expediente_empresa(ch.empresa_id)) > agora:
                continue
            gente = candidatos(db, ch)
            if not gente:
                continue
            carga = carga if carga is not None else _carga(db)
            t, motivo = escolher(db, ch, gente, carga, int(c["folga"]))
            ch.tecnico_id, ch.status = t.id, Status.em_atendimento
            carga[t.id] += 1
            tempo = WA._duracao(espera)
            S.registrar_evento(db, ch, "regra", f"T.R.I.A.: ninguém assumiu em {tempo} úteis; atribuído a {t.nome} ({motivo})", None)
            db.flush(); db.refresh(ch)
            S.notificar(ch, "Chamado atribuído a você", f"A T.R.I.A. atribuiu a você este chamado, que estava há {tempo} úteis sem técnico.",
                        para=[t])
            WA.avisar_atribuicao(db, ch, None, motivo=f"ninguém assumiu em {tempo} úteis; {motivo}")
            log.info("Tria: chamado %s atribuído a %s (%s)", ch.id, t.nome, motivo)
        db.commit()
    except Exception:
        db.rollback(); log.exception("Tria: falha ao atribuir chamados parados")
    finally:
        db.close()
