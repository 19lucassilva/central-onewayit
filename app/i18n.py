"""Idioma da interface (Minhas configurações › Personalização e menu do usuário): português, inglês e espanhol.
As chaves são o texto em português; o que não estiver aqui continua em português."""
from contextvars import ContextVar

IDIOMAS = {"pt": "Português", "en": "English", "es": "Español"}
HTML_LANG = {"pt": "pt-BR", "en": "en", "es": "es"}
_atual: ContextVar[str] = ContextVar("idioma", default="pt")

TRAD = {
    # ---- menu lateral / horizontal
    "Assistência": ("Assistance", "Asistencia"), "Visão geral": ("Overview", "Visión general"),
    "Visão pessoal": ("Personal view", "Vista personal"), "Meus chamados": ("My tickets", "Mis tickets"),
    "Chamados": ("Tickets", "Tickets"), "Fila": ("Queue", "Cola"), "Criar chamado": ("New ticket", "Crear ticket"),
    "Recorrências": ("Recurring", "Recurrencias"), "Ativos": ("Assets", "Activos"), "Computadores": ("Computers", "Computadoras"),
    "Acesso remoto": ("Remote access", "Acceso remoto"), "Licenciamento": ("Licensing", "Licenciamiento"), "Gestão de serviços": ("Service management", "Gestión de servicios"), "Dashboards": ("Dashboards", "Paneles"), "Painel da TV": ("TV panel", "Panel de TV"), "Escala de almoço": ("Lunch schedule", "Turnos de almuerzo"), "Planilha da Pelinha": ("Pelinha sheet", "Planilla de la Pelinha"), "Licenças": ("Licenses", "Licencias"),
    "Administração": ("Administration", "Administración"), "Técnicos": ("Technicians", "Técnicos"), "Usuários": ("Users", "Usuarios"),
    "Grupos": ("Groups", "Grupos"), "Entidades": ("Entities", "Entidades"), "Relatório": ("Report", "Informe"),
    "Configuração": ("Setup", "Configuración"), "Regras de busca": ("Saved searches", "Búsquedas guardadas"),
    "Formulários": ("Forms", "Formularios"), "Regras": ("Rules", "Reglas"), "Perfis": ("Profiles", "Perfiles"),
    "Categorias ITIL": ("ITIL categories", "Categorías ITIL"), "Tipos de atividade": ("Activity types", "Tipos de actividad"),
    "Modelos de tarefa": ("Task templates", "Plantillas de tarea"), "SLAs": ("SLAs", "SLAs"), "Notificações": ("Notifications", "Notificaciones"),
    "Ações automáticas": ("Automatic actions", "Acciones automáticas"),
    # ---- Painel (modelo vidro), sino e paleta
    "Painel": ("Dashboard", "Panel"), "Bom dia": ("Good morning", "Buenos días"), "Boa tarde": ("Good afternoon", "Buenas tardes"),
    "Boa noite": ("Good evening", "Buenas noches"), "Aqui está o panorama dos atendimentos": ("Here is the overview of support", "Aquí está el panorama de la atención"),
    "da OneWay IT": ("at OneWay IT", "de OneWay IT"), "vs. ontem": ("vs. yesterday", "vs. ayer"),
    "Chamados abertos": ("Open tickets", "Tickets abiertos"), "Em andamento": ("In progress", "En curso"),
    "Aguardando cliente": ("Waiting for customer", "Esperando al cliente"), "Concluídos hoje": ("Solved today", "Resueltos hoy"),
    "Chamados por status": ("Tickets by status", "Tickets por estado"), "Últimos": ("Last", "Últimos"), "dias": ("days", "días"),
    "Novos": ("New", "Nuevos"), "Aguardando": ("Waiting", "En espera"), "Resolvidos": ("Solved", "Resueltos"),
    "Atividades recentes": ("Recent activity", "Actividad reciente"), "Nenhuma atividade ainda.": ("No activity yet.", "Sin actividad aún."),
    "Novo chamado aberto": ("New ticket opened", "Nuevo ticket abierto"), "Chamado resolvido": ("Ticket solved", "Ticket resuelto"),
    "Status alterado": ("Status changed", "Estado cambiado"), "Novo acompanhamento": ("New follow-up", "Nuevo seguimiento"),
    "Tarefa registrada": ("Task logged", "Tarea registrada"), "Equipamento atualizado": ("Device updated", "Equipo actualizado"),
    "meus chamados": ("my tickets", "mis tickets"), "Nada novo nos seus chamados.": ("Nothing new on your tickets.", "Nada nuevo en tus tickets."),
    "Ver o painel": ("Open dashboard", "Ver el panel"), "Buscar chamado, tela ou ação…": ("Search ticket, screen or action…", "Buscar ticket, pantalla o acción…"),
    "Novo chamado": ("New ticket", "Nuevo ticket"), "Equipamentos": ("Devices", "Equipos"), "Clientes": ("Customers", "Clientes"),
    "Estilo visual": ("Visual style", "Estilo visual"), "Clássico": ("Classic", "Clásico"), "Estilo Nava OS": ("Nava OS style", "Estilo Nava OS"),
    "painéis de vidro sobre fundo em gradiente, inspirado no Nava OS": ("glass panels over a gradient background, inspired by Nava OS",
                                                                        "paneles de vidrio sobre fondo degradado, inspirado en Nava OS"),
    "Próximos do fim do SLA": ("Close to SLA deadline", "Próximos al fin del SLA"), "Chamados recentes": ("Recent tickets", "Tickets recientes"),
    "Abertos": ("Open", "Abiertos"), "Cancelados": ("Cancelled", "Cancelados"), "ver todos": ("see all", "ver todos"),
    "sem técnico": ("no technician", "sin técnico"), "Nenhum chamado ainda.": ("No tickets yet.", "Aún no hay tickets."),
    "Nenhum SLA vencendo nas próximas 24 h.": ("No SLA due in the next 24 h.", "Ningún SLA por vencer en las próximas 24 h."),
    "vencendo nas próximas 24 h": ("due in the next 24 h", "por vencer en las próximas 24 h"),
    "chamado(s) abertos com o SLA já vencido": ("open ticket(s) with SLA already overdue", "ticket(s) abiertos con el SLA ya vencido"),
    "Personalizar o Painel": ("Customize dashboard", "Personalizar el panel"), "Nenhum quadro escolhido.": ("No panels selected.", "Ningún cuadro elegido."),
    "Escolha os quadros do Painel": ("Choose the dashboard panels", "Elige los cuadros del panel"), "Escolha os quadros do": ("Choose the panels of the", "Elige los cuadros del"),
    "e a ordem em que aparecem (1 = primeiro).": ("and their order (1 = first).", "y el orden en que aparecen (1 = primero)."),
    "Salvar painel": ("Save dashboard", "Guardar panel"), "Abrir o Painel": ("Open dashboard", "Abrir el panel"), "Padrão (Painel)": ("Default (Dashboard)", "Predeterminado (Panel)"),
    "Indicadores (abertos, em andamento, aguardando, concluídos hoje)": ("Indicators (open, in progress, waiting, solved today)", "Indicadores (abiertos, en curso, en espera, resueltos hoy)"),
    "Ver todos": ("See all", "Ver todos"), "SLA dos chamados abertos": ("SLA of open tickets", "SLA de los tickets abiertos"),
    "Vencendo em 24 h": ("Due in 24 h", "Vence en 24 h"), "Já vencidos": ("Overdue", "Ya vencidos"), "Nada por aqui.": ("Nothing here.", "Nada por aquí."),
    "Fechamento de horas": ("Timesheet closing", "Cierre de horas"),
    "Recolher menu": ("Collapse menu", "Contraer menú"), "Expandir menu": ("Expand menu", "Expandir menú"),
    "Página inicial": ("Home page", "Página de inicio"),
    # ---- topo
    "Nº ou assunto do chamado": ("Ticket # or subject", "N.º o asunto del ticket"), "Buscar chamado": ("Search ticket", "Buscar ticket"),
    "Todas as empresas": ("All companies", "Todas las empresas"), "Empresa ativa": ("Active company", "Empresa activa"),
    "Buscar empresa": ("Search company", "Buscar empresa"), "Ajuda": ("Help", "Ayuda"),
    "Me guie pela plataforma": ("Guide me through the platform", "Guíame por la plataforma"), "Sobre a": ("About", "Acerca de"),
    "Perfil": ("Profile", "Perfil"), "Todos os meus perfis": ("All my profiles", "Todos mis perfiles"),
    "Minhas configurações": ("My settings", "Mi configuración"), "Sair": ("Log out", "Salir"), "Tema": ("Theme", "Tema"),
    "Idioma": ("Language", "Idioma"), "usuário": ("user", "usuario"),
    "Empresa ativa: filtra chamados, fila, visão geral, inventário e licenças": (
        "Active company: filters tickets, queue, overview, inventory and licenses",
        "Empresa activa: filtra tickets, cola, visión general, inventario y licencias"),
    # ---- rodapé da lateral e do site
    "Seu atendimento": ("Your work", "Tu atención"), "chamado em aberto": ("open ticket", "ticket abierto"),
    "chamados em aberto": ("open tickets", "tickets abiertos"), "lançadas hoje": ("logged today", "registradas hoy"),
    "na fila sem técnico": ("in queue without technician", "en cola sin técnico"), "fila sem pendências": ("queue is clear", "cola sin pendientes"),
    "Online": ("Online", "En línea"), "login às": ("logged in at", "conectado a las"),
    "Tecnologia que impulsiona seu negócio": ("Technology that drives your business", "Tecnología que impulsa su negocio"),
    "TI gerenciada com segurança, estabilidade e previsibilidade": (
        "Managed IT with security, stability and predictability", "TI gestionada con seguridad, estabilidad y previsibilidad"),
    "Atendimento também por suporte@onewayit.com.br": ("Support also via suporte@onewayit.com.br", "Atención también por suporte@onewayit.com.br"),
    # ---- portal do cliente
    "Chamados da empresa": ("Company tickets", "Tickets de la empresa"), "Abrir chamado": ("Open ticket", "Abrir ticket"),
    # ---- Sobre e guia
    "Versão": ("Version", "Versión"), "Novidades": ("What's new", "Novedades"),
    "Sistema de chamados, inventário, acesso remoto e licenças da OneWay IT para o atendimento aos clientes.": (
        "OneWay IT's ticketing, inventory, remote access and licensing system for customer support.",
        "Sistema de tickets, inventario, acceso remoto y licencias de OneWay IT para la atención a clientes."),
    "Suporte": ("Support", "Soporte"),
    "Primeira vez por aqui?": ("First time here?", "¿Primera vez por aquí?"), "Agora não": ("Not now", "Ahora no"),
    # ---- papéis
    "Gestor": ("Manager", "Gestor"), "Coordenador": ("Coordinator", "Coordinador"), "Técnico": ("Technician", "Técnico"), "Assistente": ("Assistant", "Asistente"), "Analista": ("Analyst", "Analista"),
    "Cliente": ("Customer", "Cliente"),
    # ---- Minhas configurações
    "Principal": ("Main", "Principal"), "Personalização": ("Personalization", "Personalización"),
    "Dados da conta": ("Account details", "Datos de la cuenta"), "Nome": ("Name", "Nombre"), "Usuário (login)": ("Username", "Usuario"),
    "E-mail": ("Email", "Correo"), "Telefone / WhatsApp": ("Phone / WhatsApp", "Teléfono / WhatsApp"), "Empresa": ("Company", "Empresa"),
    "Nome, e-mail, login e perfis são alterados pela gestão em Administração.": (
        "Name, email, username and profiles are changed by management in Administration.",
        "Nombre, correo, usuario y perfiles los cambia la gestión en Administración."),
    "Trocar senha": ("Change password", "Cambiar contraseña"), "Senha atual": ("Current password", "Contraseña actual"),
    "Nova senha": ("New password", "Nueva contraseña"), "Confirme a nova senha": ("Confirm new password", "Confirma la nueva contraseña"),
    "Salvar": ("Save", "Guardar"), "Foto": ("Photo", "Foto"), "Remover foto": ("Remove photo", "Quitar foto"),
    "JPG, PNG ou WEBP até 8 MB. A foto é recortada em quadrado e aparece no topo e no rodapé do menu.": (
        "JPG, PNG or WEBP up to 8 MB. The photo is cropped square and shows in the header and the menu footer.",
        "JPG, PNG o WEBP de hasta 8 MB. La foto se recorta en cuadrado y aparece arriba y en el pie del menú."),
    "Último usado neste navegador": ("Last used in this browser", "El último usado en este navegador"),
    "Escuro": ("Dark", "Oscuro"), "Claro": ("Light", "Claro"),
    "o sol/lua no menu do seu nome, no topo, também grava aqui": (
        "the sun/moon in your name menu, at the top, also saves here", "el sol/luna en el menú de tu nombre, arriba, también guarda aquí"),
    "Posição do menu": ("Menu position", "Posición del menú"), "Vertical, à esquerda": ("Vertical, on the left", "Vertical, a la izquierda"),
    "Horizontal, no topo": ("Horizontal, at the top", "Horizontal, arriba"),
    "no topo, cada seção abre os itens ao passar o mouse": (
        "at the top, each section opens its items on mouse hover", "arriba, cada sección abre sus ítems al pasar el mouse"),
    "Menu vertical": ("Vertical menu", "Menú vertical"), "Aberto": ("Open", "Abierto"),
    "Recolhido (ícones com cascata)": ("Collapsed (icons with flyout)", "Contraído (íconos con cascada)"),
    "Padrão do perfil": ("Profile default", "Predeterminado del perfil"),
    "Linhas por página nas listas": ("Rows per page in lists", "Filas por página en las listas"),
    "Empresa padrão ao entrar": ("Default company on login", "Empresa predeterminada al entrar"),
    "dá para trocar a qualquer momento no topo": ("you can change it anytime at the top", "se puede cambiar en cualquier momento arriba"),
    "Perfil padrão": ("Default profile", "Perfil predeterminado"), "Salvar personalização": ("Save personalization", "Guardar personalización"),
    "Salvar visão pessoal": ("Save personal view", "Guardar vista personal"), "Abrir Visão pessoal": ("Open personal view", "Abrir vista personal"),
    "Idioma do sistema": ("System language", "Idioma del sistema"),
    "menus, topo e Minhas configurações já seguem o idioma; as demais telas estão sendo traduzidas": (
        "menus, header and My settings already follow the language; other screens are being translated",
        "menús, encabezado y Mi configuración ya siguen el idioma; las demás pantallas se están traduciendo"),
    # ---- tela de entrada
    "Acesso": ("Sign in", "Acceso"), "Cada chamado,": ("Every ticket,", "Cada ticket,"),
    "do pedido à solução.": ("from request to resolution.", "de la solicitud a la solución."),
    "Abra, acompanhe e converse com a equipe da OneWay IT num só lugar, com prazo de atendimento à vista.": (
        "Open, follow and talk to the OneWay IT team in one place, with the service deadline in sight.",
        "Abre, sigue y conversa con el equipo de OneWay IT en un solo lugar, con el plazo de atención a la vista."),
    "Qualquer canal": ("Any channel", "Cualquier canal"),
    "Portal ou e-mail para o suporte@: tudo vira o mesmo chamado.": ("Portal or email to suporte@: everything becomes the same ticket.",
                                                                  "Portal o correo a suporte@: todo se vuelve el mismo ticket."),
    "Prazo à vista": ("Deadline in sight", "Plazo a la vista"),
    "SLA de resposta e solução em cada chamado.": ("Response and resolution SLA on every ticket.", "SLA de respuesta y solución en cada ticket."),
    "Histórico completo": ("Full history", "Historial completo"),
    "Mensagens, anexos e áudios na linha do tempo.": ("Messages, attachments and audio on the timeline.", "Mensajes, adjuntos y audios en la línea de tiempo."),
    "Portal de chamados": ("Ticket portal", "Portal de tickets"), "Acesse sua conta": ("Sign in to your account", "Accede a tu cuenta"), "Acesse a Central": ("Sign in to the Central", "Accede a la Central"),
    "Entre com o e-mail cadastrado pela sua empresa.": ("Sign in with the email registered by your company.", "Entra con el correo registrado por tu empresa."),
    "Usuário ou e-mail": ("Username or email", "Usuario o correo"), "Senha": ("Password", "Contraseña"), "Entrar": ("Sign in", "Entrar"),
    "esqueci minha senha": ("forgot my password", "olvidé mi contraseña"), "Redefinir senha": ("Reset password", "Restablecer contraseña"),
    "Informe seu e-mail. Enviaremos um link válido por 30 minutos.": ("Enter your email. We will send a link valid for 30 minutes.",
                                                                       "Indica tu correo. Enviaremos un enlace válido por 30 minutos."),
    "Enviar link": ("Send link", "Enviar enlace"), "voltar para o login": ("back to sign in", "volver al inicio de sesión"),
    "Ambiente monitorado · acesso restrito": ("Monitored environment · restricted access", "Entorno monitoreado · acceso restringido"),
    "Plataforma oficial · OneWay IT": ("Official platform · OneWay IT", "Plataforma oficial · OneWay IT"),
    "Usuário, e-mail ou senha inválidos.": ("Invalid username, email or password.", "Usuario, correo o contraseña inválidos."),
}


def usar(idioma: str):
    _atual.set(idioma if idioma in IDIOMAS else "pt")


def atual() -> str:
    return _atual.get()


def t(texto: str) -> str:
    i = _atual.get()
    if i == "pt" or not texto:
        return texto
    par = TRAD.get(texto)
    return par[0 if i == "en" else 1] if par else texto
