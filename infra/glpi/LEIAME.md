# GLPI congelado (15/12/2026)

O GLPI (suporte.onewayit.com.br, /var/www/glpi) ficou só para consulta depois da migração para a Central.

- **No banco do GLPI:** coletor de e-mail desligado, notificações desligadas e tarefas automáticas de chamado paradas. O backup do que mudou está em `/opt/backups-oneway-central/glpi/antes-congelar-20261215.sql`.
- **No Apache** (`glpi-le-ssl.conf`): qualquer POST/PUT/DELETE recebe 403 com a tela `consulta.html`. Ficam liberados só o login e as buscas usadas para consultar.
- **Clientes:** o bloco `redirecionamento.conf` entra no lugar de `#@REDIRECIONAMENTO@` e leva quem não é da equipe para a tela `index.html` (`/_oneway/`). Essa tela redireciona para atendimento.onewayit.com.br em 10 s. Um link antigo de chamado (`ticket.form.php?id=N`) cai direto em `/chamados/N`.
- **Equipe:** o link "acesso da equipe", no rodapé da tela, grava o cookie `ow_equipe=1` por 90 dias e abre o GLPI.

Para desfazer: restaure o backup das tabelas e o `glpi-le-ssl.conf.antes` em `/opt/backups-oneway-central/glpi/`.
