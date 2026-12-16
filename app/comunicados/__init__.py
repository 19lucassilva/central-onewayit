"""Comunicados aos clientes: e-mail agendado, só sai depois de aprovado (Assistência › Comunicados).

- Feriados: um rascunho por feriado em dia útil (dias seguidos, como o Carnaval, viram um só), para sair 2 dias úteis antes às 9h.
- Modelos prontos ficam em comunicados/<modelo>.py com html(nome) e texto(nome) (ex.: mudanca_atendimento).
O agendador chama enviar_pendentes() a cada 2 minutos."""
import importlib
import logging
from datetime import date, datetime, time, timedelta
from html import escape

import services as S
from fechamento import FERIADOS, nome_feriado
from models import Comunicado, Empresa, Perfil, SessionLocal, Usuario

log = logging.getLogger("comunicados")
DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
SITUACOES = {"rascunho": "Aguardando aprovação", "aprovado": "Aprovado · agendado", "enviando": "Enviando", "enviado": "Enviado",
             "cancelado": "Cancelado"}
HORA_ENVIO = 9          # horário de Brasília dos comunicados de feriado
DIAS_UTEIS_ANTES = 2


def util(d: date) -> bool:
    return d.weekday() < 5 and d not in FERIADOS


def dias_uteis_antes(d: date, n: int) -> date:
    while n:
        d -= timedelta(days=1)
        n -= util(d)
    return d


def proximo_util(d: date) -> date:
    d += timedelta(days=1)
    while not util(d):
        d += timedelta(days=1)
    return d


def brasilia_para_utc(d: date, hora: int, minuto: int = 0) -> datetime:
    return datetime.combine(d, time(hora, minuto)) + S.FUSO_BR


def _dia(d: date) -> str:
    return f"{DIAS[d.weekday()]}, {d:%d/%m}"


def blocos_feriado(ano: int | None = None) -> list[list[date]]:
    """Feriados em dia útil agrupados quando seguidos (Carnaval = segunda + terça)."""
    uteis = sorted(d for d in FERIADOS if d.weekday() < 5 and (ano is None or d.year == ano))
    grupos: list[list[date]] = []
    for d in uteis:
        if grupos and (d - grupos[-1][-1]).days == 1:
            grupos[-1].append(d)
        else:
            grupos.append([d])
    return grupos


def calendario(anos=(2026, 2027)) -> list[dict]:
    """Tabela de conferência: cada feriado com dia da semana, se pede comunicado e quando voltamos."""
    saida = []
    for d in sorted(x for x in FERIADOS if x.year in anos):
        fds = d.weekday() >= 5
        saida.append({"data": d, "nome": nome_feriado(d), "dia": DIAS[d.weekday()], "fim_de_semana": fds,
                      "municipal": (d.month, d.day) in ((8, 15), (12, 8)),
                      "emenda": (d.weekday() == 3 and util(d + timedelta(days=1))) or (d.weekday() == 1 and util(d - timedelta(days=1)))})
    return saida


def texto_feriado(dias: list[date]) -> tuple[str, str, str]:
    # bloco com véspera (24+25/12, 31/12+01/01): o comunicado leva o nome da festa, não da véspera
    nome = nome_feriado(dias[0]).replace("Confraternização Universal (Ano Novo)", "Ano Novo").replace("Véspera de ", "")
    festa = nome in ("Natal", "Ano Novo")
    volta = proximo_util(dias[-1])
    exp = S.cfg("expediente")
    hora = (exp.get("inicio") or "08:00")[:2].lstrip("0") + "h"
    if len(dias) == 1:
        quando = f"na <b>{_dia(dias[0])}</b>"
    else:
        quando = f"de <b>{_dia(dias[0])}</b> a <b>{_dia(dias[-1])}</b>"
    assunto = f"{nome}: como fica nosso atendimento" + ("" if festa else " no feriado")
    motivo = f"por conta do <b>{escape(nome)}</b>" if festa else f"por conta do feriado de <b>{escape(nome)}</b>"
    corpo = (f"Olá, {{nome}}! Tudo bem?<br><br>"
             f"Passando para avisar que, {motivo}, a OneWay IT não terá expediente {quando}. "
             f"Voltamos ao atendimento normal na <b>{_dia(volta)}, às {hora}</b>.<br><br>"
             f"{'Nesses dias' if festa else 'Durante o feriado'} você pode continuar abrindo chamados pela Central, pelo WhatsApp com a Lia ou pelo e-mail "
             "<b>sac@onewayit.com.br</b>. Fica tudo registrado e a equipe começa por eles assim que voltarmos.<br><br>"
             "Se tiver alguma atividade programada para esses dias, avise a gente antes, que a gente se organiza. "
             + {"Natal": "Boas festas!", "Ano Novo": "Feliz Ano Novo!"}.get(nome, "Bom feriado!"))
    return assunto, f"{nome}: nosso atendimento" + ("" if festa else " no feriado"), corpo


def _periodo(dias: list[date]) -> str:
    return f"na <b>{_dia(dias[0])}</b>" if len(dias) == 1 else f"de <b>{_dia(dias[0])}</b> a <b>{_dia(dias[-1])}</b>"


def texto_fim_de_ano(natal: list[date], ano_novo: list[date]) -> tuple[str, str, str]:
    """Um só comunicado para Natal + Ano Novo (vésperas incluídas), cada período com o dia em que voltamos."""
    exp = S.cfg("expediente")
    hora = (exp.get("inicio") or "08:00")[:2].lstrip("0") + "h"
    v1, v2 = proximo_util(natal[-1]), proximo_util(ano_novo[-1])
    linha = "padding:10px 0;border-bottom:1px solid #e3e6ea;vertical-align:top"
    tabela = ("<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin:4px 0 2px'>"
              f"<tr><td style='{linha};width:96px'><b>Natal</b></td><td style='{linha}'>Sem expediente {_periodo(natal)}.<br>"
              f"Voltamos na <b>{_dia(v1)}, às {hora}</b>.</td></tr>"
              f"<tr><td style='{linha};width:96px'><b>Ano Novo</b></td><td style='{linha}'>Sem expediente {_periodo(ano_novo)}.<br>"
              f"Voltamos na <b>{_dia(v2)}, às {hora}</b>.</td></tr></table>")
    entre = ""
    if (ano_novo[0] - v1).days >= 1:
        entre = f"Entre {v1:%d/%m} e {ano_novo[0] - timedelta(days=1):%d/%m} o atendimento funciona normalmente.<br><br>"
    corpo = ("Olá, {nome}! Tudo bem?<br><br>"
             "Passando para avisar como fica o atendimento da OneWay IT nas festas de fim de ano:<br>"
             f"{tabela}<br>{entre}"
             "Nesses dias você pode continuar abrindo chamados pela Central, pelo WhatsApp com a Lia ou pelo e-mail "
             "<b>sac@onewayit.com.br</b>. Fica tudo registrado e a equipe começa por eles assim que voltarmos.<br><br>"
             "Se tiver alguma atividade programada para esses dias, avise a gente antes, que a gente se organiza.<br><br>"
             "Boas festas e um feliz Ano Novo!")
    return "Sem expediente no fim de ano", "Fim de ano: nosso atendimento", corpo


def gerar_feriados(db, ano: int | None = None) -> int:
    """Cria os rascunhos que faltam (feriados ainda por vir). Não mexe nos que já existem."""
    hoje = (datetime.utcnow() - S.FUSO_BR).date()
    n = 0
    blocos = blocos_feriado(ano)
    for i, dias in enumerate(blocos):
        if (dias[0].month, dias[0].day) == (12, 31) or dias[0].month == 1 and dias[0].day == 1:
            continue   # Ano Novo vai junto no comunicado de fim de ano (criado no bloco do Natal)
        envio = dias_uteis_antes(dias[0], DIAS_UTEIS_ANTES)
        if envio < hoje:
            continue
        ref = f"feriado:{dias[0].isoformat()}"
        ano_novo = next((x for x in blocos_feriado() if x[0] > dias[0] and (x[0].month, x[0].day) in ((12, 31), (1, 1))), None)
        fim_de_ano = (dias[0].month, dias[0].day) in ((12, 24), (12, 25)) and ano_novo and (ano_novo[0] - dias[-1]).days < 10
        if fim_de_ano:
            ref = f"fim_de_ano:{dias[0].year}"
        if db.query(Comunicado).filter(Comunicado.referencia == ref).first():
            continue
        assunto, titulo, corpo = texto_fim_de_ano(dias, ano_novo) if fim_de_ano else texto_feriado(dias)
        if fim_de_ano:
            from comunicados import fim_de_ano as FA
            assunto = titulo = FA.assunto(dias[0].year)
        else:
            from comunicados import feriado as FE
            assunto = titulo = FE.assunto(dias)          # "Feriado de Carnaval: sem expediente em 08 e 09/02"
        db.add(Comunicado(tipo="feriado", referencia=ref, assunto=assunto, titulo=titulo, rotulo=("Comunicado · fim de ano" if fim_de_ano else "Comunicado · feriado"), corpo=corpo,
                          botao_texto="Abrir a Central", botao_link="https://atendimento.onewayit.com.br",
                          enviar_em=brasilia_para_utc(envio, HORA_ENVIO), situacao="rascunho"))
        n += 1
    db.flush()
    return n


def destinatarios(db, c: Comunicado) -> list[Usuario]:
    q = db.query(Usuario).filter(Usuario.perfil == Perfil.cliente, Usuario.ativo == True, Usuario.excluido_em == None)
    if c.empresa_id:
        q = q.filter(Usuario.empresa_id == c.empresa_id)
    vistos, saida = set(), []
    for u in q.order_by(Usuario.nome):
        e = (u.email or "").strip().lower()
        if S.email_falso(e) or e in vistos or (u.empresa and not u.empresa.ativo):
            continue
        vistos.add(e); saida.append(u)
    return saida


def _primeiro(u: Usuario | None) -> str:
    nome = (getattr(u, "nome_pessoa", None) or getattr(u, "nome", None) or "").strip()
    primeiro = nome.split()[0].title() if nome else ""
    return "" if primeiro.lower() in SETORES else primeiro   # contato de setor: "Olá!" em vez de "Olá, Administrativo!"


SETORES = {"administrativo", "adm", "financeiro", "compras", "recepção", "recepcao", "fábrica", "fabrica", "logística", "logistica",
           "comercial", "vendas", "rh", "ti", "suporte", "diretoria", "portaria", "expedição", "expedicao", "almoxarifado", "contato"}


def montar(c: Comunicado, u: Usuario | None) -> tuple[str, str]:
    """(html, texto) do comunicado para uma pessoa."""
    nome = _primeiro(u)
    if not c.modelo and (c.referencia or "").startswith(("fim_de_ano:", "feriado:")) or (not c.modelo and c.tipo == "aviso"):
        html_antigo, texto = _montar_html(c, u, nome)
        d = dados_arte(c)
        apoio = escape(" ".join(t for t, _ in d["paragrafo"]))
        if d.get("antes") and d.get("depois"):
            apoio += f" <b>{escape(d['depois'][0])}:</b> {escape(d['depois'][1])}."
        return email_com_arte(c, nome, apoio), texto
    return _montar_html(c, u, nome)


def _montar_html(c: Comunicado, u: Usuario | None, nome: str) -> tuple[str, str]:
    """Versão em HTML puro (layout.py) — usada para o texto simples e como reserva."""
    if (c.referencia or "").startswith("fim_de_ano:"):      # layout de aviso próprio (Natal + Ano Novo)
        from comunicados import fim_de_ano as F
        ano = int(c.referencia.split(":")[1])
        return F.html(ano, nome), F.texto(ano, nome)
    if (c.referencia or "").startswith("feriado:"):          # feriado: layout único com datas do calendário
        from comunicados import feriado as FE
        d0 = date.fromisoformat(c.referencia.split(":")[1])
        return FE.html(d0, nome), FE.texto(d0, nome)
    if c.modelo:
        m = importlib.import_module(f"comunicados.{c.modelo}")
        return m.html(nome), m.texto(nome)
    if True:                                                  # aviso avulso: mesmo layout, título e texto do formulário
        from comunicados import layout as L
        corpo = (c.corpo or "") if nome else (c.corpo or "").replace("Olá, {nome}!", "Olá!").replace(", {nome}", "")
        corpo = corpo.replace("{nome}", escape(nome))
        import re as _re
        corpo = _re.sub(r"^\s*Olá[^<]*?(Tudo bem\?)?\s*(<br\s*/?>\s*)*", "", corpo, count=1)   # a saudação já vem no topo do layout
        t1, _, t2 = (c.titulo or c.assunto or "").partition(":")
        h = L.pagina(nome=nome, titulo1=t1.strip(), titulo2=t2.strip(), texto=corpo, etiqueta=c.rotulo or "Comunicado",
                     botao=(c.botao_texto, c.botao_link) if c.botao_texto and c.botao_link else None)
        txt = _re.sub(r"<[^>]+>", "", _re.sub(r"<br\s*/?>", "\n", corpo))
        return h, txt
    corpo = (c.corpo or "") if nome else (c.corpo or "").replace("Olá, {nome}!", "Olá!").replace(", {nome}", "")
    corpo = corpo.replace("{nome}", escape(nome))
    html = S.modelo_email(c.titulo, corpo, rotulo=c.rotulo or "Comunicado",
                          botao=(c.botao_texto, c.botao_link) if c.botao_texto and c.botao_link else None, aviso_whatsapp=False)
    import re
    texto = re.sub(r"</td>\s*<td[^>]*>", ": ", corpo)          # tabela (fim de ano) vira "Natal: ..."
    texto = re.sub(r"</tr>", "\n", texto)
    texto = re.sub(r"<br\s*/?>", "\n", texto)
    return html, re.sub(r"<[^>]+>", "", texto)


def enviar(cid: int, so_para: str | None = None) -> str:
    """Envia o comunicado (ou só um teste para so_para). Retorna o resumo."""
    db = SessionLocal()
    try:
        c = db.get(Comunicado, cid)
        if so_para:
            u = db.query(Usuario).filter(Usuario.email == so_para).first()
            html, texto = montar(c, u)
            S.enviar_html(so_para, "[TESTE] " + c.assunto, html, texto=texto, esperar=True, forcar=True)
            return f"teste enviado para {so_para}"
        if c.situacao != "aprovado":
            return "não aprovado"
        c.situacao = "enviando"; db.commit()
        ok, falhas = 0, []
        for u in (destinatarios(db, c) if c.canal_email is not False else []):
            try:
                html, texto = montar(c, u)
                S.enviar_html(u.email, c.assunto, html, texto=texto, esperar=True, forcar=True)
                ok += 1
            except Exception as e:
                log.exception("comunicado %s para %s", cid, u.email)
                falhas.append(f"{u.email}: {e}")
        wa_ok, wa_falhas, grupo = enviar_whatsapp_clientes(db, c)
        falhas += wa_falhas
        c.situacao, c.enviado_em, c.total = "enviado", datetime.utcnow(), ok
        c.resultado = (f"{ok} e-mails e {wa_ok} WhatsApp enviados" + (" · postado no grupo de operação" if grupo else "")
                       + (f"; {len(falhas)} falharam:\n" + "\n".join(falhas) if falhas else ""))
        db.commit()
        log.info("comunicado %s: %s", cid, c.resultado)
        return c.resultado
    finally:
        db.close()


def enviar_pendentes():
    db = SessionLocal()
    try:
        ids = [c.id for c in db.query(Comunicado).filter(Comunicado.situacao == "aprovado", Comunicado.enviar_em <= datetime.utcnow())]
    finally:
        db.close()
    for cid in ids:
        enviar(cid)


# ---------------------------------------------------------------------------
# WhatsApp: o mesmo comunicado em texto, com a formatação do WhatsApp (*negrito*, _itálico_)
# ---------------------------------------------------------------------------
def texto_whatsapp(c: Comunicado, u: Usuario | None) -> str:
    """Comunicado → mensagem de WhatsApp: negrito com *, tabela em linhas, link da Central no fim."""
    import re
    nome = _primeiro(u)
    if c.modelo:
        m = importlib.import_module(f"comunicados.{c.modelo}")
        if hasattr(m, "whatsapp"):
            return m.whatsapp(nome)
        corpo = texto_html_para_wa(m.html_corpo(nome)) if hasattr(m, "html_corpo") else m.texto(nome)
        return corpo
    corpo = (c.corpo or "") if nome else (c.corpo or "").replace("Olá, {nome}!", "Olá!").replace(", {nome}", "")
    corpo = corpo.replace("{nome}", nome)
    t = texto_html_para_wa(corpo).replace("pelo WhatsApp com a Lia", "por aqui mesmo, com a Lia").replace(":\n▸", ":\n\n▸")
    t = enfeitar_whatsapp(t, c)
    titulo = f"{_emoji_titulo(c)} *{c.titulo}*\n\n" if c.titulo else ""
    rodape = "\n\n_OneWay IT · atendimento.onewayit.com.br_"
    return titulo + t + rodape


EMOJI_FERIADO = {"Natal": "🎄", "Ano Novo": "🥂", "Carnaval": "🎭", "Sexta-feira Santa": "🕊️", "Tiradentes": "🇧🇷",
                 "Corpus Christi": "⛪", "Independência do Brasil": "🇧🇷", "Nossa Senhora Aparecida": "🙏", "Finados": "🕯️",
                 "Proclamação da República": "🇧🇷", "Dia da Consciência Negra": "✊🏿", "Imaculada Conceição": "🙏",
                 "Dia do Trabalho": "🛠️", "Assunção de Nossa Senhora": "🙏"}


def _emoji_titulo(c: Comunicado) -> str:
    if (c.referencia or "").startswith("fim_de_ano"):
        return "🎄✨"
    t = c.titulo or ""
    return next((e for n, e in sorted(EMOJI_FERIADO.items(), key=lambda x: -len(x[0])) if n in t), "📢")


def enfeitar_whatsapp(t: str, c: Comunicado) -> str:
    """Emojis só na versão de WhatsApp: deixa a leitura mais leve no celular."""
    import re
    t = re.sub(r"^(Olá[^\n]*)", r"\1 👋", t, count=1)
    t = t.replace("▸ *Natal*", "🎄 *Natal*").replace("▸ *Ano Novo*", "🥂 *Ano Novo*").replace("▸ ", "📌 ")
    t = re.sub(r"(?m)^Sem expediente", "🚫 Sem expediente", t)
    t = re.sub(r"(?m)^Voltamos", "✅ Voltamos", t)
    t = t.replace("Voltamos ao atendimento normal", "\n\n✅ Voltamos ao atendimento normal")
    t = re.sub(r"(?m)^Passando para avisar que", "🗓️ Passando para avisar que", t)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"(?m)^Entre (.*?) o atendimento funciona normalmente\.", r"💼 Entre \1 o atendimento funciona normalmente.", t)
    t = re.sub(r"(?m)^(Nesses dias|Durante o feriado) você pode", r"💬 \1 você pode", t)
    t = re.sub(r"(?m)^Se tiver alguma atividade programada", "📅 Se tiver alguma atividade programada", t)
    t = t.replace("Boas festas e um feliz Ano Novo!", "Boas festas e um feliz Ano Novo! 🎉")
    t = t.replace("Bom feriado!", "\n\nBom feriado! 😊")
    return re.sub(r"\n{3,}", "\n\n", t)


def texto_html_para_wa(h: str) -> str:
    import re
    from html import unescape
    t = re.sub(r"<tr[^>]*>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>\s*</tr>",
               lambda m: f"▸ {m.group(1)}\n{m.group(2)}\n\n", h, flags=re.S)        # linha da tabela → bloco
    t = re.sub(r"</?(b|strong)>", "*", t)
    t = re.sub(r"</?(i|em)>", "_", t)
    t = re.sub(r"<br\s*/?>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = unescape(t)
    t = re.sub(r"\*\s*\*", "", t)                     # negrito vazio
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def enviar_whatsapp_teste(cid: int, telefone: str) -> str:
    """Manda a versão de WhatsApp só para um número (validação). Não marca nada no comunicado."""
    import whatsapp as W
    db = SessionLocal()
    try:
        c = db.get(Comunicado, cid)
        n = W.numero(telefone)
        if not n:
            raise ValueError("telefone inválido")
        u = db.query(Usuario).filter(Usuario.telefone == telefone).first()
        W.enviar(W.numero_whatsapp(n), texto_whatsapp(c, u))
        return f"teste no WhatsApp enviado para {telefone}"
    finally:
        db.close()



WHATSAPP_ATIVO = True          # comunicados também saem no WhatsApp (clientes + grupo de operação) — 16/12/2026
PAUSA_WHATSAPP = 4             # segundos entre uma mensagem e outra (evita o WhatsApp tratar como disparo em massa)


def destinatarios_whatsapp(db, c: Comunicado) -> list[tuple[Usuario, str]]:
    """Clientes ativos com celular no cadastro (um envio por número)."""
    import whatsapp as W
    q = db.query(Usuario).filter(Usuario.perfil == Perfil.cliente, Usuario.ativo == True, Usuario.excluido_em == None,
                                 Usuario.telefone != None)
    if c.empresa_id:
        q = q.filter(Usuario.empresa_id == c.empresa_id)
    vistos, saida = set(), []
    for u in q.order_by(Usuario.nome):
        n = W.numero(u.telefone)
        if not n or n in vistos or (u.empresa and not u.empresa.ativo):
            continue
        vistos.add(n); saida.append((u, n))
    return saida


def grupo_operacao() -> str:
    """JID do grupo interno de operação (o mesmo do resumo diário em Configurações › WhatsApp)."""
    import whatsapp as W
    return W.jid_do_grupo(W.conf().get("resumo_grupo") or "")


def enviar_whatsapp_clientes(db, c: Comunicado) -> tuple[int, list[str], bool]:
    """Manda o comunicado no WhatsApp de cada cliente e posta uma cópia no grupo de operação."""
    import time as _t
    import whatsapp as W
    if not WHATSAPP_ATIVO or c.canal_whatsapp is False:
        return 0, [], False
    ok, falhas = 0, []
    try:
        if W.estado() != "open":
            return 0, ["WhatsApp desconectado: comunicado não saiu no WhatsApp"], False
    except Exception as e:
        return 0, [f"WhatsApp indisponível: {e}"], False
    for u, n in destinatarios_whatsapp(db, c):
        try:
            W.enviar(W.numero_whatsapp(n), texto_whatsapp(c, u))
            ok += 1
        except Exception as e:
            log.exception("comunicado %s no WhatsApp para %s", c.id, u.telefone)
            falhas.append(f"WhatsApp {u.nome} {u.telefone}: {e}")
        _t.sleep(PAUSA_WHATSAPP)
    grupo = False
    jid = grupo_operacao()
    if jid:
        try:
            W.enviar(jid, f"📣 *Comunicado enviado aos clientes*\n_{ok} WhatsApp · e-mail para a lista de clientes_\n\n" + texto_whatsapp(c, None))
            grupo = True
        except Exception as e:
            falhas.append(f"grupo de operação: {e}")
    return ok, falhas, grupo



def wa_html(t: str) -> str:
    """Texto do WhatsApp → HTML da prévia (balão): *negrito*, _itálico_, quebras de linha."""
    import re
    t = escape(t)
    t = re.sub(r"\*([^*\n]+)\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w/])_([^_\n]+)_(?![\w/])", r"<i>\1</i>", t)
    return t.replace("\n", "<br>")



# ---------------------------------------------------------------------------
# Arte em imagem (comunicados/arte.py): o e-mail leva a arte, idêntica ao modelo em qualquer programa (Outlook incluso)
# ---------------------------------------------------------------------------
def dados_arte(c: Comunicado) -> dict | None:
    ref = c.referencia or ""
    if ref.startswith("fim_de_ano:"):
        from comunicados import fim_de_ano as FA
        return FA.dados_arte(int(ref.split(":")[1]))
    if ref.startswith("feriado:"):
        from comunicados import feriado as FE
        return FE.dados_arte(date.fromisoformat(ref.split(":")[1]))
    if c.modelo:
        return None
    import re
    corpo = re.sub(r"^\s*Olá[^<]*?(Tudo bem\?)?\s*(<br\s*/?>\s*)*", "", c.corpo or "", count=1).replace("{nome}", "")
    texto = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<br\s*/?>", " ", corpo))).strip()
    t1, _, t2 = (c.titulo or c.assunto or "").partition(":")
    return {"titulo1": t1.strip(), "titulo2": t2.strip(), "paragrafo": [(texto[:420], "n")],
            "urgencia": [[("Lucas: ", "n"), ("(31) 97189-6302", "b")], [("Élcio: ", "n"), ("(31) 99753-8373", "b")]]}


def versao_arte(c: Comunicado) -> str:
    import hashlib, json
    return hashlib.sha1(json.dumps(dados_arte(c), ensure_ascii=False, default=str).encode()).hexdigest()[:10]


_cache_arte: dict = {}


def arte_png(c: Comunicado) -> bytes:
    from comunicados import arte as A
    chave = (c.id, versao_arte(c))
    if chave not in _cache_arte:
        _cache_arte.clear() if len(_cache_arte) > 40 else None
        _cache_arte[chave] = A.desenhar(dados_arte(c))
    return _cache_arte[chave]


def email_com_arte(c: Comunicado, nome: str, texto_apoio: str) -> str:
    """E-mail = saudação + arte (link para o WhatsApp) + texto de apoio (para quem bloqueia imagens) + rodapé."""
    from comunicados import layout as L
    d = dados_arte(c)
    url = f"{S.APP_URL}/comunicados/arte/{c.id}.png?v={versao_arte(c)}"
    alt = escape(f"{d['titulo1']} {d['titulo2']}".strip())
    ola = f"Olá, {escape(nome)}! Tudo bem?" if nome else "Olá! Tudo bem?"
    F, A, T, FR = L.FONTE, L.APOIO, L.TINTA, L.FRACA
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light"><title>{alt}</title></head>
<body style="margin:0;padding:0;background:#ffffff">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#ffffff"><tr><td align="center" style="padding:20px 10px">
<table role="presentation" width="900" cellpadding="0" cellspacing="0" style="width:100%;max-width:900px">
<tr><td style="padding:0 6px 14px;font:15px/1.6 {F};color:{A}">{ola} Segue o aviso sobre o nosso atendimento:</td></tr>
<tr><td><a href="{L.WHATS}" style="text-decoration:none"><img src="{url}" width="900" alt="{alt}"
  style="display:block;width:100%;max-width:900px;height:auto;border:0;outline:none;border-radius:14px"></a></td></tr>
<tr><td style="padding:16px 6px 0;font:14px/1.6 {F};color:{A}">{texto_apoio}</td></tr>
<tr><td style="padding:12px 6px 0;font:14px/1.6 {F};color:{A}">{L.CANAIS} <a href="{L.WHATS}" style="color:#1a9e4b;font-weight:600;text-decoration:none">Falar no WhatsApp</a></td></tr>
<tr><td style="padding:22px 6px 0;font:12.5px/1.6 {F};color:{FR}"><b style="color:{A}">OneWay IT Tecnologia</b> &bull; Tecnologia que impulsiona seu negócio &nbsp;&middot;&nbsp;
  sac@onewayit.com.br &bull; WhatsApp (31) 9653-5199 &bull; onewayit.com.br</td></tr>
</table></td></tr></table></body></html>"""
