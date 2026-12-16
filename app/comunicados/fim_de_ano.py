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


def _icone(emoji: str) -> str:
    return (f"<td width='44' style='width:44px;vertical-align:middle'><div style='width:40px;height:40px;line-height:40px;border-radius:11px;"
            f"background:{TINTA};text-align:center;font-size:19px'>{emoji}</div></td>")


def html(ano: int, nome: str = "") -> str:
    r = resumo(ano)
    ola = f"Olá, {escape(nome)}! Tudo bem?" if nome else "Olá! Tudo bem?"
    urg = "".join(
        f"<tr><td width='34' style='width:34px;padding:7px 0;vertical-align:top'><div style='width:24px;height:24px;line-height:24px;border-radius:50%;"
        f"background:{AZUL_CLARO};color:{AZUL};font:700 12px {FONTE};text-align:center'>{i}</div></td>"
        f"<td style='padding:7px 0;font:14px/1.5 {FONTE};color:{APOIO}'>{txt}</td></tr>"
        for i, txt in enumerate([*(f"{escape(n)}: <b style='color:{TINTA}'>{t}</b>" for n, t in URGENCIA),
                                 "Chamados abertos no feriado são tratados no retorno.",
                                 f"Atendimento normal: <b style='color:{TINTA}'>{r['normal_longo']}</b>."], start=1))
    quando = "".join(f"<div style='font:700 15px/1.6 {FONTE};color:{TINTA}'>{_semana(b)}, <span style='color:{AZUL}'>{_dias(b)}</span></div>"
                     for b in (r["natal"], r["novo"]))
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light"><title>Sem expediente no fim de ano</title>
<link href="https://fonts.googleapis.com/css2?family=Poppins:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
@media (max-width:620px){{ .col{{display:block!important;width:100%!important}} .col-esp{{display:none!important}} .pad{{padding-left:22px!important;padding-right:22px!important}}
 .titulo{{font-size:32px!important}} .seta{{display:none!important}} .caixa{{margin-bottom:10px}} }}
</style></head>
<body style="margin:0;padding:0;background:{FUNDO}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{FUNDO}"><tr><td align="center" style="padding:28px 12px">
<table role="presentation" width="680" cellpadding="0" cellspacing="0" style="width:100%;max-width:680px;background:#ffffff;border:1px solid {LINHA};border-radius:18px;overflow:hidden">

<tr><td class="pad" style="padding:30px 36px 0">
  <img src="{S.APP_URL}/static/ow-logo.png?v=2" alt="OneWay IT Tecnologia" height="64" style="display:block;height:64px;width:auto;border:0">
  <div style="margin-top:18px"><span style="display:inline-block;padding:7px 16px;border-radius:999px;background:{AZUL_CLARO};border:1px solid {AZUL_BORDA};
   font:700 12px {FONTE};letter-spacing:.06em;color:{AZUL}">&#9679;&nbsp; AVISO IMPORTANTE</span></div>
  <div style="margin-top:22px;font:14px/1.6 {FONTE};color:{APOIO}">{ola}</div>
  <div class="titulo" style="margin-top:6px;font:700 40px/1.12 {FONTE};color:{TINTA};letter-spacing:-.02em">Sem expediente<br><span style="color:{AZUL}">no fim de ano</span></div>
  <div style="margin-top:14px;font:16px/1.6 {FONTE};color:{APOIO}">Nas festas de fim de ano, a OneWay IT não terá expediente em {r['extenso']}.</div>
</td></tr>

<tr><td class="pad" style="padding:22px 36px 0">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
    <td class="col caixa" width="46%" style="width:46%;vertical-align:top;border:1px solid {LINHA};border-radius:14px;padding:16px 18px">
      <div style="font:700 11.5px {FONTE};letter-spacing:.06em;color:{FRACA}">SEM EXPEDIENTE</div>
      <div style="margin-top:6px;font:700 19px {FONTE};color:{TINTA}">{r['sem']}</div></td>
    <td class="col seta" width="8%" align="center" style="width:8%;vertical-align:middle"><div style="width:36px;height:36px;line-height:36px;border-radius:50%;background:{TINTA};
      color:#ffffff;font:700 18px {FONTE};text-align:center">&rarr;</div></td>
    <td class="col caixa" width="46%" style="width:46%;vertical-align:top;border:2px solid {AZUL_BORDA};background:{AZUL_CLARO};border-radius:14px;padding:15px 18px">
      <div style="font:700 11.5px {FONTE};letter-spacing:.06em;color:{AZUL}">ATENDIMENTO NORMAL</div>
      <div style="margin-top:6px;font:700 19px {FONTE};color:{AZUL}">{r['normal_curto']}</div></td>
  </tr></table>
</td></tr>

<tr><td class="pad" style="padding:14px 36px 0">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{FUNDO};border-radius:14px"><tr>
    <td class="col" style="padding:14px 18px;font:16px {FONTE};color:{APOIO}">Dúvidas? Fale com a gente:</td>
    <td class="col" align="right" style="padding:10px 12px"><a href="{WHATS}" style="display:inline-block;background:#25D366;color:#ffffff;font:700 15px {FONTE};
      text-decoration:none;padding:11px 22px;border-radius:12px"><img src="{S.APP_URL}/static/wa-icone.png" alt="" width="22" height="22"
      style="display:inline-block;width:22px;height:22px;border:0;vertical-align:middle;margin-right:8px"><span style="vertical-align:middle">Falar no WhatsApp &nbsp;&rsaquo;</span></a></td>
  </tr></table>
</td></tr>

<tr><td class="pad" style="padding:22px 36px 0">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
    <td class="col caixa" width="47%" style="width:47%;vertical-align:top;border:1px solid {LINHA};border-radius:16px;padding:18px 20px">
      <table role="presentation" cellpadding="0" cellspacing="0"><tr>{_icone("&#128197;")}<td style="padding-left:10px;font:600 18px {FONTE};color:{TINTA}">Quando</td></tr></table>
      <div style="margin-top:12px">{quando}</div></td>
    <td class="col-esp" width="6%" style="width:6%">&nbsp;</td>
    <td class="col caixa" width="47%" style="width:47%;vertical-align:top;border:1px solid {LINHA};border-radius:16px;padding:18px 20px">
      <table role="presentation" cellpadding="0" cellspacing="0"><tr>{_icone("&#128172;")}<td style="padding-left:10px;font:600 18px {FONTE};color:{TINTA}">Em caso de urgência</td></tr></table>
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:8px">{urg}</table></td>
  </tr></table>
</td></tr>

<tr><td class="pad" style="padding:22px 36px 0;font:14px/1.6 {FONTE};color:{APOIO}">
  Nesses dias você pode continuar abrindo chamados pela <a href="https://atendimento.onewayit.com.br" style="color:{AZUL};font-weight:600;text-decoration:none">Central</a>,
  pelo WhatsApp com a Lia ou pelo e-mail <a href="mailto:sac@onewayit.com.br" style="color:{AZUL};font-weight:600;text-decoration:none">sac@onewayit.com.br</a>.
  <br><br><b style="color:{TINTA}">Boas festas e um feliz Ano Novo!</b>
</td></tr>

<tr><td style="padding:28px 0 0"></td></tr>
<tr><td class="pad" style="padding:18px 36px;border-top:1px solid {LINHA};font:13px/1.6 {FONTE};color:{FRACA}">
  <b style="color:{APOIO}">OneWay IT Tecnologia</b> &bull; Tecnologia que impulsiona seu negócio<br>
  <a href="mailto:sac@onewayit.com.br" style="color:{FRACA};text-decoration:none">sac@onewayit.com.br</a> &bull;
  <a href="{WHATS}" style="color:{FRACA};text-decoration:none">WhatsApp (31) 9653-5199</a> &bull;
  <a href="https://onewayit.com.br" style="color:{FRACA};text-decoration:none">onewayit.com.br</a>
</td></tr>
</table></td></tr></table></body></html>"""


def texto(ano: int, nome: str = "") -> str:
    r = resumo(ano)
    linhas = [f"Olá, {nome}! Tudo bem?" if nome else "Olá! Tudo bem?", "",
              "AVISO IMPORTANTE: sem expediente no fim de ano",
              f"Nas festas de fim de ano, a OneWay IT não terá expediente em {r['extenso']}.", "",
              f"Sem expediente: {r['sem']}", f"Atendimento normal: {r['normal_curto']}", "",
              "Quando:", f"- {_semana(r['natal'])}, {_dias(r['natal'])}", f"- {_semana(r['novo'])}, {_dias(r['novo'])}", "",
              "Em caso de urgência:", *(f"- {n}: {t}" for n, t in URGENCIA),
              "- Chamados abertos no feriado são tratados no retorno.", f"- Atendimento normal: {r['normal_longo']}.", "",
              f"Dúvidas? Fale com a gente no WhatsApp: {WHATS}", "", "Boas festas e um feliz Ano Novo!", "",
              "OneWay IT Tecnologia · sac@onewayit.com.br · WhatsApp (31) 9653-5199"]
    return "\n".join(linhas)
