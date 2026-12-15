#!/bin/bash
# Backup da Central de Atendimento (OneWay IT). Uso: backup.sh diario|semanal|mensal   (cron, como root)
# Cada backup é uma pasta com central.dump (Postgres) e arquivos.tar.gz (anexos, certificados, .env, compose).
# Restaurar: pg_restore -U central -d central --clean central.dump
set -o pipefail
DIR=$(cd "$(dirname "$0")" && pwd)
TIPO=${1:-diario}; RAIZ=/opt/backups-oneway-central; DEST=$RAIZ/$TIPO/$(date +%Y%m%d-%H%M)
case $TIPO in diario) DIAS=7;; semanal) DIAS=30;; mensal) DIAS=366;; *) echo "tipo inválido"; exit 2;; esac
mkdir -p "$DEST" && chmod 700 "$RAIZ"
falha() { echo "$(date '+%d/%m %H:%M') $TIPO ERRO: $1" >> $RAIZ/backup.log; rm -rf "$DEST"; exit 1; }
docker exec oneway-central-postgres pg_dump -U central -Fc central > "$DEST/central.dump" || falha "pg_dump"
tar -czf "$DEST/arquivos.tar.gz" -C "$DIR" .env Caddyfile docker-compose.yml data/anexos data/caddy data/evolution 2>/dev/null || falha "tar"
find "$RAIZ/$TIPO" -mindepth 1 -maxdepth 1 -type d -mtime +$((DIAS - 1)) -exec rm -rf {} +
echo "$(date '+%d/%m %H:%M') $TIPO ok $(du -sh "$DEST" | cut -f1) $DEST" >> $RAIZ/backup.log
