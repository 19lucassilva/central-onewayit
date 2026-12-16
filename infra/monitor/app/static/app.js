if (window.Chart) { Chart.defaults.font.family = "Epilogue, Poppins, system-ui, sans-serif"; Chart.defaults.font.size = 12; }
"use strict";
const $ = s => document.querySelector(s);
const h = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const estado = {eu: null, pagina: "painel", pHost: "6h", pCont: "6h", graficos: [], timer: null, visao: null};

async function api(caminho, opt = {}) {
  const r = await fetch("/api" + caminho, {headers: {"Content-Type": "application/json"}, credentials: "same-origin", ...opt,
    body: opt.body && typeof opt.body !== "string" ? JSON.stringify(opt.body) : opt.body});
  if (r.status === 401) { mostrarEntrada(); throw new Error("sessão"); }
  if (!r.ok) { let m = "Erro " + r.status; try { m = (await r.json()).detail || m } catch (e) {} throw new Error(m); }
  return r.json();
}

// ---------- formatação ----------
const fmtPct = v => v == null ? "—" : v.toFixed(v < 10 ? 1 : 0) + "%";
function fmtBytes(b) { if (b == null) return "—"; const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; while (b >= 1024 && i < 4) { b /= 1024; i++ } return b.toFixed(b < 10 && i ? 1 : 0) + " " + u[i]; }
const fmtBps = b => b == null ? "—" : fmtBytes(b) + "/s";
function fmtDur(s) { s = Math.floor(s); if (s < 3600) return Math.max(1, Math.floor(s / 60)) + " min"; if (s < 86400) return Math.floor(s / 3600) + " h " + Math.floor(s % 3600 / 60) + " min"; return Math.floor(s / 86400) + " d " + Math.floor(s % 86400 / 3600) + " h"; }
const fmtData = iso => iso ? new Date(iso).toLocaleString("pt-BR", {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"}) : "—";
const desde = iso => iso ? fmtDur((Date.now() - new Date(iso)) / 1000) : "—";
function medidor(v, a, e) { const c = v == null ? "" : v >= e ? "erro" : v >= a ? "aviso" : ""; return `<div class="medidor"><i class="${c}" style="width:${Math.min(100, v || 0)}%"></i></div>`; }
function estadoCont(c) {
  if (c.estado !== "running") return `<span class="etiqueta erro">${h(c.estado)}</span>`;
  if (c.saude === "unhealthy") return `<span class="etiqueta erro">unhealthy</span>`;
  if (c.saude === "starting") return `<span class="etiqueta aviso">iniciando</span>`;
  return `<span class="etiqueta ok">${c.saude === "healthy" ? "saudável" : "rodando"}</span>`;
}

// ---------- entrada ----------
function mostrarEntrada() { $("#app").hidden = true; $("#entrada").hidden = false; $("#temaEntrada").hidden = false; clearInterval(estado.timer); }
let codigoPedido = false;
$("#fEmail").addEventListener("submit", async ev => {
  ev.preventDefault(); $("#entErro").textContent = "";
  const email = $("#iEmail").value.trim();
  try {
    if (!codigoPedido) {
      await api("/solicitar-codigo", {method: "POST", body: {email}});
      codigoPedido = true; $("#blocoCod").hidden = false; $("#bOutro").hidden = false; $("#iEmail").readOnly = true;
      $("#entTit").textContent = "Código enviado"; $("#entSub").innerHTML = `Enviamos um código de 6 dígitos para <b>${h(email)}</b>. Ele expira em 10 minutos.`;
      $("#bEnt").textContent = "Entrar"; $("#iCod").focus();
    } else {
      await api("/entrar", {method: "POST", body: {email, codigo: $("#iCod").value.trim()}});
      iniciar();
    }
  } catch (e) { $("#entErro").textContent = e.message; }
});
$("#bOutro").onclick = () => { codigoPedido = false; $("#blocoCod").hidden = true; $("#bOutro").hidden = true; $("#iEmail").readOnly = false; $("#iCod").value = "";
  $("#entTit").textContent = "Acesse o Monitor"; $("#entSub").textContent = "Informe seu e-mail corporativo. Enviaremos um código de acesso."; $("#bEnt").textContent = "Receber código"; };
$("#bSair").onclick = async () => { await api("/sair", {method: "POST"}); location.hash = ""; mostrarEntrada(); };
// tema claro/escuro (sol/lua), como na Central
function botoesTema() {
  const t = document.documentElement.dataset.theme;
  const html = `<span class="bt-tema" role="group" aria-label="Tema"><button type="button" data-tema="claro" class="${t === "claro" ? "on" : ""}" title="Tema claro" aria-label="Tema claro"><svg class="ic"><use href="#i-sol"/></svg></button><button type="button" data-tema="escuro" class="${t === "escuro" ? "on" : ""}" title="Tema escuro" aria-label="Tema escuro"><svg class="ic"><use href="#i-lua"/></svg></button></span>`;
  ["#temaEntrada", "#temaMenu"].forEach(sel => { $(sel).innerHTML = html; });
}
document.addEventListener("click", e => {
  const b = e.target.closest("[data-tema]"); if (!b) return;
  document.documentElement.dataset.theme = b.dataset.tema;
  try { localStorage.setItem("ow-tema", b.dataset.tema); } catch (x) {}
  botoesTema(); if (!$("#app").hidden) rotear(true);
});
botoesTema();

async function iniciar() {
  try { estado.eu = await api("/eu"); } catch (e) { return; }
  $("#entrada").hidden = true; $("#temaEntrada").hidden = true; $("#app").hidden = false;
  $("#euIni").textContent = estado.eu.nome.split(/\s+/).filter(Boolean).slice(0, 2).map(x => x[0]).join("").toUpperCase();
  $("#euNome").textContent = estado.eu.nome; $("#euEmail").textContent = estado.eu.email;
  document.querySelectorAll(".so-admin").forEach(x => x.hidden = !estado.eu.admin);
  rotear(); clearInterval(estado.timer);
  estado.timer = setInterval(() => { if (["painel", "containers", "http", "alertas"].includes(estado.pagina) && $("#gaveta").hidden) rotear(true); }, 30000);
}

// ---------- roteamento ----------
const TITULOS = {painel: "Painel", containers: "Containers", http: "Checagens HTTP", alertas: "Alertas", equipe: "Equipe e acessos", config: "Configuração", ajuda: "Como usar"};
window.addEventListener("hashchange", () => rotear());
async function rotear(silencioso) {
  const p = (location.hash || "#painel").slice(1);
  estado.pagina = TITULOS[p] ? p : "painel";
  document.querySelectorAll(".menu nav a").forEach(a => a.classList.toggle("on", a.dataset.p === estado.pagina));
  $("#titulo").textContent = TITULOS[estado.pagina];
  try {
    const v = await api("/visao"); estado.visao = v;
    const n = v.alertas.length; $("#nAlertas").hidden = !n; $("#nAlertas").textContent = n;
    $("#atualizado").textContent = v.em ? `${estado.eu.servidor} · coleta ${fmtData(v.em)}` : "aguardando a primeira coleta…";
    await PAGINAS[estado.pagina](v, silencioso);
  } catch (e) { if (e.message !== "sessão") $("#conteudo").innerHTML = `<div class="cartao vazio">${h(e.message)}</div>`; }
}
function limparGraficos() { estado.graficos.forEach(g => g.destroy()); estado.graficos = []; }
function cores() { const s = getComputedStyle(document.documentElement); return {t: s.getPropertyValue("--tinta-2").trim(), b: s.getPropertyValue("--borda").trim()}; }
function grafico(id, labels, series, opts = {}) {
  const el = document.getElementById(id); if (!el) return; const c = cores();
  const g = new Chart(el, {type: "line", data: {labels, datasets: series.map(s => ({borderWidth: 2, pointRadius: 0, tension: .3, fill: false, ...s}))},
    options: {responsive: true, maintainAspectRatio: false, animation: false, interaction: {mode: "index", intersect: false},
      plugins: {legend: {labels: {color: c.t, boxWidth: 12}}}, scales: {x: {ticks: {color: c.t, maxTicksLimit: 8}, grid: {color: c.b}},
        y: {ticks: {color: c.t}, grid: {color: c.b}, beginAtZero: true, ...(opts.y || {})}}}});
  estado.graficos.push(g);
}
const rotulos = (rows, longo) => rows.map(r => new Date(r.t * 1000).toLocaleString("pt-BR", longo ? {day: "2-digit", month: "2-digit", hour: "2-digit"} : {hour: "2-digit", minute: "2-digit"}));
const periodos = (atual, alvo) => `<div class="periodos" data-grafico="${alvo}">${["1h", "6h", "24h", "7d"].map(p => `<button data-p="${p}" class="${p === atual ? "on" : ""}">${p}</button>`).join("")}</div>`;

// ---------- páginas ----------
const PAGINAS = {
  async painel(v) {
    const hst = v.host || {}, rodando = v.containers.filter(c => c.estado === "running").length;
    const okHttp = v.http.filter(x => x.ativo && !x.ultimo_erro).length, ativos = v.http.filter(x => x.ativo).length;
    limparGraficos();
    $("#conteudo").innerHTML = `
    <div class="grade g4">
      <div class="cartao metrica"><div class="rotulo">CPU do servidor</div><div class="valor">${fmtPct(hst.cpu_pct)}</div>${medidor(hst.cpu_pct, 70, 85)}<div class="detalhe">${hst.ncpu || "—"} núcleos · carga ${hst.carga != null ? hst.carga.toFixed(2) : "—"}</div></div>
      <div class="cartao metrica"><div class="rotulo">Memória</div><div class="valor">${fmtPct(hst.mem_pct)}</div>${medidor(hst.mem_pct, 75, 90)}<div class="detalhe">${fmtBytes(hst.mem_usada)} de ${fmtBytes(hst.mem_total)}</div></div>
      <div class="cartao metrica"><div class="rotulo">Disco</div><div class="valor">${fmtPct(hst.disco_pct)}</div>${medidor(hst.disco_pct, 75, 85)}<div class="detalhe">${fmtBytes(hst.disco_usado)} de ${fmtBytes(hst.disco_total)}</div></div>
      <div class="cartao metrica"><div class="rotulo">Containers</div><div class="valor">${rodando}<small style="font-size:15px;color:var(--tinta-2)"> / ${v.containers.length}</small></div><div class="detalhe">rodando agora</div></div>
      <div class="cartao metrica"><div class="rotulo">Endereços no ar</div><div class="valor" style="color:${okHttp < ativos ? "var(--erro)" : "inherit"}">${okHttp}<small style="font-size:15px;color:var(--tinta-2)"> / ${ativos}</small></div><div class="detalhe">checados a cada minuto</div></div>
      <div class="cartao metrica"><div class="rotulo">Alertas abertos</div><div class="valor" style="color:${v.alertas.length ? "var(--erro)" : "var(--ok)"}">${v.alertas.length}</div><div class="detalhe">${v.alertas.length ? "veja abaixo" : "tudo em ordem"}</div></div>
      <div class="cartao metrica"><div class="rotulo">Uptime do servidor</div><div class="valor" style="font-size:20px">${hst.uptime_s ? fmtDur(hst.uptime_s) : "—"}</div><div class="detalhe">desde o último reinício</div></div>
    </div>
    <div class="grade g2" style="margin-top:14px">
      <div class="cartao"><div class="titulo"><h3>Servidor: últimas horas</h3>${periodos(estado.pHost, "host")}</div><div class="grafico"><canvas id="gHost"></canvas></div></div>
      <div class="cartao"><div class="titulo"><h3>Alertas abertos</h3><a href="#alertas">ver todos →</a></div>
        ${v.alertas.length ? v.alertas.slice(0, 6).map(a => `<div class="alerta-item"><span class="ponto erro" style="margin-top:6px"></span><div><b>${h(a.titulo)}</b><div class="texto-3">${h(a.detalhe)} · há ${desde(a.aberto_em)}</div></div></div>`).join("") : `<div class="vazio">✓ Nenhum alerta aberto</div>`}</div>
    </div>
    <div class="grade g2" style="margin-top:14px">
      <div class="cartao"><div class="titulo"><h3>Checagens HTTP</h3><a href="#http">gerenciar →</a></div>
        <table class="tabela"><tbody>${v.http.filter(x => x.ativo).map(x => `<tr><td><span class="ponto ${x.ultimo_erro ? "erro" : (x.ultimo_ms > 4000 ? "aviso" : "")}"></span>${h(x.nome)}</td><td class="mono texto-3">${x.ultimo_ms != null ? Math.round(x.ultimo_ms) + " ms" : "—"}</td><td class="texto-3">${x.disponibilidade_24h != null ? x.disponibilidade_24h.toFixed(1) + "% 24h" : ""}</td></tr>`).join("")}</tbody></table></div>
      <div class="cartao"><div class="titulo"><h3>Containers</h3><a href="#containers">detalhes →</a></div>
        <table class="tabela"><tbody>${v.containers.map(c => `<tr class="clica" data-ct="${h(c.nome)}"><td><b>${h(c.apelido || c.nome)}</b><div class="texto-3 mono">${h(c.nome)}</div></td><td>${estadoCont(c)}</td><td class="mono texto-3">${fmtPct(c.cpu_pct)} CPU<br>${fmtBytes(c.mem_bytes)}</td></tr>`).join("")}</tbody></table></div>
    </div>`;
    ligarContainers(); ligarPeriodos();
    const rows = await api("/host/historico?periodo=" + estado.pHost);
    grafico("gHost", rotulos(rows, estado.pHost === "7d"), [{label: "CPU %", data: rows.map(r => r.cpu), borderColor: "#0076CE"},
      {label: "Memória %", data: rows.map(r => r.mem), borderColor: "#999999"}, {label: "Disco %", data: rows.map(r => r.disco), borderColor: "#F0A429"}], {y: {max: 100}});
  },

  async containers(v) {
    limparGraficos();
    $("#conteudo").innerHTML = `<div class="cartao"><div class="titulo"><h3>${v.containers.length} containers</h3><span class="texto-3 mono">coleta a cada minuto · clique para detalhes</span></div>
      <div style="overflow:auto"><table class="tabela"><thead><tr><th>Sistema</th><th>Estado</th><th>CPU</th><th>Memória</th><th>Rede</th><th>No ar há</th><th>Reinícios</th></tr></thead><tbody>
      ${v.containers.map(c => `<tr class="clica" data-ct="${h(c.nome)}"><td><b>${h(c.apelido || c.nome)}</b><div class="texto-3 mono">${h(c.nome)} · ${h(c.imagem)}</div></td>
        <td>${estadoCont(c)}</td><td style="min-width:110px"><span class="mono">${fmtPct(c.cpu_pct)}</span>${medidor(c.cpu_pct, 70, 85)}</td>
        <td style="min-width:130px"><span class="mono">${fmtBytes(c.mem_bytes)}</span>${c.mem_pct != null ? medidor(c.mem_pct, 75, 90) : ""}</td>
        <td class="mono texto-3">↓ ${fmtBps(c.rede_rx_bps)}<br>↑ ${fmtBps(c.rede_tx_bps)}</td><td class="texto-3">${c.estado === "running" ? desde(c.iniciado) : "—"}</td><td class="mono">${c.reinicios}</td></tr>`).join("")}
      </tbody></table></div></div>`;
    ligarContainers();
  },

  async http(v) {
    limparGraficos();
    const adm = estado.eu.admin;
    $("#conteudo").innerHTML = `${adm ? `<div class="cartao" style="margin-bottom:14px"><div class="titulo"><h3 id="hTit">Nova checagem</h3></div>
      <form id="fHttp" class="form-linha"><input type="hidden" id="hId"><label>Nome<input id="hNome" required placeholder="Ex.: Site do cliente"></label>
      <label>Endereço<input id="hUrl" required placeholder="https://..."></label><label>Código esperado<input id="hEsp" type="number" placeholder="qualquer < 400"></label>
      <div style="display:flex;gap:6px;margin:10px 0"><button class="botao">Salvar</button><button type="button" class="botao secundario" id="hLimpar">Limpar</button></div></form>
      <div class="texto-3">Sem código esperado, qualquer resposta abaixo de 400 conta como no ar. Endereços internos (127.0.0.1) também funcionam.</div></div>` : ""}
    <div class="cartao"><table class="tabela"><thead><tr><th>Endereço</th><th>Situação</th><th>Tempo</th><th>24 h</th><th>Última</th>${adm ? "<th></th>" : ""}</tr></thead><tbody>
      ${v.http.map(x => `<tr><td><b>${h(x.nome)}</b><div class="texto-3 mono">${h(x.url)}</div></td>
        <td>${!x.ativo ? `<span class="etiqueta">pausada</span>` : x.ultimo_erro ? `<span class="etiqueta erro" title="${h(x.ultimo_erro)}">fora do ar</span><div class="texto-3">${h(x.ultimo_erro).slice(0, 80)}</div>` : `<span class="etiqueta ok">no ar · ${x.ultimo_status}</span>`}</td>
        <td class="mono">${x.ultimo_ms != null ? Math.round(x.ultimo_ms) + " ms" : "—"}</td><td class="mono">${x.disponibilidade_24h != null ? x.disponibilidade_24h.toFixed(2) + "%" : "—"}</td>
        <td class="texto-3">${fmtData(x.ultimo_em)}</td>
        ${adm ? `<td style="white-space:nowrap"><button class="botao pequeno secundario" data-hist="${x.id}">Gráfico</button> <button class="botao pequeno secundario" data-edit='${h(JSON.stringify(x))}'>Editar</button> <button class="botao pequeno secundario" data-pausa='${h(JSON.stringify(x))}'>${x.ativo ? "Pausar" : "Ativar"}</button> <button class="botao pequeno perigo" data-del="${x.id}">Excluir</button></td>` : `<td><button class="botao pequeno secundario" data-hist="${x.id}">Gráfico</button></td>`}</tr>`).join("")}
    </tbody></table></div>`;
    document.querySelectorAll("[data-hist]").forEach(b => b.onclick = () => abrirHttp(v.http.find(x => x.id == b.dataset.hist)));
    if (!adm) return;
    const limpar = () => { $("#hId").value = ""; $("#fHttp").reset(); $("#hTit").textContent = "Nova checagem"; };
    $("#hLimpar").onclick = limpar;
    $("#fHttp").onsubmit = async ev => { ev.preventDefault();
      try { await api("/checagens", {method: "POST", body: {id: $("#hId").value || null, nome: $("#hNome").value, url: $("#hUrl").value, esperado: $("#hEsp").value || 0, ativo: true}}); limpar(); setTimeout(() => rotear(), 1500); } catch (e) { alert(e.message); } };
    document.querySelectorAll("[data-edit]").forEach(b => b.onclick = () => { const x = JSON.parse(b.dataset.edit); $("#hId").value = x.id; $("#hNome").value = x.nome; $("#hUrl").value = x.url; $("#hEsp").value = x.esperado || ""; $("#hTit").textContent = "Editar: " + x.nome; scrollTo(0, 0); });
    document.querySelectorAll("[data-pausa]").forEach(b => b.onclick = async () => { const x = JSON.parse(b.dataset.pausa); await api("/checagens", {method: "POST", body: {...x, ativo: !x.ativo}}); rotear(); });
    document.querySelectorAll("[data-del]").forEach(b => b.onclick = async () => { if (confirm("Excluir esta checagem e o histórico dela?")) { await api("/checagens/" + b.dataset.del, {method: "DELETE"}); rotear(); } });
  },

  async alertas() {
    limparGraficos();
    const lista = await api("/alertas"), abertos = lista.filter(a => !a.fechado_em), hist = lista.filter(a => a.fechado_em);
    $("#conteudo").innerHTML = `<div class="cartao"><div class="titulo"><h3>Abertos agora</h3><span class="etiqueta ${abertos.length ? "erro" : "ok"}">${abertos.length}</span></div>
      ${abertos.length ? abertos.map(a => `<div class="alerta-item"><span class="ponto erro" style="margin-top:6px"></span><div style="flex:1"><b>${h(a.titulo)}</b> <span class="etiqueta">${h(a.tipo)}</span><div class="texto-3">${h(a.detalhe)}</div>
        <div class="texto-3">aberto ${fmtData(a.aberto_em)} · há ${desde(a.aberto_em)}${a.reconhecido_por ? ` · visto por ${h(a.reconhecido_por)}` : ""}</div></div>
        ${a.reconhecido_por ? "" : `<button class="botao pequeno secundario" data-rec="${a.id}">Estou vendo</button>`}</div>`).join("") : `<div class="vazio">✓ Nenhum alerta aberto</div>`}</div>
      <div class="cartao" style="margin-top:14px"><div class="titulo"><h3>Histórico</h3><span class="texto-3 mono">${hist.length} registros · 90 dias</span></div>
      <table class="tabela"><thead><tr><th>Alerta</th><th>Início</th><th>Duração</th><th>Visto por</th></tr></thead><tbody>
      ${hist.map(a => `<tr><td><b>${h(a.titulo)}</b><div class="texto-3">${h(a.detalhe)}</div></td><td class="texto-3">${fmtData(a.aberto_em)}</td><td class="mono">${fmtDur((new Date(a.fechado_em) - new Date(a.aberto_em)) / 1000)}</td><td class="texto-3">${h(a.reconhecido_por || "—")}</td></tr>`).join("") || `<tr><td colspan="4" class="vazio">Sem histórico ainda</td></tr>`}
      </tbody></table></div>`;
    document.querySelectorAll("[data-rec]").forEach(b => b.onclick = async () => { await api(`/alertas/${b.dataset.rec}/reconhecer`, {method: "POST"}); rotear(); });
  },

  async equipe() {
    limparGraficos();
    const [us, acessos, acoes] = await Promise.all([api("/usuarios"), api("/acessos"), api("/acoes")]);
    $("#conteudo").innerHTML = `<div class="grade g4">
      <div class="cartao metrica"><div class="rotulo">Usuários</div><div class="valor">${us.length}</div><div class="detalhe">${us.filter(u => u.admin).length} administradores</div></div>
      <div class="cartao metrica"><div class="rotulo">Online agora</div><div class="valor">${us.filter(u => u.online).length}</div><div class="detalhe">últimos 5 minutos</div></div>
      <div class="cartao metrica"><div class="rotulo">Acessos (últimos 300)</div><div class="valor">${acessos.filter(a => a.sucesso).length}</div><div class="detalhe">${acessos.filter(a => !a.sucesso && a.detalhe !== "código pedido").length} falhas</div></div>
      <div class="cartao metrica"><div class="rotulo">Ações em containers</div><div class="valor">${acoes.length}</div><div class="detalhe">reiniciar, parar, iniciar</div></div></div>
    <div class="cartao" style="margin-top:14px"><div class="titulo"><h3>Quem pode entrar</h3></div>
      <form id="fUs" class="form-linha"><label>Nome<input id="uNome" required></label><label>E-mail<input id="uEmail" type="email" required></label>
      <label>Perfil<select id="uAdm"><option value="0">Equipe (vê tudo)</option><option value="1">Administrador</option></select></label><div style="margin:10px 0"><button class="botao">Adicionar</button></div></form>
      <table class="tabela"><thead><tr><th>Pessoa</th><th>Perfil</th><th>Último acesso</th><th></th></tr></thead><tbody>
      ${us.map(u => `<tr style="${u.ativo ? "" : "opacity:.5"}"><td><span class="ponto ${u.online ? "" : "aviso"}" title="${u.online ? "online" : "offline"}"></span><b>${h(u.nome)}</b><div class="texto-3">${h(u.email)}</div></td>
        <td>${u.admin ? `<span class="etiqueta azul">Administrador</span>` : `<span class="etiqueta">Equipe</span>`}</td><td class="texto-3">${fmtData(u.ultimo_acesso)}</td>
        <td><button class="botao pequeno secundario" data-us='${h(JSON.stringify(u))}'>${u.ativo ? "Bloquear" : "Liberar"}</button></td></tr>`).join("")}</tbody></table></div>
    <div class="grade g2" style="margin-top:14px">
      <div class="cartao"><div class="titulo"><h3>Acessos</h3></div><div style="max-height:380px;overflow:auto"><table class="tabela"><tbody>
        ${acessos.map(a => `<tr><td><span class="ponto ${a.sucesso ? "" : (a.detalhe === "código pedido" ? "aviso" : "erro")}"></span>${h(a.email)}<div class="texto-3">${h(a.detalhe)} · ${h(a.ip)}</div></td><td class="texto-3">${fmtData(a.em)}</td></tr>`).join("")}</tbody></table></div></div>
      <div class="cartao"><div class="titulo"><h3>Ações em containers</h3></div><table class="tabela"><tbody>
        ${acoes.map(a => `<tr><td><b>${h(a.acao)}</b> ${h(a.container)}<div class="texto-3">${h(a.email)} · ${h(a.resultado)}</div></td><td class="texto-3">${fmtData(a.em)}</td></tr>`).join("") || `<tr><td class="vazio">Nenhuma ação ainda</td></tr>`}</tbody></table></div></div>`;
    $("#fUs").onsubmit = async ev => { ev.preventDefault(); await api("/usuarios", {method: "POST", body: {nome: $("#uNome").value, email: $("#uEmail").value, admin: $("#uAdm").value === "1", ativo: true}}); rotear(); };
    document.querySelectorAll("[data-us]").forEach(b => b.onclick = async () => { const u = JSON.parse(b.dataset.us);
      if (u.email === estado.eu.email && u.ativo) return alert("Você não pode bloquear o próprio acesso.");
      await api("/usuarios", {method: "POST", body: {...u, ativo: !u.ativo}}); rotear(); });
  },

  async config() {
    limparGraficos();
    const c = await api("/config"), adm = estado.eu.admin, dis = adm ? "" : "disabled";
    const campo = (k, rot, suf) => `<label>${rot}<input type="number" id="c_${k}" value="${c[k]}" ${dis}><span class="texto-3">${suf}</span></label>`;
    $("#conteudo").innerHTML = `<div class="grade g2">
      <div class="cartao"><h3 style="margin:0 0 6px">Limiares de alerta</h3>
        ${campo("cpu_host", "CPU do servidor (%)", "por " + c.minutos_recurso + " minutos seguidos")}${campo("mem_host", "Memória do servidor (%)", "por " + c.minutos_recurso + " minutos seguidos")}
        ${campo("disco_host", "Disco do servidor (%)", "na hora")}${campo("cpu_container", "CPU de um container (%)", "100% = um núcleo inteiro")}
        ${campo("mem_container", "Memória de um container (% do limite)", "só para containers com limite definido")}${campo("lentidao_ms", "Lentidão HTTP (ms)", "3 checagens seguidas acima disso")}
        ${campo("falhas_http", "Falhas HTTP seguidas para alertar", "evita alarme por um soluço de rede")}${campo("minutos_recurso", "Minutos seguidos para recurso alto", "")}</div>
      <div class="cartao"><h3 style="margin:0 0 6px">E-mail de alertas</h3>
        <label>Quem recebe (um por linha)<textarea id="c_emails" rows="5" ${dis}>${h(c.emails.join("\n"))}</textarea></label>
        <label style="display:flex;gap:8px;align-items:center"><input type="checkbox" id="c_avisar" style="width:auto" ${c.avisar_normalizou ? "checked" : ""} ${dis}> Avisar também quando normalizar</label>
        ${adm ? `<div style="display:flex;gap:8px"><button class="botao" id="cSalvar">Salvar</button><button class="botao secundario" id="cTeste">Enviar e-mail de teste</button></div><div id="cMsg" class="texto-3" style="margin-top:8px"></div>` : `<div class="texto-3">Só administradores alteram a configuração.</div>`}
        <h3 style="margin:22px 0 6px">Coleta e retenção</h3><table class="tabela"><tbody>
          <tr><td>Coleta de servidor e containers</td><td class="mono">a cada ${c.coleta_s} s</td></tr><tr><td>Checagens HTTP</td><td class="mono">a cada 60 s</td></tr>
          <tr><td>Histórico de métricas</td><td class="mono">${c.retencao_dias} dias</td></tr><tr><td>Histórico de alertas</td><td class="mono">90 dias</td></tr></tbody></table></div></div>`;
    if (!adm) return;
    $("#cSalvar").onclick = async () => { const b = {emails: $("#c_emails").value, avisar_normalizou: $("#c_avisar").checked};
      ["cpu_host", "mem_host", "disco_host", "cpu_container", "mem_container", "lentidao_ms", "falhas_http", "minutos_recurso"].forEach(k => b[k] = $("#c_" + k).value);
      try { await api("/config", {method: "POST", body: b}); $("#cMsg").textContent = "Salvo."; } catch (e) { $("#cMsg").textContent = e.message; } };
    $("#cTeste").onclick = async () => { $("#cMsg").textContent = "Enviando…"; try { const r = await api("/alertas/testar-email", {method: "POST"}); $("#cMsg").textContent = "Enviado para " + r.para.join(", "); } catch (e) { $("#cMsg").textContent = e.message; } };
  },

  async ajuda() {
    limparGraficos();
    $("#conteudo").innerHTML = `<div class="grade g2"><div class="cartao"><h3 style="margin:0 0 10px">Rotina do dia</h3>
      <div class="passo"><div class="num">1</div><div><b>Abra o Painel</b><div class="texto-2">Verde em tudo = servidor saudável. O número em Alertas abertos precisa estar em zero.</div></div></div>
      <div class="passo"><div class="num">2</div><div><b>Olhe as checagens HTTP</b><div class="texto-2">Cada sistema dos clientes é testado a cada minuto. A coluna 24 h mostra a disponibilidade do dia.</div></div></div>
      <div class="passo"><div class="num">3</div><div><b>Chegou e-mail de alerta?</b><div class="texto-2">Abra Alertas e clique em <b>Estou vendo</b>, para a equipe saber que alguém assumiu.</div></div></div>
      <div class="passo"><div class="num">4</div><div><b>Container parado ou travado</b><div class="texto-2">Em Containers, clique no sistema, confira os logs e use <b>Reiniciar</b> (só administradores).</div></div></div></div>
      <div class="cartao"><h3 style="margin:0 0 10px">Como fazer, tela por tela</h3>
      <p><b>Painel:</b> servidor, containers, endereços e alertas num lugar só. Os gráficos mudam de período em 1h, 6h, 24h e 7d.</p>
      <p><b>Containers:</b> CPU, memória e rede de cada sistema. Clique numa linha para ver gráficos, volumes, portas, logs e ações.</p>
      <p><b>Checagens HTTP:</b> cadastre qualquer endereço (site de cliente, API, painel). Dá para pausar sem perder o histórico.</p>
      <p><b>Alertas:</b> o monitor abre o alerta sozinho e fecha quando normaliza, com e-mail nos dois momentos.</p>
      <p><b>Equipe e acessos:</b> quem pode entrar (pelo e-mail, sem senha) e o registro de cada acesso e ação.</p>
      <p><b>Configuração:</b> limiares de alerta e quem recebe os e-mails.</p></div></div>`;
  },
};

function ligarPeriodos() {
  document.querySelectorAll(".periodos").forEach(g => g.querySelectorAll("button").forEach(b => b.onclick = () => {
    if (g.dataset.grafico === "host") { estado.pHost = b.dataset.p; rotear(); }
    else { estado.pCont = b.dataset.p; abrirContainer(g.dataset.grafico); }
  }));
}
function ligarContainers() { document.querySelectorAll("[data-ct]").forEach(r => r.onclick = () => abrirContainer(r.dataset.ct)); }

function gaveta(html) { $("#gavetaCorpo").innerHTML = html; $("#gaveta").hidden = false; }
$("#gaveta").addEventListener("click", e => { if (e.target.id === "gaveta" || e.target.dataset.fechar !== undefined) { $("#gaveta").hidden = true; limparGraficos(); rotear(true); } });
document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("#gaveta").hidden) { $("#gaveta").hidden = true; limparGraficos(); rotear(true); } });

async function abrirContainer(nome) {
  limparGraficos();
  const c = await api("/containers/" + encodeURIComponent(nome)), adm = estado.eu.admin;
  gaveta(`<h2 style="margin:0">${h(c.apelido || c.nome)}</h2><div class="texto-3 mono">${h(c.nome)} · ${h(c.imagem)}</div>
    <div class="grade g4" style="margin:14px 0">
      <div class="cartao metrica"><div class="rotulo">Estado</div><div class="valor" style="font-size:18px">${estadoCont(c)}</div><div class="detalhe">${c.estado === "running" ? "no ar há " + desde(c.iniciado) : ""}</div></div>
      <div class="cartao metrica"><div class="rotulo">CPU</div><div class="valor" style="font-size:18px">${fmtPct(c.cpu_pct)}</div></div>
      <div class="cartao metrica"><div class="rotulo">Memória</div><div class="valor" style="font-size:18px">${fmtBytes(c.mem_bytes)}</div><div class="detalhe">${c.mem_limite ? "limite " + fmtBytes(c.mem_limite) : ""}</div></div>
      <div class="cartao metrica"><div class="rotulo">Rede</div><div class="valor" style="font-size:14px">↓ ${fmtBps(c.rede_rx_bps)}<br>↑ ${fmtBps(c.rede_tx_bps)}</div></div></div>
    ${adm ? `<div style="display:flex;gap:8px;margin-bottom:14px"><button class="botao pequeno" data-ac="restart">Reiniciar</button>${c.estado === "running" ? (c.nome !== "oneway-monitor" ? `<button class="botao pequeno perigo" data-ac="stop">Parar</button>` : "") : `<button class="botao pequeno" data-ac="start">Iniciar</button>`}<span id="acMsg" class="texto-3"></span></div>` : ""}
    <div class="cartao"><div class="titulo"><h3>Histórico</h3>${periodos(estado.pCont, c.nome)}</div>
      <div class="rotulo texto-3">CPU e memória (%)</div><div class="grafico"><canvas id="gcCpu"></canvas></div>
      <div class="rotulo texto-3" style="margin-top:10px">Rede (bytes/s)</div><div class="grafico" style="height:160px"><canvas id="gcRede"></canvas></div>
      <div class="rotulo texto-3" style="margin-top:10px">Disponibilidade (%)</div><div class="grafico" style="height:120px"><canvas id="gcDisp"></canvas></div></div>
    <div class="grade g2" style="margin-top:14px"><div class="cartao"><div class="texto-3" style="margin-bottom:8px;font-weight:600">Volumes e bind mounts</div>${(c.volumes || []).length ? c.volumes.map(v => `<div class="mono" style="font-size:12px">${h(v.origem)} → ${h(v.destino)} <span class="etiqueta">${v.modo}</span></div>`).join("") : `<div class="texto-3">nenhum</div>`}
      <div class="texto-3" style="margin:12px 0 6px;font-weight:600">Portas</div>${(c.portas || []).length ? c.portas.map(p => `<div class="mono" style="font-size:12px">${h(p)}</div>`).join("") : `<div class="texto-3">nenhuma publicada</div>`}</div>
      <div class="cartao"><div class="texto-3" style="font-weight:600">Compose</div><div class="mono" style="font-size:12px">${h(c.compose || "—")}</div>
      <div class="texto-3" style="margin-top:10px;font-weight:600">Reinício automático</div><div class="mono" style="font-size:12px">${h(c.politica_reinicio || "—")} · ${c.reinicios} reinícios</div>
      <div class="texto-3" style="margin-top:10px;font-weight:600">Criado</div><div class="mono" style="font-size:12px">${fmtData(c.criado)}</div></div></div>
    <div class="cartao" style="margin-top:14px"><div class="titulo"><h3>Logs</h3><div><select id="lgN" style="width:auto;margin:0"><option>100</option><option selected>300</option><option>1000</option></select> <button class="botao pequeno secundario" id="lgAt">Atualizar</button></div></div><pre class="logs" id="lgTxt">carregando…</pre></div>`);
  ligarPeriodos();
  const logs = async () => { const r = await api(`/containers/${encodeURIComponent(c.nome)}/logs?linhas=${$("#lgN").value}`); $("#lgTxt").textContent = r.logs || "(sem logs)"; $("#lgTxt").scrollTop = 1e9; };
  $("#lgAt").onclick = logs; $("#lgN").onchange = logs; logs();
  document.querySelectorAll("[data-ac]").forEach(b => b.onclick = async () => {
    const nomes = {restart: "Reiniciar", stop: "Parar", start: "Iniciar"};
    if (!confirm(`${nomes[b.dataset.ac]} ${c.apelido || c.nome}?`)) return;
    $("#acMsg").textContent = "executando…";
    try { await api(`/containers/${encodeURIComponent(c.nome)}/acao`, {method: "POST", body: {acao: b.dataset.ac}}); $("#acMsg").textContent = "feito."; setTimeout(() => abrirContainer(c.nome), 3000); }
    catch (e) { $("#acMsg").textContent = e.message; }
  });
  const rows = await api(`/containers/${encodeURIComponent(c.nome)}/historico?periodo=${estado.pCont}`), lb = rotulos(rows, estado.pCont === "7d");
  grafico("gcCpu", lb, [{label: "CPU %", data: rows.map(r => r.cpu), borderColor: "#0076CE"}, {label: "Memória %", data: rows.map(r => r.mem), borderColor: "#999999"}]);
  grafico("gcRede", lb, [{label: "↓ recebido", data: rows.map(r => r.rx), borderColor: "#0076CE"}, {label: "↑ enviado", data: rows.map(r => r.tx), borderColor: "#F0A429"}]);
  grafico("gcDisp", lb, [{label: "no ar %", data: rows.map(r => r.disp), borderColor: "#22A06B", fill: true, backgroundColor: "rgba(34,160,107,.12)"}], {y: {max: 100}});
}

async function abrirHttp(x) {
  limparGraficos();
  gaveta(`<h2 style="margin:0">${h(x.nome)}</h2><div class="texto-3 mono">${h(x.url)}</div>
    <div class="cartao" style="margin-top:14px"><div class="titulo"><h3>Últimas 24 horas</h3></div><div class="rotulo texto-3">Tempo de resposta (ms)</div><div class="grafico"><canvas id="ghMs"></canvas></div>
    <div class="rotulo texto-3" style="margin-top:10px">Disponibilidade (%)</div><div class="grafico" style="height:140px"><canvas id="ghDisp"></canvas></div></div>`);
  const rows = await api(`/checagens/${x.id}/historico?periodo=24h`), lb = rotulos(rows);
  grafico("ghMs", lb, [{label: "ms", data: rows.map(r => r.ms), borderColor: "#0076CE"}]);
  grafico("ghDisp", lb, [{label: "no ar %", data: rows.map(r => r.disp), borderColor: "#22A06B", fill: true, backgroundColor: "rgba(34,160,107,.12)"}], {y: {max: 100}});
}

iniciar().catch(() => {});
fetch("/api/eu", {credentials: "same-origin"}).then(r => { if (r.status === 401) mostrarEntrada(); });
