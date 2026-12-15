
"use strict";

/* ============ dados ============ */
let BASE = [];
/* Nomes ignorados em todo o painel (pessoas de fora da equipe lancadas como analista no GLPI).
   Para voltar a considerar alguem, basta remover o nome desta lista. */
const EXCLUIDOS = ['kleber'];
function ehExcluido(nome){
  const n = String(nome||'').toLowerCase();
  return EXCLUIDOS.some(function(x){ return n.indexOf(x) > -1; });
}
let INATIVOS = new Set();   /* técnicos desativados: fora da lista de filtro */
let ABERTURAS = [];
/* Um registro por chamado, com o tempo de cada etapa em segundos. */
let CHAMADOS = [];
function carregarPayload(p){
  ABERTURAS = (p.aberturas || []).map(function(r){
    return {data:r[0], hora:r[1], cliente:r[2], categoria:r[3],
            requerente:(r.length > 4 ? r[4] : null), id:(r.length > 5 ? r[5] : null)};
  });
  CHAMADOS = (p.chamados || []).map(function(r){
    return {id:r[0], titulo:r[1], cliente:r[2], categoria:r[3], status:r[4], aberto:r[5], inicio:r[6],
            solucao:r[7], fechamento:r[8], sAtend:r[9], sTrab:r[10], sResol:r[11], sFech:r[12], sIdade:r[13],
            tecnicos:r[14] || [], data:String(r[5] || '').slice(0,10)};
  });
  INATIVOS = new Set(p.inativos || []);
  BASE = p.rows.filter(function(r){ return !ehExcluido(r[3]); }).map(function(r){
    return {demanda:r[0], data:r[1], cliente:r[2], tecnico:r[3], tipo:r[4], categoria:r[5], requerente:r[6],
            min:r[7], atividade:r[8], hora:(r.length > 9 ? r[9] : null)};
  });
}
/* Os dados chegam da API do servidor, nao mais embutidos no HTML. */

/* ============ utilidades ============ */
const DIAS = ['Dom','Seg','Ter','Qua','Qui','Sex','Sáb'];
const MESES = ['janeiro','fevereiro','março','abril','maio','junho','julho','agosto','setembro','outubro','novembro','dezembro'];
function dt(iso){ const p = iso.split('-'); return new Date(+p[0], +p[1]-1, +p[2]); }
function fmtH(min){
  if(!min) return '—';
  const t = Math.round(min);
  return Math.floor(t/60) + 'h' + String(t%60).padStart(2,'0');
}
function fmtHdec(min){ return (min/60).toFixed(2).replace('.', ','); }
function fmtN(n){ return n ? String(n) : '—'; }
function ddmm(iso){ const p = iso.split('-'); return p[2]+'/'+p[1]; }
function rotuloMes(ym){ const p = ym.split('-'); return MESES[+p[1]-1] + ' de ' + p[0]; }
function rotuloMesCurto(ym){ const p = ym.split('-'); return MESES[+p[1]-1].slice(0,3) + '/' + p[0].slice(2); }
function inicioSemana(iso){
  const d = dt(iso), dow = (d.getDay()+6)%7;
  d.setDate(d.getDate()-dow);
  return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
}
function esc(s){ return String(s==null?'':s).replace(/[&<>"']/g, function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }
function chaveperiodo(iso, modo){
  if(modo === 'dia') return iso;
  if(modo === 'mes') return iso.slice(0,7);
  return inicioSemana(iso);
}
function rotuloPeriodo(chave, modo){
  if(modo === 'mes') return {t:rotuloMesCurto(chave), s:''};
  if(modo === 'dia'){ const d = dt(chave); return {t:ddmm(chave), s:DIAS[d.getDay()]}; }
  const ini = dt(chave), fim = new Date(ini); fim.setDate(fim.getDate()+6);
  const iso = new Date(Date.UTC(ini.getFullYear(), ini.getMonth(), ini.getDate()));
  const dn = (iso.getUTCDay()+6)%7; iso.setUTCDate(iso.getUTCDate()-dn+3);
  const jan4 = new Date(Date.UTC(iso.getUTCFullYear(),0,4));
  const sem = 1 + Math.round(((iso-jan4)/86400000 - 3 + ((jan4.getUTCDay()+6)%7))/7);
  return {t:'Semana '+sem, s:ddmm(chave)+' – '+String(fim.getDate()).padStart(2,'0')+'/'+String(fim.getMonth()+1).padStart(2,'0')};
}
function classeTipo(t){
  const s = String(t).toLowerCase();
  if(s.indexOf('remota') > -1) return 'remota';
  if(s.indexOf('presencial') > -1) return 'presencial';
  if(s.indexOf('extra') > -1) return 'extra';
  return '';
}

/* ============ intervalo de datas ============ */
function limites(){
  const d = BASE.map(function(r){ return r.data; }).sort();
  return d.length ? {min:d[0], max:d[d.length-1]} : {min:'', max:''};
}
function fimDoMes(ym){
  const p = ym.split('-'), d = new Date(+p[0], +p[1], 0);
  return ym + '-' + String(d.getDate()).padStart(2,'0');
}
/* Se o intervalo cobre exatamente um mes inteiro (dentro dos dados), devolve 'AAAA-MM'. */
function mesDoIntervalo(){
  if(!estado.de || !estado.ate) return '';
  const ym = estado.de.slice(0,7);
  if(estado.ate.slice(0,7) !== ym) return '';
  const lim = limites();
  const ini = estado.de <= (lim.min > ym+'-01' ? lim.min : ym+'-01');
  const fim = estado.ate >= (lim.max < fimDoMes(ym) ? lim.max : fimDoMes(ym));
  return (ini && fim) ? ym : '';
}
function rotuloIntervalo(){
  const lim = limites();
  if(!estado.de && !estado.ate) return 'Todo o período';
  const ym = mesDoIntervalo();
  if(ym) return rotuloMes(ym);
  if(estado.de <= lim.min && estado.ate >= lim.max) return 'Todo o período';
  return ddmm(estado.de) + ' a ' + ddmm(estado.ate);
}
function sufixoArquivo(){
  const ym = mesDoIntervalo();
  if(ym) return ym;
  if(!estado.de && !estado.ate) return 'periodo';
  return estado.de + '_a_' + estado.ate;
}

/* ============ estado ============ */
const estado = {vista:'resumo', de:'', ate:'', cliente:'', tecnico:'', tipos:[], busca:'',
  cMetrica:'horas', cPeriodo:'semana', tMetrica:'horas', tPeriodo:'semana', dMetrica:'horas', hMetrica:'chamados',
  ordDet:{col:'data', dir:-1}, ordSol:{col:'n', dir:-1}, ordProd:{col:'min', dir:-1}, aPeriodo:'7', aEventos:'todos',
  rAgrupar:'cliente', rSituacao:'todos', anoMensal:'', ordResGrupo:{col:'n', dir:-1}, ordResCham:{col:'aberto', dir:-1}};
const TITULOS = {resumo:'Visão geral do serviço', clientes:'Horas e chamados por cliente',
  tecnicos:'Atendimentos por técnico', diario:'Fluxo diário de atendimento',
  resolucao:'Tempo de resolução dos chamados',
  horarios:'Horários e picos de demanda', detalhes:'Lançamentos de atividade',
  auditoria:'Auditoria de acessos', acessos:'Acessos de clientes', exportavel:'Relatório exportável'};

function filtrado(){
  const b = estado.busca.trim().toLowerCase();
  return BASE.filter(function(r){
    if(estado.de && r.data < estado.de) return false;
    if(estado.ate && r.data > estado.ate) return false;
    if(estado.cliente && r.cliente !== estado.cliente) return false;
    if(estado.tecnico && r.tecnico !== estado.tecnico) return false;
    if(estado.tipos.length && estado.tipos.indexOf(r.tipo) === -1) return false;
    if(b){
      const alvo = (r.demanda+' '+r.cliente+' '+r.tecnico+' '+r.categoria+' '+r.requerente+' '+r.atividade).toLowerCase();
      if(alvo.indexOf(b) === -1) return false;
    }
    return true;
  });
}
/* As aberturas respeitam período e cliente. Técnico e tipo não se aplicam:
   quando o chamado nasce ainda não há quem o atendeu nem como. */
function aberturasFiltradas(){
  return ABERTURAS.filter(function(r){
    if(estado.de && r.data < estado.de) return false;
    if(estado.ate && r.data > estado.ate) return false;
    if(estado.cliente && r.cliente !== estado.cliente) return false;
    return true;
  });
}

function unicos(campo){
  const s = new Set(); BASE.forEach(function(r){ s.add(r[campo]); });
  return Array.from(s).sort(function(a,b){ return a.localeCompare(b,'pt-BR'); });
}

/* ============ agregação ============ */
function agrega(linhas, campo){
  const m = new Map();
  linhas.forEach(function(r){
    let a = m.get(r[campo]);
    if(!a){ a = {chave:r[campo], min:0, n:0, chamados:new Set()}; m.set(r[campo], a); }
    a.min += r.min; a.n++; a.chamados.add(r.demanda);
  });
  return Array.from(m.values()).map(function(a){
    return {chave:a.chave, min:a.min, n:a.n, chamados:a.chamados.size};
  });
}
function valor(a, metrica){ return metrica === 'horas' ? a.min : metrica === 'chamados' ? a.chamados : a.n; }
function fmtMetrica(v, metrica){ return metrica === 'horas' ? fmtH(v) : fmtN(v); }
function matriz(linhas, campoEnt, modo){
  const periodos = new Set(), ents = new Map();
  linhas.forEach(function(r){
    const p = chaveperiodo(r.data, modo);
    periodos.add(p);
    let e = ents.get(r[campoEnt]);
    if(!e){ e = {nome:r[campoEnt], cel:new Map(), min:0, n:0, chamados:new Set()}; ents.set(r[campoEnt], e); }
    let c = e.cel.get(p);
    if(!c){ c = {min:0, n:0, chamados:new Set()}; e.cel.set(p, c); }
    c.min += r.min; c.n++; c.chamados.add(r.demanda);
    e.min += r.min; e.n++; e.chamados.add(r.demanda);
  });
  return {periodos:Array.from(periodos).sort(), ents:Array.from(ents.values())};
}

/* ============ ledger ============ */
function desenhaLedger(tabela, linhas, campoEnt, modo, metrica, cor, clicavel, fixos){
  const m = matriz(linhas, campoEnt, modo);
  if(fixos) m.periodos = fixos;   // colunas fixas (ex.: os 12 meses do ano), mesmo as sem lançamento
  if(!m.ents.length){
    tabela.innerHTML = '<tbody><tr><td class="vazio"><strong>Nenhum lançamento</strong>Ajuste os filtros para ver dados aqui.</td></tr></tbody>';
    return;
  }
  function vCel(c){ return c ? (metrica==='horas'?c.min:metrica==='chamados'?c.chamados.size:c.n) : 0; }
  m.ents.sort(function(a,b){
    const va = metrica==='horas'?a.min:metrica==='chamados'?a.chamados.size:a.n;
    const vb = metrica==='horas'?b.min:metrica==='chamados'?b.chamados.size:b.n;
    return vb - va;
  });
  let maxCel = 0;
  m.ents.forEach(function(e){ e.cel.forEach(function(c){ const v = vCel(c); if(v > maxCel) maxCel = v; }); });

  const attr = cor === 'tec' ? ' data-tec="1"' : '';
  const corBolinha = cor === 'tec' ? 'var(--serie-2)' : 'var(--serie-1)';
  let h = '<thead><tr><th class="ent">'+(campoEnt === 'cliente' ? 'Cliente' : 'Técnico')+'</th>';
  m.periodos.forEach(function(p){
    const r = rotuloPeriodo(p, modo);
    h += '<th>'+esc(r.t)+(r.s?'<small>'+esc(r.s)+'</small>':'')+'</th>';
  });
  h += '<th class="total">Total<small>'+(metrica==='horas'?'no período':'distintos')+'</small></th></tr></thead><tbody>';

  const somaPer = new Map();
  m.ents.forEach(function(e){
    const totE = metrica==='horas'?e.min:metrica==='chamados'?e.chamados.size:e.n;
    const nome = clicavel
      ? '<button class="linha-nome" data-ent="'+esc(e.nome)+'" data-campo="'+campoEnt+'"><span class="bolinha" style="background:'+corBolinha+'"></span>'+esc(e.nome)+'</button>'
      : esc(e.nome);
    h += '<tr><td class="ent">'+nome+'</td>';
    m.periodos.forEach(function(p){
      const c = e.cel.get(p), v = vCel(c);
      if(c){
        let s = somaPer.get(p);
        if(!s){ s = {min:0, n:0, chamados:new Set()}; somaPer.set(p, s); }
        s.min += c.min; s.n += c.n; c.chamados.forEach(function(d){ s.chamados.add(d); });
      }
      const larg = maxCel ? Math.max(0, v/maxCel*100) : 0;
      h += '<td><span class="cel'+(v?'':' zero')+'"'+attr+'>'
         + (v ? '<span class="barra" style="width:calc('+larg.toFixed(1)+'% - 6px)"></span>' : '')
         + '<span class="v">'+fmtMetrica(v, metrica)+'</span></span></td>';
    });
    h += '<td class="total"><span class="cel"'+attr+'><span class="v">'+fmtMetrica(totE, metrica)+'</span></span></td></tr>';
  });

  h += '</tbody><tfoot><tr><td class="ent">Total · '+m.ents.length+(campoEnt==='cliente'?' clientes':' técnicos')+'</td>';
  m.periodos.forEach(function(p){
    const s = somaPer.get(p) || {min:0, n:0, chamados:new Set()};
    const v = metrica==='horas'?s.min:metrica==='chamados'?s.chamados.size:s.n;
    h += '<td><span class="cel"><span class="v">'+fmtMetrica(v, metrica)+'</span></span></td>';
  });
  const totFim = metrica==='horas'
    ? linhas.reduce(function(a,b){ return a+b.min; },0)
    : metrica==='chamados'
      ? new Set(linhas.map(function(r){ return r.demanda; })).size
      : linhas.length;
  h += '<td class="total"><span class="cel"><span class="v">'+fmtMetrica(totFim, metrica)+'</span></span></td></tr></tfoot>';
  tabela.innerHTML = h;
}

/* ============ rankings ============ */
function desenhaRank(el, linhas, campo, metrica, classe, limite){
  const todos = agrega(linhas, campo);
  const dados = todos.slice().sort(function(a,b){ return valor(b,metrica)-valor(a,metrica); }).slice(0, limite||10);
  const max = dados.length ? valor(dados[0], metrica) : 1;
  const totalGeral = todos.reduce(function(a,b){ return a+valor(b,metrica); },0) || 1;
  el.innerHTML = dados.map(function(d){
    const v = valor(d, metrica);
    const pct = (v/totalGeral*100).toFixed(1).replace('.',',');
    return '<div class="rank-item '+classe+'"><span class="rank-nome" title="'+esc(d.chave)+'">'+esc(d.chave)+'</span>'
      + '<span class="rank-trilho"><span class="rank-fill" style="width:'+(v/max*100).toFixed(1)+'%"></span></span>'
      + '<span class="rank-val">'+(metrica==='horas'?fmtH(v):fmtN(v))+' <em>'+pct+'%</em></span></div>';
  }).join('') || '<p class="nota">Sem dados no filtro atual.</p>';
}

/* ============ gráfico de área ============ */
function grafico(pontos, metrica){
  if(!pontos.length) return '<div class="vazio"><strong>Sem lançamentos</strong>Ajuste os filtros para ver o fluxo diário.</div>';
  const W = 1000, H = 280, eL = 52, eR = 14, eT = 16, eB = 42;
  const larg = W - eL - eR, alt = H - eT - eB;
  const max = Math.max.apply(null, pontos.map(function(p){ return p.v; }).concat([1]));
  const passo = pontos.length > 1 ? larg/(pontos.length-1) : 0;
  const x = function(i){ return eL + i*passo; };
  const y = function(v){ return eT + alt - (v/max)*alt; };

  let s = '<svg class="grafico" viewBox="0 0 '+W+' '+H+'" role="img" aria-label="Fluxo diário">'
    + '<defs><linearGradient id="deg" x1="0" y1="0" x2="0" y2="1">'
    + '<stop offset="0%" stop-color="var(--serie-1)" stop-opacity=".3"/><stop offset="100%" stop-color="var(--serie-1)" stop-opacity="0"/>'
    + '</linearGradient></defs>';

  pontos.forEach(function(p,i){
    if(p.fds) s += '<rect class="fds" x="'+(x(i)-passo/2).toFixed(1)+'" y="'+eT+'" width="'+Math.max(passo,6).toFixed(1)+'" height="'+alt+'" rx="4"/>';
  });
  for(let g = 0; g <= 4; g++){
    const v = max*g/4, yy = y(v);
    s += '<line class="malha" x1="'+eL+'" y1="'+yy.toFixed(1)+'" x2="'+(W-eR)+'" y2="'+yy.toFixed(1)+'"/>'
      + '<text class="eixo" x="'+(eL-10)+'" y="'+(yy+4).toFixed(1)+'" text-anchor="end">'+(metrica==='horas'?(v/60).toFixed(0)+'h':Math.round(v))+'</text>';
  }

  let d = '', a = '';
  pontos.forEach(function(p,i){
    const px = x(i), py = y(p.v);
    if(i === 0){ d = 'M'+px.toFixed(1)+' '+py.toFixed(1); a = 'M'+px.toFixed(1)+' '+py.toFixed(1); }
    else{
      const px0 = x(i-1), py0 = y(pontos[i-1].v), cx = (px0+px)/2;
      const seg = ' C'+cx.toFixed(1)+' '+py0.toFixed(1)+','+cx.toFixed(1)+' '+py.toFixed(1)+','+px.toFixed(1)+' '+py.toFixed(1);
      d += seg; a += seg;
    }
  });
  a += ' L'+x(pontos.length-1).toFixed(1)+' '+(eT+alt)+' L'+x(0).toFixed(1)+' '+(eT+alt)+' Z';
  s += '<path d="'+a+'" fill="url(#deg)"/><path class="linha-serie" d="'+d+'"/>';

  const salto = Math.ceil(pontos.length/14);
  pontos.forEach(function(p,i){
    const px = x(i), py = y(p.v);
    s += '<g><circle class="ponto" cx="'+px.toFixed(1)+'" cy="'+py.toFixed(1)+'" r="'+(pontos.length>20?2.6:3.6)+'"><title>'+esc(p.rot+' · '+p.detalhe)+'</title></circle>'
      + '<circle cx="'+px.toFixed(1)+'" cy="'+py.toFixed(1)+'" r="12" fill="transparent"><title>'+esc(p.rot+' · '+p.detalhe)+'</title></circle></g>';
    if(i % salto === 0 || i === pontos.length-1){
      s += '<text class="eixo" x="'+px.toFixed(1)+'" y="'+(H-16)+'" text-anchor="middle">'+esc(p.rot)+'</text>';
    }
  });
  return s + '</svg>';
}

/* ============ vistas ============ */
function icone(nome){
  const p = {
    relogio:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>',
    tickets:'<path d="M4 8a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v2a2 2 0 0 0 0 4v2a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-2a2 2 0 0 0 0-4z"/><path d="M13 6v12"/>',
    predio:'<path d="M3 21V6a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v15"/><path d="M15 11h4a2 2 0 0 1 2 2v8"/><path d="M7 8h4M7 12h4M7 16h4"/>',
    time:'<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/>',
    alvo:'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><circle cx="12" cy="12" r=".6" fill="currentColor"/>',
    onda:'<path d="M3 15l4-6 4 4 4-8 6 10"/>',
    concluido:'<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16 9.8"/>',
    ampulheta:'<path d="M6 2h12M6 22h12"/><path d="M7 2v4a5 5 0 0 0 10 0V2"/><path d="M7 22v-4a5 5 0 0 1 10 0v4"/>',
    entrar:'<path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><path d="M10 17l5-5-5-5M15 12H3"/>',
    online:'<circle cx="12" cy="12" r="3"/><path d="M6.3 17.7a8 8 0 0 1 0-11.4M17.7 6.3a8 8 0 0 1 0 11.4"/>',
    bloqueio:'<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>'
  }[nome];
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'+p+'</svg>';
}

function pintarResumo(linhas){
  const totMin = linhas.reduce(function(a,r){ return a+r.min; },0);
  const chamados = new Set(linhas.map(function(r){ return r.demanda; })).size;
  const clientes = new Set(linhas.map(function(r){ return r.cliente; })).size;
  const tecnicos = new Set(linhas.map(function(r){ return r.tecnico; })).size;
  const dias = new Set(linhas.map(function(r){ return r.data; })).size;
  const uteis = new Set(linhas.filter(function(r){ const d = dt(r.data).getDay(); return d!==0 && d!==6; }).map(function(r){ return r.data; })).size;

  document.getElementById('kpis').innerHTML = [
    ['relogio','t-laranja','Horas no período', fmtH(totMin), fmtHdec(totMin)+' h decimais'],
    ['tickets','t-azul','Chamados', String(chamados), linhas.length+' lançamentos'],
    ['predio','t-verde','Clientes atendidos', String(clientes), 'média '+fmtH(clientes?totMin/clientes:0)+' por cliente'],
    ['time','t-ambar','Técnicos ativos', String(tecnicos), 'média '+fmtH(tecnicos?totMin/tecnicos:0)+' por técnico'],
    ['alvo','t-alerta','Média por chamado', fmtH(chamados?totMin/chamados:0), 'por lançamento: '+fmtH(linhas.length?totMin/linhas.length:0)],
    ['onda','t-erro','Média por dia útil', fmtH(uteis?totMin/uteis:0), dias+' dias com lançamento']
  ].map(function(k){
    return '<div class="kpi"><div class="icone '+k[1]+'">'+icone(k[0])+'</div><div class="val n">'+k[3]+'</div>'
      + '<div class="rot">'+k[2]+'</div><div class="sub">'+esc(k[4])+'</div></div>';
  }).join('');

  const porSemana = new Map();
  linhas.forEach(function(r){
    const k = inicioSemana(r.data);
    let a = porSemana.get(k);
    if(!a){ a = {min:0, n:0, chamados:new Set(), clientes:new Set(), tecnicos:new Set()}; porSemana.set(k, a); }
    a.min += r.min; a.n++; a.chamados.add(r.demanda); a.clientes.add(r.cliente); a.tecnicos.add(r.tecnico);
  });
  const chaves = Array.from(porSemana.keys()).sort();
  const maxS = Math.max.apply(null, chaves.map(function(k){ return porSemana.get(k).min; }).concat([1]));
  let h = '<thead><tr><th class="ent">Indicador</th>';
  chaves.forEach(function(k){ const r = rotuloPeriodo(k,'semana'); h += '<th>'+r.t+'<small>'+r.s+'</small></th>'; });
  h += '<th class="total">Total</th></tr></thead><tbody>';
  const modelo = [
    ['Horas', function(a){ return fmtH(a.min); }, function(a){ return a.min/maxS; }, fmtH(linhas.reduce(function(x,r){return x+r.min;},0))],
    ['Chamados', function(a){ return fmtN(a.chamados.size); }, null, fmtN(new Set(linhas.map(function(r){return r.demanda;})).size)],
    ['Lançamentos', function(a){ return fmtN(a.n); }, null, fmtN(linhas.length)],
    ['Clientes', function(a){ return fmtN(a.clientes.size); }, null, fmtN(new Set(linhas.map(function(r){return r.cliente;})).size)],
    ['Técnicos', function(a){ return fmtN(a.tecnicos.size); }, null, fmtN(new Set(linhas.map(function(r){return r.tecnico;})).size)]
  ];
  modelo.forEach(function(lr){
    h += '<tr><td class="ent">'+lr[0]+'</td>';
    chaves.forEach(function(k){
      const a = porSemana.get(k);
      const barra = lr[2] ? '<span class="barra" style="width:calc('+(lr[2](a)*100).toFixed(1)+'% - 6px)"></span>' : '';
      h += '<td><span class="cel">'+barra+'<span class="v">'+lr[1](a)+'</span></span></td>';
    });
    h += '<td class="total"><span class="cel"><span class="v">'+lr[3]+'</span></span></td></tr>';
  });
  document.getElementById('tabSemanas').innerHTML = h + '</tbody>';
  document.getElementById('semanaNota').textContent = chaves.length + ' semanas · segunda a domingo';
  pintarMensal();

  desenhaRank(document.getElementById('rankClientes'), linhas, 'cliente', 'horas', 'cli', 999);
  desenhaRank(document.getElementById('rankTecnicos'), linhas, 'tecnico', 'horas', 'tec', 999);
  desenhaRank(document.getElementById('rankTipos'), linhas, 'tipo', 'horas', 'tipo', 999);
  desenhaRank(document.getElementById('rankCategorias'), linhas, 'categoria', 'chamados', 'cia', 999);
  function conta(campo){ return new Set(linhas.map(function(r){ return r[campo]; })).size; }
  document.getElementById('notaClientes').textContent = conta('cliente') + ' no período';
  document.getElementById('notaTecnicos').textContent = conta('tecnico') + ' no período';
  document.getElementById('notaTipos').textContent = conta('tipo') + ' tipos · por horas';
  document.getElementById('notaCategorias').textContent = conta('categoria') + ' categorias · por chamados';
}

/* Horas mensais por técnico: o ano inteiro (jan a dez) do ano escolhido, com os filtros de cliente,
   técnico, tipo e busca, mas sem o filtro de datas (o ano manda). */
function pintarMensal(){
  const tab = document.getElementById('tabMensal'); if(!tab) return;
  const salva = {de:estado.de, ate:estado.ate};
  estado.de = ''; estado.ate = '';
  let base; try{ base = filtrado(); } finally { estado.de = salva.de; estado.ate = salva.ate; }
  const anos = Array.from(new Set(BASE.map(function(r){ return r.data.slice(0,4); }))).sort().slice(-5);
  const padrao = (salva.ate || salva.de || '').slice(0,4);
  let ano = estado.anoMensal;
  if(anos.indexOf(ano) === -1) ano = anos.indexOf(padrao) !== -1 ? padrao : (anos[anos.length-1] || String(new Date().getFullYear()));
  document.getElementById('anoSeg').innerHTML = anos.map(function(a){
    return '<button data-v="'+a+'"'+(a===ano?' class="on"':'')+'>'+a+'</button>'; }).join('');
  const linhas = base.filter(function(r){ return r.data.slice(0,4) === ano && !INATIVOS.has(r.tecnico); });   // só técnicos ativos
  const meses = []; for(let i=1;i<=12;i++) meses.push(ano+'-'+String(i).padStart(2,'0'));
  desenhaLedger(tab, linhas, 'tecnico', 'mes', 'horas', 'tec', true, meses);
  tab.querySelectorAll('.barra').forEach(function(b){ b.remove(); });   // só os números: barras poluíam a tabela do ano
  const tecs = new Set(linhas.map(function(r){ return r.tecnico; })).size;
  const ini = BASE.reduce(function(m,r){ return !m || r.data < m ? r.data : m; }, '');
  const parcial = ini && ini > ano+'-01-01' ? ' · dados desde '+ddmm(ini)+'/'+ini.slice(0,4) : ' · jan a dez';
  document.getElementById('mensalNota').textContent = ano + ' · ' + tecs + (tecs===1?' técnico ativo':' técnicos ativos') + parcial;
}

function pintarClientes(linhas){
  desenhaLedger(document.getElementById('tabClientes'), linhas, 'cliente', estado.cPeriodo, estado.cMetrica, 'cli', true);
  pintarSolicitantes();
}

/* ============ quem mais solicita ============ */
/* O solicitante só chega para quem vê a operação inteira. */
function temSolicitantes(){ return ABERTURAS.some(function(r){ return r.requerente !== null; }); }

/* Agrupa as aberturas por quem pediu e cruza com os chamados (horas e resolução). */
function porSolicitante(aberturas){
  const chamados = new Map(CHAMADOS.map(function(c){ return [c.id, c]; }));
  const m = new Map();
  aberturas.forEach(function(r){
    if(!r.requerente || r.requerente === '—') return;
    let a = m.get(r.requerente);
    if(!a){ a = {nome:r.requerente, ids:new Set(), clientes:new Map(), categorias:new Map()}; m.set(r.requerente, a); }
    a.ids.add(r.id);
    a.clientes.set(r.cliente, (a.clientes.get(r.cliente) || 0) + 1);
    a.categorias.set(r.categoria, (a.categorias.get(r.categoria) || 0) + 1);
  });
  function maior(mapa){
    let k = null, v = 0;
    mapa.forEach(function(n, chave){ if(n > v){ v = n; k = chave; } });
    return k;
  }
  return Array.from(m.values()).map(function(a){
    const cs = Array.from(a.ids).map(function(id){ return chamados.get(id); }).filter(Boolean);
    const resol = valores(cs.filter(function(c){ return c.sResol !== null; }), 'sResol');
    const categoria = maior(a.categorias);
    return {
      nome: a.nome,
      cliente: maior(a.clientes),
      clientes: a.clientes.size,
      n: a.ids.size,
      min: cs.reduce(function(t,c){ return t + (c.sTrab || 0); }, 0) / 60,
      resol: mediana(resol),
      abertos: cs.filter(function(c){ return c.status < 5; }).length,
      categoria: categoria,
      catN: categoria ? a.categorias.get(categoria) : 0
    };
  });
}

function pintarSolicitantes(){
  const cartao = document.getElementById('cartaoSolicitantes');
  if(!temSolicitantes()){ cartao.hidden = true; return; }
  cartao.hidden = false;

  const aberturas = aberturasFiltradas();
  const lista = porSolicitante(aberturas);
  const semNome = aberturas.filter(function(r){ return !r.requerente || r.requerente === '—'; }).length;
  const total = lista.reduce(function(t,s){ return t + s.n; }, 0);
  const t = document.getElementById('tabSolicitantes');
  document.getElementById('notaSolicitantes').textContent = lista.length + ' solicitantes · ' + total + ' chamados'
    + (semNome ? ' · ' + semNome + ' sem solicitante' : '');

  if(!lista.length){
    t.innerHTML = '<tbody><tr><td><div class="vazio"><strong>Nenhum chamado aberto</strong>no período e cliente filtrados.</div></td></tr></tbody>';
    return;
  }
  const cols = [['nome','Solicitante',''], ['cliente','Cliente',''], ['n','Chamados','n'], ['pct','% do total','n'],
                ['min','Horas','n'], ['resol','Resolução','n'], ['abertos','Em aberto','n'], ['categoria','Mais pede','']];
  lista.forEach(function(s){ s.pct = total ? s.n / total * 100 : 0; });
  const o = estado.ordSol;
  const max = Math.max.apply(null, lista.map(function(s){ return s.n; }));
  const linhas = ordenar(lista, o).slice(0, 30);
  t.innerHTML = cabecalhoOrdenavel(cols, o) + '<tbody>' + linhas.map(function(s){
    return '<tr>'
      + '<td><button class="sol-nome" data-sol="' + esc(s.nome) + '" title="Ver as solicitações">' + esc(s.nome) + '</button></td>'
      + '<td><button class="linha-nome" data-campo="cliente" data-ent="' + esc(s.cliente) + '">' + esc(s.cliente) + '</button>'
        + (s.clientes > 1 ? ' <span class="etiqueta">+' + (s.clientes - 1) + '</span>' : '') + '</td>'
      + '<td class="n"><span class="sol-barra"><span style="width:' + (s.n / max * 100).toFixed(1) + '%"></span></span>' + s.n + '</td>'
      + '<td class="n">' + s.pct.toFixed(1).replace('.', ',') + '%</td>'
      + '<td class="n">' + fmtH(s.min) + '</td>'
      + '<td class="n">' + fmtDur(s.resol) + '</td>'
      + '<td class="n">' + (s.abertos || '—') + '</td>'
      + '<td title="' + esc(s.categoria) + '">' + esc(String(s.categoria || '—').split('>').pop().trim())
        + ' <span class="etiqueta">' + s.catN + '</span></td>'
      + '</tr>';
  }).join('') + '</tbody>';
  ligarOrdenacao(t, 'ordSol', ['nome', 'cliente', 'categoria']);
}

function pintarTecnicos(linhas){
  desenhaLedger(document.getElementById('tabTecnicos'), linhas, 'tecnico', estado.tPeriodo, estado.tMetrica, 'tec', true);

  const porTec = new Map();
  linhas.forEach(function(r){
    let a = porTec.get(r.tecnico);
    if(!a){ a = {nome:r.tecnico, min:0, n:0, chamados:new Set(), clientes:new Set(), dias:new Set(), pres:0}; porTec.set(r.tecnico, a); }
    a.min += r.min; a.n++; a.chamados.add(r.demanda); a.clientes.add(r.cliente); a.dias.add(r.data);
    if(String(r.tipo).indexOf('Presencial') > -1) a.pres += r.min;
  });
  const arr = Array.from(porTec.values()).map(function(a){
    return {nome:a.nome, min:a.min, n:a.n, chamados:a.chamados.size, clientes:a.clientes.size, dias:a.dias.size,
      media:a.chamados.size?a.min/a.chamados.size:0, diaria:a.dias.size?a.min/a.dias.size:0, pres:a.min?a.pres/a.min*100:0};
  });
  const o = estado.ordProd;
  arr.sort(function(a,b){ const x = a[o.col], y = b[o.col];
    return (typeof x === 'string' ? x.localeCompare(y,'pt-BR') : x-y) * o.dir; });
  const maxH = Math.max.apply(null, arr.map(function(a){ return a.min; }).concat([1]));

  const cols = [['nome','Técnico',''],['chamados','Chamados','n'],['n','Lançamentos','n'],['min','Horas','n'],
    ['media','Média/chamado','n'],['dias','Dias ativos','n'],['diaria','Média/dia','n'],['clientes','Clientes','n'],['pres','% presencial','n']];
  let h = '<thead><tr>' + cols.map(function(c){
    return '<th class="'+c[2]+'" data-ord="'+c[0]+'"'+(o.col===c[0]?' aria-sort="'+(o.dir<0?'descending':'ascending')+'"':'')+'>'+c[1]+'</th>';
  }).join('') + '</tr></thead><tbody>';
  arr.forEach(function(a){
    h += '<tr><td><div style="display:flex;align-items:center;gap:9px"><span class="bolinha" style="width:7px;height:7px;border-radius:50%;background:var(--serie-2);flex:0 0 7px"></span>'
      + esc(a.nome)+'</div><div style="margin-top:5px;height:5px;border-radius:999px;background:var(--campo);max-width:170px"><div style="height:100%;border-radius:999px;width:'
      + (a.min/maxH*100).toFixed(1)+'%;background:var(--serie-2)"></div></div></td>'
      + '<td class="n">'+a.chamados+'</td><td class="n">'+a.n+'</td><td class="n"><strong>'+fmtH(a.min)+'</strong></td>'
      + '<td class="n">'+fmtH(a.media)+'</td><td class="n">'+a.dias+'</td><td class="n">'+fmtH(a.diaria)
      + '</td><td class="n">'+a.clientes+'</td><td class="n">'+a.pres.toFixed(0)+'%</td></tr>';
  });
  const t = document.getElementById('tabProdutividade');
  t.innerHTML = h + '</tbody>';
  t.querySelectorAll('th[data-ord]').forEach(function(th){
    th.addEventListener('click', function(){
      const c = th.dataset.ord;
      estado.ordProd = {col:c, dir:(o.col===c ? -o.dir : (c==='nome'?1:-1))};
      pintar();
    });
  });
}

function pintarDiario(linhas){
  const porDia = new Map();
  linhas.forEach(function(r){
    let a = porDia.get(r.data);
    if(!a){ a = {min:0, n:0, chamados:new Set(), clientes:new Set(), tecnicos:new Set()}; porDia.set(r.data, a); }
    a.min += r.min; a.n++; a.chamados.add(r.demanda); a.clientes.add(r.cliente); a.tecnicos.add(r.tecnico);
  });
  const dias = Array.from(porDia.keys()).sort();
  const met = estado.dMetrica;
  const pontos = dias.map(function(d){
    const a = porDia.get(d), dow = dt(d).getDay();
    const v = met==='horas'?a.min:met==='chamados'?a.chamados.size:a.n;
    return {rot:ddmm(d), v:v, fds:(dow===0||dow===6),
      detalhe: fmtH(a.min)+' · '+a.chamados.size+' chamados · '+a.n+' lançamentos'};
  });
  document.getElementById('serieDiaria').innerHTML = grafico(pontos, met);

  let h = '<thead><tr><th>Dia</th><th class="n">Chamados</th><th class="n">Lançamentos</th><th class="n">Horas</th><th class="n">Clientes</th><th class="n">Técnicos</th><th class="n">Média/chamado</th></tr></thead><tbody>';
  let tm = 0, tn = 0;
  dias.forEach(function(d){
    const a = porDia.get(d); tm += a.min; tn += a.n;
    h += '<tr><td><strong>'+ddmm(d)+'</strong> <span class="etiqueta">'+DIAS[dt(d).getDay()]+'</span></td><td class="n">'+a.chamados.size
      + '</td><td class="n">'+a.n+'</td><td class="n"><strong>'+fmtH(a.min)+'</strong></td><td class="n">'+a.clientes.size
      + '</td><td class="n">'+a.tecnicos.size+'</td><td class="n">'+fmtH(a.min/a.chamados.size)+'</td></tr>';
  });
  h += '</tbody><tfoot><tr><td class="ent" style="position:static">Total</td><td class="n">'+new Set(linhas.map(function(r){return r.demanda;})).size
    + '</td><td class="n">'+tn+'</td><td class="n">'+fmtH(tm)+'</td><td class="n">—</td><td class="n">—</td><td class="n">—</td></tr></tfoot>';
  document.getElementById('tabDiaria').innerHTML = dias.length ? h : '<tbody><tr><td class="vazio"><strong>Sem lançamentos</strong>Ajuste os filtros.</td></tr></tbody>';
}

/* Ha horario de relogio nos dados? Depende de o export do GLPI trazer data com hora. */
function temHora(){ return BASE.some(function(r){ return r.hora !== null && r.hora !== undefined; }); }

function corCalor(p){
  if(p <= 0) return {fundo:'var(--campo)', texto:'var(--tinta-fraca)'};
  const pct = Math.round(12 + p*70);
  return {fundo:'color-mix(in srgb, var(--serie-1) '+pct+'%, transparent)', texto: p > .5 ? '#fff' : 'var(--tinta)'};
}
function mapaDeCalor(linhas, chaveLinha, rotulosLinha, chaveCol, rotuloCol, metrica){
  const cels = new Map(), cols = new Set();
  linhas.forEach(function(r){
    const c = chaveCol(r), l = chaveLinha(r), k = l+'|'+c;
    cols.add(c);
    let a = cels.get(k);
    if(!a){ a = {min:0, n:0, chamados:new Set()}; cels.set(k, a); }
    a.min += r.min; a.n++; a.chamados.add(r.demanda);
  });
  const listaCols = Array.from(cols).sort(function(a,b){ return String(a).localeCompare(String(b)); });
  function v(a){ return !a ? 0 : metrica==='horas'?a.min:metrica==='chamados'?a.chamados.size:a.n; }
  let max = 0;
  cels.forEach(function(a){ const x = v(a); if(x > max) max = x; });

  let h = '<table class="mapa"><thead><tr><th class="lado"></th>';
  listaCols.forEach(function(c){ h += '<th>'+esc(rotuloCol(c))+'</th>'; });
  h += '</tr></thead><tbody>';
  rotulosLinha.forEach(function(rl){
    h += '<tr><th class="lado">'+esc(rl.rot)+'</th>';
    listaCols.forEach(function(c){
      const a = cels.get(rl.chave+'|'+c), x = v(a);
      const cor = corCalor(max ? x/max : 0);
      h += '<td><span class="quadro" style="background:'+cor.fundo+';color:'+cor.texto+'" title="'+esc(rl.rot+' · '+rotuloCol(c)+': '+(a?fmtH(a.min)+', '+a.chamados.size+' chamados, '+a.n+' lançamentos':'sem registros'))+'">'
        + (x ? (metrica==='horas'?fmtH(x):x) : '·') + '</span></td>';
    });
    h += '</tr>';
  });
  return h + '</tbody></table>';
}

function pintarAberturas(){
  const bloco = document.getElementById('blocoAberturas');
  const dados = aberturasFiltradas();

  if(!ABERTURAS.length){
    bloco.innerHTML = '';
    return;
  }
  if(!dados.length){
    bloco.innerHTML = '<div class="cartao"><div class="cartao-topo"><h3>Abertura de chamados por hora</h3></div>'
      + '<div class="cartao-corpo"><div class="vazio"><strong>Sem chamados no filtro</strong>Ajuste o período ou o cliente.</div></div></div>';
    return;
  }

  const porHora = [];
  for(let i = 0; i < 24; i++) porHora.push(0);
  const dias = new Set();
  dados.forEach(function(r){ porHora[r.hora]++; dias.add(r.data); });

  const total = dados.length;
  const max = Math.max.apply(null, porHora.concat([1]));
  const pico = porHora.indexOf(max);

  /* Faixa de 3 horas mais movimentada: mais útil que a hora isolada para
     decidir escala de plantão. */
  let melhorIni = 0, melhorSoma = -1;
  for(let i = 0; i <= 21; i++){
    const s = porHora[i] + porHora[i+1] + porHora[i+2];
    if(s > melhorSoma){ melhorSoma = s; melhorIni = i; }
  }
  const hh = function(i){ return String(i).padStart(2,'0') + 'h'; };
  const comercial = porHora.slice(8, 18).reduce(function(a,b){ return a+b; }, 0);

  let h = '<div class="cartao">'
    + '<div class="cartao-topo"><h3>Abertura de chamados por hora</h3>'
    + '<span class="nota">' + total + ' chamados · ' + dias.size + ' dias</span></div>'
    + '<div class="cartao-corpo">'
    + '<div class="destaques">'
    +   '<div><div class="r">Hora de pico</div><div class="v">' + hh(pico) + '</div>'
    +     '<div class="s">' + max + ' chamados · ' + (max/total*100).toFixed(1).replace('.',',') + '% do total</div></div>'
    +   '<div><div class="r">Faixa mais movimentada</div><div class="v">' + hh(melhorIni) + '–' + hh(melhorIni+3) + '</div>'
    +     '<div class="s">' + melhorSoma + ' chamados · ' + (melhorSoma/total*100).toFixed(1).replace('.',',') + '% do total</div></div>'
    +   '<div><div class="r">Média por hora de pico</div><div class="v">' + (dias.size ? (max/dias.size).toFixed(1).replace('.',',') : '—') + '</div>'
    +     '<div class="s">chamados por dia às ' + hh(pico) + '</div></div>'
    +   '<div><div class="r">Dentro do horário comercial</div><div class="v">' + (comercial/total*100).toFixed(0) + '%</div>'
    +     '<div class="s">abertos entre 08h e 18h</div></div>'
    + '</div>'
    + '<div class="colunas colunas-hora">'
    + porHora.map(function(n, i){
        const ehPico = i === pico;
        const naFaixa = i >= melhorIni && i < melhorIni + 3;
        return '<div class="coluna' + (ehPico ? ' pico' : (naFaixa ? ' faixa' : '')) + '"'
          + ' title="' + esc(hh(i) + ': ' + n + ' chamados' + (dias.size ? ' · média de ' + (n/dias.size).toFixed(1) + ' por dia' : '')) + '">'
          + '<div class="marca">' + (n || '') + '</div>'
          + '<div class="campo"><div class="haste" style="height:' + (n/max*100).toFixed(1) + '%"></div></div>'
          + '<div class="base">' + String(i).padStart(2,'0') + '</div></div>';
      }).join('')
    + '</div>'
    + '<div class="legenda"><span><i style="background:var(--acao)"></i>Hora de pico</span>'
    + '<span><i style="background:var(--serie-1)"></i>Faixa mais movimentada</span>'
    + '<span><i style="background:var(--linha-forte)"></i>Demais horas</span></div>'
    + '<p class="nota" style="margin:12px 0 0;font-size:11.5px;color:var(--tinta-fraca)">'
    + 'Hora em que o chamado foi aberto no GLPI — quando o cliente pediu atendimento, '
    + 'diferente da hora em que a equipe lançou o tempo. Os filtros de técnico e tipo não se aplicam aqui.</p>'
    + '</div></div>';

  /* mapa hora x dia da semana das aberturas */
  const cels = new Map();
  let maxCel = 0;
  dados.forEach(function(r){
    const k = dt(r.data).getDay() + '|' + r.hora;
    const v = (cels.get(k) || 0) + 1;
    cels.set(k, v);
    if(v > maxCel) maxCel = v;
  });
  const ordem = [1,2,3,4,5,6,0];
  let m = '<table class="mapa"><thead><tr><th class="lado"></th>';
  for(let i = 0; i < 24; i++) m += '<th>' + String(i).padStart(2,'0') + '</th>';
  m += '</tr></thead><tbody>';
  ordem.forEach(function(d){
    m += '<tr><th class="lado">' + DIAS[d] + '</th>';
    for(let i = 0; i < 24; i++){
      const v = cels.get(d + '|' + i) || 0;
      const cor = corCalor(maxCel ? v/maxCel : 0);
      m += '<td><span class="quadro" style="background:' + cor.fundo + ';color:' + cor.texto + '" title="'
        + esc(DIAS[d] + ' às ' + hh(i) + ': ' + v + ' chamados') + '">' + (v || '·') + '</span></td>';
    }
    m += '</tr>';
  });
  m += '</tbody></table>';

  h += '<div class="cartao"><div class="cartao-topo"><h3>Quando os chamados chegam</h3>'
    + '<span class="nota">hora × dia da semana</span></div>'
    + '<div class="cartao-corpo"><div class="rolagem">' + m + '</div></div></div>';

  bloco.innerHTML = h;
}

function pintarHorarios(linhas){
  const met = estado.hMetrica;
  pintarAberturas();
  function medir(a){ return met==='horas'?a.min:met==='chamados'?a.chamados.size:a.n; }
  function fmtMed(v){ return met==='horas'?fmtH(v):String(v); }

  /* --- aviso sobre o campo de horario --- */
  const comHora = temHora();
  document.getElementById('avisoHora').innerHTML = comHora ? '' :
    '<div class="aviso-card"><span class="ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg></span>'
    + '<div><h4>O export atual não traz a hora do registro</h4>'
    + '<p>A coluna <code>Data</code> vem apenas como <code>31-07-2026</code>, sem horário, então não dá para dizer em que hora do dia os chamados se concentram. '
    + 'Se o GLPI puder exportar a data com hora (<code>31-07-2026 14:35</code>) ou uma coluna de abertura/criação, este painel monta sozinho a distribuição por hora e o cruzamento hora × dia da semana — é só carregar o novo arquivo. '
    + 'Enquanto isso, abaixo está a leitura de pico possível com os dados de hoje.</p></div></div>';

  /* --- colunas por dia da semana --- */
  const porDow = [0,1,2,3,4,5,6].map(function(){ return {min:0, n:0, chamados:new Set(), dias:new Set()}; });
  linhas.forEach(function(r){
    const d = dt(r.data).getDay(), a = porDow[d];
    a.min += r.min; a.n++; a.chamados.add(r.demanda); a.dias.add(r.data);
  });
  const ordem = [1,2,3,4,5,6,0];
  const maxDow = Math.max.apply(null, ordem.map(function(d){ return medir(porDow[d]); }).concat([1]));
  document.getElementById('colunasSemana').innerHTML = '<div class="colunas">'
    + ordem.map(function(d){
        const a = porDow[d], v = medir(a);
        const media = a.dias.size ? v/a.dias.size : 0;
        return '<div class="coluna'+((d===0||d===6)?' fds':'')+'" title="'+esc(DIAS[d]+': '+fmtH(a.min)+' · '+a.chamados.size+' chamados · '+a.n+' lançamentos · '+a.dias.size+' dias no período')+'">'
          + '<div class="marca">'+(v?fmtMed(v):'—')+'</div>'
          + '<div class="campo"><div class="haste" style="height:'+(v/maxDow*100).toFixed(1)+'%"></div></div>'
          + '<div class="base">'+DIAS[d]+'</div>'
          + '<div class="base" style="font-weight:400;font-size:10.5px">'+(a.dias.size?'~'+(met==='horas'?fmtH(media):media.toFixed(1).replace('.',','))+'/dia':'—')+'</div></div>';
      }).join('')
    + '</div>';

  /* --- distribuicao por hora, quando houver --- */
  const bloco = document.getElementById('blocoHoraDia');
  if(comHora){
    const porHora = [];
    for(let i = 0; i < 24; i++) porHora.push({min:0, n:0, chamados:new Set()});
    linhas.forEach(function(r){
      if(r.hora === null || r.hora === undefined) return;
      const a = porHora[r.hora];
      a.min += r.min; a.n++; a.chamados.add(r.demanda);
    });
    const maxH = Math.max.apply(null, porHora.map(medir).concat([1]));
    let hh = '<div class="cartao"><div class="cartao-topo"><h3>Distribuição por hora do dia</h3><span class="nota">registros lançados em cada faixa</span></div><div class="cartao-corpo"><div class="colunas">'
      + porHora.map(function(a,i){
          const v = medir(a);
          return '<div class="coluna" title="'+esc(String(i).padStart(2,'0')+'h: '+fmtH(a.min)+' · '+a.chamados.size+' chamados')+'">'
            + '<div class="campo"><div class="haste" style="height:'+(v/maxH*100).toFixed(1)+'%"></div></div>'
            + '<div class="base" style="font-size:10px">'+String(i).padStart(2,'0')+'</div></div>';
        }).join('')
      + '</div></div></div>';
    hh += '<div class="cartao"><div class="cartao-topo"><h3>Mapa de calor · hora por dia da semana</h3></div><div class="cartao-corpo"><div class="rolagem">'
      + mapaDeCalor(linhas, function(r){ return String(dt(r.data).getDay()); },
          ordem.map(function(d){ return {chave:String(d), rot:DIAS[d]}; }),
          function(r){ return String(r.hora).padStart(2,'0'); }, function(c){ return c+'h'; }, met)
      + '</div></div></div>';
    bloco.innerHTML = hh;
  } else {
    bloco.innerHTML = '';
  }

  /* --- mapa dia da semana x semana --- */
  document.getElementById('mapaCalor').innerHTML = mapaDeCalor(linhas,
    function(r){ return String(dt(r.data).getDay()); },
    ordem.map(function(d){ return {chave:String(d), rot:DIAS[d]}; }),
    function(r){ return inicioSemana(r.data); },
    function(c){ const x = rotuloPeriodo(c,'semana'); return x.s; }, met);
  document.getElementById('notaMapa').textContent = (met==='horas'?'horas':met==='chamados'?'chamados':'lançamentos') + ' por célula';

  /* --- picos --- */
  const porDia = new Map();
  linhas.forEach(function(r){
    let a = porDia.get(r.data);
    if(!a){ a = {min:0, n:0, chamados:new Set()}; porDia.set(r.data, a); }
    a.min += r.min; a.n++; a.chamados.add(r.demanda);
  });
  const picos = Array.from(porDia.entries()).map(function(e){ return {d:e[0], v:medir(e[1]), a:e[1]}; })
    .sort(function(a,b){ return b.v - a.v; }).slice(0,10);
  const maxP = picos.length ? picos[0].v : 1;
  document.getElementById('rankPicos').innerHTML = picos.map(function(p){
    return '<div class="rank-item"><span class="rank-nome">'+ddmm(p.d)+' · '+DIAS[dt(p.d).getDay()]+'</span>'
      + '<span class="rank-trilho"><span class="rank-fill" style="width:'+(p.v/maxP*100).toFixed(1)+'%"></span></span>'
      + '<span class="rank-val">'+fmtMed(p.v)+' <em>'+fmtH(p.a.min)+'</em></span></div>';
  }).join('') || '<p class="nota">Sem dados no filtro atual.</p>';

  /* --- faixas de duracao --- */
  const faixas = [
    {rot:'até 15 min', ok:function(m){ return m <= 15; }},
    {rot:'15 a 30 min', ok:function(m){ return m > 15 && m <= 30; }},
    {rot:'30 min a 1h', ok:function(m){ return m > 30 && m <= 60; }},
    {rot:'1h a 2h', ok:function(m){ return m > 60 && m <= 120; }},
    {rot:'2h a 4h', ok:function(m){ return m > 120 && m <= 240; }},
    {rot:'acima de 4h', ok:function(m){ return m > 240; }}
  ].map(function(f){
    const sel = linhas.filter(function(r){ return f.ok(r.min); });
    return {rot:f.rot, n:sel.length, min:sel.reduce(function(a,r){ return a+r.min; },0)};
  });
  const totalF = linhas.length || 1;
  const maxF = Math.max.apply(null, faixas.map(function(f){ return f.n; }).concat([1]));
  document.getElementById('rankFaixas').innerHTML = faixas.map(function(f){
    return '<div class="rank-item cia"><span class="rank-nome">'+f.rot+'</span>'
      + '<span class="rank-trilho"><span class="rank-fill" style="width:'+(f.n/maxF*100).toFixed(1)+'%"></span></span>'
      + '<span class="rank-val">'+f.n+' <em>'+(f.n/totalF*100).toFixed(1).replace('.',',')+'%</em></span></div>';
  }).join('');
}

function pintarDetalhes(linhas){
  const o = estado.ordDet;
  const arr = linhas.slice().sort(function(a,b){
    const x = a[o.col], y = b[o.col];
    return (typeof x === 'string' ? x.localeCompare(y,'pt-BR') : x-y) * o.dir;
  });
  const lim = arr.slice(0, 400);
  document.getElementById('detalhesNota').textContent = arr.length + ' lançamentos' + (arr.length > 400 ? ' · exibindo os 400 primeiros — refine os filtros ou exporte' : '');
  const cols = [['demanda','Chamado','n'],['data','Data',''],['cliente','Cliente',''],['tecnico','Técnico',''],
    ['tipo','Tipo',''],['categoria','Categoria',''],['min','Tempo','n'],['atividade','Atividade','']];
  let h = '<thead><tr>'+cols.map(function(c){
    return '<th class="'+c[2]+'" data-ord="'+c[0]+'"'+(o.col===c[0]?' aria-sort="'+(o.dir<0?'descending':'ascending')+'"':'')+'>'+c[1]+'</th>';
  }).join('')+'</tr></thead><tbody>';
  lim.forEach(function(r){
    h += '<tr class="clicavel" data-chamado="'+r.demanda+'" title="Abrir o chamado"><td class="n"><span class="link-chamado">#'+r.demanda+'</span></td><td class="n">'+ddmm(r.data)+'</td><td>'+esc(r.cliente)+'</td><td>'+esc(r.tecnico)
      + '</td><td><span class="etiqueta '+classeTipo(r.tipo)+'">'+esc(r.tipo)+'</span></td><td>'+esc(r.categoria)
      + '</td><td class="n">'+fmtH(r.min)+'</td><td class="desc">'+esc(r.atividade)+'</td></tr>';
  });
  const totMin = arr.reduce(function(a,r){ return a+r.min; },0);
  if(arr.length) h += '</tbody><tfoot><tr><td colspan="6"><strong>Total · '+arr.length+' lançamentos</strong></td>'
    + '<td class="n">'+fmtH(totMin)+'</td><td></td></tr></tfoot>';
  pintarSomatorio(arr, totMin);
  const t = document.getElementById('tabDetalhes');
  t.innerHTML = arr.length ? h : '<tbody><tr><td class="vazio"><strong>Nada encontrado</strong>Tente outro termo de busca ou limpe os filtros.</td></tr></tbody>';
  t.querySelectorAll('th[data-ord]').forEach(function(th){
    th.addEventListener('click', function(){
      const c = th.dataset.ord;
      estado.ordDet = {col:c, dir:(o.col===c ? -o.dir : (c==='data'||c==='min'||c==='demanda' ? -1 : 1))};
      pintar();
    });
  });
}

/* Soma de horas do filtro atual, com a quebra por tipo de atendimento. */
function pintarSomatorio(linhas, totMin){
  const el = document.getElementById('somatorio');
  if(!linhas.length){ el.innerHTML = ''; return; }
  const chamados = new Set(linhas.map(function(r){ return r.demanda; })).size;
  const porTipo = agrega(linhas, 'tipo').sort(function(a,b){ return b.min - a.min; });
  let h = '<div class="soma-total"><div class="r">Total de horas</div><div class="v n">'+fmtH(totMin)+'</div>'
    + '<div class="s n">'+fmtHdec(totMin)+' h decimais · '+linhas.length+' lançamentos · '+chamados+' chamados</div></div>';
  h += '<div class="soma-tipos">' + porTipo.map(function(a){
    return '<div class="soma-tipo"><span class="etiqueta '+classeTipo(a.chave)+'">'+esc(a.chave)+'</span>'
      + '<span class="v n">'+fmtH(a.min)+'</span><span class="s n">'+(totMin ? (a.min/totMin*100).toFixed(1).replace('.',',') : '0')+'% · '+a.n+' lanç.</span></div>';
  }).join('') + '</div>';
  el.innerHTML = h;
}

/* ============ tempo de resolução ============ */
/* Registro -> 1º atendimento -> solução -> fechamento, chamado a chamado.
   O período vale pela data de abertura; tipo não se aplica, porque o tipo é
   da tarefa e um chamado pode ter tarefas de vários tipos. */
const SITUACOES = {1:'Novo', 2:'Em atendimento', 3:'Planejado', 4:'Pendente', 5:'Solucionado', 6:'Fechado'};
function chamadosFiltrados(){
  const b = estado.busca.trim().toLowerCase();
  return CHAMADOS.filter(function(c){
    if(estado.de && c.data < estado.de) return false;
    if(estado.ate && c.data > estado.ate) return false;
    if(estado.cliente && c.cliente !== estado.cliente) return false;
    if(estado.tecnico && c.tecnicos.indexOf(estado.tecnico) === -1) return false;
    if(b){
      const alvo = (c.id+' '+c.titulo+' '+c.cliente+' '+c.categoria+' '+c.tecnicos.join(' ')).toLowerCase();
      if(alvo.indexOf(b) === -1) return false;
    }
    return true;
  });
}
function noFiltroSituacao(lista){
  if(estado.rSituacao === 'resolvidos') return lista.filter(function(c){ return c.sResol !== null; });
  if(estado.rSituacao === 'abertos') return lista.filter(function(c){ return c.status < 5; });
  return lista;
}
function valores(lista, campo){
  return lista.map(function(c){ return c[campo]; }).filter(function(v){ return v !== null && v !== undefined; });
}
function media(v){ return v.length ? v.reduce(function(a,b){ return a+b; },0)/v.length : null; }
function mediana(v){
  if(!v.length) return null;
  const o = v.slice().sort(function(a,b){ return a-b; }), m = Math.floor(o.length/2);
  return o.length % 2 ? o[m] : (o[m-1]+o[m])/2;
}
/* Duração legível em qualquer escala: minutos, horas ou dias. */
function fmtDur(seg){
  if(seg === null || seg === undefined) return '—';
  const min = Math.round(seg/60);
  if(min < 1) return '< 1 min';
  if(min < 60) return min + ' min';
  const h = Math.floor(min/60);
  if(h < 24) return h + 'h' + String(min%60).padStart(2,'0');
  const d = Math.floor(h/24);
  return d + (d === 1 ? ' dia ' : ' dias ') + (h%24) + 'h';
}
function fmtDataHora(s){ return s ? ddmm(s.slice(0,10)) + ' ' + s.slice(11,16) : '—'; }
function etiquetaSituacao(c){
  const classe = c.status >= 5 ? 'ok' : c.status === 4 ? 'extra' : 'info';
  return '<span class="etiqueta '+classe+'">'+esc(SITUACOES[c.status] || '—')+'</span>';
}
const FAIXAS_DUR = [
  {rot:'até 1h',          max:3600},
  {rot:'1h a 4h',         max:4*3600},
  {rot:'4h a 8h',         max:8*3600},
  {rot:'8h a 24h',        max:24*3600},
  {rot:'1 a 3 dias',      max:3*86400},
  {rot:'3 a 7 dias',      max:7*86400},
  {rot:'mais de 7 dias',  max:Infinity}
];
function desenhaFaixasDur(el, segs, classe){
  if(!segs.length){ el.innerHTML = '<p class="nota">Nenhum chamado nesta situação.</p>'; return; }
  const cont = FAIXAS_DUR.map(function(){ return 0; });
  segs.forEach(function(s){
    for(let i = 0; i < FAIXAS_DUR.length; i++){ if(s <= FAIXAS_DUR[i].max){ cont[i]++; break; } }
  });
  const max = Math.max.apply(null, cont.concat([1]));
  el.innerHTML = FAIXAS_DUR.map(function(f, i){
    return '<div class="rank-item '+classe+'"><span class="rank-nome">'+f.rot+'</span>'
      + '<span class="rank-trilho"><span class="rank-fill" style="width:'+(cont[i]/max*100).toFixed(1)+'%"></span></span>'
      + '<span class="rank-val">'+cont[i]+' <em>'+(cont[i]/segs.length*100).toFixed(1).replace('.',',')+'%</em></span></div>';
  }).join('');
}
/* Cabeçalho ordenável: clica uma vez desce, clica de novo sobe. */
function cabecalhoOrdenavel(cols, o){
  return '<thead><tr>' + cols.map(function(c){
    return '<th class="'+c[2]+'" data-ord="'+c[0]+'"'+(o.col===c[0]?' aria-sort="'+(o.dir<0?'descending':'ascending')+'"':'')+'>'+c[1]+'</th>';
  }).join('') + '</tr></thead>';
}
function ligarOrdenacao(tabela, chaveEstado, textuais){
  const o = estado[chaveEstado];
  tabela.querySelectorAll('th[data-ord]').forEach(function(th){
    th.addEventListener('click', function(){
      const c = th.dataset.ord;
      estado[chaveEstado] = {col:c, dir:(o.col===c ? -o.dir : (textuais.indexOf(c) > -1 ? 1 : -1))};
      pintar();
    });
  });
}
/* Vazios sempre no fim, qualquer que seja o sentido. */
function ordenar(lista, o){
  return lista.slice().sort(function(a,b){
    const x = a[o.col], y = b[o.col];
    const vx = x === null || x === undefined, vy = y === null || y === undefined;
    if(vx || vy) return vx === vy ? 0 : vx ? 1 : -1;
    return (typeof x === 'string' ? x.localeCompare(y,'pt-BR') : x-y) * o.dir;
  });
}

function pintarResolucao(){
  const vazio = document.getElementById('resVazio'), conteudo = document.getElementById('resConteudo');
  if(!CHAMADOS.length){
    vazio.innerHTML = '<div class="cartao"><div class="cartao-corpo"><div class="vazio"><strong>Disponível com o banco do GLPI</strong>'
      + 'O tempo de resolução precisa das datas de abertura, solução e fechamento de cada chamado, que só vêm da leitura direta do GLPI.</div></div></div>';
    conteudo.hidden = true;
    return;
  }
  vazio.innerHTML = ''; conteudo.hidden = false;

  const lista = chamadosFiltrados();
  const resolvidos = lista.filter(function(c){ return c.sResol !== null; });
  const abertos = lista.filter(function(c){ return c.status < 5; });
  const vAtend = valores(lista, 'sAtend');
  const vTrab = lista.map(function(c){ return c.sTrab; }).filter(function(s){ return s > 0; });
  const vResol = valores(resolvidos, 'sResol');
  const vFech = valores(lista, 'sFech');
  const maisAntigo = abertos.reduce(function(a,c){ return Math.max(a, c.sIdade || 0); }, 0);

  document.getElementById('resKpis').innerHTML = [
    ['tickets','t-azul','Chamados abertos no período', String(lista.length), resolvidos.length+' resolvidos · '+abertos.length+' em andamento'],
    ['relogio','t-ambar','Registro → 1º atendimento', fmtDur(mediana(vAtend)), 'mediana · média '+fmtDur(media(vAtend))],
    ['alvo','t-laranja','Tempo de atendimento', fmtDur(media(vTrab)), 'média lançada por chamado · mediana '+fmtDur(mediana(vTrab))],
    ['onda','t-verde','Registro → solução', fmtDur(mediana(vResol)), 'mediana · média '+fmtDur(media(vResol))],
    ['concluido','t-azul','Solução → fechamento', fmtDur(mediana(vFech)), 'mediana · média '+fmtDur(media(vFech))],
    ['ampulheta','t-erro','Ainda em aberto', String(abertos.length), abertos.length ? 'o mais antigo há '+fmtDur(maisAntigo) : 'nenhum pendente']
  ].map(function(k){
    return '<div class="kpi"><div class="icone '+k[1]+'">'+icone(k[0])+'</div><div class="val n">'+esc(k[3])+'</div>'
      + '<div class="rot">'+k[2]+'</div><div class="sub">'+esc(k[4])+'</div></div>';
  }).join('');

  /* --- jornada: as quatro etapas lado a lado --- */
  const marcos = [
    {rot:'Registro', s:lista.length+' chamados'},
    {rot:'1º atendimento', s:vAtend.length+' com tarefa'},
    {rot:'Solução', s:resolvidos.length+' solucionados'},
    {rot:'Fechamento', s:vFech.length+' fechados'}
  ];
  const vAtendSol = resolvidos.filter(function(c){ return c.sAtend !== null; })
    .map(function(c){ return Math.max(0, c.sResol - c.sAtend); });
  const trechos = [
    {med:mediana(vAtend), avg:media(vAtend), rot:'espera até começar'},
    {med:mediana(vAtendSol), avg:media(vAtendSol), rot:'do atendimento à solução',
     extra:'trabalho lançado: '+fmtDur(media(vTrab))+' em média'},
    {med:mediana(vFech), avg:media(vFech), rot:'aguardando fechamento'}
  ];
  let j = '<div class="jornada">';
  marcos.forEach(function(m, i){
    j += '<div class="jor-marco"><span class="jor-ponto"></span><div class="jor-rot">'+m.rot+'</div><div class="jor-sub">'+esc(m.s)+'</div></div>';
    if(i < trechos.length){
      const t = trechos[i];
      j += '<div class="jor-trecho"><div class="jor-dur n">'+fmtDur(t.med)+'</div><div class="jor-linha"></div>'
        + '<div class="jor-sub">'+t.rot+'</div><div class="jor-sub">média '+fmtDur(t.avg)+'</div>'
        + (t.extra ? '<div class="jor-sub jor-extra">'+esc(t.extra)+'</div>' : '') + '</div>';
    }
  });
  j += '</div>';
  j += '<div class="jor-total">Do registro à solução: <strong>'+fmtDur(mediana(vResol))+'</strong> na mediana · <strong>'+fmtDur(media(vResol))+'</strong> na média</div>';
  document.getElementById('resJornada').innerHTML = j;
  document.getElementById('resNotaJornada').textContent = rotuloIntervalo();

  desenhaFaixasDur(document.getElementById('resFaixas'), vResol, '');
  document.getElementById('resNotaFaixas').textContent = vResol.length + ' resolvidos';
  desenhaFaixasDur(document.getElementById('resIdade'), valores(abertos, 'sIdade'), 'tec');
  document.getElementById('resNotaIdade').textContent = abertos.length + ' em andamento';

  /* --- por grupo --- */
  const campo = estado.rAgrupar;
  const grupos = new Map();
  lista.forEach(function(c){
    const chaves = campo === 'tecnico' ? (c.tecnicos.length ? c.tecnicos : ['Sem técnico']) : [c[campo]];
    chaves.forEach(function(k){
      let g = grupos.get(k);
      if(!g){ g = {nome:k, itens:[]}; grupos.set(k, g); }
      g.itens.push(c);
    });
  });
  const linhasG = Array.from(grupos.values()).map(function(g){
    const res = g.itens.filter(function(c){ return c.sResol !== null; });
    const trab = g.itens.map(function(c){ return c.sTrab; }).filter(function(s){ return s > 0; });
    return {nome:g.nome, n:g.itens.length, res:res.length,
      abertos:g.itens.filter(function(c){ return c.status < 5; }).length,
      atend:mediana(valores(g.itens, 'sAtend')), trab:media(trab),
      resolMed:mediana(valores(res, 'sResol')), resolAvg:media(valores(res, 'sResol'))};
  });
  const rotGrupo = {cliente:'Cliente', tecnico:'Técnico', categoria:'Categoria'}[campo];
  const colsG = [['nome',rotGrupo,''],['n','Chamados','n'],['res','Resolvidos','n'],['abertos','Em aberto','n'],
    ['atend','Até 1º atend.<small>mediana</small>','n'],['trab','Atendimento<small>média lançada</small>','n'],
    ['resolMed','Até solução<small>mediana</small>','n'],['resolAvg','Até solução<small>média</small>','n']];
  let h = cabecalhoOrdenavel(colsG, estado.ordResGrupo) + '<tbody>';
  ordenar(linhasG, estado.ordResGrupo).forEach(function(g){
    h += '<tr><td>'+esc(g.nome)+'</td><td class="n">'+g.n+'</td><td class="n">'+g.res+'</td><td class="n">'+fmtN(g.abertos)+'</td>'
      + '<td class="n">'+fmtDur(g.atend)+'</td><td class="n">'+fmtDur(g.trab)+'</td>'
      + '<td class="n"><strong>'+fmtDur(g.resolMed)+'</strong></td><td class="n">'+fmtDur(g.resolAvg)+'</td></tr>';
  });
  const tG = document.getElementById('tabResGrupo');
  tG.innerHTML = linhasG.length ? h + '</tbody>' : '<tbody><tr><td class="vazio"><strong>Nenhum chamado</strong>Ajuste os filtros.</td></tr></tbody>';
  ligarOrdenacao(tG, 'ordResGrupo', ['nome']);

  /* --- chamado a chamado --- */
  const sel = noFiltroSituacao(lista).map(function(c){
    return Object.assign({}, c, {tec:c.tecnicos[0] || '', resol:c.sResol !== null ? c.sResol : (c.status < 5 ? c.sIdade : null)});
  });
  const arr = ordenar(sel, estado.ordResCham);
  const colsC = [['id','Chamado','n'],['titulo','Título',''],['cliente','Cliente',''],['tec','Técnico',''],
    ['aberto','Registro','n'],['sAtend','1º atendimento','n'],['sTrab','Atendimento','n'],
    ['resol','Solução','n'],['sFech','Fechamento','n'],['status','Situação','']];
  h = cabecalhoOrdenavel(colsC, estado.ordResCham) + '<tbody>';
  arr.slice(0, 400).forEach(function(c){
    const tec = c.tecnicos.length ? esc(c.tecnicos[0]) + (c.tecnicos.length > 1 ? ' <span class="aud-fraco">+'+(c.tecnicos.length-1)+'</span>' : '') : '—';
    const resol = c.sResol !== null
      ? '<span title="'+esc('Solucionado em '+fmtDataHora(c.solucao))+'">'+fmtDur(c.sResol)+'</span>'
      : c.status < 5 ? '<span class="aud-fraco" title="ainda sem solução">aberto há '+fmtDur(c.sIdade)+'</span>' : '—';
    h += '<tr class="clicavel" data-chamado="'+c.id+'"><td class="n"><span class="link-chamado">#'+c.id+'</span></td><td class="desc" title="'+esc(c.titulo)+'">'+esc(c.titulo)+'</td><td>'+esc(c.cliente)+'</td>'
      + '<td title="'+esc(c.tecnicos.join(', '))+'">'+tec+'</td><td class="n">'+fmtDataHora(c.aberto)+'</td>'
      + '<td class="n" title="'+esc(c.inicio ? 'Primeira tarefa em '+fmtDataHora(c.inicio) : 'sem tarefa lançada')+'">'+fmtDur(c.sAtend)+'</td>'
      + '<td class="n">'+(c.sTrab ? fmtDur(c.sTrab) : '—')+'</td><td class="n">'+resol+'</td>'
      + '<td class="n" title="'+esc(c.fechamento ? 'Fechado em '+fmtDataHora(c.fechamento) : '')+'">'+fmtDur(c.sFech)+'</td>'
      + '<td>'+etiquetaSituacao(c)+'</td></tr>';
  });
  const tC = document.getElementById('tabResChamados');
  tC.innerHTML = arr.length ? h + '</tbody>' : '<tbody><tr><td class="vazio"><strong>Nenhum chamado</strong>Ajuste os filtros ou a situação.</td></tr></tbody>';
  ligarOrdenacao(tC, 'ordResCham', ['titulo','cliente','tec']);
  document.getElementById('resNotaChamados').textContent = arr.length + ' chamados'
    + (arr.length > 400 ? ' · exibindo 400 — exporte para ver todos' : '');

  document.getElementById('subTitulo').textContent = lista.length
    ? 'Chamados registrados no período · ' + lista.length + ' chamados · ' + resolvidos.length + ' resolvidos'
    : 'Nenhum chamado registrado no filtro atual';
}

/* ============ gaveta do solicitante ============ */
/* Os chamados que a pessoa abriu no período (e no cliente, se filtrado). */
function abrirSolicitante(nome){
  const chamados = new Map(CHAMADOS.map(function(c){ return [c.id, c]; }));
  const abs = aberturasFiltradas().filter(function(r){ return r.requerente === nome; });
  const lista = abs.map(function(r){
    return chamados.get(r.id) || {id:r.id, titulo:'—', cliente:r.cliente, categoria:r.categoria, status:0,
                                   aberto:r.data, tecnicos:[], sTrab:0, sResol:null, sIdade:null};
  }).sort(function(a,b){ return String(b.aberto).localeCompare(String(a.aberto)); });
  const resolvidos = lista.filter(function(c){ return c.sResol !== null; });
  const abertos = lista.filter(function(c){ return c.status && c.status < 5; });
  const totSeg = lista.reduce(function(t,c){ return t + (c.sTrab || 0); }, 0);

  document.getElementById('gavetaTitulo').textContent = nome;
  const clientes = Array.from(new Set(lista.map(function(c){ return c.cliente; })));
  document.getElementById('gavetaSub').textContent = 'Solicitante · ' + clientes.join(', ') + ' · ' + rotuloIntervalo();

  let h = '<div class="mini">'
    + '<div><div class="r">Chamados</div><div class="v n">' + lista.length + '</div></div>'
    + '<div><div class="r">Horas</div><div class="v n">' + fmtH(totSeg / 60) + '</div></div>'
    + '<div><div class="r">Resolução</div><div class="v n">' + fmtDur(mediana(valores(resolvidos, 'sResol'))) + '</div></div>'
    + '<div><div class="r">Em aberto</div><div class="v n">' + abertos.length + '</div></div></div>';

  const cats = new Map();
  lista.forEach(function(c){ cats.set(c.categoria, (cats.get(c.categoria) || 0) + 1); });
  const topCats = Array.from(cats.entries()).sort(function(a,b){ return b[1] - a[1]; }).slice(0, 6);
  if(topCats.length){
    h += '<div class="cartao"><div class="cartao-topo"><h3>O que mais pede</h3></div><div class="cartao-corpo"><div class="rank">'
      + topCats.map(function(c){
          return '<div class="rank-item cia"><span class="rank-nome" title="' + esc(c[0]) + '">' + esc(String(c[0]).split('>').pop().trim()) + '</span>'
            + '<span class="rank-trilho"><span class="rank-fill" style="width:' + (c[1] / topCats[0][1] * 100).toFixed(1) + '%"></span></span>'
            + '<span class="rank-val">' + c[1] + ' <em>' + (c[1] / lista.length * 100).toFixed(0) + '%</em></span></div>';
        }).join('')
      + '</div></div></div>';
  }

  h += '<div class="cartao"><div class="cartao-topo"><h3>Solicitações</h3><div class="ferramentas"><span class="nota">clique para abrir o chamado</span>'
    + '<button class="bt bt-mini" data-exp-sol="pdf" data-nome="' + esc(nome) + '">PDF</button>'
    + '<button class="bt bt-mini" data-exp-sol="csv" data-nome="' + esc(nome) + '">CSV</button></div></div>'
    + '<div class="cartao-corpo"><div class="rolagem"><table class="simples"><thead><tr>'
    + '<th class="n">Chamado</th><th>Título</th><th class="n">Registro</th><th class="n">Solução</th><th>Situação</th></tr></thead><tbody>'
    + lista.map(function(c){
        const resol = c.sResol !== null ? fmtDur(c.sResol)
          : (c.status && c.status < 5 ? '<span class="aud-fraco">aberto há ' + fmtDur(c.sIdade) + '</span>' : '—');
        return '<tr class="clicavel" data-chamado="' + c.id + '"><td class="n"><span class="link-chamado">#' + c.id + '</span></td>'
          + '<td class="desc" title="' + esc(c.titulo) + '">' + esc(c.titulo) + '</td>'
          + '<td class="n">' + (String(c.aberto).length > 10 ? fmtDataHora(c.aberto) : ddmm(c.aberto)) + '</td>'
          + '<td class="n">' + resol + '</td>'
          + '<td>' + (c.status ? etiquetaSituacao(c) : '—') + '</td></tr>';
      }).join('')
    + '</tbody></table></div></div></div>';

  document.getElementById('gavetaCorpo').innerHTML = h;
  document.getElementById('gaveta').hidden = false;
}
document.addEventListener('click', function(e){
  const b = e.target.closest('[data-sol]');
  if(b) abrirSolicitante(b.dataset.sol);
});

/* ============ gaveta ============ */
function abrirGaveta(campo, nome){
  const linhas = filtrado().filter(function(r){ return r[campo] === nome; });
  const totMin = linhas.reduce(function(a,r){ return a+r.min; },0);
  const chamados = new Set(linhas.map(function(r){ return r.demanda; })).size;
  document.getElementById('gavetaTitulo').textContent = nome;
  document.getElementById('gavetaSub').textContent = (campo==='cliente'?'Cliente':'Técnico') + ' · ' + rotuloIntervalo();

  let h = '<div class="mini">'
    + '<div><div class="r">Horas</div><div class="v n">'+fmtH(totMin)+'</div></div>'
    + '<div><div class="r">Chamados</div><div class="v n">'+chamados+'</div></div>'
    + '<div><div class="r">Lançamentos</div><div class="v n">'+linhas.length+'</div></div>'
    + '<div><div class="r">Média/chamado</div><div class="v n">'+fmtH(chamados?totMin/chamados:0)+'</div></div></div>';

  const porSem = new Map();
  linhas.forEach(function(r){
    const k = inicioSemana(r.data);
    let a = porSem.get(k);
    if(!a){ a = {min:0, chamados:new Set(), n:0}; porSem.set(k,a); }
    a.min += r.min; a.n++; a.chamados.add(r.demanda);
  });
  const sems = Array.from(porSem.keys()).sort();
  const maxS = Math.max.apply(null, sems.map(function(k){ return porSem.get(k).min; }).concat([1]));
  h += '<div class="cartao"><div class="cartao-topo"><h3>Semana a semana</h3></div><div class="cartao-corpo"><div class="rank">'
    + sems.map(function(k){
        const a = porSem.get(k), r = rotuloPeriodo(k,'semana');
        return '<div class="rank-item '+(campo==='cliente'?'':'tec')+'"><span class="rank-nome">'+r.t+' · '+r.s+'</span>'
          + '<span class="rank-trilho"><span class="rank-fill" style="width:'+(a.min/maxS*100).toFixed(1)+'%"></span></span>'
          + '<span class="rank-val">'+fmtH(a.min)+' <em>'+a.chamados.size+' ch.</em></span></div>';
      }).join('')
    + '</div></div></div>';

  function bloco(titulo, campo2, metrica, classe){
    const dados = agrega(linhas, campo2).sort(function(a,b){ return valor(b,metrica)-valor(a,metrica); }).slice(0,8);
    const max = dados.length ? valor(dados[0], metrica) : 1;
    return '<div class="cartao"><div class="cartao-topo"><h3>'+titulo+'</h3></div><div class="cartao-corpo"><div class="rank">'
      + dados.map(function(d){
          const v = valor(d, metrica);
          return '<div class="rank-item '+classe+'"><span class="rank-nome" title="'+esc(d.chave)+'">'+esc(d.chave)+'</span>'
            + '<span class="rank-trilho"><span class="rank-fill" style="width:'+(v/max*100).toFixed(1)+'%"></span></span>'
            + '<span class="rank-val">'+(metrica==='horas'?fmtH(v):fmtN(v))+'</span></div>';
        }).join('')
      + '</div></div></div>';
  }
  if(campo === 'cliente' && temSolicitantes()){
    const abs = ABERTURAS.filter(function(r){
      return r.cliente === nome && (!estado.de || r.data >= estado.de) && (!estado.ate || r.data <= estado.ate);
    });
    const sols = porSolicitante(abs).sort(function(a,b){ return b.n - a.n; });
    const totSol = sols.reduce(function(t,s){ return t + s.n; }, 0);
    if(sols.length){
      h += '<div class="cartao"><div class="cartao-topo"><h3>Quem mais solicita</h3><span class="nota">'
        + totSol + ' chamados abertos · ' + sols.length + ' solicitantes</span></div><div class="cartao-corpo"><div class="rank">'
        + sols.slice(0, 8).map(function(s){
            return '<div class="rank-item clicavel" data-sol="' + esc(s.nome) + '" title="Ver as solicitações"><span class="rank-nome">' + esc(s.nome) + '</span>'
              + '<span class="rank-trilho"><span class="rank-fill" style="width:' + (s.n / sols[0].n * 100).toFixed(1) + '%"></span></span>'
              + '<span class="rank-val">' + s.n + ' ch. <em>' + (s.n / totSol * 100).toFixed(0) + '%</em></span></div>';
          }).join('')
        + '</div></div></div>';
    }
  }
  h += bloco(campo==='cliente'?'Técnicos que atenderam':'Clientes atendidos', campo==='cliente'?'tecnico':'cliente', 'horas', campo==='cliente'?'tec':'');
  h += bloco('Categorias', 'categoria', 'chamados', 'cia');
  h += bloco('Tipo de atendimento', 'tipo', 'horas', 'tipo');

  const porDia = new Map();
  linhas.forEach(function(r){
    let a = porDia.get(r.data);
    if(!a){ a = {min:0, chamados:new Set()}; porDia.set(r.data,a); }
    a.min += r.min; a.chamados.add(r.demanda);
  });
  const ds = Array.from(porDia.keys()).sort();
  h += '<div class="cartao"><div class="cartao-topo"><h3>Dia a dia</h3></div><div class="cartao-corpo"><div class="rolagem"><table class="simples">'
    + '<thead><tr><th>Dia</th><th class="n">Chamados</th><th class="n">Horas</th></tr></thead><tbody>'
    + ds.map(function(d){
        const a = porDia.get(d);
        return '<tr><td><strong>'+ddmm(d)+'</strong> <span class="etiqueta">'+DIAS[dt(d).getDay()]+'</span></td><td class="n">'+a.chamados.size+'</td><td class="n">'+fmtH(a.min)+'</td></tr>';
      }).join('')
    + '</tbody></table></div></div></div>';

  document.getElementById('gavetaCorpo').innerHTML = h;
  document.getElementById('gaveta').hidden = false;
}
/* ============ gaveta do chamado ============ */
/* Dados da solicitação e linha do tempo das atividades, lidos do GLPI na
   hora em que a gaveta abre. */
const PRIORIDADES = {1:'Muito baixa', 2:'Baixa', 3:'Média', 4:'Alta', 5:'Muito alta', 6:'Crítica'};
const TIPOS_CHAMADO = {1:'Incidente', 2:'Requisição'};
let CHAMADO = null, chamadoFiltro = 'tudo', pedidoChamado = 0;

function dataHora(s){ const p = s.split(/[- :]/); return new Date(+p[0], +p[1]-1, +p[2], +p[3]||0, +p[4]||0); }
function segEntre(a, b){ return a && b ? Math.max(0, (dataHora(b) - dataHora(a))/1000) : null; }
function fmtDataHoraLonga(s){ return s && s !== '—' ? ddmm(s.slice(0,10)) + '/' + s.slice(0,4) + ' ' + s.slice(11,16) : '—'; }

async function abrirChamado(id){
  /* Dentro da Central: o chamado abre na própria Central. */
  window.top.location.href = '/chamados/' + encodeURIComponent(id); return;
  const pedido = ++pedidoChamado;
  CHAMADO = null; chamadoFiltro = 'tudo';
  document.getElementById('gavetaTitulo').textContent = 'Chamado #' + id;
  document.getElementById('gavetaSub').textContent = 'Carregando do GLPI...';
  document.getElementById('gavetaCorpo').innerHTML = '<div class="vazio"><strong>Carregando</strong>Buscando a solicitação e as atividades.</div>';
  document.getElementById('gaveta').hidden = false;
  let d;
  try{
    const r = await fetch('/relatorio/api/chamado/' + encodeURIComponent(id), {credentials:'same-origin'});
    if(r.status === 401){ window.top.location.href = '/entrar'; return; }
    d = await r.json();
    if(!r.ok) throw new Error(d.erro || 'Não consegui abrir o chamado.');
  }catch(e){
    if(pedido !== pedidoChamado) return;
    document.getElementById('gavetaSub').textContent = '';
    document.getElementById('gavetaCorpo').innerHTML = '<div class="vazio"><strong>Não foi possível abrir</strong>' + esc(e.message) + '</div>';
    return;
  }
  /* Se a pessoa já clicou em outro chamado, esta resposta chegou tarde. */
  if(pedido !== pedidoChamado) return;
  CHAMADO = d;
  pintarChamado();
}

function pintarChamado(){
  const d = CHAMADO;
  const tarefas = d.eventos.filter(function(e){ return e.tipo === 'tarefa'; });
  const inicio = tarefas.reduce(function(a, e){ return !a || e.quando < a ? e.quando : a; }, null);
  const lancado = tarefas.reduce(function(a, e){ return a + e.segundos; }, 0);
  const aberto = d.status < 5;
  const situacao = etiquetaSituacao({status:d.status});

  document.getElementById('gavetaTitulo').textContent = '#' + d.id + ' · ' + d.titulo;
  document.getElementById('gavetaSub').innerHTML = esc(d.cliente) + ' · ' + situacao
    + (d.link ? ' · <a class="link-glpi" href="' + esc(d.link) + '" target="_blank" rel="noopener">abrir no GLPI ↗</a>' : '');

  let h = '<div class="mini">'
    + '<div><div class="r">Até 1º atendimento</div><div class="v n">' + fmtDur(segEntre(d.aberto, inicio)) + '</div></div>'
    + '<div><div class="r">Tempo lançado</div><div class="v n">' + (lancado ? fmtDur(lancado) : '—') + '</div></div>'
    + (aberto
        ? '<div><div class="r">Em aberto há</div><div class="v n">' + fmtDur(d.segIdade) + '</div></div>'
        : '<div><div class="r">Até a solução</div><div class="v n">' + fmtDur(d.segResolucao) + '</div></div>')
    + '<div><div class="r">Solução → fechamento</div><div class="v n">' + fmtDur(d.segFechamento) + '</div></div>'
    + '</div>';

  function campo(rot, valor){ return '<div><dt>' + rot + '</dt><dd>' + (valor ? esc(valor) : '—') + '</dd></div>'; }
  h += '<div class="cartao"><div class="cartao-topo"><h3>Solicitação</h3></div><div class="cartao-corpo">'
    + '<dl class="ficha">'
    + campo('Requerente', d.requerentes.join(', '))
    + campo('Técnicos responsáveis', d.responsaveis.join(', '))
    + (d.grupos.length ? campo('Grupo', d.grupos.join(', ')) : '')
    + (d.observadores.length ? campo('Observadores', d.observadores.join(', ')) : '')
    + campo('Categoria', d.categoria)
    + campo('Tipo', TIPOS_CHAMADO[d.tipo])
    + campo('Origem', d.origem)
    + campo('Prioridade', PRIORIDADES[d.prioridade])
    + campo('Registro', fmtDataHoraLonga(d.aberto))
    + campo('1º atendimento', inicio ? fmtDataHoraLonga(inicio) : '')
    + campo('Solução', d.solucao ? fmtDataHoraLonga(d.solucao) : '')
    + campo('Fechamento', d.fechamento ? fmtDataHoraLonga(d.fechamento) : '')
    + '</dl>'
    + (d.descricao ? '<div class="ficha-desc"><div class="r">Descrição</div><div class="texto-longo">' + esc(d.descricao) + '</div></div>' : '')
    + '</div></div>';

  /* Linha do tempo: registro, atividades na ordem em que aconteceram, fechamento. */
  const nAcomp = d.eventos.length - tarefas.length;
  const itens = [{tipo:'marco', quando:d.aberto, rotulo:'Registro do chamado', autor:d.requerentes.join(', '), texto:''}]
    .concat(d.eventos.filter(function(e){
      return chamadoFiltro === 'tudo' || (chamadoFiltro === 'tarefas' ? e.tipo === 'tarefa' : e.tipo !== 'tarefa');
    }));
  if(d.fechamento) itens.push({tipo:'fim', quando:d.fechamento, rotulo:'Chamado fechado', autor:'', texto:''});

  h += '<div class="cartao"><div class="cartao-topo"><h3>Linha do tempo</h3>'
    + '<div class="seg" id="segLinhaTempo">'
    + [['tudo','Tudo · ' + d.eventos.length], ['tarefas','Tarefas · ' + tarefas.length], ['outros','Acompanhamentos · ' + nAcomp]].map(function(b){
        return '<button data-v="' + b[0] + '"' + (chamadoFiltro === b[0] ? ' class="on"' : '') + '>' + b[1] + '</button>';
      }).join('')
    + '</div></div><div class="cartao-corpo"><ol class="linha-tempo">';
  let anterior = null;
  itens.forEach(function(e){
    const gap = anterior ? segEntre(anterior, e.quando) : null;
    if(gap) h += '<li class="lt-intervalo">' + fmtDur(gap) + ' depois</li>';
    anterior = e.quando;
    const etiqueta = e.tipo === 'tarefa' ? '<span class="etiqueta ' + classeTipo(e.rotulo) + '">' + esc(e.rotulo) + '</span>'
      : e.tipo === 'solucao' ? '<span class="etiqueta ok">' + esc(e.rotulo) + '</span>'
      : e.tipo === 'acompanhamento' ? '<span class="etiqueta">' + esc(e.rotulo) + '</span>'
      : '<strong>' + esc(e.rotulo) + '</strong>';
    h += '<li class="lt-item lt-' + e.tipo + '"><span class="lt-ponto"></span>'
      + '<div class="lt-topo"><span class="lt-quando n">' + fmtDataHoraLonga(e.quando) + '</span>' + etiqueta
      + (e.segundos ? '<span class="lt-tempo n">' + fmtDur(e.segundos) + '</span>' : '')
      + (e.tipo === 'tarefa' && e.estado === 1 ? '<span class="etiqueta extra">A fazer</span>' : '')
      + (e.privado ? '<span class="etiqueta">Privado</span>' : '') + '</div>'
      + (e.autor ? '<div class="lt-autor">' + esc(e.autor) + '</div>' : '')
      + (e.texto ? '<div class="texto-longo">' + esc(e.texto) + '</div>' : '')
      + '</li>';
  });
  h += '</ol>'
    + (itens.length === 1 ? '<p class="nota">Nenhuma atividade lançada' + (chamadoFiltro !== 'tudo' ? ' neste filtro' : '') + '.</p>' : '')
    + '</div></div>';

  document.getElementById('gavetaCorpo').innerHTML = h;
  document.getElementById('segLinhaTempo').addEventListener('click', function(ev){
    const b = ev.target.closest('button');
    if(!b) return;
    chamadoFiltro = b.dataset.v;
    pintarChamado();
  });
}
document.addEventListener('click', function(e){
  if(e.target.closest('a, th')) return;
  const alvo = e.target.closest('[data-chamado]');
  if(alvo) abrirChamado(alvo.dataset.chamado);
});

document.getElementById('btnFechar').addEventListener('click', function(){ document.getElementById('gaveta').hidden = true; });
document.getElementById('gaveta').addEventListener('click', function(e){ if(e.target.id === 'gaveta') e.currentTarget.hidden = true; });
document.addEventListener('keydown', function(e){ if(e.key === 'Escape') document.getElementById('gaveta').hidden = true; });
document.addEventListener('click', function(e){
  const b = e.target.closest('.linha-nome');
  if(b) abrirGaveta(b.dataset.campo, b.dataset.ent);
});

/* ============ auditoria ============ */
/* Quem entrou na plataforma, quando e de onde. Só administradores veem a guia;
   o servidor também recusa o pedido de quem não é. */
let AUD = null;
let SESSAO = null;
const EVENTOS_AUD = {
  'entrou':         {rot:'Entrou',               classe:'ok'},
  'saiu':           {rot:'Saiu',                 classe:''},
  'glpi-negado':    {rot:'Login recusado',       classe:'falha'},
  'acesso-negado':  {rot:'E-mail sem permissão', classe:'falha'},
  'codigo-errado':  {rot:'Código incorreto',     classe:'falha'},
  'codigo-enviado': {rot:'Código enviado',       classe:''},
  'importou':       {rot:'Importou base',        classe:'info'},
  'exportou':       {rot:'Exportou relatório',   classe:'info'},
  'acesso-cliente-criado':   {rot:'Acesso de cliente liberado', classe:'info'},
  'acesso-cliente-alterado': {rot:'Acesso de cliente alterado', classe:'info'},
  'acesso-cliente-removido': {rot:'Acesso de cliente removido', classe:'info'}
};
const FALHAS_AUD = ['glpi-negado','acesso-negado','codigo-errado'];
const FUSO = 'America/Sao_Paulo';

function audDiaSP(ms){ return new Date(ms).toLocaleDateString('sv-SE', {timeZone:FUSO}); }
function audQuando(ms){
  return new Date(ms).toLocaleString('pt-BR', {timeZone:FUSO, day:'2-digit', month:'2-digit', year:'numeric', hour:'2-digit', minute:'2-digit'}).replace(',', ' às');
}
function audRelativo(ms){
  const min = Math.round((Date.now() - ms) / 60000);
  if(min < 1) return 'agora há pouco';
  if(min < 60) return 'há ' + min + ' min';
  const h = Math.round(min / 60);
  if(h < 24) return 'há ' + h + ' h';
  const d = Math.round(h / 24);
  return 'há ' + d + (d === 1 ? ' dia' : ' dias');
}
function audOrigem(o){ return o === 'glpi' ? 'GLPI' : o === 'codigo' ? 'Código por e-mail' : ''; }
function audPessoa(e){
  return e.nome
    ? '<div class="aud-nome">'+esc(e.nome)+'</div><div class="aud-email">'+esc(e.email)+'</div>'
    : '<div class="aud-nome">'+esc(e.email || '—')+'</div>';
}

async function carregarAuditoria(){
  const r = await fetch('/relatorio/api/auditoria', {credentials:'same-origin'});
  if(r.status === 401){ window.top.location.href = '/entrar'; return; }
  if(!r.ok) throw new Error('auditoria indisponível');
  AUD = await r.json();
  AUD.eventos.forEach(function(e){ e.ms = Date.parse(e.em); });
}

/* Período e busca valem para as duas tabelas; o filtro de eventos só para o registro. */
function audNoPeriodo(){
  const agora = Date.now(), hoje = audDiaSP(agora), p = estado.aPeriodo;
  const b = estado.busca.trim().toLowerCase();
  return AUD.eventos.filter(function(e){
    if(p === 'hoje' && audDiaSP(e.ms) !== hoje) return false;
    if(p !== 'hoje' && p !== 'tudo' && e.ms < agora - Number(p) * 86400000) return false;
    if(b && [e.nome, e.email, e.ip, e.perfil].join(' ').toLowerCase().indexOf(b) < 0) return false;
    return true;
  });
}
function audFiltrado(){
  const f = estado.aEventos;
  return audNoPeriodo().filter(function(e){
    if(f === 'acessos') return e.evento === 'entrou' || e.evento === 'saiu';
    if(f === 'falhas') return FALHAS_AUD.indexOf(e.evento) > -1;
    return true;
  });
}

function pintarAuditoria(){
  document.getElementById('tituloVista').textContent = TITULOS.auditoria;
  if(!AUD){
    document.getElementById('subTitulo').textContent = 'Carregando registros de acesso...';
    document.getElementById('tabAudEventos').innerHTML = '<tbody><tr><td class="vazio"><strong>Carregando</strong>Buscando o registro de acessos.</td></tr></tbody>';
    return;
  }
  const periodo = audNoPeriodo();
  const eventos = audFiltrado();
  const entradas = periodo.filter(function(e){ return e.evento === 'entrou'; });
  const falhas = periodo.filter(function(e){ return FALHAS_AUD.indexOf(e.evento) > -1; });
  const abertas = new Map();
  AUD.ativas.forEach(function(s){
    const a = abertas.get(s.email);
    if(!a || s.criadaEm > a.criadaEm) abertas.set(s.email, s);
  });

  /* Uma linha por pessoa: acessos, falhas, primeiro e último acesso. */
  const pessoas = new Map();
  periodo.forEach(function(e){
    if(!e.email || (e.evento !== 'entrou' && FALHAS_AUD.indexOf(e.evento) < 0)) return;
    let p = pessoas.get(e.email);
    if(!p){ p = {email:e.email, nome:e.nome, perfil:'', origem:'', acessos:0, falhas:0, primeiro:0, ultimo:0, ip:'', dias:new Set()}; pessoas.set(e.email, p); }
    if(!p.nome && e.nome) p.nome = e.nome;
    if(e.evento === 'entrou'){
      p.acessos++;
      p.dias.add(audDiaSP(e.ms));
      if(!p.ultimo || e.ms > p.ultimo){ p.ultimo = e.ms; p.perfil = e.perfil; p.origem = e.origem; p.ip = e.ip; }
      if(!p.primeiro || e.ms < p.primeiro) p.primeiro = e.ms;
    } else p.falhas++;
  });
  const lista = Array.from(pessoas.values()).sort(function(a,b){ return (b.ultimo - a.ultimo) || (b.falhas - a.falhas); });
  const comAcesso = lista.filter(function(p){ return p.acessos; }).length;

  const ultimo = entradas[0];
  document.getElementById('audKpis').innerHTML = [
    ['entrar','t-azul','Acessos no período', String(entradas.length), entradas.length ? 'média de '+(entradas.length/Math.max(comAcesso,1)).toFixed(1).replace('.',',')+' por pessoa' : 'nenhum acesso'],
    ['time','t-verde','Colaboradores', String(comAcesso), 'entraram ao menos uma vez'],
    ['online','t-laranja','Sessões abertas', String(abertas.size), 'logadas e ainda válidas agora'],
    ['bloqueio','t-erro','Tentativas recusadas', String(falhas.length), falhas.length ? 'senha errada ou sem permissão' : 'nenhuma no período'],
    ['relogio','t-ambar','Último acesso', ultimo ? audRelativo(ultimo.ms) : '—', ultimo ? (ultimo.nome || ultimo.email) : 'sem registros']
  ].map(function(k){
    return '<div class="kpi"><div class="icone '+k[1]+'">'+icone(k[0])+'</div><div class="val n">'+esc(k[3])+'</div>'
      + '<div class="rot">'+k[2]+'</div><div class="sub">'+esc(k[4])+'</div></div>';
  }).join('');

  let h = '<thead><tr><th>Colaborador</th><th>Perfil</th><th>Entrada por</th><th class="n">Acessos</th><th class="n">Dias</th>'
    + '<th class="n">Recusas</th><th>Primeiro acesso</th><th>Último acesso</th><th>Situação</th></tr></thead><tbody>';
  lista.forEach(function(p){
    const aberta = abertas.get(p.email);
    const situacao = aberta
      ? '<span class="etiqueta ok">Sessão aberta</span>'
      : p.acessos ? '<span class="aud-fraco">'+audRelativo(p.ultimo)+'</span>' : '<span class="etiqueta falha">Só recusas</span>';
    h += '<tr><td>'+audPessoa(p)+'</td><td>'+esc(p.perfil || '—')+'</td><td>'+esc(audOrigem(p.origem) || '—')+'</td>'
      + '<td class="n">'+fmtN(p.acessos)+'</td><td class="n">'+fmtN(p.dias.size)+'</td>'
      + '<td class="n">'+(p.falhas ? '<span class="aud-alerta">'+p.falhas+'</span>' : '—')+'</td>'
      + '<td class="n">'+(p.primeiro ? audQuando(p.primeiro) : '—')+'</td>'
      + '<td class="n">'+(p.ultimo ? audQuando(p.ultimo) : '—')+'</td><td>'+situacao+'</td></tr>';
  });
  document.getElementById('tabAudPessoas').innerHTML = lista.length ? h + '</tbody>'
    : '<tbody><tr><td class="vazio"><strong>Nenhum acesso</strong>Ninguém entrou na plataforma neste período.</td></tr></tbody>';
  document.getElementById('audNotaPessoas').textContent = lista.length + (lista.length === 1 ? ' pessoa' : ' pessoas') + ' · mais recente primeiro';

  const lim = eventos.slice(0, 500);
  h = '<thead><tr><th>Data e hora</th><th>Colaborador</th><th>Evento</th><th>Entrada por</th><th>Perfil</th><th>IP</th><th>Detalhe</th></tr></thead><tbody>';
  lim.forEach(function(e){
    const tipo = EVENTOS_AUD[e.evento] || {rot:e.evento, classe:''};
    h += '<tr><td class="n">'+audQuando(e.ms)+'</td><td>'+audPessoa(e)+'</td>'
      + '<td><span class="etiqueta '+tipo.classe+'">'+esc(tipo.rot)+'</span></td>'
      + '<td>'+esc(audOrigem(e.origem))+'</td><td>'+esc(e.perfil)+'</td>'
      + '<td class="n">'+esc(e.ip)+'</td><td class="desc">'+esc(e.detalhe)+'</td></tr>';
  });
  document.getElementById('tabAudEventos').innerHTML = eventos.length ? h + '</tbody>'
    : '<tbody><tr><td class="vazio"><strong>Nenhum evento</strong>Ajuste o período ou o tipo de evento.</td></tr></tbody>';
  document.getElementById('audNotaEventos').textContent = eventos.length + ' eventos'
    + (eventos.length > 500 ? ' · exibindo os 500 mais recentes — exporte para ver todos' : '');

  document.getElementById('subTitulo').textContent = 'Registro de acessos à plataforma · atualizado ' + audRelativo(AUD.geradoEm);
}

async function abrirAuditoria(){
  pintarAuditoria();
  try{ await carregarAuditoria(); }
  catch(e){ notificar('Não consegui carregar a auditoria agora.'); return; }
  if(estado.vista === 'auditoria') pintarAuditoria();
}

/* ============ relatório exportável (CSV do GLPI para a planilha de relatório técnico) ============ */
let EXP_OPCOES = null, EXP_ULTIMA = '', EXP_DADOS = null;
function expParams(){
  const f = document.getElementById('formExportavel');
  return new URLSearchParams({inicio:f.inicio.value, fim:f.fim.value, tecnico:f.tecnico.value, cliente:f.cliente.value}).toString();
}
async function abrirExportavel(){
  document.getElementById('tituloVista').textContent = TITULOS.exportavel;
  document.getElementById('subTitulo').textContent = 'Data inicial, data final, técnico e cliente · Excel no modelo de relatório técnico ou CSV do GLPI';
  const f = document.getElementById('formExportavel');
  if(!f.inicio.value){
    const hoje = new Date(Date.now() - 3*3600e3), iso = function(d){ return d.toISOString().slice(0,10); };
    const ini = new Date(Date.UTC(hoje.getUTCFullYear(), hoje.getUTCMonth()-1, 1)), fim = new Date(Date.UTC(hoje.getUTCFullYear(), hoje.getUTCMonth(), 0));
    f.inicio.value = iso(ini); f.fim.value = iso(fim);   // padrão: o mês anterior inteiro
  }
  if(EXP_OPCOES) return;
  try{
    const r = await fetch('/relatorio/api/relatorio-tecnico/opcoes', {credentials:'same-origin'});
    if(!r.ok) throw new Error();
    EXP_OPCOES = await r.json();
    f.tecnico.innerHTML = '<option value="0">Todos</option>' + EXP_OPCOES.tecnicos.map(function(t){ return '<option value="'+t.id+'">'+esc(t.nome)+(t.ativo ? '' : ' (inativo)')+'</option>'; }).join('');
    f.cliente.innerHTML = '<option value="0">Todos</option>' + EXP_OPCOES.clientes.map(function(c){ return '<option value="'+c.id+'">'+esc(c.nome)+'</option>'; }).join('');
  }catch(e){ notificar('Não consegui carregar técnicos e clientes do GLPI agora.'); }
}
document.getElementById('formExportavel').addEventListener('submit', async function(ev){
  ev.preventDefault();
  const bt = document.getElementById('btnExpPesquisar'), q = expParams();
  bt.disabled = true;
  try{
    const r = await fetch('/relatorio/api/relatorio-tecnico?' + q, {credentials:'same-origin'});
    const p = await r.json();
    if(!r.ok){ notificar(p.erro || 'Não consegui gerar o relatório.'); return; }
    EXP_ULTIMA = q; EXP_DADOS = p;
    document.getElementById('btnExpCsv').disabled = document.getElementById('btnExpXlsx').disabled = !p.linhas.length;
    const seg = p.linhas.reduce(function(a,l){ return a + (l.segundos||0); }, 0), min = seg/60;
    const nCh = new Set(p.linhas.map(function(l){ return l.demanda; })).size;
    const nTec = new Set(p.linhas.map(function(l){ return l.analista; })).size;
    const nCli = new Set(p.linhas.map(function(l){ return l.cliente; })).size;
    const k = document.getElementById('kpisExp');
    k.innerHTML = [['relogio','t-laranja','Tempo de atendimento', fmtH(min), fmtHdec(min)+' h decimais'],
                   ['tickets','t-azul','Demandas', String(nCh), p.linhas.length+' tarefas'],
                   ['time','t-ambar','Analistas', String(nTec), ''], ['predio','t-verde','Clientes', String(nCli), '']]
      .map(function(x){ return '<div class="kpi"><div class="icone '+x[1]+'">'+icone(x[0])+'</div><div class="val n">'+x[3]+'</div><div class="rot">'+x[2]+'</div><div class="sub">'+esc(x[4])+'</div></div>'; }).join('');
    k.hidden = false;
    const cab = '<thead><tr><th>Demanda</th><th>Data</th><th>Cliente</th><th>Tipo de Atendimento</th><th>Requerente</th><th>Atividade</th><th>Analista</th><th>Categoria</th><th class="n">Tempo</th></tr></thead>';
    const corpo = p.linhas.slice(0,500).map(function(l){
      const a = l.atividade.length > 160 ? l.atividade.slice(0,160) + '…' : l.atividade;
      return '<tr><td class="n">'+l.demanda+'</td><td class="n">'+esc(l.data)+'</td><td>'+esc(l.cliente)+'</td><td>'+esc(l.tipo)+'</td><td>'+esc(l.requerente)
        +'</td><td style="min-width:260px">'+esc(a)+'</td><td>'+esc(l.analista)+'</td><td>'+esc(l.categoria)+'</td><td class="n">'+esc(l.tempo)+'</td></tr>';
    }).join('');
    document.getElementById('tabExp').innerHTML = cab + '<tbody>' + (corpo || '<tr><td class="vazio" colspan="9"><strong>Nada no período</strong>Nenhuma tarefa com esses filtros.</td></tr>') + '</tbody>';
    document.getElementById('notaExp').textContent = p.linhas.length + ' linhas · ' + p.de.split('-').reverse().join('/') + ' a ' + p.ate.split('-').reverse().join('/');
    document.getElementById('cartaoExp').hidden = false;
  }catch(e){ notificar('Não consegui gerar o relatório agora.'); }
  finally{ bt.disabled = false; }
});
document.getElementById('formExportavel').addEventListener('change', function(){
  document.getElementById('btnExpCsv').disabled = document.getElementById('btnExpXlsx').disabled = expParams() !== EXP_ULTIMA;   // exporta o que está na tela
});
document.getElementById('btnExpXlsx').addEventListener('click', function(){
  if(EXP_ULTIMA) location.href = '/relatorio/api/relatorio-tecnico.xlsx?' + EXP_ULTIMA;   // layout do modelo de relatório técnico
});
document.getElementById('btnExpCsv').addEventListener('click', function(){
  if(EXP_ULTIMA) location.href = '/relatorio/api/relatorio-tecnico.csv?' + EXP_ULTIMA;
});

/* ============ acessos de clientes ============ */
let ACESSOS = null;
async function carregarAcessos(){
  const r = await fetch('/relatorio/api/acessos', {credentials:'same-origin'});
  if(r.status === 401){ window.top.location.href = '/entrar'; return; }
  if(!r.ok) throw new Error('acessos indisponíveis');
  ACESSOS = await r.json();
}
async function abrirAcessos(){
  pintarAcessos();
  try{ await carregarAcessos(); }
  catch(e){ notificar('Não consegui carregar os acessos agora.'); return; }
  if(estado.vista === 'acessos') pintarAcessos();
}
function formAcesso(){ return document.getElementById('formAcesso'); }
function preencherClientesAcesso(marcados){
  const sel = formAcesso().elements.clientes;
  const lista = (ACESSOS && ACESSOS.clientes) || [];
  /* Cliente marcado que sumiu da base continua na lista, para não ser perdido ao salvar. */
  const todos = lista.concat((marcados || []).filter(function(c){ return lista.indexOf(c) < 0; }));
  sel.innerHTML = todos.map(function(c){
    return '<option' + ((marcados || []).indexOf(c) > -1 ? ' selected' : '') + '>' + esc(c) + '</option>';
  }).join('');
}
function limparFormAcesso(){
  const f = formAcesso();
  f.reset(); f.elements.id.value = '';
  f.elements.ativo.checked = true;
  document.getElementById('btnAcessoCancelar').hidden = true;
  document.getElementById('btnAcessoSalvar').textContent = 'Liberar acesso';
  atualizarRotuloIdent();
  preencherClientesAcesso([]);
}
function atualizarRotuloIdent(){
  const f = formAcesso(), email = f.elements.tipo.value === 'email';
  document.getElementById('rotIdent').textContent = email ? 'E-mail' : 'Login do GLPI';
  f.elements.identificador.placeholder = email ? 'ex.: ti@cliente.com.br' : 'ex.: ti';
}
function pintarAcessos(){
  const t = document.getElementById('tabAcessos');
  if(!ACESSOS){ t.innerHTML = '<tbody><tr><td class="vazio"><strong>Carregando</strong></td></tr></tbody>'; return; }
  const f = formAcesso();
  if(!f.elements.id.value) preencherClientesAcesso(Array.from(f.elements.clientes.selectedOptions).map(function(o){ return o.value; }));
  const lista = ACESSOS.acessos.slice().sort(function(a,b){ return (a.nome || a.identificador).localeCompare(b.nome || b.identificador, 'pt-BR'); });
  document.getElementById('acNota').textContent = lista.length + (lista.length === 1 ? ' conta' : ' contas');
  document.getElementById('subTitulo').textContent = 'Contas de clientes com acesso ao painel';
  document.getElementById('tituloVista').textContent = TITULOS.acessos;
  if(!lista.length){
    t.innerHTML = '<tbody><tr><td class="vazio"><strong>Nenhuma conta de cliente</strong>Use o formulário acima para liberar a primeira.</td></tr></tbody>';
    return;
  }
  t.innerHTML = '<thead><tr><th>Conta</th><th>Entra por</th><th>Clientes</th><th>Situação</th><th>Alterado</th><th></th></tr></thead><tbody>'
    + lista.map(function(a){
        return '<tr><td><div class="aud-nome">' + esc(a.nome || a.identificador) + '</div><div class="aud-email">' + esc(a.identificador) + '</div></td>'
          + '<td>' + (a.tipo === 'email' ? 'Código no e-mail' : 'Login do GLPI') + '</td>'
          + '<td>' + a.clientes.map(function(c){ return '<span class="etiqueta">' + esc(c) + '</span>'; }).join(' ') + '</td>'
          + '<td>' + (a.ativo ? '<span class="etiqueta presencial">ativo</span>' : '<span class="etiqueta">inativo</span>') + '</td>'
          + '<td class="n"><span class="aud-fraco">' + audQuando(a.alteradoEm || a.criadoEm) + '<br>' + esc(a.alteradoPor || a.criadoPor || '') + '</span></td>'
          + '<td class="n" style="white-space:nowrap"><button class="bt bt-mini" data-ac-editar="' + a.id + '">Editar</button> '
          + '<button class="bt bt-mini bt-perigo" data-ac-remover="' + a.id + '">Remover</button></td></tr>';
      }).join('') + '</tbody>';
}
document.getElementById('formAcesso').elements.tipo.addEventListener('change', atualizarRotuloIdent);
document.getElementById('btnAcessoCancelar').addEventListener('click', limparFormAcesso);
document.getElementById('formAcesso').addEventListener('submit', async function(e){
  e.preventDefault();
  const f = e.currentTarget;
  const corpo = {
    id: f.elements.id.value || undefined,
    tipo: f.elements.tipo.value,
    identificador: f.elements.identificador.value,
    nome: f.elements.nome.value,
    clientes: Array.from(f.elements.clientes.selectedOptions).map(function(o){ return o.value; }),
    ativo: f.elements.ativo.checked
  };
  try{
    const r = await fetch('/relatorio/api/acessos', {method:'POST', credentials:'same-origin',
      headers:{'Content-Type':'application/json'}, body:JSON.stringify(corpo)});
    const d = await r.json();
    if(!r.ok) throw new Error(d.erro || 'Não consegui salvar.');
    notificar(corpo.id ? 'Acesso atualizado.' : 'Acesso liberado.');
    limparFormAcesso();
    await carregarAcessos(); pintarAcessos();
  }catch(err){ notificar(err.message); }
});
document.getElementById('tabAcessos').addEventListener('click', async function(e){
  const ed = e.target.closest('[data-ac-editar]'), rm = e.target.closest('[data-ac-remover]');
  if(ed){
    const a = ACESSOS.acessos.find(function(x){ return x.id === ed.dataset.acEditar; });
    if(!a) return;
    const f = formAcesso();
    f.elements.id.value = a.id; f.elements.tipo.value = a.tipo; f.elements.identificador.value = a.identificador;
    f.elements.nome.value = a.nome || ''; f.elements.ativo.checked = a.ativo;
    atualizarRotuloIdent(); preencherClientesAcesso(a.clientes);
    document.getElementById('btnAcessoCancelar').hidden = false;
    document.getElementById('btnAcessoSalvar').textContent = 'Salvar alterações';
    f.scrollIntoView({behavior:'smooth', block:'start'});
  }
  if(rm){
    const a = ACESSOS.acessos.find(function(x){ return x.id === rm.dataset.acRemover; });
    if(!a || !confirm('Remover o acesso de ' + (a.nome || a.identificador) + '? Se a pessoa estiver logada, sai na hora.')) return;
    try{
      const r = await fetch('/relatorio/api/acessos/' + encodeURIComponent(a.id), {method:'DELETE', credentials:'same-origin'});
      if(!r.ok) throw new Error((await r.json()).erro || 'Não consegui remover.');
      notificar('Acesso removido.');
      await carregarAcessos(); pintarAcessos();
    }catch(err){ notificar(err.message); }
  }
});

/* ============ pintura ============ */
function pintar(){
  if(estado.vista === 'auditoria'){ pintarAuditoria(); return; }
  if(estado.vista === 'acessos'){ pintarAcessos(); return; }
  const linhas = filtrado();
  if(estado.vista === 'resumo') pintarResumo(linhas);
  if(estado.vista === 'clientes') pintarClientes(linhas);
  if(estado.vista === 'tecnicos') pintarTecnicos(linhas);
  if(estado.vista === 'diario') pintarDiario(linhas);
  if(estado.vista === 'horarios') pintarHorarios(linhas);
  if(estado.vista === 'detalhes') pintarDetalhes(linhas);

  document.getElementById('tituloVista').textContent = TITULOS[estado.vista];
  const datas = linhas.map(function(r){ return r.data; }).sort();
  const totMin = linhas.reduce(function(a,r){ return a+r.min; },0);
  document.getElementById('subTitulo').textContent = datas.length
    ? 'Dados de ' + ddmm(datas[0]) + ' a ' + ddmm(datas[datas.length-1]) + ' · ' + linhas.length + ' lançamentos'
    : 'Nenhum lançamento no filtro atual';
  /* Esta vista conta chamados, não lançamentos: o subtítulo é dela. */
  if(estado.vista === 'resolucao') pintarResolucao();
  document.getElementById('chipPeriodo').textContent = rotuloIntervalo();
  document.getElementById('chipSub').textContent = fmtH(totMin) + ' · ' + new Set(linhas.map(function(r){ return r.demanda; })).size + ' chamados';
}

/* ============ controles ============ */
function mesesDisponiveis(){
  return Array.from(new Set(BASE.map(function(r){ return r.data.slice(0,7); }))).sort();
}
function definirIntervalo(de, ate){
  const lim = limites();
  if(de && ate && de > ate){ const x = de; de = ate; ate = x; }
  estado.de = de < lim.min ? lim.min : de;
  estado.ate = ate > lim.max ? lim.max : ate;
  sincronizarControles();
}
/* Deixa os controles de data coerentes com o intervalo em vigor. */
function sincronizarControles(){
  const lim = limites();
  const de = document.getElementById('fDe'), ate = document.getElementById('fAte');
  de.min = ate.min = lim.min; de.max = ate.max = lim.max;
  de.value = estado.de; ate.value = estado.ate;

  const meses = mesesDisponiveis(), ym = mesDoIntervalo();
  const todo = estado.de <= lim.min && estado.ate >= lim.max;
  let h = '<option value="">Todos os meses</option>';
  meses.forEach(function(m){ h += '<option value="'+m+'"'+(m===ym&&!todo?' selected':'')+'>'+esc(rotuloMes(m))+'</option>'; });
  if(!ym && !todo) h += '<option value="custom" selected>Período personalizado</option>';
  const sel = document.getElementById('fMes');
  sel.innerHTML = h;
  if(todo) sel.value = '';

  const base = estado.de.slice(0,7);
  const meio = base + '-15';
  const atalho = todo ? '' : (ym ? 'tudo' : (estado.de === base+'-01' && estado.ate === meio ? 'q1'
    : (estado.de === base+'-16' && estado.ate === fimDoMes(base) ? 'q2' : '')));
  document.querySelectorAll('#segAtalho button').forEach(function(b){ b.classList.toggle('on', b.dataset.v === atalho); });
}
function preencherSelects(){
  const meses = mesesDisponiveis();
  const lim = limites();
  if(!estado.de || !estado.ate || estado.de < lim.min || estado.ate > lim.max){
    const ultimo = meses.length ? meses[meses.length-1] : '';
    estado.de = ultimo ? (lim.min > ultimo+'-01' ? lim.min : ultimo+'-01') : '';
    estado.ate = ultimo ? (lim.max < fimDoMes(ultimo) ? lim.max : fimDoMes(ultimo)) : '';
  }
  function ops(el, lista, todos, sel){
    el.innerHTML = '<option value="">'+todos+'</option>' + lista.map(function(v){
      return '<option value="'+esc(v)+'"'+(v===sel?' selected':'')+'>'+esc(v)+'</option>';
    }).join('');
  }
  ops(document.getElementById('fCliente'), unicos('cliente'), 'Todos os clientes', estado.cliente);
  ops(document.getElementById('fTecnico'), unicos('tecnico').filter(function(v){ return !INATIVOS.has(v) || v === estado.tecnico; }), 'Todos os técnicos', estado.tecnico);
  preencherTipos();
  sincronizarControles();
}
document.getElementById('fMes').addEventListener('change', function(e){
  const v = e.target.value;
  const lim = limites();
  if(v === 'custom'){ sincronizarControles(); return; }
  if(!v) definirIntervalo(lim.min, lim.max);
  else definirIntervalo(v+'-01', fimDoMes(v));
  pintar();
});
['fDe','fAte'].forEach(function(id){
  document.getElementById(id).addEventListener('change', function(){
    const de = document.getElementById('fDe').value || limites().min;
    const ate = document.getElementById('fAte').value || limites().max;
    definirIntervalo(de, ate);
    pintar();
  });
});
document.getElementById('segAtalho').addEventListener('click', function(e){
  const b = e.target.closest('button');
  if(!b) return;
  const meses = mesesDisponiveis();
  const base = mesDoIntervalo() || estado.de.slice(0,7) || (meses.length ? meses[meses.length-1] : '');
  if(!base) return;
  if(b.dataset.v === 'q1') definirIntervalo(base+'-01', base+'-15');
  else if(b.dataset.v === 'q2') definirIntervalo(base+'-16', fimDoMes(base));
  else definirIntervalo(base+'-01', fimDoMes(base));
  pintar();
});
[['fCliente','cliente'],['fTecnico','tecnico']].forEach(function(p){
  document.getElementById(p[0]).addEventListener('change', function(e){ estado[p[1]] = e.target.value; pintar(); });
});
/* Tipo de atendimento aceita mais de um valor ao mesmo tempo
   (ex.: Horas extras cliente + Horas extras técnicas). Lista vazia = todos. */
function preencherTipos(){
  const caixa = document.getElementById('fTipo');
  const lista = unicos('tipo');
  estado.tipos = estado.tipos.filter(function(t){ return lista.indexOf(t) > -1; });
  caixa.querySelector('.multi-lista').innerHTML = lista.map(function(v){
    return '<label class="multi-op"><input type="checkbox" value="'+esc(v)+'"'+(estado.tipos.indexOf(v) > -1 ? ' checked' : '')+'>'
      + '<span>'+esc(v)+'</span></label>';
  }).join('');
  rotuloTipos();
}
function rotuloTipos(){
  const caixa = document.getElementById('fTipo');
  const n = estado.tipos.length;
  caixa.querySelector('.multi-rot').textContent = !n ? 'Todos os tipos' : n === 1 ? estado.tipos[0] : n + ' tipos selecionados';
  caixa.querySelector('.multi-bt').title = n ? estado.tipos.join(', ') : '';
  caixa.classList.toggle('ativo', n > 0);
}
(function(){
  const caixa = document.getElementById('fTipo');
  const bt = caixa.querySelector('.multi-bt'), painel = caixa.querySelector('.multi-painel');
  function abrir(sim){ painel.hidden = !sim; bt.setAttribute('aria-expanded', sim ? 'true' : 'false'); }
  bt.addEventListener('click', function(){ abrir(painel.hidden); });
  document.addEventListener('click', function(e){ if(!caixa.contains(e.target)) abrir(false); });
  document.addEventListener('keydown', function(e){ if(e.key === 'Escape') abrir(false); });
  function lerMarcados(){
    estado.tipos = Array.from(caixa.querySelectorAll('.multi-lista input:checked')).map(function(i){ return i.value; });
    rotuloTipos(); pintar();
  }
  caixa.querySelector('.multi-lista').addEventListener('change', lerMarcados);
  caixa.querySelector('.multi-acoes').addEventListener('click', function(e){
    const b = e.target.closest('button');
    if(!b) return;
    const marcar = b.dataset.acao === 'todos';
    caixa.querySelectorAll('.multi-lista input').forEach(function(i){ i.checked = marcar; });
    lerMarcados();
  });
})();
let deb;
document.getElementById('fBusca').addEventListener('input', function(e){
  clearTimeout(deb);
  const v = e.target.value;
  deb = setTimeout(function(){ estado.busca = v; pintar(); }, 220);
});
document.getElementById('btnLimpar').addEventListener('click', function(){
  estado.cliente = estado.tecnico = estado.busca = ''; estado.tipos = [];
  estado.de = estado.ate = '';
  document.getElementById('fBusca').value = '';
  preencherSelects(); pintar();
});
document.querySelectorAll('.seg').forEach(function(g){
  g.addEventListener('click', function(e){
    const b = e.target.closest('button');
    if(!b) return;
    g.querySelectorAll('button').forEach(function(x){ x.classList.toggle('on', x === b); });
    estado[g.dataset.alvo] = b.dataset.v;
    pintar();
  });
});
document.querySelectorAll('.item[role="tab"]').forEach(function(b){
  b.addEventListener('click', function(){
    document.querySelectorAll('.item[role="tab"]').forEach(function(x){ x.setAttribute('aria-selected', x===b ? 'true':'false'); });
    document.querySelectorAll('.vista').forEach(function(s){ s.hidden = true; });
    estado.vista = b.dataset.vista;
    document.getElementById('v-'+estado.vista).hidden = false;
    /* A auditoria tem período próprio: os filtros de lançamentos não se aplicam. */
    const aud = estado.vista === 'auditoria' || estado.vista === 'acessos' || estado.vista === 'exportavel';
    document.querySelector('.filtros').hidden = aud;
    document.getElementById('fBusca').placeholder = aud ? 'Buscar colaborador, e-mail ou IP...' : 'Buscar chamado, categoria, texto...';
    /* Sem lançamentos no GLPI a tela principal fica oculta, mas a auditoria continua valendo. */
    if(!BASE.length){
      document.querySelector('main').hidden = !aud;
      document.getElementById('vazioGeral').hidden = aud;
      if(!aud) document.querySelector('.filtros').hidden = true;
    }
    if(estado.vista === 'auditoria') abrirAuditoria();
    else if(estado.vista === 'acessos') abrirAcessos();
    else if(estado.vista === 'exportavel') abrirExportavel();
    else pintar();
  });
});

/* Menu lateral recolhível: a escolha fica guardada no navegador. */
(function(){
  const lat = document.getElementById('lateral'), bt = document.getElementById('btnMenu');
  document.querySelectorAll('.lateral .item').forEach(function(b){ b.title = b.textContent.trim(); });
  function aplicar(recolhido){
    lat.classList.toggle('recolhida', recolhido);
    const rot = recolhido ? 'Expandir menu' : 'Recolher menu';
    bt.title = rot; bt.setAttribute('aria-label', rot); bt.setAttribute('aria-expanded', recolhido ? 'false' : 'true');
    try{ localStorage.setItem('ow-menu', recolhido ? 'recolhido' : 'aberto'); }catch(e){}
  }
  let salvo = false;
  try{ salvo = localStorage.getItem('ow-menu') === 'recolhido'; }catch(e){}
  aplicar(salvo);
  bt.addEventListener('click', function(){ aplicar(!lat.classList.contains('recolhida')); });
})();

/* ============ exportar ============ */
function baixar(nome, texto){
  const blob = new Blob(['\ufeff'+texto], {type:'text/csv;charset=utf-8'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = nome; a.click();
  setTimeout(function(){ URL.revokeObjectURL(a.href); }, 1000);
}
function csvCampo(v){ return '"' + String(v==null?'':v).replace(/"/g,'""') + '"'; }
/* Monta o que vai para o arquivo, a partir da tela aberta. O CSV e o PDF usam
   as mesmas seções; o PDF ganha também um resumo no topo. */
function exportacao(formato){
  const sufixo = sufixoArquivo();
  const linhas = filtrado();
  const tabela = function(l){ return l.map(function(x){ return x.map(function(v){ return v == null ? '' : String(v); }); }); };
  const horasDec = function(s){ return s === null || s === undefined ? '' : (s/3600).toFixed(2).replace('.', ','); };
  const ex = {titulo: TITULOS[estado.vista] || 'Relatório', sub: rotuloIntervalo(), secoes: [], resumo: [], paisagem: true};
  const totMin = linhas.reduce(function(a,r){ return a+r.min; },0);
  const nCham = new Set(linhas.map(function(r){ return r.demanda; })).size;
  if(estado.cliente) ex.sub += ' · cliente ' + estado.cliente;
  if(estado.tecnico) ex.sub += ' · técnico ' + estado.tecnico;

  function lancamentos(limite){
    let l = linhas;
    const sec = {titulo:'Lançamentos', cab:['Chamado','Data','Cliente','Técnico','Tipo','Categoria','Requerente','Horas (decimal)','Tempo','Atividade'], num:[0,1,7,8]};
    if(limite && l.length > limite){ sec.nota = 'Exibindo os ' + limite + ' mais recentes de ' + l.length + ' — use o CSV para a lista completa.'; l = l.slice(0, limite); }
    sec.linhas = tabela(l.map(function(r){
      return [r.demanda, ddmm(r.data)+'/'+r.data.slice(0,4), r.cliente, r.tecnico, r.tipo, r.categoria, r.requerente, fmtHdec(r.min), fmtH(r.min), r.atividade];
    }));
    if(formato === 'pdf') sec.larguras = {9: 230};
    return sec;
  }
  function ranking(titulo, campo, metrica){
    const dados = agrega(linhas, campo).sort(function(a,b){ return valor(b,metrica) - valor(a,metrica); });
    const tot = dados.reduce(function(t,d){ return t + valor(d,metrica); }, 0);
    return {titulo:titulo, cab:[campo === 'tecnico' ? 'Técnico' : campo === 'cliente' ? 'Cliente' : campo === 'tipo' ? 'Tipo' : 'Categoria', 'Horas', 'Chamados', 'Lançamentos', '% ' + (metrica === 'horas' ? 'das horas' : 'dos chamados')],
      num:[1,2,3,4],
      linhas: tabela(dados.map(function(d){ return [d.chave, fmtH(d.min), d.chamados, d.n, tot ? (valor(d,metrica)/tot*100).toFixed(1).replace('.',',')+'%' : '']; }))};
  }

  if(estado.vista === 'exportavel'){
    const d = EXP_DADOS || {linhas:[], de:'', ate:''};
    ex.sub = d.de ? d.de.split('-').reverse().join('/') + ' a ' + d.ate.split('-').reverse().join('/') : 'Faça uma pesquisa antes de exportar';
    ex.secoes.push({titulo:'Relatório técnico', cab:['Demanda','Data','Cliente','Tipo de Atendimento','Requerente','Atividade','Analista','Categoria','Tempo de Atendimento'],
      num:[0,8], linhas: tabela(d.linhas.map(function(l){ return [l.demanda, l.data, l.cliente, l.tipo, l.requerente, l.atividade, l.analista, l.categoria, l.tempo]; }))});
    ex.nome = 'relatorio_tecnico_' + (d.de || audDiaSP(Date.now()));
    return ex;
  }
  if(estado.vista === 'auditoria'){
    ex.sub = 'Gerado em ' + audQuando(Date.now());
    ex.secoes.push({titulo:'Registro de eventos', cab:['Data e hora','Colaborador','E-mail/login','Evento','Entrada por','Perfil','IP','Detalhe'],
      linhas: tabela(audFiltrado().map(function(e){
        return [audQuando(e.ms), e.nome, e.email, (EVENTOS_AUD[e.evento]||{rot:e.evento}).rot, audOrigem(e.origem), e.perfil, e.ip, e.detalhe];
      }))});
    ex.nome = 'auditoria_acessos_' + audDiaSP(Date.now());
    return ex;
  }
  if(estado.vista === 'acessos'){
    ex.sub = 'Gerado em ' + audQuando(Date.now());
    ex.secoes.push({titulo:'Contas de clientes', cab:['Conta','Identificador','Entra por','Clientes','Situação'],
      linhas: tabela(((ACESSOS && ACESSOS.acessos) || []).map(function(a){
        return [a.nome || '', a.identificador, a.tipo === 'email' ? 'Código no e-mail' : 'Login do GLPI', a.clientes.join(', '), a.ativo ? 'ativo' : 'inativo'];
      }))});
    ex.nome = 'acessos_clientes_' + audDiaSP(Date.now());
    return ex;
  }

  ex.resumo = [['Horas lançadas', fmtH(totMin)], ['Chamados atendidos', String(nCham)], ['Lançamentos', String(linhas.length)],
               ['Média por chamado', fmtH(nCham ? totMin/nCham : 0)]];

  if(estado.vista === 'resolucao'){
    const lista = chamadosFiltrados(), sel = noFiltroSituacao(lista);
    const resolvidos = lista.filter(function(c){ return c.sResol !== null; });
    ex.resumo = [['Chamados no período', String(lista.length)], ['Resolvidos', String(resolvidos.length)],
                 ['Até a solução (mediana)', fmtDur(mediana(valores(resolvidos,'sResol')))],
                 ['1º atendimento (mediana)', fmtDur(mediana(valores(lista,'sAtend')))]];
    ex.secoes.push({titulo:'Chamados', cab:['Chamado','Título','Cliente','Categoria','Técnicos','Situação','Registro','1º atendimento','Solução','Fechamento',
      'Até 1º atend. (h)','Atendimento (h)','Até solução (h)','Solução→fech. (h)','Em aberto há (h)'], num:[0,6,7,8,9,10,11,12,13,14],
      linhas: tabela(ordenar(sel, estado.ordResCham).map(function(c){
        return [c.id, c.titulo, c.cliente, c.categoria, c.tecnicos.join(', '), SITUACOES[c.status] || '',
          fmtDataHoraLonga(c.aberto), fmtDataHoraLonga(c.inicio), fmtDataHoraLonga(c.solucao), fmtDataHoraLonga(c.fechamento),
          horasDec(c.sAtend), horasDec(c.sTrab), horasDec(c.sResol), horasDec(c.sFech), c.status < 5 ? horasDec(c.sIdade) : ''];
      }))});
    if(formato === 'pdf'){ const s0 = ex.secoes[0]; s0.cab = s0.cab.slice(0,10); s0.linhas = s0.linhas.map(function(l){ return l.slice(0,10); }); s0.num = [0,6,7,8,9]; s0.fonte = 7; }
    ex.nome = 'tempo_resolucao_' + sufixo;
  } else if(estado.vista === 'clientes' || estado.vista === 'tecnicos'){
    const campo = estado.vista === 'clientes' ? 'cliente' : 'tecnico';
    const modo = estado.vista === 'clientes' ? estado.cPeriodo : estado.tPeriodo;
    const met = estado.vista === 'clientes' ? estado.cMetrica : estado.tMetrica;
    const m = matriz(linhas, campo, modo);
    const rotMet = {horas:'horas', chamados:'chamados', atividades:'lançamentos'}[met];
    const cab = [campo === 'cliente' ? 'Cliente' : 'Técnico'].concat(m.periodos.map(function(p){ const r = rotuloPeriodo(p,modo); return r.t+(r.s?' ('+r.s+')':''); })).concat(['Total']);
    ex.secoes.push({titulo:(campo === 'cliente' ? 'Clientes' : 'Técnicos') + ' por ' + modo + ' · ' + rotMet, cab:cab,
      num: cab.map(function(_,i){ return i; }).slice(1), fonte: cab.length > 14 ? 6.5 : 8,
      linhas: tabela(m.ents.map(function(e){
        const vals = m.periodos.map(function(p){
          const c = e.cel.get(p);
          const v = c ? (met==='horas'?c.min:met==='chamados'?c.chamados.size:c.n) : 0;
          return met==='horas' ? fmtHdec(v) : v;
        });
        return [e.nome].concat(vals).concat([met==='horas'?fmtHdec(e.min):met==='chamados'?e.chamados.size:e.n]);
      }))});
    if(campo === 'cliente' && temSolicitantes()){
      const sols = ordenar(porSolicitante(aberturasFiltradas()), estado.ordSol);
      const tot = sols.reduce(function(t,x){ return t + x.n; }, 0);
      ex.secoes.push({titulo:'Quem mais solicita', cab:['Solicitante','Cliente','Chamados','% do total','Horas','Resolução (mediana)','Em aberto','Mais pede'],
        num:[2,3,4,5,6], quebra: formato === 'pdf',
        linhas: tabela(sols.map(function(x){
          return [x.nome, x.cliente, x.n, tot ? (x.n/tot*100).toFixed(1).replace('.',',')+'%' : '', fmtH(x.min), fmtDur(x.resol), x.abertos,
                  String(x.categoria || '').split('>').pop().trim()];
        }))});
    }
    ex.nome = campo + '_' + modo + '_' + met + '_' + sufixo;
  } else if(formato === 'pdf' && estado.vista === 'resumo'){
    ex.secoes.push(ranking('Clientes por horas', 'cliente', 'horas'));
    ex.secoes.push(ranking('Técnicos por horas', 'tecnico', 'horas'));
    ex.secoes.push(ranking('Tipo de atendimento', 'tipo', 'horas'));
    ex.secoes.push(ranking('Categorias por chamados', 'categoria', 'chamados'));
    ex.secoes.forEach(function(x, i){ if(i) x.quebra = false; });
    ex.paisagem = false;
    ex.nome = 'visao_geral_' + sufixo;
  } else if(formato === 'pdf' && estado.vista === 'diario'){
    const porDia = new Map();
    linhas.forEach(function(r){
      let a = porDia.get(r.data);
      if(!a){ a = {min:0, n:0, chamados:new Set(), tecnicos:new Set()}; porDia.set(r.data, a); }
      a.min += r.min; a.n++; a.chamados.add(r.demanda); a.tecnicos.add(r.tecnico);
    });
    ex.secoes.push({titulo:'Dia a dia', cab:['Dia','Semana','Chamados','Lançamentos','Técnicos','Horas'], num:[2,3,4,5],
      linhas: tabela(Array.from(porDia.keys()).sort().map(function(d){
        const a = porDia.get(d);
        return [ddmm(d)+'/'+d.slice(0,4), DIAS[dt(d).getDay()], a.chamados.size, a.n, a.tecnicos.size, fmtH(a.min)];
      }))});
    ex.paisagem = false;
    ex.nome = 'dia_a_dia_' + sufixo;
  } else if(formato === 'pdf' && estado.vista === 'horarios'){
    const abs = aberturasFiltradas();
    const porDow = [0,0,0,0,0,0,0], porHora = new Array(24).fill(0);
    abs.forEach(function(r){ porDow[dt(r.data).getDay()]++; if(r.hora !== null) porHora[r.hora]++; });
    ex.resumo = [['Chamados abertos', String(abs.length)]].concat(ex.resumo.slice(0,1));
    ex.secoes.push({titulo:'Chamados abertos por dia da semana', cab:['Dia','Chamados','%'], num:[1,2],
      linhas: tabela([1,2,3,4,5,6,0].map(function(i){ return [DIAS[i], porDow[i], abs.length ? (porDow[i]/abs.length*100).toFixed(1).replace('.',',')+'%' : '']; }))});
    ex.secoes.push({titulo:'Chamados abertos por hora', cab:['Hora','Chamados','%'], num:[0,1,2],
      linhas: tabela(porHora.map(function(n,h){ return [String(h).padStart(2,'0')+'h', n, abs.length ? (n/abs.length*100).toFixed(1).replace('.',',')+'%' : '']; }).filter(function(l){ return l[1] > 0; }))});
    ex.paisagem = false;
    ex.nome = 'horarios_' + sufixo;
  } else {
    ex.secoes.push(lancamentos(formato === 'pdf' ? 1500 : 0));
    ex.nome = 'lancamentos_' + sufixo;
  }
  return ex;
}

/* Solicitações de uma pessoa (gaveta do solicitante). */
function exportacaoSolicitante(nome){
  const chamados = new Map(CHAMADOS.map(function(c){ return [c.id, c]; }));
  const abs = aberturasFiltradas().filter(function(r){ return r.requerente === nome; });
  const lista = abs.map(function(r){ return chamados.get(r.id) || {id:r.id, titulo:'', cliente:r.cliente, categoria:r.categoria, status:0, aberto:r.data, sTrab:0, sResol:null, sIdade:null, tecnicos:[]}; })
    .sort(function(a,b){ return String(b.aberto).localeCompare(String(a.aberto)); });
  const resolvidos = lista.filter(function(c){ return c.sResol !== null; });
  const abertos = lista.filter(function(c){ return c.status && c.status < 5; });
  const clientes = Array.from(new Set(lista.map(function(c){ return c.cliente; })));
  return {
    titulo: 'Solicitações de ' + nome,
    sub: clientes.join(', ') + ' · ' + rotuloIntervalo(),
    resumo: [['Chamados', String(lista.length)], ['Horas lançadas', fmtH(lista.reduce(function(t,c){ return t + (c.sTrab||0); },0)/60)],
             ['Até a solução (mediana)', fmtDur(mediana(valores(resolvidos,'sResol')))], ['Em aberto', String(abertos.length)]],
    secoes: [{titulo:'Solicitações', cab:['Chamado','Título','Categoria','Técnicos','Registro','Solução','Até a solução','Situação'], num:[0,4,5,6],
      linhas: lista.map(function(c){
        return [String(c.id), c.titulo || '', String(c.categoria || '').split('>').pop().trim(), (c.tecnicos || []).join(', '),
          fmtDataHoraLonga(c.aberto && c.aberto.length > 10 ? c.aberto : ''), fmtDataHoraLonga(c.solucao), c.sResol !== null ? fmtDur(c.sResol) : (c.status && c.status < 5 ? 'aberto há ' + fmtDur(c.sIdade) : ''),
          SITUACOES[c.status] || ''];
      })}],
    paisagem: true,
    nome: 'solicitacoes_' + nome.normalize('NFD').replace(/[̀-ͯ]/g,'').replace(/[^a-z0-9]+/gi,'_').toLowerCase() + '_' + sufixoArquivo()
  };
}

function exportarCSV(ex){
  const partes = [];
  ex.secoes.forEach(function(sec, i){
    if(ex.secoes.length > 1){ if(i) partes.push(''); partes.push(csvCampo(sec.titulo)); }
    partes.push(sec.cab.map(csvCampo).join(';'));
    sec.linhas.forEach(function(l){ partes.push(l.map(csvCampo).join(';')); });
  });
  baixar(ex.nome + '.csv', partes.join('\r\n'));
  notificar('Arquivo gerado: ' + ex.nome + '.csv');
}

/* ---- PDF com a identidade OneWay IT (jsPDF, carregado só na primeira vez) ---- */
function carregarScript(src){
  return new Promise(function(ok, falha){
    const s = document.createElement('script'); s.src = src; s.onload = ok;
    s.onerror = function(){ falha(new Error('Não consegui carregar o gerador de PDF.')); };
    document.head.appendChild(s);
  });
}
async function prepararPDF(){
  if(!(window.jspdf && window.jspdf.jsPDF)) await carregarScript('/static/relatorio/vendor/jspdf.umd.min.js');
  if(!window.jspdf.jsPDF.API.autoTable) await carregarScript('/static/relatorio/vendor/jspdf.plugin.autotable.min.js');
  return window.jspdf.jsPDF;
}
const COR = {navy:[14,26,36], laranja:[0,118,206], tinta:[18,33,44], tinta2:[74,91,104], fraca:[124,140,153], linha:[221,227,233], zebra:[245,247,249], branco:[255,255,255]};

async function exportarPDF(ex){
  notificar('Gerando o PDF...');
  let JsPDF;
  try{ JsPDF = await prepararPDF(); }catch(e){ notificar(e.message); return; }
  const doc = new JsPDF({orientation: ex.paisagem ? 'landscape' : 'portrait', unit:'pt', format:'a4'});
  const W = doc.internal.pageSize.getWidth(), H = doc.internal.pageSize.getHeight(), M = 36;
  const quando = new Date().toLocaleString('pt-BR', {timeZone:'America/Sao_Paulo', day:'2-digit', month:'2-digit', year:'numeric', hour:'2-digit', minute:'2-digit'}).replace(',', ' às');
  const autor = SESSAO ? (SESSAO.nome || SESSAO.email || '') : '';

  function moldura(){
    doc.setFillColor.apply(doc, COR.navy); doc.rect(0, 0, W, 52, 'F');
    doc.setFillColor.apply(doc, COR.laranja); doc.rect(0, 52, W, 3, 'F');
    doc.setFont('helvetica', 'bold'); doc.setFontSize(20);
    doc.setTextColor.apply(doc, COR.branco); doc.text('VIA', M, 33);
    const w = doc.getTextWidth('VIA');
    doc.setTextColor.apply(doc, COR.laranja); doc.text('3', M + w, 33);
    doc.setFont('helvetica', 'normal'); doc.setFontSize(7); doc.setTextColor(169, 180, 189);
    doc.text('T E C N O L O G I A', M + w + 16, 32);
    doc.setFontSize(9); doc.setTextColor.apply(doc, COR.branco);
    doc.text('Relatório de Chamados', W - M, 26, {align:'right'});
    doc.setFontSize(7.5); doc.setTextColor(169, 180, 189);
    doc.text(ex.titulo.length > 70 ? ex.titulo.slice(0, 67) + '...' : ex.titulo, W - M, 38, {align:'right'});
    doc.setDrawColor.apply(doc, COR.linha); doc.setLineWidth(0.5); doc.line(M, H - 28, W - M, H - 28);
    doc.setFontSize(7.5); doc.setTextColor.apply(doc, COR.fraca);
    doc.text('OneWay IT · Relatório de Chamados · gerado em ' + quando + (autor ? ' por ' + autor : ''), M, H - 16);
    doc.text('Página ' + doc.internal.getCurrentPageInfo().pageNumber + ' de {total}', W - M, H - 16, {align:'right'});
  }

  moldura();
  let y = 84;
  doc.setFont('helvetica', 'bold'); doc.setFontSize(17); doc.setTextColor.apply(doc, COR.tinta);
  doc.text(ex.titulo, M, y);
  y += 16;
  doc.setFont('helvetica', 'normal'); doc.setFontSize(9.5); doc.setTextColor.apply(doc, COR.tinta2);
  doc.text(doc.splitTextToSize(ex.sub || '', W - 2*M), M, y);
  y += 18;

  if(ex.resumo && ex.resumo.length){
    const gap = 10, n = ex.resumo.length, bw = (W - 2*M - gap*(n-1)) / n;
    ex.resumo.forEach(function(k, i){
      const x = M + i*(bw + gap);
      doc.setFillColor.apply(doc, COR.zebra); doc.roundedRect(x, y, bw, 48, 4, 4, 'F');
      doc.setFillColor.apply(doc, COR.laranja); doc.rect(x, y, 3, 48, 'F');
      doc.setFont('helvetica', 'bold'); doc.setFontSize(15); doc.setTextColor.apply(doc, COR.tinta);
      doc.text(k[1], x + 12, y + 22);
      doc.setFont('helvetica', 'normal'); doc.setFontSize(7.5); doc.setTextColor.apply(doc, COR.fraca);
      doc.text(k[0].toUpperCase(), x + 12, y + 38);
    });
    y += 66;
  }

  ex.secoes.forEach(function(sec){
    if(sec.quebra || y > H - 120){ doc.addPage(); moldura(); y = 80; }
    doc.setFont('helvetica', 'bold'); doc.setFontSize(10.5); doc.setTextColor.apply(doc, COR.laranja);
    doc.text(sec.titulo.toUpperCase(), M, y);
    doc.setFont('helvetica', 'normal'); doc.setFontSize(8); doc.setTextColor.apply(doc, COR.fraca);
    doc.text(sec.linhas.length + (sec.linhas.length === 1 ? ' linha' : ' linhas') + (sec.nota ? ' · ' + sec.nota : ''), W - M, y, {align:'right'});
    const estilos = {};
    (sec.num || []).forEach(function(i){ estilos[i] = {halign:'right'}; });
    Object.keys(sec.larguras || {}).forEach(function(i){ estilos[i] = Object.assign(estilos[i] || {}, {cellWidth: sec.larguras[i]}); });
    doc.autoTable({
      head: [sec.cab], body: sec.linhas.length ? sec.linhas : [[{content:'Nenhum registro no filtro atual.', colSpan: sec.cab.length}]],
      startY: y + 8, margin: {top: 72, bottom: 40, left: M, right: M},
      styles: {font:'helvetica', fontSize: sec.fonte || 8, cellPadding: 4, textColor: COR.tinta, lineColor: COR.linha, lineWidth: 0.4, overflow:'linebreak', valign:'middle'},
      headStyles: {fillColor: COR.navy, textColor: COR.branco, fontStyle:'bold', fontSize: (sec.fonte || 8) - 0.5},
      alternateRowStyles: {fillColor: COR.zebra},
      columnStyles: estilos,
      didParseCell: function(d){ if(d.section === 'head' && (sec.num || []).indexOf(d.column.index) > -1) d.cell.styles.halign = 'right'; },
      didDrawPage: function(d){ if(d.pageNumber > 1 || doc.internal.getCurrentPageInfo().pageNumber > 1) moldura(); }
    });
    y = doc.lastAutoTable.finalY + 28;
  });

  if(typeof doc.putTotalPages === 'function') doc.putTotalPages('{total}');
  doc.save(ex.nome + '.pdf');
  notificar('Arquivo gerado: ' + ex.nome + '.pdf');
}

function exportar(formato, ex){
  if(formato === 'pdf') exportarPDF(ex); else exportarCSV(ex);
}

/* Excel no modelo de relatório técnico: na aba Relatório exportável usa os filtros dela; nas outras, o período em tela (todos os técnicos e clientes). */
function exportarTecnico(){
  let q;
  if(estado.vista === 'exportavel'){
    const f = document.getElementById('formExportavel');
    if(!f.inicio.value || !f.fim.value){ notificar('Informe a data inicial e a final.'); return; }
    q = expParams();
  }else{
    const de = document.getElementById('fDe').value, ate = document.getElementById('fAte').value;
    if(!de || !ate){ notificar('Escolha o período (De e até) para exportar.'); return; }
    q = new URLSearchParams({inicio:de, fim:ate, tecnico:0, cliente:0}).toString();
  }
  location.href = '/relatorio/api/relatorio-tecnico.xlsx?' + q;
}

/* Botão Exportar: abre o menu PDF / CSV. */
(function(){
  const bt = document.getElementById('btnExportar'), menu = document.getElementById('menuExportar');
  function fechar(){ menu.hidden = true; bt.setAttribute('aria-expanded', 'false'); }
  bt.addEventListener('click', function(e){
    e.stopPropagation();
    const abrir = menu.hidden;
    menu.hidden = !abrir; bt.setAttribute('aria-expanded', abrir ? 'true' : 'false');
  });
  menu.addEventListener('click', function(e){
    const b = e.target.closest('[data-formato]');
    if(!b) return;
    fechar();
    if(b.dataset.formato === 'xlsx'){ exportarTecnico(); return; }
    if(estado.vista === 'auditoria' && !AUD) return;
    exportar(b.dataset.formato, exportacao(b.dataset.formato));
  });
  document.addEventListener('click', function(e){ if(!menu.hidden && !e.target.closest('.exportar')) fechar(); });
  document.addEventListener('keydown', function(e){ if(e.key === 'Escape') fechar(); });
})();

/* Exportar direto da gaveta do solicitante. */
document.addEventListener('click', function(e){
  const b = e.target.closest('[data-exp-sol]');
  if(b) exportar(b.dataset.expSol, exportacaoSolicitante(b.dataset.nome));
});

function notificar(msg){
  const el = document.getElementById('aviso');
  el.textContent = msg; el.hidden = false;
  clearTimeout(el._t);
  el._t = setTimeout(function(){ el.hidden = true; }, 3200);
}

/* ============ CSV ============ */
function dividirCSV(texto){
  const linhas = []; let campo = '', linha = [], aspas = false;
  texto = texto.replace(/^\ufeff/, '');
  for(let i = 0; i < texto.length; i++){
    const c = texto[i];
    if(aspas){
      if(c === '"'){ if(texto[i+1] === '"'){ campo += '"'; i++; } else aspas = false; }
      else campo += c;
    } else if(c === '"'){ aspas = true; }
    else if(c === ';'){ linha.push(campo); campo = ''; }
    else if(c === '\n'){ linha.push(campo); linhas.push(linha); linha = []; campo = ''; }
    else if(c === '\r'){ /* ignora */ }
    else campo += c;
  }
  if(campo.length || linha.length){ linha.push(campo); linhas.push(linha); }
  return linhas.filter(function(l){ return l.some(function(x){ return x.trim() !== ''; }); });
}
function interpretarCSV(texto){
  const linhas = dividirCSV(texto);
  const cab = linhas[0].map(function(c){ return c.trim().toLowerCase(); });
  function idx(nomes){
    for(let i = 0; i < cab.length; i++){
      for(let j = 0; j < nomes.length; j++){ if(cab[i].indexOf(nomes[j]) === 0) return i; }
    }
    return -1;
  }
  const iD = idx(['demanda','chamado','id']), iDt = idx(['data']), iC = idx(['cliente','entidade']),
        iT = idx(['tipo']), iR = idx(['requerente','solicitante']), iA = idx(['atividade','descri']),
        iAn = idx(['analista','técnico','tecnico']), iCat = idx(['categoria']), iTm = idx(['tempo','duração','duracao']);
  /* Coluna opcional com horario de relogio: usada para a analise de horarios e picos. */
  const iHr = idx(['data de abertura','data abertura','abertura','criação','criacao','data/hora','horário','horario','hora']);
  if(iDt < 0 || iC < 0 || iAn < 0 || iTm < 0) throw new Error('colunas obrigatórias não encontradas');
  const saida = [];
  for(let i = 1; i < linhas.length; i++){
    const l = linhas[i];
    if(!l[iDt]) continue;
    if(ehExcluido(l[iAn])) continue;
    const p = String(l[iDt]).trim().slice(0,10).split(/[-\/]/);
    let iso;
    if(p[0].length === 4) iso = p[0]+'-'+p[1].padStart(2,'0')+'-'+p[2].padStart(2,'0');
    else iso = p[2]+'-'+p[1].padStart(2,'0')+'-'+p[0].padStart(2,'0');
    /* Extrai a hora do relogio, se o export trouxer data com hora ou coluna propria. */
    let hora = null;
    const fonteHora = (iHr > -1 ? String(l[iHr]||'') : '') + ' ' + String(l[iDt]||'');
    const mh = fonteHora.match(/(?:^|[\sT])([01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?![\d:])/);
    if(mh) hora = parseInt(mh[1], 10);

    const t = String(l[iTm] || '0:00:00').trim().split(':');
    const min = (+t[0]||0)*60 + (+t[1]||0) + (+t[2]||0)/60;
    const limpaPref = function(s){ return String(s||'').replace(/^\s*\d+\./,'').trim(); };
    saida.push({
      demanda: parseInt(l[iD], 10) || 0,
      data: iso,
      cliente: limpaPref(l[iC]) || '—',
      tecnico: String(l[iAn]||'—').replace(/\s*-\s*OneWay IT\s*$/i,'').replace(/\s{2,}/g,' ').trim(),
      tipo: limpaPref(l[iT]) || 'Não informado',
      categoria: String(l[iCat]||'—').trim(),
      requerente: String(l[iR]||'—').trim(),
      min: min,
      atividade: String(l[iA]||'').replace(/\[[0-9a-f\-\.]{20,}\]/g,'').replace(/\s+/g,' ').trim().slice(0,150),
      hora: hora
    });
  }
  return saida;
}

/* ============ atualização automática ============ */
function marcarOrigem(p){
  const el = document.getElementById('chipAtualizacao');
  if(p.fonte === 'glpi'){
    el.innerHTML = '<span class="ao-vivo"><i></i>Central · ' + esc(p.atualizadoEm || 'agora') + '</span>';
  } else if(p.importadoEm){
    el.textContent = 'Base de ' + p.importadoEm + (p.importadoPor ? ' · ' + p.importadoPor : '');
  }
  const av = document.getElementById('avisoBase');
  if(av){ av.textContent = p.aviso || ''; av.hidden = !p.aviso; }
}

/* Só baixa os dados de novo quando o servidor avisa que a base mudou —
   e nunca com a aba em segundo plano. */
let versaoAtual = 0, relogioVigia = null;
function vigiarAtualizacoes(versao){
  versaoAtual = versao || 0;
  if(relogioVigia) return;
  relogioVigia = setInterval(async function(){
    if(document.visibilityState !== 'visible') return;
    try{
      const r = await fetch('/relatorio/api/versao', {credentials:'same-origin'});
      if(r.status === 401){ window.top.location.href = '/entrar'; return; }
      const v = await r.json();
      if(v.versao && v.versao !== versaoAtual) await recarregar();
    }catch(e){ /* rede instável não pode quebrar a tela */ }
  }, Number(30000));
}

async function recarregar(){
  const r = await fetch('/relatorio/api/dados', {credentials:'same-origin'});
  if(r.status === 401){ window.top.location.href = '/entrar'; return; }
  const p = await r.json();
  if(!p.rows || !p.rows.length) return;
  versaoAtual = p.versao || versaoAtual;
  carregarPayload(p);
  preencherSelects();
  pintar();
  marcarOrigem(p);
}

/* ============ início ============ */
function mostrarEstadoVazio(msg){
  document.getElementById('vazioGeral').innerHTML =
    '<div class="cartao-flutuante sem-dados"><h3>Nenhum relatório carregado</h3><p>' + esc(msg) + '</p></div>';
  document.getElementById('vazioGeral').hidden = false;
  document.querySelector('main').hidden = true;
  document.querySelector('.filtros').hidden = true;
}
async function carregarSessao(){
  try{
    const r = await fetch('/relatorio/api/sessao', {credentials:'same-origin'});
    if(r.status === 401){ window.top.location.href = '/entrar'; return null; }
    const s = await r.json();
    SESSAO = s;
    const rotulo = s.nome || s.email;
    document.getElementById('emailSessao').textContent = rotulo;
    document.getElementById('emailSessao').title = s.perfil ? rotulo + ' · ' + s.perfil : rotulo;
    document.getElementById('inicial').textContent = (rotulo || '?').charAt(0);

    /* Quem vê só os próprios números precisa saber disso — senão acha que a
       operação inteira encolheu. */
    const faixa = document.getElementById('faixaEscopo');
    if(s.escopo === 'cliente'){
      faixa.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg>'
        + '<span>Você está vendo os chamados de <strong>' + esc((s.clientes || []).join(', ')) + '</strong>.</span>';
      faixa.hidden = false;
      const abaTec = document.querySelector('.item[data-vista="tecnicos"]');
      if(abaTec) abaTec.hidden = true;
    } else if(s.escopo === 'atendidos'){
      faixa.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg>'
        + '<span>Você está vendo os clientes que atende: <strong>' + esc((s.clientes || []).join(', ') || 'nenhum cliente ligado a você') + '</strong>.</span>';
      faixa.hidden = false;
    } else if(s.escopo === 'proprio'){
      faixa.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg>'
        + '<span>Você está vendo <strong>apenas os seus lançamentos</strong>. '
        + 'A visão da operação completa é liberada para supervisão.</span>';
      faixa.hidden = false;
      /* Sem comparação entre colegas, o menu de técnicos perde o sentido. */
      const abaTec = document.querySelector('.item[data-vista="tecnicos"]');
      if(abaTec) abaTec.hidden = true;
    } else {
      faixa.hidden = true;
    }

    /* A guia de auditoria só aparece para quem administra o painel. */
    if(s.podeExportar){   /* na Central: Controle traz só o Relatório exportável */
      document.getElementById('rotControle').hidden = false;
      document.querySelector('.item[data-vista="exportavel"]').hidden = false;
      document.getElementById('itemExpTecnico').hidden = false;   // o .xlsx é só da gestão e coordenação (mesmo direito do exportável)
    }
    if(s.podeAuditar){
      document.getElementById('rotControle').hidden = false;
      document.querySelector('.item[data-vista="auditoria"]').hidden = false;
      document.querySelector('.item[data-vista="acessos"]').hidden = false;
    }
    return s;
  }catch(e){ return null; }
}
document.getElementById('btnAtualizar').addEventListener('click', async function(){
  const bt = this;
  bt.disabled = true;
  if(estado.vista === 'auditoria'){
    await abrirAuditoria();
    bt.disabled = false;
    return;
  }
  if(estado.vista === 'exportavel'){
    bt.disabled = false;
    document.getElementById('formExportavel').requestSubmit();
    return;
  }
  try{
    const r = await fetch('/relatorio/api/dados?forcar=1', {credentials:'same-origin'});
    if(r.status === 401){ window.top.location.href = '/entrar'; return; }
    const p = await r.json();
    versaoAtual = p.versao || versaoAtual;
    carregarPayload(p);
    preencherSelects(); pintar(); marcarOrigem(p);
    notificar('Dados atualizados a partir do GLPI.');
  }catch(e){
    notificar('Não consegui atualizar agora.');
  }finally{ bt.disabled = false; }
});
document.getElementById('btnSair').addEventListener('click', async function(){
  try{ await fetch('/relatorio/api/acesso/sair', {method:'POST', credentials:'same-origin'}); }catch(e){}
  window.top.location.href = '/entrar';
});
async function iniciar(){
  try{
    await carregarSessao();
    const resp = await fetch('/relatorio/api/dados', {credentials:'same-origin'});
    if(resp.status === 401){ window.top.location.href = '/entrar'; return; }
    const p = await resp.json();
    if(!p.rows || !p.rows.length){
      mostrarEstadoVazio('Ainda não há lançamentos no GLPI para exibir. Use "Atualizar" para buscar de novo.');
      return;
    }
    carregarPayload(p);
    document.getElementById('vazioGeral').hidden = true;
    document.querySelector('main').hidden = false;
    document.querySelector('.filtros').hidden = false;
    preencherSelects();
    pintar();
    marcarOrigem(p);
    if(p.fonte === 'glpi') vigiarAtualizacoes(p.versao);
  }catch(err){
    mostrarEstadoVazio('Não foi possível carregar os dados agora. Recarregue a página em instantes.');
  }
}
iniciar().then(function(){
  /* Central: abre direto na aba pedida (ex.: ?vista=exportavel) */
  const v = new URLSearchParams(location.search).get('vista');
  const b = v && document.querySelector('.item[data-vista="' + v + '"]');
  if(b) b.click();
});
