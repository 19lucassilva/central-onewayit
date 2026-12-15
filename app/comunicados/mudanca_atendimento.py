"""Comunicado aos clientes: suporte.onewayit.com.br (GLPI) -> atendimento.onewayit.com.br (Central)."""
from html import escape

import services as S

ASSUNTO = "Nosso atendimento mudou: conheça a nova Central da OneWay IT"
WHATS = "https://wa.me/553196535199"


def html(nome: str) -> str:
    intro = ((f"Olá, {escape(nome)}! Tudo bem?" if nome else "Olá! Tudo bem?") + "<br><br>"
             "Para deixar seu atendimento mais rápido e organizado, a OneWay IT passou a usar uma <b>nova Central de Atendimento</b>. "
             "A partir de agora, seus chamados são abertos e acompanhados em <b>atendimento.onewayit.com.br</b>.<br><br>"
             "O endereço antigo, <b>suporte.onewayit.com.br</b>, deixa de receber chamados e passa a levar você automaticamente para a Central nova. "
             "Seu histórico continua guardado.")
    linhas = [("Novo endereço", "<a href='https://atendimento.onewayit.com.br' style='color:#0076CE'>atendimento.onewayit.com.br</a>"),
              ("Login e senha", "Os mesmos que você já usava"),
              ("WhatsApp", f"<a href='{WHATS}' style='color:#0076CE'>(31) 9653-5199</a>: fale com a Lia, nossa assistente, e abra chamados por lá"),
              ("E-mail", "<a href='mailto:sac@onewayit.com.br' style='color:#0076CE'>sac@onewayit.com.br</a>: o e-mail também vira chamado")]
    corpo = S.modelo_email("Nosso atendimento mudou de endereço", intro, rotulo="Comunicado",
                           botao=("Acessar a nova Central", "https://atendimento.onewayit.com.br"),
                           nota="Esqueceu a senha? Na tela de entrada, clique em <b>Esqueci minha senha</b> e enviamos uma nova para o seu e-mail.",
                           aviso_whatsapp=False)
    tabela = "".join(f"<tr><td style='padding:8px 0;width:130px;vertical-align:top;font:600 13px Arial,sans-serif;color:#6B6B6B;border-bottom:1px solid #E3E6EA'>{k}</td>"
                     f"<td style='padding:8px 0;font:13px/1.5 Arial,sans-serif;color:#2B2B2B;border-bottom:1px solid #E3E6EA'>{v}</td></tr>" for k, v in linhas)
    bloco = f"<tr><td style='padding:16px 32px 4px'><table role='presentation' width='100%' cellpadding='0' cellspacing='0'>{tabela}</table></td></tr>"
    marca = "<tr><td style=\"padding:20px 32px 6px\"><a href=\"https://atendimento.onewayit.com.br\""
    return corpo.replace(marca, bloco + marca, 1)


def texto(nome: str) -> str:
    return ((f"Olá, {nome}! " if nome else "Olá! ") + "A OneWay IT tem uma nova Central de Atendimento: https://atendimento.onewayit.com.br\n"
            "Login e senha: os mesmos que você já usava. O endereço antigo suporte.onewayit.com.br agora leva para a Central nova.\n"
            "WhatsApp (31) 9653-5199 (Lia) · sac@onewayit.com.br")
