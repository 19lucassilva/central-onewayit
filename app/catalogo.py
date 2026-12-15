"""Carga inicial: catálogo ITIL, tipos de atividade e clientes.

Catálogo proposto a partir das 271 categorias do GLPI (volume dos últimos 24 meses), com as correções:
- uma árvore só, sem duplicadas (Advwin ×3, FCerta ×2, UAU ×2, "Operação" ×3);
- só as folhas recebem chamado — "Gestão" (7.640 chamados) e "Gerenciamento e Suporte" eram valas comuns;
- cada folha é incidente OU requisição (no GLPI muitas eram as duas coisas);
- "Duplicidade", "Erro operacional" e "Solicitações sem registro" deixam de ser categoria e viram o tipo da solução;
- os sistemas de clientes (Advwin, FCerta, UAU, SAP...) ficam sob "Sistemas de negócio" com os mesmos itens;
- rotinas internas da OneWay IT ficam em "Gestão do serviço", que o cliente não vê.
"""
from models import Categoria, Empresa, TipoAtividade

I, R = "incidente", "requisicao"

# (nome, descrição para o cliente, [(item, tipo) | (item, tipo, [(detalhe, tipo)])], visível ao cliente)
SERVICOS = [
    ("Acesso e contas", "Usuário, senha, permissão de pasta ou sistema", [
        ("Resetar senha", R), ("Desbloquear conta", I), ("Criar usuário", R), ("Desativar usuário", R),
        ("Permissão em pasta ou compartilhamento", R), ("Sem acesso a pasta ou sistema", I),
    ], True),
    ("Colaboradores (RH)", "Entrada, saída e mudanças de colaboradores", [
        ("Admissão de colaborador", R), ("Desligamento de colaborador", R), ("Bloqueio temporário", R),
        ("Redirecionamento de e-mail", R),
    ], True),
    ("E-mail e Microsoft 365", "Outlook, Teams, OneDrive, SharePoint", [
        ("Configurar e-mail ou Outlook", R), ("Criar caixa de e-mail", R), ("Caixa compartilhada ou grupo", R),
        ("Excluir caixa de e-mail", R), ("Erro no e-mail ou Outlook", I), ("Teams", R), ("OneDrive", R),
        ("SharePoint – configuração e permissão", R), ("SharePoint – erro", I), ("Entra ID e Intune", R),
        ("Alerta do Microsoft 365", I), ("Relatório de e-mails", R),
    ], True),
    ("Computador e notebook", "Equipamento, lentidão, Windows", [
        ("Entrega ou instalação de equipamento", R), ("Substituição de equipamento", R), ("Empréstimo de notebook", R),
        ("Formatação ou reinstalação", R), ("Lentidão", I), ("Defeito no equipamento", I),
        ("Atualização do Windows", R), ("Erro no Windows", I), ("Aquisição de equipamento", R),
    ], True),
    ("Impressão", "Impressoras e suprimentos", [
        ("Instalar ou configurar impressora", R), ("Toner e suprimentos", R), ("Não imprime", I),
        ("Defeito na impressora", I),
    ], True),
    ("Periféricos", "Monitor, teclado, mouse, modem", [
        ("Solicitar periférico", R), ("Defeito em periférico", I),
    ], True),
    ("Software e aplicativos", "Programas, Office, certificado digital", [
        ("Instalar programa", R), ("Atualizar programa", R), ("Desinstalar programa", R), ("Erro em programa", I),
        ("Pacote Office – instalação ou ativação", R), ("Pacote Office – erro", I),
        ("Certificado digital ou token – instalação e renovação", R), ("Certificado digital ou token – erro", I),
        ("VPN – instalar no computador", R),
    ], True),
    ("Sistemas de negócio", "Advwin, FCerta, UAU, SAP e outros sistemas", [
        (s, R, [("Instalação", R), ("Atualização", R), ("Erro no sistema", I), ("Manutenção e banco de dados", R)])
        for s in ["Advwin", "Alfresco", "FCerta", "Navis", "NG", "SAP", "Starsoft", "SupraMais", "UAU", "Veragi"]
    ] + [("Nextcloud", R, [("Configuração e acesso", R), ("Erro", I), ("Backup", R)]),
         ("N8N", R, [("Atualização", R), ("Erro", I)]),
         ("Outro sistema", R, [("Solicitação", R), ("Erro", I)])], True),
    ("Rede e internet", "Internet, VPN, Wi-Fi, pontos de rede", [
        ("Sem internet", I), ("Internet lenta ou instável", I), ("Queda de link", I), ("VPN – sem acesso", I),
        ("VPN – criar ou configurar", R), ("Wi-Fi – acesso ou configuração", R), ("Wi-Fi – instabilidade", I),
        ("Ponto de rede – instalar ou alterar", R), ("Switch ou equipamento de rede – instalação", R),
        ("Equipamento de rede com falha", I),
    ], True),
    ("Telefonia", "Ramais e aparelhos", [
        ("Instalar ou alterar ramal", R), ("Telefone com defeito", I),
    ], True),
    ("CFTV", "Câmeras e gravações", [
        ("Recuperar gravação", R), ("Manutenção de câmeras", R), ("Câmera sem imagem", I),
    ], True),
    ("Segurança", "Antivírus, firewall, sites bloqueados", [
        ("Liberar site ou programa", R), ("Bloquear site", R), ("Antivírus – instalação e atualização", R),
        ("Firewall – configuração", R), ("Suspeita de vírus ou invasão", I), ("Antivírus ou firewall fora do ar", I),
    ], True),
    ("Backup e arquivos", "Restauração e rotinas de backup", [
        ("Restaurar arquivo ou pasta", R), ("Criar ou ajustar rotina de backup", R), ("Falha no backup", I),
        ("Arquivo perdido ou corrompido", I),
    ], True),
    ("Servidores", "Servidores e serviços de infraestrutura", [
        ("Servidor ou serviço fora do ar", I), ("Manutenção de servidor", R), ("Implantação de servidor ou serviço", R),
    ], True),
    ("Domínio, DNS e site", "Apontamentos, site da empresa", [
        ("Alterar DNS ou apontamento", R), ("Site fora do ar", I), ("Manutenção do site", R),
    ], True),
    ("Chat seguro", "Chat interno da empresa", [
        ("Criar usuário no chat", R), ("Ingressar em grupo", R), ("Resetar senha do chat", R),
    ], True),
    ("Orientação e treinamento", "Dúvidas de uso e treinamentos", [
        ("Dúvida ou orientação", R), ("Treinamento", R),
    ], True),
    ("Compras e cotações", "Orçamentos de equipamentos e serviços", [
        ("Cotação", R), ("Serviço adicional", R),
    ], True),
    ("Gestão do serviço", "Rotinas internas da OneWay IT", [
        ("Verificação de ambiente", R), ("Alerta de monitoramento", I), ("Plantão", R), ("Planilha de disponibilidade", R),
        ("Reunião e gestão do cliente", R), ("Registro administrativo", R), ("Projeto", R),
    ], False),
]

TIPOS_ATIVIDADE = ["Remoto", "Presencial", "Hora extra técnica", "Hora extra cliente", "Deslocamento",
                   "Participação em reunião", "Treinamento", "Gestão", "Serviços adicionais"]

# Clientes cadastrados na primeira subida (vazio: cadastre em Cadastros › Empresas)
CLIENTES: list = []


def semear(db):
    if not db.query(Categoria).filter(Categoria.pai_id != None).count():   # catálogo ITIL ainda não carregado
        for ordem, (nome, desc, itens, visivel) in enumerate(SERVICOS):
            raiz = Categoria(nome=nome, descricao=desc, tipo=R, visivel_cliente=visivel, ordem=ordem)
            db.add(raiz); db.flush()
            for o2, it in enumerate(itens):
                filho = Categoria(nome=it[0], tipo=it[1], pai_id=raiz.id, visivel_cliente=visivel, ordem=o2)
                db.add(filho); db.flush()
                for o3, (det, tipo) in enumerate(it[2] if len(it) > 2 else []):
                    db.add(Categoria(nome=det, tipo=tipo, pai_id=filho.id, visivel_cliente=visivel, ordem=o3))
    if not db.query(TipoAtividade).count():
        for i, n in enumerate(TIPOS_ATIVIDADE):
            db.add(TipoAtividade(nome=n, ordem=i + 1))
    if db.query(Empresa).count() <= 1:
        for nome, tag in CLIENTES:
            db.add(Empresa(nome=nome, tag_inventario=tag or None))
