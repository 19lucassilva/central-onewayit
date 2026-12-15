"""Importa os chamados do GLPI para a Central, com o MESMO número (Chamado.id = id do GLPI; glpi_id marca a origem).

Uso (dentro do container):  python importar_glpi_chamados.py /data/anexos/_glpi
A pasta tem os JSONL exportados do GLPI (glpi_tickets, glpi_tickets_users, glpi_itilfollowups, glpi_tickettasks,
glpi_itilsolutions, glpi_documents, glpi_documents_items, glpi_itilcategories, glpi_taskcategories, glpi_users, glpi_useremails)
e os arquivos dos documentos no caminho do GLPI (PNG/7e/....PNG).

- Nada é avisado: sem e-mail, sem WhatsApp (as rotinas da Central ignoram chamados com glpi_id).
- Acompanhamentos → Mensagem; tarefas → Tarefa (horas); solução → solucao_texto; documentos → Anexo
  (imagem colada no texto fica no lugar dela). Categorias do GLPI → ramo inativo "GLPI (importado)".
- Chamados na lixeira do GLPI ficam de fora. Pode rodar de novo: chamado já importado é pulado.
"""
import html, json, os, re, shutil, sys, uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

import services as S
import transcricao as TR
from models import (Anexo, Categoria, Chamado, Empresa, Evento, Mensagem, Participante, PerfilAcesso, Perfil, SessionLocal, Status,
                    STATUS_GLPI, Tarefa, TipoAtividade, Usuario, nome_pessoa)

ANEXOS = Path(os.environ.get("ANEXOS_DIR", "/data/anexos"))
ENTIDADES = {0: "OneWay IT", 2: "LS Metais"}
NIVEL = {1: "baixa", 2: "baixa", 3: "media", 4: "alta", 5: "critica", 6: "critica"}
ORIGEM = {2: "email", 3: "telefone", 4: "portal", 7: "formulario"}
STATUS = {v: Status(k) for k, v in STATUS_GLPI.items()}
TIPO_TAREFA = {"tarefa presencial": "Presencial", "tarefa remota": "Remoto", "deslocamento": "Deslocamento",
               "hora extra cliente": "Hora extra cliente", "hora extra tecnico": "Hora extra técnica", "reuniao": "Participação em reunião",
               "gestao": "Gestão", "treinamento": "Treinamento", "servicos adicionais": "Serviços adicionais"}


def ler(pasta, t):
    p = Path(pasta) / f"{t}.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def dt(v):
    return datetime.fromisoformat(str(v)) if v and not str(v).startswith("0000") else None


def norm(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", (s or "").lower()) if unicodedata.category(c) != "Mn")


IMG = re.compile(r"<img[^>]*?docid=(\d+)[^>]*>", re.I)


def texto(conteudo: str | None) -> tuple[str, list[int]]:
    """HTML do GLPI → texto da Central. Imagens coladas viram ⟦imagem:glpiN⟧. Devolve (texto, docids citados)."""
    t = conteudo or ""
    if "&#60;" in t or "&lt;" in t[:200]:
        t = html.unescape(t)
    docs = [int(x) for x in IMG.findall(t)]
    t = IMG.sub(lambda m: f"\n⟦imagem:glpi{m.group(1)}⟧\n", t)
    t = re.sub(r"(?is)<(style|script|head)[^>]*>.*?</\1>", "", t)
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d)>", "\n", t)
    t = re.sub(r"(?i)<li[^>]*>", "• ", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t).replace("\xa0", " ")
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t, docs


def main(pasta):
    tk = [t for t in ler(pasta, "glpi_tickets") if not t["is_deleted"]]
    tu = defaultdict(list)
    for r in ler(pasta, "glpi_tickets_users"): tu[r["tickets_id"]].append(r)
    fups, tasks, sols = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in ler(pasta, "glpi_itilfollowups"): fups[r["items_id"]].append(r)
    for r in ler(pasta, "glpi_tickettasks"): tasks[r["tickets_id"]].append(r)
    for r in ler(pasta, "glpi_itilsolutions"): sols[r["items_id"]].append(r)
    docs = {d["id"]: d for d in ler(pasta, "glpi_documents")}
    ditens = ler(pasta, "glpi_documents_items")
    gusers = {u["id"]: u for u in ler(pasta, "glpi_users")}
    gmail = {}
    for e in sorted(ler(pasta, "glpi_useremails"), key=lambda e: -e["is_default"]): gmail.setdefault(e["users_id"], e["email"].lower())
    gcats = {c["id"]: c for c in ler(pasta, "glpi_itilcategories")}
    gtcat = {c["id"]: c["name"] for c in ler(pasta, "glpi_taskcategories")}
    fup_tk = {f["id"]: f["items_id"] for fs in fups.values() for f in fs}
    task_tk = {t["id"]: t["tickets_id"] for ts in tasks.values() for t in ts}
    sol_tk = {s["id"]: s["items_id"] for ss in sols.values() for s in ss}

    db = SessionLocal()
    stats = defaultdict(int)
    try:
        emp = {}
        for gid, nome in ENTIDADES.items():
            e = db.query(Empresa).filter(Empresa.nome == nome).first()
            if not e: e = Empresa(nome=nome); db.add(e); db.flush()
            emp[gid] = e
        pf = {p.nome: p for p in db.query(PerfilAcesso)}
        tipos = {norm(t.nome): t for t in db.query(TipoAtividade)}
        lucas = db.query(Usuario).filter(Usuario.email == "lucas@onewayit.com.br").first()

        cache_u = {}

        def usuario(gid, ent):
            """Usuário da Central para o id do GLPI (glpi_id, depois e-mail); sem cadastro, cria inativo (histórico)."""
            if not gid: return None
            if gid in cache_u: return cache_u[gid]
            u = db.query(Usuario).filter(Usuario.glpi_id == gid).first()
            email = gmail.get(gid)
            if not u and email: u = db.query(Usuario).filter(Usuario.email == email).first()
            if not u:
                g = gusers.get(gid) or {}
                nome = nome_pessoa(" ".join(x for x in (g.get("firstname"), g.get("realname")) if x)) or g.get("name") or f"GLPI {gid}"
                u = Usuario(nome=nome[:120], email=email or f"glpi.{gid}@importado.local", login=f"glpi.{g.get('name') or gid}"[:80],
                            senha_hash=S.hash_senha(uuid.uuid4().hex), perfil=Perfil.cliente, ativo=False, glpi_id=gid,
                            empresa_id=emp.get(ent, emp[2]).id)
                if pf.get("Cliente"): u.perfis = [pf["Cliente"]]
                db.add(u); db.flush(); stats["usuarios inativos criados (histórico)"] += 1
            cache_u[gid] = u
            return u

        # categorias do GLPI em um ramo inativo (não aparecem para escolher; ficam no histórico e nos relatórios)
        raiz = db.query(Categoria).filter(Categoria.nome == "GLPI (importado)", Categoria.pai_id == None).first()
        if not raiz:
            raiz = Categoria(nome="GLPI (importado)", ativo=False, visivel_cliente=False, ordem=999); db.add(raiz); db.flush()
        cat_map = {}

        def categoria(cid):
            if not cid or cid not in gcats: return None
            if cid in cat_map: return cat_map[cid]
            g = gcats[cid]
            pai = categoria(g["itilcategories_id"]) or raiz
            c = db.query(Categoria).filter(Categoria.pai_id == pai.id, Categoria.nome == g["name"][:120]).first()
            if not c:
                c = Categoria(pai_id=pai.id, nome=g["name"][:120], tipo="requisicao", ativo=False, visivel_cliente=False); db.add(c); db.flush()
            cat_map[cid] = c
            return c

        existentes = {i for (i,) in db.query(Chamado.id).execution_options(lixeira=True)}
        docs_do_tk = defaultdict(list)   # ticket → [(doc, itemtype, items_id)]
        for di in ditens:
            t = {"Ticket": lambda i: i, "ITILFollowup": fup_tk.get, "TicketTask": task_tk.get, "ITILSolution": sol_tk.get}[di["itemtype"]](di["items_id"])
            if t and di["documents_id"] in docs: docs_do_tk[t].append((docs[di["documents_id"]], di["itemtype"], di["items_id"]))
        for t, lst in docs_do_tk.items():   # mesmo documento ligado ao chamado e ao acompanhamento: fica um só, no item mais específico
            um = {}
            for x in sorted(lst, key=lambda x: x[1] == "Ticket"):
                um.setdefault(x[0]["id"], x)
            docs_do_tk[t] = list(um.values())

        for t in sorted(tk, key=lambda x: x["id"]):
            if t["id"] in existentes:
                stats["já existiam (pulados)"] += 1; continue
            ent = t["entities_id"] if t["entities_id"] in ENTIDADES else 2
            atores = tu.get(t["id"], [])
            req = [usuario(a["users_id"], ent) for a in atores if a["type"] == 1 and a["users_id"]]
            tec = [usuario(a["users_id"], ent) for a in atores if a["type"] == 2 and a["users_id"]]
            obs = [usuario(a["users_id"], ent) for a in atores if a["type"] == 3 and a["users_id"]]
            solicitante = (req or [usuario(t["users_id_recipient"], ent)] or [None])[0] or lucas
            st = STATUS.get(t["status"], Status.novo)
            ch = Chamado(id=t["id"], glpi_id=t["id"], empresa_id=emp[ent].id, solicitante_id=solicitante.id,
                         tecnico_id=tec[0].id if tec else None, categoria_id=(categoria(t["itilcategories_id"]) or raiz).id if t["itilcategories_id"] else None,
                         titulo=(html.unescape(t["name"] or "") or f"Chamado {t['id']}")[:200], tipo="incidente" if t["type"] == 1 else "requisicao",
                         status=st, urgencia=NIVEL.get(t["urgency"], "media"), impacto=NIVEL.get(t["impact"], "baixa"),
                         prioridade=NIVEL.get(t["priority"], "media"), origem=ORIGEM.get(t["requesttypes_id"], "portal"),
                         origem_dispositivo="Importado do GLPI", aberto_em=dt(t["date"]), atualizado_em=dt(t["date_mod"]) or dt(t["date"]),
                         primeira_resposta_em=dt(t["takeintoaccountdate"]), resolvido_em=dt(t["solvedate"]), fechado_em=dt(t["closedate"]),
                         sla_resposta_em=dt(t["time_to_own"]), sla_solucao_em=dt(t["time_to_resolve"]),
                         sla_pausado_em=dt(t["begin_waiting_date"]) if st == Status.aguardando_cliente else None)
            db.add(ch); db.flush()
            for u, papel in [(x, "tecnico") for x in tec[1:]] + [(x, "observador") for x in obs + req[1:]]:
                if u and u.id not in (ch.solicitante_id, ch.tecnico_id) and u.id not in {p.usuario_id for p in ch.participantes}:
                    ch.participantes.append(Participante(usuario_id=u.id, papel=papel))

            canal = "email" if t["requesttypes_id"] == 2 else "portal"
            corpo, cit = texto(t["content"])
            primeira = Mensagem(chamado_id=ch.id, autor_id=solicitante.id, corpo=corpo, canal=canal, criado_em=ch.aberto_em)
            db.add(primeira); db.flush()
            mensagens = [(primeira, cit)]
            por_fup = {}
            for f in sorted(fups.get(t["id"], []), key=lambda f: f["date"] or ""):
                c, ci = texto(f["content"])
                m = Mensagem(chamado_id=ch.id, autor_id=(usuario(f["users_id"], ent) or solicitante).id, corpo=c, publica=not f["is_private"],
                             canal="email" if f.get("requesttypes_id") == 2 else "portal", criado_em=dt(f["date"]) or ch.aberto_em)
                db.add(m); db.flush(); mensagens.append((m, ci)); por_fup[f["id"]] = m; stats["acompanhamentos"] += 1
            por_task = {}
            for tt in sorted(tasks.get(t["id"], []), key=lambda x: x["date"] or ""):
                c, _ = texto(tt["content"])
                c = re.sub(r"⟦imagem:glpi\d+⟧", "[imagem nos anexos do chamado]", c)   # tarefa mostra só texto
                quem = usuario(tt["users_id_tech"], ent) or usuario(tt["users_id"], ent) or (tec[0] if tec else lucas)
                tipo = tipos.get(norm(TIPO_TAREFA.get(norm(re.sub(r"^\d+\.", "", gtcat.get(tt["taskcategories_id"], ""))).strip(), "")))
                ta = Tarefa(chamado_id=ch.id, tecnico_id=quem.id, tipo_id=tipo.id if tipo else None, descricao=c,
                            inicio=dt(tt["begin"]) or dt(tt["date"]) or ch.aberto_em, minutos=int(tt["actiontime"] or 0) // 60,
                            estado="a_fazer" if tt["state"] == 1 else "feita", privada=bool(tt["is_private"]), criado_em=dt(tt["date"]) or ch.aberto_em)
                db.add(ta); db.flush(); por_task[tt["id"]] = ta; stats["tarefas"] += 1; stats["minutos"] += ta.minutos
            sol_msg = {}
            ss = sorted(sols.get(t["id"], []), key=lambda s: s["date_creation"] or "")
            if ss:
                s = ss[-1]
                ch.solucao_texto = re.sub(r"⟦imagem:glpi\d+⟧", "[imagem nos anexos do chamado]", texto(s["content"])[0])
                ch.solucao_tipo = "resolvido"
                autor = usuario(s["users_id"], ent)
                ch.solucao_autor_id = autor.id if autor else ch.tecnico_id
                stats["soluções"] += 1
            # documentos: imagem citada no texto fica na mensagem que a cita; o resto vai para o item de origem
            citada = {d: m for m, ds in mensagens for d in ds}
            for d, itemtype, items_id in docs_do_tk.get(t["id"], []):
                origem = ANEXOS / "_glpi" / (d["filepath"] or "")
                if not d["filepath"] or not origem.is_file():
                    stats["documentos sem arquivo"] += 1; continue
                alvo_msg, alvo_tarefa, cid = citada.get(d["id"]), None, None
                if alvo_msg:
                    cid = f"glpi{d['id']}"
                elif itemtype == "TicketTask" and items_id in por_task:
                    alvo_tarefa = por_task[items_id]
                elif itemtype == "ITILFollowup" and items_id in por_fup:
                    alvo_msg = por_fup[items_id]
                elif itemtype == "ITILSolution":
                    if t["id"] not in sol_msg:
                        sol_msg[t["id"]] = Mensagem(chamado_id=ch.id, autor_id=ch.solucao_autor_id or solicitante.id, corpo="Anexos da solução (GLPI)",
                                                    canal="portal", criado_em=ch.resolvido_em or ch.aberto_em)
                        db.add(sol_msg[t["id"]]); db.flush()
                    alvo_msg = sol_msg[t["id"]]
                else:
                    alvo_msg = primeira
                nome = d["filename"] or d["name"] or origem.name
                seguro = re.sub(r"[^\w.\-]+", "_", nome)[:120]
                destino = ANEXOS / str(ch.id) / f"{uuid.uuid4().hex}_{seguro}"
                destino.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(origem, destino)
                a = Anexo(mensagem_id=alvo_msg.id if alvo_msg else None, tarefa_id=alvo_tarefa.id if alvo_tarefa else None, nome=nome[:255],
                          mime=(d["mime"] or None) and d["mime"][:120], tamanho=destino.stat().st_size, caminho=str(destino), content_id=cid)
                TR.marcar(a); db.add(a); stats["anexos"] += 1
            # imagem citada que não veio (documento apagado no GLPI): tira o marcador do texto
            for m, ds in mensagens:
                for d in ds:
                    if not any(x[0]["id"] == d for x in docs_do_tk.get(t["id"], [])):
                        m.corpo = m.corpo.replace(f"⟦imagem:glpi{d}⟧", "[imagem do GLPI não encontrada]")
            db.add(Evento(chamado_id=ch.id, tipo="abertura", descricao=f"importado do GLPI (chamado #{t['id']}, {ORIGEM.get(t['requesttypes_id'], 'portal')})",
                          autor_id=solicitante.id, criado_em=ch.aberto_em))
            stats["chamados"] += 1; stats[f"status {st.value}"] += 1
            db.flush()
        db.commit()
        db.execute(text("SELECT setval('chamado_id_seq', (SELECT COALESCE(max(id), 0) + 1 FROM chamado), false)")); db.commit()
        prox = db.execute(text("SELECT last_value FROM chamado_id_seq")).scalar()
    except Exception:
        db.rollback(); raise
    finally:
        db.close()
    for k in sorted(stats): print(f"{k}: {stats[k]}")
    print(f"chamados na lixeira do GLPI (fora): {sum(1 for t in ler(pasta, 'glpi_tickets') if t['is_deleted'])}")
    print("próximo número de chamado na Central:", prox)


if __name__ == "__main__":
    main(sys.argv[1])
