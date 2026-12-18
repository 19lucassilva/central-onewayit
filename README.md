# Central de Atendimento · OneWay IT

Sistema de chamados (Service Desk) da OneWay IT: portal do cliente, painel dos técnicos, SLA em horas úteis,
recorrências, tarefas e fechamento de horas, inventário, acesso remoto (RustDesk), licenças, relatórios,
e-mail de entrada e saída e avisos da equipe no WhatsApp pela **T.R.I.A.**, a assistente da Central.

O banco começa vazio: só o gestor do `.env`, os perfis de acesso padrão, o catálogo de serviços (ITIL) e os tipos de atividade.
Clientes, usuários, equipes, recorrências e integrações são cadastrados pelas telas.

**Stack:** Python 3.12, FastAPI, SQLAlchemy 2, PostgreSQL 16, Jinja2 (sem build de frontend), APScheduler, Docker Compose e Caddy (HTTPS automático).

## O que a Central faz

| Área | Funcionalidades |
|---|---|
| Chamados | status Novo, Em atendimento (atribuído/planejado), Pendente, Solucionado e Fechado; categorias ITIL (serviço › item › detalhe); tarefas com duração; anexos de qualquer tipo (HEIC, áudio, vídeo, PDF, .eml); ditado e transcrição de áudio no servidor (Whisper); ações em massa; lixeira |
| SLA | prazos em horas úteis pelo expediente de cada cliente; pausa em Pendente e em Em atendimento (planejado) |
| Busca | critérios combináveis (E / OU / E NÃO); buscas salvas por técnico |
| Portal do cliente | abrir chamado por categoria ou formulário, acompanhar, responder e avaliar |
| Recorrências | rotinas por cliente, atribuídas a grupo e técnicos; executam todo dia às 7h |
| Fechamento de horas | horas extras e horas do mês com prazo; aviso na tela; gestores isentos |
| Notificações | e-mail (Resend ou Microsoft 365), WhatsApp (Evolution API) e fechamento de horas, em Configuração › Notificações |
| E-mail de entrada | caixa de suporte lida a cada 1 minuto pelo Microsoft Graph (OAuth configurado na tela) |
| Cadastros | clientes, usuários, técnicos, equipes, perfis de acesso editáveis, status, tipos de solução |
| Relatórios | painel de início, painel da TV, relatório de chamados exportável, pesquisa NPS e auditoria |
| API | REST em `/api/v1` (chamados, acompanhamentos, tarefas, relatório de horas, clientes, usuários, cadastros, inventário e licenças); chaves com escopos de leitura e alteração por área em Configuração › API e integrações; OpenAPI em `/api/v1/openapi.json` e Swagger em `/api/v1/docs` |

## Instalação

Requisitos: servidor Linux com Docker e Docker Compose, portas 80 e 443 livres e o DNS do domínio apontando para ele.

```bash
cd /opt/oneway-central                 # esta pasta
cp .env.exemplo .env && nano .env      # SECRET_KEY: openssl rand -hex 32 · POSTGRES_PASSWORD: openssl rand -hex 16
nano Caddyfile                         # domínio (padrão: atendimento.onewayit.com.br)
docker compose up -d --build
```

O primeiro acesso usa `ADMIN_EMAIL` / `ADMIN_SENHA` do `.env`. As tabelas são criadas e atualizadas sozinhas na subida (`app/migracao.py`).

### Variáveis do `.env`

| Variável | Uso |
|---|---|
| `APP_NOME`, `APP_URL` | nome exibido e endereço público (usado nos links dos e-mails e do WhatsApp) |
| `SECRET_KEY` | assina sessões e links de senha |
| `POSTGRES_PASSWORD` | senha do banco `central` |
| `ADMIN_NOME`, `ADMIN_EMAIL`, `ADMIN_SENHA` | gestor criado na primeira subida |
| `EVOLUTION_URL`, `EVOLUTION_KEY` | Evolution API (avisos no WhatsApp), opcional |
| `MATRIX_ENABLED` | chat Matrix dentro do chamado (desligado) |

E-mail de saída, caixa de entrada, WhatsApp, SLA, expediente, feriados e ações automáticas são configurados nas telas de **Configuração**.
Tudo começa desligado: nenhum e-mail sai para clientes até o modo de envio ser liberado em Configuração › Notificações.

### Primeiros passos depois de subir

1. Entrar com o gestor do `.env` e trocar a senha.
2. Cadastros › Empresas: cadastrar a OneWay IT (equipe) e os clientes, com os domínios de e-mail de cada um.
3. Cadastros › Usuários: técnicos (e-mail `@onewayit.com.br`) e contatos dos clientes.
4. Configuração › SLAs e expediente; Equipes e Regras de atribuição.
5. Configuração › Notificações: e-mail (remetente padrão `suporte@onewayit.com.br`) e, se for usar, WhatsApp.

## Atualizar o sistema

O código vai dentro da imagem. Toda mudança precisa de rebuild:

```bash
docker compose build -q app && docker compose up -d app
```

- Ao mudar CSS ou JS, suba o `?v=` em `app/templates/_cabeca.html` para os navegadores baixarem a nova versão.
- Registre cada melhoria em `NOVIDADES` (`app/services.py`) com a data do dia. A versão sai sozinha (cada dia com update é um `1.0.N`).

## Backup

`backup.sh diario|semanal|mensal` grava em `/opt/backups-oneway-central/<tipo>/AAAAMMDD-HHMM/` o `central.dump` e um
`arquivos.tar.gz` com `.env`, `Caddyfile`, `docker-compose.yml`, anexos e certificados. Exemplo de cron (`/etc/cron.d/oneway-central-backup`):

```
0 3 * * *   root /opt/oneway-central/backup.sh diario
30 3 * * 0  root /opt/oneway-central/backup.sh semanal
0 4 1 * *   root /opt/oneway-central/backup.sh mensal
```

Restaurar: `docker exec -i oneway-central-postgres pg_restore -U central -d central --clean < central.dump` e `docker compose restart app`.

## Estrutura do código

```
app/main.py                 rotas (portal, painel, configuração, APIs) e agendador
app/services.py             sessão e senhas, SLA e horas úteis, e-mail, recorrências, configurações, NOVIDADES/versão
app/models.py               tabelas (SQLAlchemy) · app/migracao.py: ajustes de esquema na subida
app/catalogo.py             catálogo de serviços e tipos de atividade semeados na primeira subida
app/whatsapp.py             T.R.I.A.: Evolution API, grupos, fila e textos dos avisos · app/tria.py: triagem
app/fechamento.py           ciclos e equipe do fechamento de horas (feriados em FERIADOS)
app/templates/ app/static/  telas Jinja2, CSS e JS (ow-ui.css define as cores da marca)
backup.sh                   backups
```

O repositório não guarda o `.env` nem `data/` (banco, anexos, certificados, modelos do Whisper).
