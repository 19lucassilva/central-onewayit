import enum
import os
import re
from datetime import date, datetime

from sqlalchemy import (Boolean, Column, Date, DateTime, Enum, Float, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine)
from sqlalchemy.orm import DeclarativeBase, relationship, sessionmaker

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./central.db")
engine = create_engine(DATABASE_URL, pool_pre_ping=True,
                       connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


# ---------------- perfis ----------------
class Perfil(str, enum.Enum):
    gestor = "gestor"            # OneWay IT: tudo, inclusive cadastros
    coordenador = "coordenador"  # OneWay IT: fila, atribuição, visão geral, licenças, inventário
    tecnico = "tecnico"          # OneWay IT: atende chamados
    cliente = "cliente"          # cliente: portal (ve_empresa = vê os chamados da empresa toda)


PERFIL_LABEL = {"gestor": "Gestor", "coordenador": "Analista", "tecnico": "Assistente", "cliente": "Cliente"}   # perfis renomeados em 27/10/2026

# permissões que os perfis de acesso combinam (um usuário pode ter vários perfis; vale a soma)
PERMISSOES = {
    "chamado_proprio": "Abrir e acompanhar os próprios chamados",
    "chamado_empresa": "Ver os chamados da própria empresa",
    "chamado_todos": "Ver todos os clientes e a fila (equipe)",
    "atender": "Lançar acompanhamentos, tarefas e soluções",
    "atribuir": "Atribuir chamados a outros técnicos",
    "reabrir": "Reabrir chamados fechados",
    "visao_todos": "Visão geral de todos os técnicos",
    "inventario": "Inventário e acesso remoto",
    "licencas": "Cadastrar e editar licenças",
    "ocs": "Sincronizar o OCS",
    "admin": "Administração e configuração",
    "relatorio": "Relatório (leitor): técnico vê as próprias horas, cliente vê só a própria empresa",
}
# Direitos por módulo, no estilo dos perfis do GLPI: cada módulo tem as ações que fazem sentido para ele.
# No perfil ficam como "modulo.acao" (ex.: "sla.ler"). Quem tem "admin" (Gestor) tem todos.
ACOES = {"ler": "Ler", "criar": "Criar", "atualizar": "Atualizar", "excluir": "Excluir"}
LCAE = ("ler", "criar", "atualizar", "excluir")
MODULOS = {   # chave: (seção do menu, nome, ações) — um por item de menu, para o gestor ajustar cada perfil
    "painel_inicio": ("Assistência", "Painel", ("ler",)),
    "visao": ("Assistência", "Visão geral", ("ler",)),
    "meus": ("Assistência", "Meus chamados", ("ler",)),
    "fila": ("Assistência", "Fila", ("ler",)),
    "lixeira": ("Assistência", "Lixeira de chamados", ("ler", "atualizar", "excluir")),   # atualizar = restaurar · excluir = apagar de vez
    "conversas": ("Assistência", "Conversas do WhatsApp", ("ler", "atualizar", "excluir")),   # atualizar = responder/assumir · excluir = apagar conversa
    "recorrencias": ("Assistência", "Recorrências", LCAE),
    "comunicados": ("Assistência", "Comunicados aos clientes", LCAE),   # atualizar = aprovar/cancelar o envio
    "fechamento": ("Assistência", "Fechamento de horas", ("ler", "atualizar")),
    "painel_tv": ("Dashboards", "Painel da TV", ("ler",)),
    "escala_almoco": ("Dashboards", "Escala de almoço", ("ler", "atualizar")),
    "pelinha": ("Dashboards", "Planilha da Pelinha", ("ler", "atualizar")),
    "licencas": ("Gestão de serviços", "Licenças", LCAE),
    "tecnicos": ("Administração", "Técnicos", LCAE),
    "usuarios": ("Administração", "Usuários", LCAE),
    "grupos": ("Administração", "Grupos", LCAE),
    "entidades": ("Administração", "Entidades", LCAE),
    "buscas": ("Configuração", "Regras de busca", LCAE),   # cada um nas próprias; o gestor em todas
    "formularios": ("Configuração", "Formulários", LCAE),
    "regras": ("Configuração", "Regras", LCAE),
    "perfis": ("Configuração", "Perfis", LCAE),
    "categorias": ("Configuração", "Categorias ITIL", LCAE),
    "atividades": ("Configuração", "Tipos de atividade", LCAE),
    "modelos": ("Configuração", "Modelos de tarefa", LCAE),
    "modelos_solucao": ("Configuração", "Modelos de solução", LCAE),
    "solucoes": ("Configuração", "Tipos de solução", LCAE),
    "status": ("Configuração", "Status", ("ler", "atualizar")),
    "sla": ("Configuração", "SLAs", ("ler", "atualizar")),
    "notificacoes": ("Configuração", "Notificações", ("ler", "atualizar")),
    "automaticas": ("Configuração", "Ações automáticas", ("ler", "atualizar")),
    "auditoria": ("Auditoria", "Acessos, alterações e envios", ("ler",)),
}
DIREITOS = {f"{m}.{a}" for m, (_, _, acoes) in MODULOS.items() for a in acoes}


def direitos(*itens) -> list[str]:
    """direitos("sla:l", "usuarios:lca") → ["sla.ler", "usuarios.ler", "usuarios.criar", "usuarios.atualizar"]."""
    letra = {"l": "ler", "c": "criar", "a": "atualizar", "e": "excluir"}
    return [f"{m}.{letra[x]}" for item in itens for m, ls in [item.split(":")] for x in ls if f"{m}.{letra[x]}" in DIREITOS]


PERFIS_PADRAO = {
    "Gestor": list(PERMISSOES),
    "Analista": ["chamado_proprio", "chamado_todos", "atender", "atribuir", "visao_todos", "inventario", "licencas", "ocs", "relatorio"]
                   + direitos("painel_inicio:l", "visao:l", "meus:l", "fila:l", "lixeira:la", "buscas:lcae", "conversas:la",
                              "recorrencias:lcae", "fechamento:la", "painel_tv:l", "escala_almoco:la", "pelinha:la", "licencas:lcae",
                              "tecnicos:l", "usuarios:lca", "grupos:l", "entidades:l", "sla:l", "status:l", "categorias:l"),
    "Assistente": ["chamado_proprio", "chamado_todos", "atender", "inventario", "relatorio"]
               + direitos("painel_inicio:l", "visao:l", "meus:l", "fila:l", "lixeira:la", "buscas:lcae", "conversas:la",
                          "fechamento:la", "painel_tv:l", "licencas:l", "usuarios:lca", "entidades:l", "categorias:l", "status:l", "sla:l"),
    "Cliente": ["chamado_proprio"],
    "Cliente responsável": ["chamado_proprio", "chamado_empresa", "relatorio"],
    "Dashboards": direitos("painel_tv:l", "escala_almoco:la", "pelinha:la"),   # só as telas da seção Dashboards (TV do monitoramento), editando escala e pelinha
}
DOMINIOS_EQUIPE = ("onewayit.com.br",)

# Minhas configurações › Visão pessoal: blocos que o técnico pode ligar e ordenar
BLOCOS_PESSOAL = {
    "horas": "Minhas horas (hoje, semana e mês)",
    "atendendo": "Chamados que estou atendendo",
    "sla": "SLA vencido ou vencendo nas próximas 24 h",
    "tarefas": "Minhas tarefas a fazer",
    "pendentes": "Pendentes (aguardando o cliente)",
    "aprovacao": "Solucionados aguardando aprovação do cliente",
    "grupos": "Fila dos meus grupos sem técnico",
    "observador": "Chamados em que sou observador",
    "licencas": "Licenças vencendo em 30 dias",
}
PREFS_PADRAO = {"estilo": "vidro", "tema": "", "idioma": "pt", "menu": "aberto", "posicao": "vertical", "busca_padrao": 0, "pp": 50, "inicio": "auto", "entidade": 0, "perfil": 0,
                "blocos": ["horas", "atendendo", "sla", "tarefas", "pendentes", "aprovacao", "grupos"]}


# ---------------- chamados ----------------
class Status(str, enum.Enum):
    novo = "novo"
    em_atendimento = "em_atendimento"           # "Em atendimento (atribuído)" no GLPI
    planejado = "planejado"                     # "Em atendimento (planejado)": tem tarefa agendada (a fazer)
    aguardando_cliente = "aguardando_cliente"   # "Pendente" no GLPI
    resolvido = "resolvido"                     # "Solucionado": aguarda aprovação do cliente
    fechado = "fechado"


STATUS_LABEL = {
    "novo": "Novo", "em_atendimento": "Em atendimento (atribuído)", "planejado": "Em atendimento (planejado)",
    "aguardando_cliente": "Pendente", "resolvido": "Solucionado", "fechado": "Fechado",
}
# os 6 status do GLPI (código do GLPI, cor, para que serve). Nome, cor e descrição são editáveis em Configuração › Status;
# os rótulos acima são atualizados no lugar (services.aplicar_status) para valerem em toda a Central.
STATUS_GLPI = {"novo": 1, "em_atendimento": 2, "planejado": 3, "aguardando_cliente": 4, "resolvido": 5, "fechado": 6}
STATUS_PADRAO = {
    "novo": {"cor": "#0076ce", "descricao": "Chamado aberto, ainda sem técnico."},
    "em_atendimento": {"cor": "#2f6fb5", "descricao": "Técnico atribuído trabalhando no chamado."},
    "planejado": {"cor": "#6d5bd0", "descricao": "Há tarefa agendada (a fazer) para uma data futura."},
    "aguardando_cliente": {"cor": "#b07d10", "descricao": "Aguardando retorno do cliente ou de terceiros."},
    "resolvido": {"cor": "#1f8f57", "descricao": "Solução registrada, aguardando aprovação do cliente."},
    "fechado": {"cor": "#4a5b68", "descricao": "Atendimento encerrado."},
}
STATUS_OPCIONAIS = ("planejado",)          # os demais são do fluxo e não podem ser desativados
NIVEIS = ["baixa", "media", "alta", "critica"]
PRIORIDADES = NIVEIS
PRIORIDADE_LABEL = {"baixa": "Baixa", "media": "Média", "alta": "Alta", "critica": "Crítica"}
URGENCIA_CLIENTE = {"baixa": "Posso esperar", "media": "Atrapalha meu trabalho", "alta": "Parou o meu trabalho",
                    "critica": "Parou a empresa ou um setor"}
IMPACTO_LABEL = {"baixa": "Uma pessoa", "media": "Algumas pessoas", "alta": "Um setor", "critica": "Empresa toda"}

# Matriz ITIL urgência × impacto → prioridade (mesma lógica do GLPI)
MATRIZ_PRIORIDADE = {
    "baixa":   {"baixa": "baixa", "media": "baixa", "alta": "media", "critica": "alta"},
    "media":   {"baixa": "media", "media": "media", "alta": "alta", "critica": "alta"},
    "alta":    {"baixa": "media", "media": "alta", "alta": "alta", "critica": "critica"},
    "critica": {"baixa": "alta", "media": "alta", "alta": "critica", "critica": "critica"},
}
# SLA padrão por prioridade, em minutos corridos: (primeira resposta, solução)
SLA_PRIORIDADE = {"critica": (60, 240), "alta": (120, 480), "media": (240, 1440), "baixa": (480, 4320)}

TIPO_LABEL = {"incidente": "Incidente", "requisicao": "Requisição", "projeto": "Projeto"}   # projeto: sem SLA
ORIGENS_CANAIS = {"email": "E-mail", "portal": "Plataforma", "whatsapp": "WhatsApp", "telefone": "Telefone", "formulario": "Formulário"}
ORIGENS = {**ORIGENS_CANAIS, "presencial": "Presencial", "monitoramento": "Monitoramento", "recorrencia": "Recorrência", "api": "API"}
MODOS_GRUPO = {"fila": "Fila do grupo (o primeiro técnico que assumir)", "rodizio": "Rodízio entre os membros"}
# Motivos de encerramento — no GLPI eram categorias ("Duplicidade", "Erro Operacional"); aqui são o tipo da solução
SOLUCAO_TIPOS = {"resolvido": "Resolvido", "contorno": "Resolvido com solução de contorno", "orientacao": "Orientação ao usuário",
                 "erro_operacional": "Erro operacional do usuário", "duplicado": "Duplicado de outro chamado",
                 "cancelado": "Cancelado a pedido do cliente", "sem_retorno": "Encerrado sem retorno do cliente",
                 "terceiro": "Encaminhado a fornecedor / terceiro"}
SOLUCAO_PADRAO = dict(SOLUCAO_TIPOS)   # semente da tabela tipo_solucao; SOLUCAO_TIPOS passa a refletir a tabela (services.aplicar_solucoes)
SOLUCAO_ATIVOS = [(k, v, "") for k, v in SOLUCAO_TIPOS.items()]   # (chave, nome, texto padrão) dos ativos, na ordem — selects
SOLUCAO_FIXOS = {"resolvido": "padrão quando nada é escolhido", "cancelado": "conta como Cancelados no painel"}


class Empresa(Base):
    __tablename__ = "empresa"
    id = Column(Integer, primary_key=True)
    nome = Column(String(120), nullable=False)
    cnpj = Column(String(20))
    dominios = Column(String(300), default="")      # separados por vírgula; vincula remetentes novos
    tag_inventario = Column(String(200))             # TAGs do OCS / GLPI Agent, separadas por vírgula (ex.: NMBM)
    token_agente = Column(String(64), unique=True)   # URL própria do GLPI Agent desta empresa
    ativo = Column(Boolean, default=True)
    # ficha do cliente (Entidades › cliente): contato e endereço; o CEP preenche o resto pelo ViaCEP
    telefone = Column(String(30))
    site = Column(String(200))
    email_contato = Column(String(160))
    cep = Column(String(9))
    logradouro = Column(String(200))
    numero = Column(String(20))
    complemento = Column(String(100))
    bairro = Column(String(100))
    cidade = Column(String(100))
    uf = Column(String(2))
    observacoes = Column(Text)
    expediente_inicio = Column(String(5))            # "07:30": atendimento começa nesse horário para este cliente (vazio = padrão)
    expediente_fim = Column(String(5))               # vazio = fim do expediente padrão
    usuarios = relationship("Usuario", back_populates="empresa")
    locais = relationship("Local", back_populates="empresa", order_by="Local.nome")

    @property
    def endereco(self):
        """Endereço numa linha: "Rua X, 120 - sala 3, Centro, Belo Horizonte/MG, CEP 30110-000"."""
        rua = ", ".join(x for x in (self.logradouro, self.numero) if x) + (f" - {self.complemento}" if self.complemento else "")
        cid = "/".join(x for x in (self.cidade, self.uf) if x)
        return ", ".join(x for x in (rua, self.bairro, cid, f"CEP {self.cep}" if self.cep else "") if x)

    @property
    def tags(self):
        return [t.strip().upper() for t in (self.tag_inventario or "").split(",") if t.strip()]


class Local(Base):
    __tablename__ = "local"
    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresa.id"), nullable=False)
    nome = Column(String(120), nullable=False)       # Sede · 3º andar · Financeiro
    endereco = Column(String(250))
    ativo = Column(Boolean, default=True)
    empresa = relationship("Empresa", back_populates="locais")


def nome_pessoa(nome: str) -> str:
    """"Fulano de Tal | OneWay IT" (ou "Fulano de Tal - OneWay") → "Fulano de Tal"."""
    return re.split(r"\s*\|\s*|\s+-(?:\s+|$)|^-\s*", (nome or "").strip())[0].strip()


def nome_exibicao(nome: str, empresa=None) -> str:
    """Padrão de exibição: "Nome Sobrenome | Empresa" (primeiro nome + último sobrenome)."""
    n = nome_pessoa(nome)
    if " " not in n and re.search(r"[._]", n):            # veio do login/e-mail: "joao.silva" → "Joao Silva"
        n = re.sub(r"[._]+", " ", n).title()
    p = n.split()
    base = f"{p[0]} {p[-1]}" if len(p) > 1 else "".join(p)
    return (f"{base} | {empresa.nome}" if base and empresa else base)[:120]


class Usuario(Base):
    __tablename__ = "usuario"
    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresa.id"))
    nome = Column(String(120), nullable=False)
    email = Column(String(160), unique=True, nullable=False)
    login = Column(String(80), index=True)                   # ow + iniciais (equipe) · nome.sobrenome (clientes)
    senha_hash = Column(String(200), nullable=False)
    telefone = Column(String(60))                            # pode ter mais de um: "(31) 99915-9045 / (31) 98223-2176"
    perfil = Column(Enum(Perfil), default=Perfil.cliente, nullable=False)
    ve_empresa = Column(Boolean, default=False)      # cliente responsável: vê os chamados da empresa
    ativo = Column(Boolean, default=True)
    matrix_user = Column(String(200))
    glpi_id = Column(Integer, index=True)                    # usuário importado do GLPI
    excluido_em = Column(DateTime)                           # na lixeira de usuários (recuperável); fora das listas e sem acesso
    preferencias = Column(Text)                              # JSON de Minhas configurações (tema, menu, visão pessoal...)
    foto = Column(String(80))                                # arquivo em ANEXOS/fotos (Minhas configurações › Principal)
    criado_em = Column(DateTime, default=datetime.utcnow)
    empresa = relationship("Empresa", back_populates="usuarios")
    perfis = relationship("PerfilAcesso", secondary="usuario_perfil", order_by="PerfilAcesso.nome")

    # perfil escolhido no topo (GLPI: troca de perfil); None = soma de todos os perfis
    perfil_ativo_id = None
    perfil_teste = None      # gestor testando um perfil que não é dele (escolhido no topo)

    @property
    def perfil_ativo(self):
        return self.perfil_teste or next((p for p in self.perfis if p.id == self.perfil_ativo_id and p.ativo), None)

    @property
    def permissoes(self) -> set:
        if self.perfis:
            usados = [self.perfil_ativo] if self.perfil_ativo else self.perfis
            return {p for pf in usados if pf.ativo for p in (pf.permissoes or "").split(",") if p}
        base = {"gestor": "Gestor", "coordenador": "Analista", "tecnico": "Assistente"}.get(self.perfil.value)
        nome = base or ("Cliente responsável" if self.ve_empresa else "Cliente")
        return set(PERFIS_PADRAO[nome])

    def pode(self, permissao: str) -> bool:
        perms = self.permissoes
        return permissao in perms or ("." in permissao and "admin" in perms)   # Gestor tem todos os direitos de módulo

    def pode_mudar(self, modulo: str) -> bool:
        """Tem algum direito de gravação no módulo (criar, atualizar ou excluir)?"""
        return any(self.pode(f"{modulo}.{a}") for a in ("criar", "atualizar", "excluir"))

    @property
    def gestor_real(self) -> bool:
        """Gestor pelos próprios perfis, mesmo testando outro perfil no topo."""
        return any("admin" in p.lista for p in self.perfis if p.ativo)

    @property
    def ow(self):
        return self.email.lower().endswith(DOMINIOS_EQUIPE)

    @property
    def nome_pessoa(self):
        return nome_pessoa(self.nome)

    @property
    def iniciais(self):
        p = self.nome_pessoa.split() or self.nome.split()
        return (p[0][0] + (p[-1][0] if len(p) > 1 else "")).upper()

    @property
    def interno(self):
        return self.pode("chamado_todos")

    @property
    def coordena(self):
        """Atribui chamados e vê a visão geral da equipe."""
        return self.pode("atribuir")

    @property
    def gestor(self):
        return self.pode("admin")

    @property
    def ve_empresa_toda(self):
        return self.ve_empresa or self.pode("chamado_empresa")

    @property
    def prefs(self) -> dict:
        import json as _json
        try: v = _json.loads(self.preferencias or "{}")
        except ValueError: v = {}
        return {**PREFS_PADRAO, **(v if isinstance(v, dict) else {})}

    @property
    def relatorio_escopo(self):
        """Relatório de Chamados: gestão e coordenação veem tudo; com a permissão de leitor,
        técnico vê só as próprias horas e cliente só a própria empresa. None = sem acesso."""
        if self.gestor or self.coordena:
            return "tudo"
        if not self.pode("relatorio"):
            return None
        return "atendidos" if self.interno else ("cliente" if self.empresa_id else None)

    @property
    def so_dashboards(self) -> bool:
        """Perfil só de Dashboards (ex.: owms, monitoramento): nenhum direito de chamado, só as telas da seção Dashboards."""
        p = self.permissoes
        return not p & {"chamado_proprio", "chamado_empresa", "chamado_todos", "admin"} \
            and bool(p & {"painel_tv.ler", "escala_almoco.ler", "pelinha.ler"})

    @property
    def papel(self):
        """Um só rótulo para o rodapé e o topo: o perfil escolhido ou o mais alto que a pessoa tem."""
        if self.perfil_ativo:
            return self.perfil_ativo.nome
        return "Gestor" if self.gestor else "Analista" if self.coordena else "Assistente" if self.interno else "Cliente"

    @property
    def perfil_label(self):
        if self.perfil_ativo:
            return self.perfil_ativo.nome
        if self.perfis:
            return " + ".join(p.nome for p in self.perfis)
        if self.perfil == Perfil.cliente and self.ve_empresa:
            return "Cliente · responsável"
        return PERFIL_LABEL[self.perfil.value]


class PerfilAcesso(Base):
    __tablename__ = "perfil_acesso"
    id = Column(Integer, primary_key=True)
    nome = Column(String(80), nullable=False, unique=True)
    descricao = Column(String(250))
    permissoes = Column(Text, default="")                    # chaves de PERMISSOES separadas por vírgula
    ativo = Column(Boolean, default=True)

    @property
    def lista(self):
        return [p for p in (self.permissoes or "").split(",") if p]


class UsuarioPerfil(Base):
    __tablename__ = "usuario_perfil"
    usuario_id = Column(Integer, ForeignKey("usuario.id"), primary_key=True)
    perfil_id = Column(Integer, ForeignKey("perfil_acesso.id"), primary_key=True)


class Config(Base):
    """Configurações editáveis pela tela (SLA, e-mail, layout, ações automáticas, RustDesk...). valor = JSON."""
    __tablename__ = "config"
    chave = Column(String(60), primary_key=True)
    valor = Column(Text, default="{}")
    atualizado_em = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class BuscaSalva(Base):
    """Regra de busca salva (GLPI: pesquisa salva). Pública = aparece para toda a equipe."""
    __tablename__ = "busca_salva"
    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuario.id"), nullable=False)
    nome = Column(String(120), nullable=False)
    consulta = Column(Text, nullable=False)                  # query string dos critérios
    publica = Column(Boolean, default=False)
    ordem = Column(Integer, default=0)
    criado_em = Column(DateTime, default=datetime.utcnow)
    usuario = relationship("Usuario")


class Categoria(Base):
    """Árvore ITIL: serviço › item (› detalhe). Só as folhas são escolhidas no chamado."""
    __tablename__ = "categoria"
    id = Column(Integer, primary_key=True)
    pai_id = Column(Integer, ForeignKey("categoria.id"))
    nome = Column(String(120), nullable=False)
    tipo = Column(String(20), default="requisicao")   # requisicao | incidente | projeto
    descricao = Column(String(250))
    visivel_cliente = Column(Boolean, default=True)
    sla_resposta_min = Column(Integer)                # vazio = SLA da prioridade
    sla_solucao_min = Column(Integer)
    ordem = Column(Integer, default=0)
    ativo = Column(Boolean, default=True)
    pai = relationship("Categoria", remote_side=[id], back_populates="filhos")
    filhos = relationship("Categoria", back_populates="pai", order_by="(Categoria.ordem, Categoria.nome)")

    @property
    def caminho(self):
        partes, c = [], self
        while c is not None:
            partes.append(c.nome); c = c.pai
        return " › ".join(reversed(partes))

    @property
    def raiz(self):
        c = self
        while c.pai is not None:
            c = c.pai
        return c

    @property
    def folha(self):
        return not any(f.ativo for f in self.filhos)


class Chamado(Base):
    __tablename__ = "chamado"
    id = Column(Integer, primary_key=True)                  # é o número do chamado (#1042)
    empresa_id = Column(Integer, ForeignKey("empresa.id"), nullable=False)
    solicitante_id = Column(Integer, ForeignKey("usuario.id"), nullable=False)
    tecnico_id = Column(Integer, ForeignKey("usuario.id"))  # técnico responsável
    categoria_id = Column(Integer, ForeignKey("categoria.id"))
    recorrencia_id = Column(Integer, ForeignKey("recorrencia.id"))
    maquina_id = Column(Integer, ForeignKey("maquina.id"))
    local_id = Column(Integer, ForeignKey("local.id"))
    titulo = Column(String(200), nullable=False)
    tipo = Column(String(20), default="incidente")           # incidente | requisicao | projeto (sem SLA)
    status = Column(Enum(Status), default=Status.novo, nullable=False)
    urgencia = Column(String(20), default="media")
    impacto = Column(String(20), default="baixa")
    prioridade = Column(String(20), default="media")
    origem = Column(String(20), default="portal")
    # de onde o cliente abriu o chamado
    local_texto = Column(String(200))                        # o que o cliente escreveu ("sala 302")
    origem_ip = Column(String(60))
    origem_dispositivo = Column(String(200))
    origem_lat = Column(Float)
    origem_lon = Column(Float)
    origem_precisao = Column(Integer)                        # metros
    aberto_em = Column(DateTime, default=datetime.utcnow)
    excluido_em = Column(DateTime, index=True)               # na lixeira desde (some de todas as telas; apaga de vez em 30 dias)
    excluido_por_id = Column(Integer)
    primeira_resposta_em = Column(DateTime)
    resolvido_em = Column(DateTime)
    fechado_em = Column(DateTime)
    sla_resposta_em = Column(DateTime)
    sla_solucao_em = Column(DateTime)
    sla_pausado_em = Column(DateTime)                        # Pendente: o SLA fica parado desde aqui
    sla_resta_resposta = Column(Integer)                     # minutos úteis que faltavam quando pausou
    sla_resta_solucao = Column(Integer)
    atualizado_em = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    solucao_tipo = Column(String(30))
    solucao_texto = Column(Text)
    solucao_autor_id = Column(Integer, ForeignKey("usuario.id"))
    avaliacao = Column(Integer)
    avaliacao_comentario = Column(String(500))
    avaliado_em = Column(DateTime)                         # quando o cliente avaliou (e-mail de solução em 1 clique ou aprovação)
    matrix_room = Column(String(200))
    email_thread = Column(String(300))                       # Message-ID do primeiro e-mail
    checklist = Column(Text)                                 # JSON para recorrências
    glpi_id = Column(Integer, index=True)                    # importado do GLPI (mesmo número)
    grupo_id = Column(Integer, ForeignKey("grupo.id"))       # grupo de atendimento atribuído
    fixo_planejado = Column(Boolean, default=False)          # rotina do cliente (consultoria, revisão anual): não sai do Planejado sozinho
    formulario_id = Column(Integer, ForeignKey("formulario.id"))
    respostas = Column(Text)                                 # JSON: [[seção, pergunta, resposta], ...]

    empresa = relationship("Empresa")
    solicitante = relationship("Usuario", foreign_keys=[solicitante_id])
    tecnico = relationship("Usuario", foreign_keys=[tecnico_id])
    grupo = relationship("Grupo")
    formulario = relationship("Formulario")
    solucao_autor = relationship("Usuario", foreign_keys=[solucao_autor_id])
    categoria = relationship("Categoria")
    maquina = relationship("Maquina")
    local = relationship("Local")
    mensagens = relationship("Mensagem", back_populates="chamado", order_by="Mensagem.criado_em")
    tarefas = relationship("Tarefa", back_populates="chamado", order_by="Tarefa.inicio")
    participantes = relationship("Participante", back_populates="chamado", cascade="all, delete-orphan")
    eventos = relationship("Evento", order_by="Evento.criado_em")

    @property
    def status_label(self):
        return STATUS_LABEL[self.status.value]

    @property
    def aberto(self):
        return self.status not in (Status.resolvido, Status.fechado)

    @property
    def minutos_apontados(self):
        return sum(t.minutos or 0 for t in self.tarefas)

    @property
    def sla_estourado(self):
        return bool(self.aberto and not self.sla_pausado_em and self.sla_solucao_em and datetime.utcnow() > self.sla_solucao_em)

    @property
    def observadores(self):
        return [p.usuario for p in self.participantes if p.papel == "observador"]

    @property
    def tecnicos_extras(self):
        return [p.usuario for p in self.participantes if p.papel == "tecnico"]


class Participante(Base):
    """Atores além do requerente e do técnico responsável (GLPI: observadores e técnicos adicionais)."""
    __tablename__ = "participante"
    id = Column(Integer, primary_key=True)
    chamado_id = Column(Integer, ForeignKey("chamado.id"), nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuario.id"), nullable=False)
    papel = Column(String(20), default="observador")         # observador | tecnico
    chamado = relationship("Chamado", back_populates="participantes")
    usuario = relationship("Usuario")


class Mensagem(Base):
    """Acompanhamento (followup) e documentos."""
    __tablename__ = "mensagem"
    id = Column(Integer, primary_key=True)
    chamado_id = Column(Integer, ForeignKey("chamado.id"), nullable=False)
    autor_id = Column(Integer, ForeignKey("usuario.id"))
    corpo = Column(Text, default="")
    publica = Column(Boolean, default=True)                  # False = privada (nota interna)
    canal = Column(String(20), default="portal")
    email_message_id = Column(String(300))
    criado_em = Column(DateTime, default=datetime.utcnow)
    chamado = relationship("Chamado", back_populates="mensagens")
    autor = relationship("Usuario")
    anexos = relationship("Anexo", back_populates="mensagem")


class Anexo(Base):
    __tablename__ = "anexo"
    id = Column(Integer, primary_key=True)
    mensagem_id = Column(Integer, ForeignKey("mensagem.id"))
    tarefa_id = Column(Integer, ForeignKey("tarefa.id"))
    nome = Column(String(255), nullable=False)
    mime = Column(String(120))
    tamanho = Column(Integer, default=0)
    caminho = Column(String(400), nullable=False)
    content_id = Column(String(200))         # imagem do corpo do e-mail (cid:): aparece no lugar dela no texto
    transcricao = Column(Text)               # texto do áudio (transcricao.py)
    transcricao_estado = Column(String(12))  # pendente · ok · erro · longo (None = não é áudio)
    mensagem = relationship("Mensagem", back_populates="anexos")

    @property
    def ext(self):
        n = (self.nome or "").lower()
        return n.rsplit(".", 1)[-1][:6] if "." in n else ""

    @property
    def visual(self):
        """Como o chamado mostra o anexo: imagem (miniatura), audio, video, pdf, texto ou arquivo (baixar).
        Vale a extensão e, se não houver, o tipo informado (e-mail e celular às vezes mandam tipo genérico).
        HEIC (foto de iPhone), TIFF e afins entram como imagem: a Central converte para JPEG ao mostrar."""
        m, e = (self.mime or "").lower(), self.ext
        if e == "webm":   # o gravador da Central gera audio-*.webm; webm de câmera é vídeo
            return "audio" if m.startswith("audio/") or (self.nome or "").lower().startswith("audio") else "video"
        if e in EXT_IMAGEM or (not e and m.startswith("image/") and "svg" not in m):
            return "imagem"
        if e in EXT_AUDIO or (m.startswith("audio/") and e not in EXT_VIDEO):
            return "audio"
        if e in EXT_VIDEO or m.startswith("video/"):
            return "video"
        if e == "pdf" or m == "application/pdf":
            return "pdf"
        if e in EXT_TEXTO or (not e and m.startswith("text/")):
            return "texto"
        return "arquivo"

    @property
    def no_texto(self):
        """Imagem que aparece dentro do texto do e-mail (assinatura, print colado): não repete na lista de anexos."""
        return bool(self.content_id and self.mensagem and f"⟦imagem:{self.content_id}⟧" in (self.mensagem.corpo or ""))

    @property
    def audio(self):
        return self.visual == "audio"

    @property
    def imagem(self):
        return self.visual == "imagem"


EXT_IMAGEM = {"png", "jpg", "jpeg", "jfif", "gif", "webp", "bmp", "avif", "heic", "heif", "tif", "tiff", "ico"}
EXT_AUDIO = {"mp3", "wav", "ogg", "oga", "opus", "m4a", "aac", "amr", "wma", "flac", "3ga"}
EXT_VIDEO = {"mp4", "m4v", "mov", "mkv", "avi", "3gp", "wmv"}
EXT_TEXTO = {"txt", "log", "csv", "json", "xml", "ini", "cfg", "conf", "md", "ps1", "bat", "sh", "reg", "yml", "yaml"}


class TipoAtividade(Base):
    """Categoria da tarefa realizada: remoto, presencial, hora extra..."""
    __tablename__ = "tipo_atividade"
    id = Column(Integer, primary_key=True)
    nome = Column(String(80), nullable=False)
    ordem = Column(Integer, default=0)
    ativo = Column(Boolean, default=True)


class Tarefa(Base):
    """Tarefa do chamado (GLPI: tarefa do chamado). É dela que saem as horas."""
    __tablename__ = "tarefa"
    id = Column(Integer, primary_key=True)
    chamado_id = Column(Integer, ForeignKey("chamado.id"), nullable=False)
    tecnico_id = Column(Integer, ForeignKey("usuario.id"), nullable=False)
    tipo_id = Column(Integer, ForeignKey("tipo_atividade.id"))
    descricao = Column(Text, default="")
    inicio = Column(DateTime, default=datetime.utcnow)
    minutos = Column(Integer, default=0)
    estado = Column(String(20), default="feita")             # a_fazer | feita
    privada = Column(Boolean, default=False)
    criado_em = Column(DateTime, default=datetime.utcnow)
    chamado = relationship("Chamado", back_populates="tarefas")
    tecnico = relationship("Usuario")
    tipo = relationship("TipoAtividade")
    anexos = relationship("Anexo")


class TipoSolucao(Base):
    """Tipo de solução do chamado (Configuração › Tipos de solução). chamado.solucao_tipo guarda a chave."""
    __tablename__ = "tipo_solucao"
    id = Column(Integer, primary_key=True)
    chave = Column(String(30), nullable=False, unique=True)
    nome = Column(String(120), nullable=False)
    texto = Column(Text, default="")   # texto padrão: preenche a solução ao escolher o tipo
    ordem = Column(Integer, default=0)
    ativo = Column(Boolean, default=True)


class ModeloSolucao(Base):
    """Modelo de solução (GLPI: modelo de solução) — preenche o texto e o tipo da solução com um clique."""
    __tablename__ = "modelo_solucao"
    id = Column(Integer, primary_key=True)
    nome = Column(String(120), nullable=False)
    texto = Column(Text, default="")
    tipo = Column(String(30), default="resolvido")            # chave de TipoSolucao
    ativo = Column(Boolean, default=True)
    glpi_id = Column(Integer, index=True)                      # importado do GLPI (glpi_solutiontemplates)


class ModeloTarefa(Base):
    """Modelo de tarefa (GLPI: modelo de tarefa) — preenche a tarefa com um clique."""
    __tablename__ = "modelo_tarefa"
    id = Column(Integer, primary_key=True)
    nome = Column(String(120), nullable=False)
    descricao = Column(Text, default="")
    tipo_id = Column(Integer, ForeignKey("tipo_atividade.id"))
    minutos = Column(Integer, default=0)
    privada = Column(Boolean, default=False)
    ativo = Column(Boolean, default=True)
    tipo = relationship("TipoAtividade")


# ---------------- grupos de atendimento e regras de negócio ----------------
class Grupo(Base):
    __tablename__ = "grupo"
    id = Column(Integer, primary_key=True)
    nome = Column(String(120), nullable=False)
    descricao = Column(String(250))
    modo = Column(String(20), default="fila")                # fila | rodizio
    ultimo_tecnico_id = Column(Integer)                       # para o rodízio
    ativo = Column(Boolean, default=True)
    membros = relationship("GrupoMembro", back_populates="grupo", cascade="all, delete-orphan")

    @property
    def tecnicos(self):
        return sorted([m.usuario for m in self.membros if m.usuario.ativo], key=lambda u: u.nome)


class AvisoWhatsapp(Base):
    """Fila dos avisos de WhatsApp (whatsapp.py). Um por chamado e tipo: também evita mandar o mesmo alerta duas vezes."""
    __tablename__ = "aviso_whatsapp"
    __table_args__ = (UniqueConstraint("chamado_id", "tipo"),)
    id = Column(Integer, primary_key=True)
    chamado_id = Column(Integer, index=True)                 # 0 = resumo diário
    tipo = Column(String(30), nullable=False)                # novo · atrib-N · sla75 · estouro (+ "-op": cópia no grupo da operação) · resumo-AAAA-MM-DD
    destino = Column(String(80))                             # JID do grupo (…@g.us)
    texto = Column(Text)
    mencoes = Column(String(300))                            # números marcados com @, separados por vírgula
    criado_em = Column(DateTime, default=datetime.utcnow)
    enviar_apos = Column(DateTime)                           # fora do expediente: segura até o início
    enviado_em = Column(DateTime)
    tentativas = Column(Integer, default=0)
    erro = Column(String(300))


class GrupoMembro(Base):
    __tablename__ = "grupo_membro"
    id = Column(Integer, primary_key=True)
    grupo_id = Column(Integer, ForeignKey("grupo.id"), nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuario.id"), nullable=False)
    grupo = relationship("Grupo", back_populates="membros")
    usuario = relationship("Usuario")


class Regra(Base):
    """Regra de negócio aplicada na abertura: se as condições baterem, executa as ações (GLPI: regras de chamado)."""
    __tablename__ = "regra"
    id = Column(Integer, primary_key=True)
    nome = Column(String(150), nullable=False)
    ordem = Column(Integer, default=0)
    ativo = Column(Boolean, default=True)
    parar = Column(Boolean, default=True)                    # não avalia as regras seguintes
    cond_empresa_id = Column(Integer, ForeignKey("empresa.id"))
    cond_servico_id = Column(Integer, ForeignKey("categoria.id"))   # serviço (nível 1) do catálogo
    cond_tipo = Column(String(20))
    cond_origem = Column(String(20))
    cond_palavra = Column(String(120))                       # trecho no assunto
    acao_grupo_id = Column(Integer, ForeignKey("grupo.id"))
    acao_tecnico_id = Column(Integer, ForeignKey("usuario.id"))
    acao_prioridade = Column(String(20))
    acao_observadores = Column(String(300))                  # ids de usuário separados por vírgula
    empresa = relationship("Empresa")
    servico = relationship("Categoria")
    grupo = relationship("Grupo")
    tecnico = relationship("Usuario")


# ---------------- formulários (GLPI: Formcreator) ----------------
class Formulario(Base):
    __tablename__ = "formulario"
    id = Column(Integer, primary_key=True)
    nome = Column(String(150), nullable=False)
    descricao = Column(String(300))
    empresa_id = Column(Integer, ForeignKey("empresa.id"))    # vazio = todos os clientes
    categoria_id = Column(Integer, ForeignKey("categoria.id"))
    tipo = Column(String(20), default="requisicao")
    ativo = Column(Boolean, default=True)
    glpi_id = Column(Integer)
    uso = Column(String(20), default="chamado")              # chamado (portal: vira chamado) | verificacao (preenchido dentro do chamado da recorrência)
    empresa = relationship("Empresa")
    categoria = relationship("Categoria")
    perguntas = relationship("Pergunta", back_populates="formulario", order_by="Pergunta.ordem", cascade="all, delete-orphan")

    @property
    def finalidade(self):
        """admissional | demissional | outro — pelo nome (Admissional/Contratação · Demissional/Rescisão)."""
        import unicodedata
        n = "".join(c for c in unicodedata.normalize("NFD", self.nome or "") if unicodedata.category(c) != "Mn").lower()
        if any(x in n for x in ("admiss", "contrata", "integracao")): return "admissional"
        if any(x in n for x in ("demiss", "rescis", "deslig")): return "demissional"
        return "outro"

    @property
    def secoes(self):
        out = []
        for p in self.perguntas:
            if not out or out[-1][0] != p.secao:
                out.append((p.secao, []))
            out[-1][1].append(p)
        return out


class FormularioEnvio(Base):
    """Cada vez que um formulário foi enviado (auditoria por cliente). Origem glpi = histórico do Formcreator."""
    __tablename__ = "formulario_envio"
    id = Column(Integer, primary_key=True)
    formulario_id = Column(Integer, ForeignKey("formulario.id"), nullable=False, index=True)
    chamado_num = Column(Integer, index=True)                # número do chamado (o mesmo no GLPI e na Central)
    usuario_id = Column(Integer, ForeignKey("usuario.id"))
    usuario_nome = Column(String(150))
    origem = Column(String(10), default="central")           # central | glpi
    glpi_resposta_id = Column(Integer, unique=True)
    em = Column(DateTime, default=datetime.utcnow, index=True)
    formulario = relationship("Formulario")


class FormularioHistorico(Base):
    """Histórico de alterações do formulário: quem mudou, quando e o quê."""
    __tablename__ = "formulario_historico"
    id = Column(Integer, primary_key=True)
    formulario_id = Column(Integer, ForeignKey("formulario.id"), nullable=False, index=True)
    usuario_id = Column(Integer, ForeignKey("usuario.id"))
    em = Column(DateTime, default=datetime.utcnow)
    resumo = Column(String(300))
    detalhes = Column(Text)                                  # JSON: lista de mudanças
    usuario = relationship("Usuario")

    @property
    def lista(self):
        import json
        try: return json.loads(self.detalhes or "[]")
        except ValueError: return []


class FechamentoHoras(Base):
    """Confirmação do técnico: horas extras (fecha dia 28) e horas do mês (fecha dia 2), por competência."""
    __tablename__ = "fechamento_horas"
    __table_args__ = (UniqueConstraint("usuario_id", "tipo", "competencia", name="ux_fechamento"),)
    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuario.id"), nullable=False, index=True)
    tipo = Column(String(10), nullable=False)                # extras | mensal
    competencia = Column(String(7), nullable=False)          # AAAA-MM
    minutos = Column(Integer, default=0)                     # horas no momento da confirmação
    confirmado_em = Column(DateTime, default=datetime.utcnow)
    usuario = relationship("Usuario")


class EnvioEmail(Base):
    """Auditoria de Notificações: cada e-mail que a Central tentou mandar e o que aconteceu com ele."""
    __tablename__ = "envio_email"
    id = Column(Integer, primary_key=True)
    em = Column(DateTime, default=datetime.utcnow, index=True)
    para = Column(String(200), index=True)
    assunto = Column(String(300))
    status = Column(String(20), index=True)                  # enviado | retido | falha | simulado
    modo = Column(String(20))                                # modo de envio no momento (lista, equipe, todos...)
    provedor = Column(String(20))                            # microsoft | smtp (resend: histórico)
    id_externo = Column(String(80))                          # ID do Resend, para conferir a entrega
    entrega = Column(String(30))                             # último evento no Resend (delivered, bounced...)
    detalhe = Column(String(500))
    message_id = Column(String(200))


class Auditoria(Base):
    """Auditoria › Acessos e alterações: logins (ok e falhos), saídas, exportações e toda gravação (POST) feita no sistema."""
    __tablename__ = "auditoria"
    id = Column(Integer, primary_key=True)
    em = Column(DateTime, default=datetime.utcnow, index=True)
    tipo = Column(String(20), index=True)                    # acesso | alteracao
    acao = Column(String(60), index=True)                    # login, login falhou, saiu, exportou, gravou...
    usuario_id = Column(Integer, index=True)
    usuario_nome = Column(String(200))
    usuario_email = Column(String(200))
    descricao = Column(String(400))                          # onde: "Chamados › #46373 › tarefa"
    caminho = Column(String(300))
    metodo = Column(String(10))
    resultado = Column(Integer)                              # código HTTP da resposta
    ip = Column(String(64))
    detalhe = Column(Text)                                   # campos enviados (senhas e chaves mascaradas)


class Pergunta(Base):
    __tablename__ = "pergunta"
    id = Column(Integer, primary_key=True)
    formulario_id = Column(Integer, ForeignKey("formulario.id"), nullable=False)
    secao = Column(String(150), default="")
    rotulo = Column(String(250), nullable=False)
    tipo = Column(String(20), default="texto")               # texto | textarea | data | email | numero | unica | multipla | lista | arquivo
    obrigatoria = Column(Boolean, default=False)
    opcoes = Column(Text)                                    # JSON: ["A", "B"]
    padrao = Column(Text)                                    # JSON ou texto
    ajuda = Column(String(500))
    ordem = Column(Integer, default=0)
    mostrar_se = Column(Text)                                # JSON [[id_pergunta, "resposta"], ...]: só aparece (e só é exigida) se alguma bater
    formulario = relationship("Formulario", back_populates="perguntas")

    @property
    def condicoes(self):
        import json
        try:
            return [(int(a), str(b)) for a, b in json.loads(self.mostrar_se)] if self.mostrar_se else []
        except (ValueError, TypeError):
            return []

    @property
    def lista_opcoes(self):
        import json
        try:
            return json.loads(self.opcoes) if self.opcoes else []
        except ValueError:
            return []

    @property
    def lista_padrao(self):
        import json
        try:
            v = json.loads(self.padrao) if self.padrao else []
            return v if isinstance(v, list) else [v]
        except ValueError:
            return [self.padrao] if self.padrao else []


class Recorrencia(Base):
    __tablename__ = "recorrencia"
    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresa.id"), nullable=False)
    categoria_id = Column(Integer, ForeignKey("categoria.id"))
    tecnico_id = Column(Integer, ForeignKey("usuario.id"))
    titulo = Column(String(200), nullable=False)             # título do chamado gerado
    nome = Column(String(200))                               # nome da rotina (GLPI: "AGA - Verificação de Ambiente - Quarta")
    descricao = Column(Text, default="")                     # descrição do chamado gerado
    checklist = Column(Text, default="")                     # uma linha por item
    periodicidade = Column(String(20), default="mensal")     # chave de services.PERIODOS
    inicio = Column(DateTime)                                # âncora do calendário (GLPI: begin_date), UTC
    fim = Column(DateTime)                                   # depois disso a rotina pausa sozinha
    dias_uteis = Column(Boolean, default=True)               # sábado/domingo → próximo dia útil (calendário do GLPI)
    planejado = Column(Boolean, default=False)               # abre como Planejado (SLA parado): rotina que dura o mês, ex. plantão
    proxima_execucao = Column(DateTime, nullable=False)
    ultima_execucao = Column(DateTime)
    ativo = Column(Boolean, default=True)
    solicitante_id = Column(Integer, ForeignKey("usuario.id"))
    grupo_id = Column(Integer, ForeignKey("grupo.id"))
    observadores = Column(String(200), default="")           # ids de usuário separados por vírgula (só manual)
    tecnicos = Column(String(200), default="")               # técnicos atribuídos (ids); o 1º é o responsável = tecnico_id
    glpi_id = Column(Integer, index=True)                    # glpi_ticketrecurrents.id
    formulario_id = Column(Integer, ForeignKey("formulario.id"))   # verificação de ambiente: o chamado gerado já vem com este formulário
    empresa = relationship("Empresa")
    formulario = relationship("Formulario")
    categoria = relationship("Categoria")
    tecnico = relationship("Usuario", foreign_keys=[tecnico_id])
    solicitante = relationship("Usuario", foreign_keys=[solicitante_id])
    grupo = relationship("Grupo")

    @property
    def observadores_ids(self):
        return [int(x) for x in (self.observadores or "").split(",") if x.strip().isdigit()]

    @property
    def tecnicos_ids(self):
        ids = [int(x) for x in (self.tecnicos or "").split(",") if x.strip().isdigit()]
        return ids or ([self.tecnico_id] if self.tecnico_id else [])


class Evento(Base):
    __tablename__ = "evento"
    id = Column(Integer, primary_key=True)
    chamado_id = Column(Integer, ForeignKey("chamado.id"), nullable=False)
    tipo = Column(String(40))
    descricao = Column(String(300))
    autor_id = Column(Integer, ForeignKey("usuario.id"))
    criado_em = Column(DateTime, default=datetime.utcnow)
    autor = relationship("Usuario")


# ---------------- inventário e acesso remoto ----------------
class Maquina(Base):
    __tablename__ = "maquina"
    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresa.id"))
    local_id = Column(Integer, ForeignKey("local.id"))
    nome = Column(String(120), nullable=False)
    origem = Column(String(20), default="agente")            # agente (GLPI Agent) | ocs | manual
    deviceid = Column(String(200), index=True)               # GLPI Agent
    ocs_id = Column(Integer, index=True)
    tag = Column(String(60))
    tipo = Column(String(20), default="estacao")             # estacao | notebook | servidor
    fabricante = Column(String(120))
    modelo = Column(String(160))
    serial = Column(String(120))
    so = Column(String(160))
    so_versao = Column(String(80))
    cpu = Column(String(200))
    ram_mb = Column(Integer)
    disco_gb = Column(Integer)
    ip = Column(String(200))
    mac = Column(String(200))
    usuario = Column(String(160))                            # último usuário logado
    dominio = Column(String(120))
    antivirus = Column(String(200))
    ultimo_inventario = Column(DateTime)
    rustdesk_id = Column(String(40))
    anydesk_id = Column(String(40))
    teamviewer_id = Column(String(40))
    acesso_obs = Column(String(300))
    ativo = Column(Boolean, default=True)
    dados = Column(Text)                                     # JSON: discos, rede, monitores
    softwares = Column(Text)                                 # JSON: [[nome, versão, editor], ...]
    criado_em = Column(DateTime, default=datetime.utcnow)
    atualizado_em = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    empresa = relationship("Empresa")
    local = relationship("Local")

    @property
    def dias_sem_reportar(self):
        return (datetime.utcnow() - self.ultimo_inventario).days if self.ultimo_inventario else None


# ---------------- licenças ----------------
class Licenca(Base):
    __tablename__ = "licenca"
    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresa.id"), nullable=False)
    produto = Column(String(120), default="Bitdefender GravityZone")
    edicao = Column(String(120))                             # Business Security, Premium...
    chave = Column(String(300), nullable=False)
    quantidade = Column(Integer)                             # estações licenciadas
    em_uso = Column(Integer)
    inicio = Column(Date)
    vencimento = Column(Date, nullable=False)
    fornecedor = Column(String(120))
    responsavel_email = Column(String(160))                  # recebe o alerta junto com a gestão
    alerta_dias = Column(Integer, default=30)
    observacao = Column(String(500))
    ultimo_alerta = Column(Date)
    ativo = Column(Boolean, default=True)
    criado_em = Column(DateTime, default=datetime.utcnow)
    atualizado_em = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    empresa = relationship("Empresa")

    @property
    def dias_restantes(self):
        return (self.vencimento - date.today()).days if self.vencimento else None

    @property
    def situacao(self):
        d = self.dias_restantes
        if d is None: return ("", "—")
        if d < 0: return ("erro", f"Vencida há {-d} dia{'s' if d != -1 else ''}")
        if d == 0: return ("erro", "Vence hoje")
        if d <= (self.alerta_dias or 30): return ("alerta", f"Vence em {d} dia{'s' if d != 1 else ''}")
        return ("ok", "Em dia")


SUGESTAO_TIPO = {"falha": "Falha", "melhoria": "Melhoria"}
SUGESTAO_STATUS = {"nova": "Nova", "analise": "Em análise", "andamento": "Em desenvolvimento", "feita": "Feita", "recusada": "Não será feita"}


class NpsResposta(Base):
    """NPS trimestral (28/11/2026): um envio por pessoa do cliente e trimestre; nota de 0 a 10 em 1 clique, sem login."""
    __tablename__ = "nps_resposta"
    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuario.id"), nullable=False, index=True)
    empresa_id = Column(Integer, ForeignKey("empresa.id"), index=True)
    trimestre = Column(String(8), index=True)               # "2027-T1" (trimestre do envio)
    nota = Column(Integer)                                  # 0 a 10; vazio = não respondeu
    comentario = Column(String(1000))
    enviado_em = Column(DateTime, default=datetime.utcnow)
    respondido_em = Column(DateTime)
    usuario = relationship("Usuario")
    empresa = relationship("Empresa")


class Sugestao(Base):
    """Falhas e melhorias da própria Central, enviadas pela equipe da OneWay IT (23/11/2026; antes iam como tarefas do chamado #48876)."""
    __tablename__ = "sugestao"
    id = Column(Integer, primary_key=True)
    autor_id = Column(Integer, ForeignKey("usuario.id"), nullable=False)
    tipo = Column(String(12), default="melhoria")          # falha | melhoria
    titulo = Column(String(200), nullable=False)
    descricao = Column(Text, default="")
    pagina = Column(String(300))                            # onde aconteceu (endereço da tela), opcional
    status = Column(String(12), default="nova")             # chave de SUGESTAO_STATUS
    resposta = Column(Text)                                 # retorno de quem cuida do sistema
    respondido_por_id = Column(Integer, ForeignKey("usuario.id"))
    anexos = Column(Text)                                   # JSON: [{nome, arquivo, mime, tamanho}]
    criado_em = Column(DateTime, default=datetime.utcnow)
    atualizado_em = Column(DateTime, default=datetime.utcnow)
    autor = relationship("Usuario", foreign_keys=[autor_id])
    respondido_por = relationship("Usuario", foreign_keys=[respondido_por_id])


class Comunicado(Base):
    """E-mail para todos os clientes (ou um cliente), agendado: mudança de sistema, feriados etc. Sai só depois de aprovado."""
    __tablename__ = "comunicado"
    id = Column(Integer, primary_key=True)
    tipo = Column(String(20), default="aviso")            # aviso · feriado · mudanca
    referencia = Column(String(40), unique=True)   # feriado:2027-02-08 (não gera duas vezes)
    modelo = Column(String(40))                    # modelo pronto (comunicados/<modelo>.py); vazio = texto abaixo
    assunto = Column(String(200))
    titulo = Column(String(200))
    rotulo = Column(String(60), default="Comunicado")
    corpo = Column(Text, default="")                      # HTML simples; {nome} = primeiro nome
    botao_texto = Column(String(60))
    botao_link = Column(String(300))
    empresa_id = Column(Integer, ForeignKey("empresa.id", ondelete="SET NULL"))  # vazio = todos os clientes
    enviar_em = Column(DateTime, nullable=False, index=True)   # UTC
    situacao = Column(String(20), default="rascunho")     # rascunho · aprovado · enviando · enviado · cancelado
    canal_email = Column(Boolean, default=True)          # sai por e-mail (NULL = sim)
    canal_whatsapp = Column(Boolean, default=True)       # sai no WhatsApp dos clientes + grupo de operação (NULL = sim)
    aprovado_por = Column(Integer, ForeignKey("usuario.id", ondelete="SET NULL"))
    aprovado_em = Column(DateTime)
    enviado_em = Column(DateTime)
    total = Column(Integer, default=0)
    resultado = Column(Text)
    criado_em = Column(DateTime, default=datetime.utcnow)
    empresa = relationship("Empresa", foreign_keys=[empresa_id])
    aprovador = relationship("Usuario", foreign_keys=[aprovado_por])


class ConversaWa(Base):
    """Atendimento de clientes no WhatsApp (atendimento_wa.py): uma conversa por número.
    estado: bot (a Lia responde) · aguardando (pediu a equipe) · humano (a equipe assumiu; a Lia não fala)."""
    __tablename__ = "conversa_wa"
    id = Column(Integer, primary_key=True)
    telefone_e164 = Column(String(40), unique=True, nullable=False)   # 5531998124410 ou 75844861063330@lid (conta sem número)
    nome_exibicao = Column(String(120))
    usuario_id = Column(Integer, ForeignKey("usuario.id", ondelete="SET NULL"))   # contato do cliente (pelo telefone do cadastro)
    estado = Column(String(12), default="bot", nullable=False)
    atendente_id = Column(Integer, ForeignKey("usuario.id", ondelete="SET NULL"))
    nao_lidas = Column(Integer, default=0, nullable=False)
    ultima_mensagem = Column(String(160))
    ultima_direcao = Column(String(3))
    ultima_em = Column(DateTime, index=True)
    bot_estado = Column(Text)                                # JSON do fluxo da Lia
    criado_em = Column(DateTime, default=datetime.utcnow)
    usuario = relationship("Usuario", foreign_keys=[usuario_id])
    atendente = relationship("Usuario", foreign_keys=[atendente_id])


class MensagemWa(Base):
    __tablename__ = "mensagem_wa"
    id = Column(Integer, primary_key=True)
    conversa_id = Column(Integer, ForeignKey("conversa_wa.id", ondelete="CASCADE"), nullable=False, index=True)
    direcao = Column(String(3), nullable=False)              # in | out
    autor = Column(String(12), nullable=False)               # cliente | tria | equipe | sistema
    autor_id = Column(Integer)
    texto = Column(Text, default="")
    tipo = Column(String(10), default="text", nullable=False)   # text | image | audio | video | file | sticker | system
    wa_id = Column(String(80), index=True)
    status = Column(String(10), default="enviado")           # enviado | falha
    midia_mime = Column(String(120))
    midia_nome = Column(String(160))
    midia_tamanho = Column(Integer)
    midia_arquivo = Column(String(60))
    criado_em = Column(DateTime, default=datetime.utcnow, index=True)


class ChaveApi(Base):
    """Configuração › API e integrações: chave de acesso à API REST (/api/v1). Guarda só o hash; a chave aparece uma vez, ao criar.
    Cada chave age em nome de um usuário (conta de serviço própria ou uma pessoa) e vale o que os escopos E o perfil dele permitirem."""
    __tablename__ = "chave_api"
    id = Column(Integer, primary_key=True)
    nome = Column(String(120), nullable=False)
    descricao = Column(String(300))
    prefixo = Column(String(16), index=True)                 # início da chave, para reconhecer na lista (ow_AbCd12…)
    hash = Column(String(64), unique=True, nullable=False)   # sha256 da chave inteira
    escopos = Column(Text, default="")                       # "chamados:ler,tarefas:criar" (ESCOPOS_API)
    usuario_id = Column(Integer, ForeignKey("usuario.id"), nullable=False)
    conta_servico = Column(Boolean, default=True)            # a conta foi criada para esta chave
    ips = Column(String(500))                                # IPs ou redes permitidos, separados por vírgula (vazio = qualquer um)
    criado_por_id = Column(Integer, ForeignKey("usuario.id"))
    criado_em = Column(DateTime, default=datetime.utcnow)
    expira_em = Column(DateTime)                             # vazio = sem validade
    revogada_em = Column(DateTime)
    ultimo_uso_em = Column(DateTime)
    ultimo_ip = Column(String(64))
    usos = Column(Integer, default=0)
    usuario = relationship("Usuario", foreign_keys=[usuario_id])
    criado_por = relationship("Usuario", foreign_keys=[criado_por_id])

    @property
    def lista(self):
        return [e for e in (self.escopos or "").split(",") if e]

    @property
    def situacao(self):
        if self.revogada_em: return "revogada"
        if self.expira_em and self.expira_em < datetime.utcnow(): return "expirada"
        return "ativa"


# escopos da API: chave → (área, ação, o que libera). A tela monta a matriz Área × Ler/Criar/Atualizar a partir daqui.
ESCOPOS_API = {
    "chamados:ler": ("Chamados", "ler", "Listar e ler chamados, com acompanhamentos, tarefas, SLA e solução"),
    "chamados:criar": ("Chamados", "criar", "Abrir chamados"),
    "chamados:atualizar": ("Chamados", "atualizar", "Mudar situação, classificar, atribuir técnico ou grupo e solucionar"),
    "acompanhamentos:criar": ("Acompanhamentos", "criar", "Escrever acompanhamentos e notas privadas"),
    "tarefas:criar": ("Tarefas (horas)", "criar", "Lançar tarefas com tempo"),
    "relatorios:ler": ("Relatório de horas", "ler", "Horas por técnico, cliente, tipo e dia, com as tarefas do período"),
    "empresas:ler": ("Entidades (clientes)", "ler", "Listar e ler clientes"),
    "empresas:criar": ("Entidades (clientes)", "criar", "Cadastrar clientes"),
    "empresas:atualizar": ("Entidades (clientes)", "atualizar", "Editar e ativar/desativar clientes"),
    "usuarios:ler": ("Usuários", "ler", "Listar e ler usuários dos clientes"),
    "usuarios:criar": ("Usuários", "criar", "Cadastrar usuários de clientes"),
    "usuarios:atualizar": ("Usuários", "atualizar", "Editar e ativar/desativar usuários de clientes"),
    "cadastros:ler": ("Cadastros de apoio", "ler", "Técnicos, grupos, categorias, tipos de atividade, situações e tipos de solução"),
    "inventario:ler": ("Inventário", "ler", "Computadores do inventário"),
    "licencas:ler": ("Licenças", "ler", "Listar licenças e vencimentos"),
    "licencas:criar": ("Licenças", "criar", "Cadastrar licenças"),
    "licencas:atualizar": ("Licenças", "atualizar", "Editar licenças"),
}


def init_db():
    Base.metadata.create_all(engine)


# ---- lixeira: todo SELECT de chamados ignora os que estão na lixeira, inclusive em joins e carregamentos de relação.
# Só a tela da Lixeira (e restaurar/excluir) enxerga, com .execution_options(lixeira=True).
from sqlalchemy import event as _event
from sqlalchemy.orm import Session as _Session, with_loader_criteria as _wlc


@_event.listens_for(_Session, "do_orm_execute")
def _esconde_lixeira(estado):
    if estado.is_select and not estado.execution_options.get("lixeira", False):
        estado.statement = estado.statement.options(_wlc(Chamado, lambda c: c.excluido_em.is_(None), include_aliases=True))
