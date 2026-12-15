'use strict';
/*
 * Patch do Baileys 7.0.0-rc.9 (usado pela Evolution API v2.3.7): confirma (ack) as stanzas <status>.
 *
 * O WhatsApp passou a entregar <status> aos aparelhos conectados e o Baileys não responde a elas.
 * A fila de entrega do servidor trava esperando esse ack: a instância segue "open", mas não recebe
 * nem entrega mensagens, até o servidor derrubar a conexão ~50 min depois com
 * stream:error <ack class="status">. Na reconexão chegam poucas mensagens e trava de novo.
 * Ref.: evolution-foundation/evolution-api#2778 e WhiskeySockets/Baileys#2858 (PR #2866).
 *
 * Falha o build se a versão ou o trecho de referência não forem os esperados.
 */
const fs = require('fs');
const path = require('path');

const raiz = process.argv[2] || '/evolution/node_modules/baileys';
const versao = JSON.parse(fs.readFileSync(path.join(raiz, 'package.json'), 'utf8')).version;
if (versao !== '7.0.0-rc.9') { console.error(`Baileys ${versao}: patch feito para 7.0.0-rc.9, revise.`); process.exit(1) }

const arq = path.join(raiz, 'lib/Socket/messages-recv.js');
let src = fs.readFileSync(arq, 'utf8');
if (src.includes("ws.on('CB:status'")) { console.log('patch já aplicado'); process.exit(0) }

const ancora = "    ws.on('CB:ack,class:message', (node) => {";
if (src.split(ancora).length !== 2) { console.error('trecho de referência não encontrado (ou repetido)'); process.exit(1) }

const handler =
  "    ws.on('CB:status', (node) => {\n" +
  "        sendMessageAck(node).catch(error => onUnexpectedError(error, 'acking status stanza'));\n" +
  "    });\n";
src = src.replace(ancora, handler + ancora);
fs.writeFileSync(arq, src);
console.log('patch <status> aplicado em', arq);
