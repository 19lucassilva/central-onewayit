# Evolution API v2.3.7 com o patch do Baileys que confirma as stanzas <status> (ver patch-status.cjs).
# Remova quando sair uma versão da Evolution com Baileys corrigido (WhiskeySockets/Baileys#2866).
FROM evoapicloud/evolution-api:v2.3.7
COPY patch-status.cjs /tmp/patch-status.cjs
RUN node /tmp/patch-status.cjs /evolution/node_modules/baileys \
 && node --check /evolution/node_modules/baileys/lib/Socket/messages-recv.js \
 && rm /tmp/patch-status.cjs
