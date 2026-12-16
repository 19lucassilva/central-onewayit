"""E-mail de feriado no layout único (comunicados/layout.py): "Sem expediente / no Carnaval", faixa sem expediente → atendimento normal,
cartões Quando e Em caso de urgência. As datas saem do calendário (fechamento.FERIADOS)."""
from datetime import date

from fechamento import nome_feriado

SEMANA = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
# nome do feriado com o artigo certo (título da arte, assunto e WhatsApp)
COM_ARTIGO = {"Carnaval": "Feriado de Carnaval", "Sexta-feira Santa": "Feriado da Sexta-feira Santa", "Tiradentes": "Feriado de Tiradentes",
              "Dia do Trabalho": "Feriado do Dia do Trabalho", "Corpus Christi": "Feriado de Corpus Christi",
              "Assunção de Nossa Senhora": "Feriado de Nossa Senhora da Assunção", "Independência do Brasil": "Feriado da Independência",
              "Nossa Senhora Aparecida": "Feriado de Nossa Senhora Aparecida", "Finados": "Feriado de Finados",
              "Proclamação da República": "Feriado da Proclamação da República", "Dia da Consciência Negra": "Feriado da Consciência Negra",
              "Imaculada Conceição": "Feriado da Imaculada Conceição"}


def bloco(d0: date) -> list[date]:
    from comunicados import blocos_feriado
    return next((bl for bl in blocos_feriado() if bl[0] == d0), [d0])


def nome(dias: list[date]) -> str:
    return nome_feriado(dias[0]).replace("Confraternização Universal (Ano Novo)", "Ano Novo")


def titulo1(dias: list[date]) -> str:
    return COM_ARTIGO.get(nome(dias), f"Feriado de {nome(dias)}")


def titulo2(dias: list[date]) -> str:
    return f"Sem expediente em {_datas(dias)}"


def assunto(dias: list[date]) -> str:
    """Assunto do e-mail e título no WhatsApp: "Feriado de Carnaval: sem expediente em 08 e 09/02"."""
    return f"{titulo1(dias)}: sem expediente em {_datas(dias)}"


def _semana(dias):
    t = SEMANA[dias[0].weekday()] if len(dias) == 1 else ", ".join(SEMANA[d.weekday()] for d in dias[:-1]) + " e " + SEMANA[dias[-1].weekday()]
    return t[0].upper() + t[1:]


def _datas(dias):
    if len(dias) == 1:
        return f"{dias[0]:%d/%m}"
    return ", ".join(f"{d:%d}" for d in dias[:-1]) + f" e {dias[-1]:%d/%m}"


def html(d0: date, nome_pessoa: str = "") -> str:
    from comunicados import layout as L, proximo_util, S
    dias = bloco(d0)
    volta = proximo_util(dias[-1])
    hora = (S.cfg("expediente").get("inicio") or "08:00")[:2].lstrip("0") + "h"
    n = nome(dias)
    quando_txt = f"{_semana(dias).lower()}, {_datas(dias)}"
    return L.pagina(
        nome=nome_pessoa, titulo1=titulo1(dias), titulo2=titulo2(dias),
        texto=f"Por conta do feriado de {L.b(n)}, a OneWay IT não terá expediente na {quando_txt}." if len(dias) == 1 else
              f"Por conta do feriado de {L.b(n)}, a OneWay IT não terá expediente na {quando_txt}.",
        antes=("Sem expediente", _datas(dias)), depois=("Atendimento normal", f"a partir de {volta:%d/%m}"),
        quando=L.linha_quando(_semana(dias), _datas(dias)),
        urgencia=L.lista_urgencia(["Chamados abertos no feriado são tratados no retorno.",
                                   f"Atendimento normal: {L.b(f'{SEMANA[volta.weekday()]}, {volta:%d/%m}, às {hora}')}."]),
        fecho=L.CANAIS + f"<br><br>{L.b('Bom feriado!')}")


def texto(d0: date, nome_pessoa: str = "") -> str:
    from comunicados import layout as L, proximo_util
    dias = bloco(d0); volta = proximo_util(dias[-1])
    return "\n".join([f"Olá, {nome_pessoa}! Tudo bem?" if nome_pessoa else "Olá! Tudo bem?", "",
                      f"AVISO IMPORTANTE: {assunto(dias)}",
                      f"Por conta do feriado de {nome(dias)}, a OneWay IT não terá expediente na {_semana(dias).lower()}, {_datas(dias)}.",
                      f"Atendimento normal a partir de {SEMANA[volta.weekday()]}, {volta:%d/%m}.", "",
                      "Em caso de urgência:", *(f"- {a}: {t}" for a, t in L.URGENCIA),
                      "- Chamados abertos no feriado são tratados no retorno.", "",
                      f"Dúvidas? Fale com a gente no WhatsApp: {L.WHATS}", "", "Bom feriado!", "",
                      "OneWay IT Tecnologia · sac@onewayit.com.br · WhatsApp (31) 9653-5199"])


def dados_arte(d0: date) -> dict:
    """Conteúdo da arte (comunicados/arte.py): "Feriado de Carnaval / Sem expediente em 08 e 09/02"."""
    from comunicados import proximo_util, S
    dias = bloco(d0); volta = proximo_util(dias[-1])
    hora = (S.cfg("expediente").get("inicio") or "08:00")[:2].lstrip("0") + "h"
    return {"titulo1": titulo1(dias), "titulo2": titulo2(dias),
            "paragrafo": [("Por conta do feriado de ", "n"), (nome(dias), "b"),
                          (f", a OneWay IT não terá expediente na {_semana(dias).lower()}, {_datas(dias)}.", "n")],
            "antes": ("Sem expediente", _datas(dias)), "depois": ("Atendimento normal", f"a partir de {volta:%d/%m}"),
            "quando": [(_semana(dias), _datas(dias))],
            "urgencia": [[("Lucas: ", "n"), ("(31) 97189-6302", "b")], [("Élcio: ", "n"), ("(31) 99753-8373", "b")],
                         [("Chamados abertos no feriado são tratados no retorno.", "n")],
                         [("Atendimento normal: ", "n"), (f"{SEMANA[volta.weekday()]}, {volta:%d/%m}, às {hora}.", "b")]]}
