"""E-mail de feriado no layout único (comunicados/layout.py): "Sem expediente / no Carnaval", faixa sem expediente → atendimento normal,
cartões Quando e Em caso de urgência. As datas saem do calendário (fechamento.FERIADOS)."""
from datetime import date

from fechamento import nome_feriado

SEMANA = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
# segunda linha do título ("Sem expediente / no Carnaval") e o assunto do e-mail
TITULO = {"Carnaval": "no Carnaval", "Sexta-feira Santa": "na Sexta-feira Santa", "Tiradentes": "no Tiradentes",
          "Dia do Trabalho": "no Dia do Trabalho", "Corpus Christi": "no Corpus Christi", "Assunção de Nossa Senhora": "no feriado de 15/08",
          "Independência do Brasil": "na Independência", "Nossa Senhora Aparecida": "no feriado de 12/10", "Finados": "no Finados",
          "Proclamação da República": "na Proclamação da República", "Dia da Consciência Negra": "na Consciência Negra",
          "Imaculada Conceição": "no feriado de 08/12"}


def bloco(d0: date) -> list[date]:
    from comunicados import blocos_feriado
    return next((bl for bl in blocos_feriado() if bl[0] == d0), [d0])


def nome(dias: list[date]) -> str:
    return nome_feriado(dias[0]).replace("Confraternização Universal (Ano Novo)", "Ano Novo")


def titulo2(dias: list[date]) -> str:
    return TITULO.get(nome(dias), "no feriado")


def assunto(dias: list[date]) -> str:
    return f"Sem expediente {titulo2(dias)}"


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
        nome=nome_pessoa, titulo1="Sem expediente", titulo2=titulo2(dias),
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
                      f"AVISO IMPORTANTE: sem expediente {titulo2(dias)}",
                      f"Por conta do feriado de {nome(dias)}, a OneWay IT não terá expediente na {_semana(dias).lower()}, {_datas(dias)}.",
                      f"Atendimento normal a partir de {SEMANA[volta.weekday()]}, {volta:%d/%m}.", "",
                      "Em caso de urgência:", *(f"- {a}: {t}" for a, t in L.URGENCIA),
                      "- Chamados abertos no feriado são tratados no retorno.", "",
                      f"Dúvidas? Fale com a gente no WhatsApp: {L.WHATS}", "", "Bom feriado!", "",
                      "OneWay IT Tecnologia · sac@onewayit.com.br · WhatsApp (31) 9653-5199"])
