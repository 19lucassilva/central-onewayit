"""Auditoria › Acessos e alterações: middleware que grava toda gravação (POST/PUT/PATCH/DELETE) e as exportações,
com quem fez, onde, o resultado e os campos enviados (senhas, segredos e chaves mascarados).
Logins, saídas e redefinição de senha são gravados nas próprias rotas (main.py), porque lá se sabe se deu certo."""
import json
import re
from http.cookies import SimpleCookie
from urllib.parse import parse_qsl

import anyio

import services as S

METODOS = {"POST", "PUT", "PATCH", "DELETE"}
# rotas que não entram: o login (gravado na rota), o agente de inventário (máquina, não pessoa) e o que é só leitura
IGNORAR = re.compile(r"^/(entrar|esqueci|senha/|inventario/agente/|static/|saude|webhook/whatsapp)")
# GETs que contam como acesso: exportações e downloads
EXPORTA = re.compile(r"(\.csv$|/remoto/instalador\.cmd$|/remoto/msi$|/admin/email/oauth/retorno$)")
SENSIVEL = re.compile(r"senha|password|secret|segredo|token|api_key|refresh|^chave$", re.I)
LIMITE_CORPO = 64 * 1024

SEGMENTOS = {
    "chamados": "Chamados", "admin": "Administração", "conta": "Minhas configurações", "recorrencias": "Recorrências",
    "inventario": "Inventário", "fechamento": "Fechamento de horas", "licencas": "Licenças", "buscas": "Regras de busca",
    "topo": "Topo", "lixeira": "Lixeira", "tv": "Painel da TV", "remoto": "Acesso remoto", "formularios": "Formulários",
    "relatorio": "Relatório", "relatorios": "Relatório",
    # administração
    "tecnicos": "Técnicos", "usuarios": "Usuários", "grupos": "Grupos", "empresas": "Entidades", "regras": "Regras",
    "perfis": "Perfis", "categorias": "Categorias ITIL", "atividades": "Tipos de atividade", "modelos": "Modelos de tarefa", "solucoes": "Tipos de solução",
    "status": "Status", "sla": "SLAs", "email": "Notificações", "email-teste": "Notificações › e-mail de teste",
    "automaticas": "Ações automáticas", "locais": "Locais", "matriz": "matriz de permissões", "entrada": "caixa do SAC",
    "envio": "envio", "layout": "layout", "oauth": "conexão Microsoft", "auditoria": "auditoria",
    # ações
    "novo": "criou", "nova": "criou", "excluir": "apagou", "apagar": "apagou de vez", "alternar": "ativou/desativou",
    "massa": "ação em massa", "restaurar": "restaurou", "padrao": "restaurou o padrão", "executar": "executou",
    "editar": "editou", "concluir": "concluiu", "remover": "removeu", "salvar": "salvou", "alertar": "enviou alerta",
    "tarefa": "tarefa", "acompanhamento": "acompanhamento", "documento": "documento", "solucao": "solução",
    "aprovar": "aprovou a solução", "recusar": "recusou a solução", "classificar": "classificação", "local": "local",
    "grupo": "grupo", "atribuir": "atribuição", "assumir": "assumiu", "participante": "participante", "checklist": "checklist",
    "entidade": "trocou a empresa ativa", "perfil": "trocou o perfil", "idioma": "idioma", "pref": "preferência",
    "principal": "dados principais", "foto": "foto", "personalizacao": "personalização", "painel": "painel", "pessoal": "visão pessoal",
    "confirmar": "confirmou", "reabrir": "reabriu", "teste": "teste", "config": "configuração", "sincronizar": "sincronizou",
    "token": "novo token", "rapido": "cadastro rápido", "tipo": "tipo", "automatico": "automático", "desconectar": "desconectou",
    "ler": "leu agora", "conferir": "conferiu entregas", "iniciar": "iniciou", "retorno": "conectou", "testar": "testou",
    "api": "API", "acompanhamentos": "acompanhamento", "tarefas": "tarefa", "situacao": "situação", "chaves": "chaves", "revogar": "revogou",
    "instalador.cmd": "baixou o instalador", "msi": "baixou o MSI", "chave": "chave",
}


def descrever(caminho: str) -> str:
    """'/chamados/46373/tarefa' → 'Chamados › #46373 › tarefa'."""
    partes = []
    for seg in [p for p in caminho.strip("/").split("/") if p and p != "v1"]:
        if seg.isdigit():
            partes.append(f"#{seg}")
        elif seg.endswith(".csv"):
            partes.append("exportou CSV")
        else:
            partes.append(SEGMENTOS.get(seg, seg))
    return " › ".join(partes) or "/"


def _campos(corpo: bytes, ctype: str):
    if "multipart/form-data" in ctype:
        return {"(envio)": "com arquivo"}
    if "json" in ctype and corpo:
        try:
            dados = json.loads(corpo.decode("utf-8", "replace"))
        except ValueError:
            return {"(corpo)": corpo[:300].decode("utf-8", "replace")}
        if not isinstance(dados, dict):
            return {"(corpo)": str(dados)[:300]}
        def texto(v):   # a tela da auditoria espera texto (ou lista de textos), como nos formulários
            v = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            return v[:300] + "…" if len(v) > 300 else v
        return {k: "••••" if SENSIVEL.search(k) and v else [texto(x) for x in v] if isinstance(v, list) else texto(v)
                for k, v in dados.items()} or None
    if "application/x-www-form-urlencoded" not in ctype or not corpo:
        return None
    campos = {}
    for k, v in parse_qsl(corpo.decode("utf-8", "replace"), keep_blank_values=True):
        v = "••••" if SENSIVEL.search(k) and v else (v[:300] + "…" if len(v) > 300 else v)
        if k in campos:
            campos[k] = (campos[k] if isinstance(campos[k], list) else [campos[k]]) + [v]
        else:
            campos[k] = v
    return campos or None


class AuditoriaMiddleware:
    """ASGI puro: lê o corpo do formulário enquanto ele passa para a rota (sem consumir) e grava depois da resposta."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        metodo, caminho = scope["method"], scope["path"]
        grava = (metodo in METODOS or (metodo == "GET" and EXPORTA.search(caminho))) and not IGNORAR.match(caminho)
        if not grava:
            return await self.app(scope, receive, send)
        hdr = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        ctype = hdr.get("content-type", "")
        corpo, resp = bytearray(), {}

        async def receber():
            msg = await receive()
            if msg["type"] == "http.request" and ("urlencoded" in ctype or "json" in ctype) and len(corpo) < LIMITE_CORPO:
                corpo.extend(msg.get("body", b"")[:LIMITE_CORPO - len(corpo)])
            return msg

        async def enviar(msg):
            if msg["type"] == "http.response.start":
                resp["status"] = msg["status"]
            await send(msg)

        try:
            await self.app(scope, receber, enviar)
        finally:
            ck = SimpleCookie()
            try: ck.load(hdr.get("cookie", ""))
            except Exception: pass
            uid = S.uid_do_token(ck["sessao"].value) if "sessao" in ck else None
            estado = scope.get("state") or {}
            via_api = estado.get("api_chave")   # API REST: quem gravou é a conta da chave (api_externa.autenticar)
            if via_api and not uid:
                uid = estado.get("api_uid")
            ip = (hdr.get("x-forwarded-for", "").split(",")[0].strip() or (scope.get("client") or ("",))[0])
            tipo, acao = ("acesso", "exportou") if metodo == "GET" else ("alteracao", "gravou")
            st = resp.get("status", 500)
            if st >= 400:
                acao = "tentou (negado)" if st in (401, 403) else "tentou (erro)"
            elif not uid and metodo != "GET" and not caminho.startswith("/tv/"):
                acao, st = "tentou (sem login)", 401   # o sistema mandou para a tela de entrada, nada foi gravado
            if via_api and st < 400:
                acao = "gravou pela API" if metodo != "GET" else acao
            elif caminho.startswith("/api/") and st == 401:
                acao = "tentou (chave inválida)"
            dados = dict(tipo=tipo, acao=acao, descricao=descrever(caminho) + (f" · chave {via_api}" if via_api else ""), usuario_id=uid, caminho=caminho, metodo=metodo,
                         resultado=st, ip=ip, detalhe=_campos(bytes(corpo), ctype))
            try:
                await anyio.to_thread.run_sync(lambda: S.auditar(**dados))
            except Exception:
                pass
