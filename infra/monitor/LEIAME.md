# OneWay Monitor · monitor.onewayit.com.br

Painel de servidor, containers e endereços, no modelo do monitor da Via3. Roda em `/opt/oneway-monitor` (cópia desta pasta).

- **Coleta:** CPU, memória, disco e rede do servidor e de cada container a cada 60 s (Docker pelo socket, `network_mode: host`).
- **Checagens HTTP:** cada endereço a cada 60 s; cadastro na tela (Checagens HTTP).
- **Alertas por e-mail:** container parado/unhealthy, endereço fora do ar (2 falhas seguidas), lentidão, CPU/memória/disco acima do limite. Avisa também quando normaliza.
- **Acesso:** e-mail da equipe + código de 6 dígitos (10 min). Administradores reiniciam containers, editam checagens, equipe e limiares.
- **Dados:** SQLite em `data/monitor.db` (métricas 7 dias, alertas 90 dias).

## Instalar / atualizar
```
cp -r infra/monitor/* /opt/oneway-monitor/ && cd /opt/oneway-monitor
# .env (chmod 600): SECRET_KEY, SERVIDOR_NOME, MONITOR_URL, SMTP_HOST/PORT/USER/PASS/FROM (os mesmos da Central)
docker compose build && docker compose up -d
cp apache-monitor.conf /etc/apache2/sites-available/monitor.conf && a2ensite monitor && systemctl reload apache2
certbot --apache -d monitor.onewayit.com.br     # depois do DNS apontar para o servidor
```
O fonte de chart.umd.js (Chart.js 4.4.6, MIT) é baixado do jsDelivr para `app/static/` na instalação.
