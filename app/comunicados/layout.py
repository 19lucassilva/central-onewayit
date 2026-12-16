"""Layout único dos comunicados por e-mail (modelo "Sem expediente no fim de ano", 16/12/2026):
logo OneWay IT, etiqueta AVISO IMPORTANTE, título em duas linhas (preto + azul), texto, faixa "antes → depois",
botão do WhatsApp com o ícone oficial, cartões "Quando" e "Em caso de urgência" e rodapé.
Tudo em tabelas e estilos inline (Outlook/Gmail); no celular os cartões ficam um embaixo do outro."""
from html import escape

import services as S

WHATS = "https://wa.me/553196535199"
URGENCIA = [("Lucas", "(31) 97189-6302"), ("Élcio", "(31) 99753-8373")]
AZUL, AZUL_CLARO, AZUL_BORDA, TINTA, APOIO, FRACA, LINHA, FUNDO = ("#0076CE", "#EEF5FC", "#B9D6F2", "#12212C", "#4A5B68",
                                                                    "#6B7C89", "#E3E6EA", "#F5F7FA")
LARANJA, LARANJA_CLARO, LARANJA_BORDA, LARANJA_TEXTO = "#E85A24", "#FDF1EA", "#F6C9AE", "#C9471A"   # etiqueta de aviso
FONTE = "Poppins,'Segoe UI',Helvetica,Arial,sans-serif"


def _img(nome: str, px: int, alt: str = "") -> str:
    """Ícone em PNG (o Outlook ignora border-radius/altura de <div>, então círculos e quadrados viram imagem)."""
    return (f"<img src='{S.APP_URL}/static/{nome}?v=1' width='{px}' height='{px}' alt='{alt}' "
            f"style='display:block;width:{px}px;height:{px}px;border:0;outline:none'>")


def _icone(arquivo: str) -> str:
    return f"<td width='40' style='width:40px;vertical-align:middle'>{_img(arquivo, 40)}</td>"


def botao_cheio(texto: str, link: str, cor: str, icone: str = "") -> str:
    """Botão "à prova de Outlook": tabela com bgcolor na célula, link no texto e ícone em célula própria."""
    ic = (f"<td style='padding:0 8px 0 0;vertical-align:middle'><a href='{link}' style='text-decoration:none'>{_img(icone, 22)}</a></td>"
          if icone else "")
    return (f"<table role='presentation' cellpadding='0' cellspacing='0' style='border-collapse:separate'><tr>"
            f"<td bgcolor='{cor}' style='background:{cor};border-radius:12px;padding:11px 20px;mso-padding-alt:11px 20px'>"
            f"<table role='presentation' cellpadding='0' cellspacing='0'><tr>{ic}"
            f"<td style='vertical-align:middle'><a href='{link}' style='color:#ffffff;font:700 15px {FONTE};text-decoration:none;white-space:nowrap'>"
            f"{escape(texto)}&nbsp;&nbsp;&rsaquo;</a></td></tr></table></td></tr></table>")


def _cartao(emoji: str, titulo: str, miolo: str) -> str:
    return (f"<table role='presentation' cellpadding='0' cellspacing='0'><tr>{_icone(emoji)}"
            f"<td style='padding-left:10px;font:600 18px {FONTE};color:{TINTA}'>{titulo}</td></tr></table>"
            f"<div style='margin-top:12px'>{miolo}</div>")


def linha_quando(rotulo: str, destaque: str) -> str:
    """"Quinta e sexta, <azul>24 e 25/12</azul>"."""
    return f"<div style='font:700 15px/1.6 {FONTE};color:{TINTA}'>{rotulo}, <span style='color:{AZUL}'>{destaque}</span></div>"


def b(txt: str) -> str:
    return f"<b style='color:{TINTA}'>{txt}</b>"


def lista_urgencia(extras: list[str]) -> str:
    itens = [f"{escape(n)}: {b(t)}" for n, t in URGENCIA] + extras
    return "<table role='presentation' width='100%' cellpadding='0' cellspacing='0'>" + "".join(
        f"<tr><td width='34' style='width:34px;padding:7px 0;vertical-align:top'>{_img(f'com-num-{i}.png', 24, str(i))}</td>"
        f"<td style='padding:7px 0;font:14px/1.5 {FONTE};color:{APOIO}'>{txt}</td></tr>" for i, txt in enumerate(itens, start=1)) + "</table>"


def pagina(*, nome: str, titulo1: str, titulo2: str, texto: str, etiqueta: str = "AVISO IMPORTANTE",
           antes: tuple[str, str] | None = None, depois: tuple[str, str] | None = None,
           quando: str = "", urgencia: str = "", fecho: str = "", botao: tuple[str, str] | None = None) -> str:
    """Monta o e-mail. texto/quando/urgencia/fecho já em HTML. antes/depois = (rótulo, valor) da faixa com a seta."""
    ola = f"Olá, {escape(nome)}! Tudo bem?" if nome else "Olá! Tudo bem?"
    faixa = ""
    if antes and depois:
        faixa = f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:26px"><tr>
    <td class="col caixa" width="46%" style="width:46%;vertical-align:top;border:1px solid {LINHA};border-radius:14px;padding:16px 18px">
      <div style="font:700 11.5px {FONTE};letter-spacing:.06em;color:{FRACA}">{escape(antes[0]).upper()}</div>
      <div style="margin-top:6px;font:700 19px {FONTE};color:{TINTA}">{antes[1]}</div></td>
    <td class="col seta" width="8%" align="center" style="width:8%;vertical-align:middle">{_img("com-seta.png", 36, "→").replace("display:block", "display:inline-block")}</td>
    <td class="col caixa" width="46%" style="width:46%;vertical-align:top;border:2px solid {AZUL_BORDA};background:{AZUL_CLARO};border-radius:14px;padding:15px 18px">
      <div style="font:700 11.5px {FONTE};letter-spacing:.06em;color:{AZUL}">{escape(depois[0]).upper()}</div>
      <div style="margin-top:6px;font:700 19px {FONTE};color:{AZUL}">{depois[1]}</div></td>
  </tr></table>"""
    acao = ""
    if botao:
        acao = botao_cheio(botao[0], botao[1], AZUL)
    def card(arquivo, titulo, miolo, topo):
        return (f"""<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:{topo}px"><tr>"""
                f"""<td class="caixa" style="vertical-align:top;border:1px solid {LINHA};border-radius:16px;padding:22px 24px">{_cartao(arquivo, titulo, miolo)}</td></tr></table>""")
    direita = (card("com-calendario.png", "Quando", quando, 0) if quando else "") + \
              (card("com-conversa.png", "Em caso de urgência", urgencia, 18 if quando else 0) if urgencia else "")
    tam = 46 if max(len(titulo1), len(titulo2)) <= 22 else 38
    esquerda = f"""
  <img src="{S.APP_URL}/static/ow-logo.png?v=2" alt="OneWay IT Tecnologia" width="172" height="120" style="display:block;width:172px;height:120px;border:0">
  <table role="presentation" cellpadding="0" cellspacing="0" style="margin-top:20px;border-collapse:separate"><tr>
    <td bgcolor="{LARANJA_CLARO}" style="background:{LARANJA_CLARO};border:1px solid {LARANJA_BORDA};border-radius:999px;padding:8px 18px;
      font:700 13px {FONTE};letter-spacing:.06em;color:{LARANJA_TEXTO}"><span style="color:{LARANJA}">&#9679;</span>&nbsp; {escape(etiqueta).upper()}</td></tr></table>
  <div style="margin-top:24px;font:15px/1.6 {FONTE};color:{APOIO}">{ola}</div>
  <div class="titulo" style="margin-top:6px;font:700 {tam}px/1.1 {FONTE};color:{TINTA};letter-spacing:-.02em">{escape(titulo1)}<br><span style="color:{AZUL}">{escape(titulo2)}</span></div>
  <div style="margin-top:16px;font:17px/1.6 {FONTE};color:{APOIO}">{texto}</div>
  {f'<div style="margin-top:18px">{acao}</div>' if acao else ''}
  {faixa}
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:16px;background:{FUNDO};border-radius:14px"><tr>
    <td class="col" style="padding:14px 18px;font:16px {FONTE};color:{APOIO}">Dúvidas? Fale com a gente:</td>
    <td class="col" align="right" style="padding:10px 12px"><table role="presentation" cellpadding="0" cellspacing="0" align="right"><tr><td>{botao_cheio("Falar no WhatsApp", WHATS, "#25D366", "wa-icone.png")}</td></tr></table></td>
  </tr></table>"""
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light"><title>{escape(titulo1)} {escape(titulo2)}</title>
<link href="https://fonts.googleapis.com/css2?family=Poppins:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
@media (max-width:760px){{ .col{{display:block!important;width:100%!important}} .pad{{padding-left:22px!important;padding-right:22px!important}}
 .lado{{padding:0 22px 10px!important}} .titulo{{font-size:32px!important}} .seta{{display:none!important}} .caixa{{margin-bottom:10px}} }}
</style></head>
<body style="margin:0;padding:0;background:{FUNDO}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{FUNDO}"><tr><td align="center" style="padding:28px 12px">
<!-- formato do modelo (2240 × 1386): cartão largo em duas colunas -->
<table role="presentation" width="1120" cellpadding="0" cellspacing="0" style="width:100%;max-width:1120px;background:#ffffff;border:1px solid {LINHA};border-radius:22px;overflow:hidden">
<tr>
  <td class="col pad" width="640" style="width:640px;vertical-align:top;padding:48px 32px 36px 56px">{esquerda}
  </td>
  <td class="col lado" width="480" style="width:480px;vertical-align:top;padding:48px 56px 36px 8px">{direita}</td>
</tr>
{f'<tr><td class="pad" colspan="2" style="padding:4px 56px 0;font:15px/1.6 {FONTE};color:{APOIO}">{fecho}</td></tr>' if fecho else ''}
<tr><td colspan="2" style="padding:30px 0 0"></td></tr>
<tr><td class="pad" colspan="2" style="padding:20px 56px;border-top:1px solid {LINHA};font:14px/1.6 {FONTE};color:{FRACA}">
  <b style="color:{APOIO}">OneWay IT Tecnologia</b> &bull; Tecnologia que impulsiona seu negócio &nbsp;&middot;&nbsp;
  <a href="mailto:sac@onewayit.com.br" style="color:{FRACA};text-decoration:none">sac@onewayit.com.br</a> &bull;
  <a href="{WHATS}" style="color:{FRACA};text-decoration:none">WhatsApp (31) 9653-5199</a> &bull;
  <a href="https://onewayit.com.br" style="color:{FRACA};text-decoration:none">onewayit.com.br</a>
</td></tr>
</table></td></tr></table></body></html>"""


CANAIS = (f"Nesses dias você pode continuar abrindo chamados pela <a href=\"https://atendimento.onewayit.com.br\" style=\"color:{AZUL};font-weight:600;"
          f"text-decoration:none\">Central</a>, pelo WhatsApp com a Lia ou pelo e-mail <a href=\"mailto:sac@onewayit.com.br\" style=\"color:{AZUL};"
          "font-weight:600;text-decoration:none\">sac@onewayit.com.br</a>.")
