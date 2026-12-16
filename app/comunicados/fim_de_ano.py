"""Comunicado de fim de ano (Natal + Ano Novo) no layout de aviso: título grande, faixa "sem expediente → atendimento normal",
cartões "Quando" e "Em caso de urgência" e botão do WhatsApp. Identidade OneWay IT (azul #0076CE, cinza #999, Poppins, logo oficial).
As datas saem do calendário (fechamento.FERIADOS), então serve para qualquer ano."""
from datetime import date, timedelta
from html import escape

import services as S

WHATS = "https://wa.me/553196535199"
URGENCIA = [("Lucas", "(31) 97189-6302"), ("Élcio", "(31) 99753-8373")]
AZUL, AZUL_CLARO, AZUL_BORDA, TINTA, APOIO, FRACA, LINHA, FUNDO = ("#0076CE", "#EEF5FC", "#B9D6F2", "#12212C", "#4A5B68",
                                                                    "#6B7C89", "#E3E6EA", "#F5F7FA")
FONTE = "Poppins,'Segoe UI',Helvetica,Arial,sans-serif"
SEMANA = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]


def periodos(ano: int) -> dict:
    """Blocos sem expediente do Natal (24/25 de dez.) e do Ano Novo (31/12 e 01/01) e os dias de volta."""
    from comunicados import blocos_feriado, proximo_util
    blocos = blocos_feriado()
    natal = next(b for b in blocos if any((d.year, d.month, d.day) in ((ano, 12, 24), (ano, 12, 25)) for d in b))
    novo = next(b for b in blocos if any(d in (date(ano, 12, 31), date(ano + 1, 1, 1)) for d in b))
    v1, v2 = proximo_util(natal[-1]), proximo_util(novo[-1])
    normal = [v1 + timedelta(days=i) for i in range((novo[0] - v1).days) if (v1 + timedelta(days=i)).weekday() < 5]
    return {"natal": natal, "novo": novo, "volta_natal": v1, "volta_novo": v2, "normal": normal}


def _dias(b: list[date]) -> str:
    """[24/12, 25/12] → "24 e 25/12"; [31/12, 01/01] → "31/12 e 01/01"; [24/12] → "24/12"."""
    if len(b) == 1:
        return f"{b[0]:%d/%m}"
    if b[0].month == b[-1].month:
        return ", ".join(f"{d:%d}" for d in b[:-1]) + f" e {b[-1]:%d/%m}"
    return ", ".join(f"{d:%d/%m}" for d in b[:-1]) + f" e {b[-1]:%d/%m}"


def _semana(b: list[date]) -> str:
    nomes = [SEMANA[d.weekday()].lower() for d in b]
    t = nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1]
    return t[0].upper() + t[1:]


def _lista_dias(ds: list[date]) -> str:
    """Dias corridos no mesmo mês: [28,29,30/12] → "28 a 30/12"."""
    if not ds:
        return ""
    if len(ds) == 1:
        return f"{ds[0]:%d/%m}"
    return f"{ds[0]:%d} a {ds[-1]:%d/%m}"


def resumo(ano: int) -> dict:
    p = periodos(ano)
    todos = p["natal"] + p["novo"]
    dez = [d for d in todos if d.month == 12]
    jan = [d for d in todos if d.month == 1]
    extenso = ", ".join(str(d.day) for d in dez[:-1]) + (" e " if len(dez) > 1 else "") + f"{dez[-1].day} de dezembro"
    if jan:
        extenso += " e 1º de janeiro"
    itens = [f"{d:%d}" for d in dez[:-1]] + [f"{dez[-1]:%d/%m}"] + ([f"{jan[0]:%d/%m}"] if jan else [])
    sem = itens[0] if len(itens) == 1 else ", ".join(itens[:-1]) + " e " + itens[-1]
    normal = (_lista_dias(p["normal"]) + " e " if p["normal"] else "") + f"{p['volta_novo']:%d/%m}"
    normal_longo = ((", ".join(f"{d:%d}" for d in p["normal"][:-1]) + " e " + f"{p['normal'][-1]:%d/%m}" if len(p["normal"]) > 1
                     else _lista_dias(p["normal"])) + " e a partir de " if p["normal"] else "a partir de ") + f"{p['volta_novo']:%d/%m/%Y}"
    return {**p, "extenso": extenso, "sem": sem, "normal_curto": normal, "normal_longo": normal_longo}


def html(ano: int, nome: str = "") -> str:
    from comunicados import layout as L
    r = resumo(ano)
    quando = "".join(L.linha_quando(_semana(bl), _dias(bl)) for bl in (r["natal"], r["novo"]))
    urg = L.lista_urgencia(["Chamados abertos no feriado são tratados no retorno.", f"Atendimento normal: {L.b(r['normal_longo'])}."])
    return L.pagina(nome=nome, titulo1="Festas de fim de ano", titulo2=f"Sem expediente em {r['sem']}",
                    texto=f"Nas festas de fim de ano, a OneWay IT não terá expediente em {r['extenso']}.",
                    antes=("Sem expediente", r["sem"]), depois=("Atendimento normal", r["normal_curto"]),
                    quando=quando, urgencia=urg, fecho=L.CANAIS + f"<br><br>{L.b('Boas festas e um feliz Ano Novo!')}")


def texto(ano: int, nome: str = "") -> str:
    r = resumo(ano)
    linhas = [f"Olá, {nome}! Tudo bem?" if nome else "Olá! Tudo bem?", "",
              f"AVISO IMPORTANTE: {assunto(ano)}",
              f"Nas festas de fim de ano, a OneWay IT não terá expediente em {r['extenso']}.", "",
              f"Sem expediente: {r['sem']}", f"Atendimento normal: {r['normal_curto']}", "",
              "Quando:", f"- {_semana(r['natal'])}, {_dias(r['natal'])}", f"- {_semana(r['novo'])}, {_dias(r['novo'])}", "",
              "Em caso de urgência:", *(f"- {n}: {t}" for n, t in URGENCIA),
              "- Chamados abertos no feriado são tratados no retorno.", f"- Atendimento normal: {r['normal_longo']}.", "",
              f"Dúvidas? Fale com a gente no WhatsApp: {WHATS}", "", "Boas festas e um feliz Ano Novo!", "",
              "OneWay IT Tecnologia · sac@onewayit.com.br · WhatsApp (31) 9653-5199"]
    return "\n".join(linhas)


def assunto(ano: int) -> str:
    """Assunto do e-mail e título no WhatsApp: "Festas de fim de ano: sem expediente em 24, 25, 31/12 e 01/01"."""
    return f"Festas de fim de ano: sem expediente em {resumo(ano)['sem']}"


def dados_arte(ano: int) -> dict:
    """Conteúdo da arte (comunicados/arte.py), igual ao modelo: Sem expediente / no fim de ano."""
    r = resumo(ano)
    return {"titulo1": "Sem expediente", "titulo2": "no fim de ano",
            "paragrafo": [(f"Nas festas de fim de ano, a OneWay IT não terá expediente em {r['extenso']}.", "n")],
            "antes": ("Sem expediente", r["sem"]), "depois": ("Atendimento normal", r["normal_curto"]),
            "quando": [(_semana(r["natal"]), _dias(r["natal"])), (_semana(r["novo"]), _dias(r["novo"]))],
            "urgencia": [[("Lucas: ", "n"), ("(31) 97189-6302", "b")], [("Élcio: ", "n"), ("(31) 99753-8373", "b")],
                         [("Chamados abertos no feriado são tratados no retorno.", "n")],
                         [("Atendimento normal: ", "n"), (r["normal_longo"] + ".", "b")]]}
