/* Avisos da equipe no estilo "anúncio de aeroporto" (o mesmo da Escala de almoço):
   carrilhão, painel de partidas, voz de aeromoça, aviso 5 min antes, repetição e fechamento sozinho.
   Usado pela Planilha da Pelinha e pelo Painel da TV (almoço + pelinha).

   AvisosEquipe.iniciar({fontes: ["almoco", "pelinha"], dados: {escala, pelinha}, audio: url, chave: "ow-avisos-tv",
                         aoPagar: function(isoDia){...} (opcional: mostra o botão "Já pagou")})
   AvisosEquipe.atualizar(dados) · AvisosEquipe.testar("almoco" | "pelinha") · AvisosEquipe.eventos(data) */
(function () {
  "use strict";
  var p2 = function (n) { return String(n).padStart(2, "0"); };
  var FIM = " A OneWay IT agradece a sua atenção.";
  var DIAS_EXT = ["domingo", "segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado"];
  var cfg = {fontes: [], dados: {}, audio: null, chave: "ow-avisos", aoPagar: null};
  var pref = {voz: true, pre: true, ret: true, audio: true, vol: 80, vozNome: ""};
  var ouvintes = [];

  function iso(d) { return d.getFullYear() + "-" + p2(d.getMonth() + 1) + "-" + p2(d.getDate()); }
  function deIso(s) { var p = s.split("-"); return new Date(+p[0], +p[1] - 1, +p[2]); }
  function util(d) { var w = d.getDay(); return w >= 1 && w <= 5; }
  function salvarPref() { try { localStorage.setItem(cfg.chave + "-pref", JSON.stringify(pref)); } catch (e) {} avisar(); }
  function avisar() { ouvintes.forEach(function (f) { try { f(); } catch (e) {} }); }

  // ---------- Pelinha: rodízio das quartas ----------
  function hora() {
    var m = /^(\d{1,2}):(\d{2})$/.exec((cfg.dados.pelinha || {}).hora || "15:00");
    return m ? [+m[1], +m[2]] : [15, 0];
  }
  function quartasAntes(d) {   // quantas quartas existem em [início do rodízio, d)
    var ini = deIso((cfg.dados.pelinha || {}).inicio || "2026-04-01"), alvo = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    if (alvo <= ini) return 0;
    var dias = Math.round((alvo - ini) / 86400000), n = Math.floor(dias / 7), r = new Date(ini);
    for (var i = 0; i < dias % 7; i++) { if (r.getDay() === 3) n++; r.setDate(r.getDate() + 1); }
    return n;
  }
  function pelinhaAuto(d) {
    var lista = (cfg.dados.pelinha || {}).lista || [];
    return d.getDay() === 3 && lista.length ? lista[quartasAntes(d) % lista.length] : "";
  }
  function pelinhaReg(d) { return (((cfg.dados.pelinha || {}).dias) || {})[iso(d)] || {}; }
  function pelinhaNome(d) { var r = pelinhaReg(d); return (r.nome !== undefined && r.nome !== null) ? r.nome : pelinhaAuto(d); }

  // ---------- Eventos do dia ----------

  // Férias (Config "almoco" › ferias: [{nome, ate: "AAAA-MM-DD", de?}]): quem está de férias não tem aviso;
  // nos avisos combinados (12h55 e 13h) fica só a outra pessoa. Sem o 2º horário, a escala encerra às 13h.
  function deFerias(nome, isoDia){
    var n = String(nome || "").trim().toLowerCase();
    return (cfg.dados.ferias || []).some(function(f){
      return String(f.nome || "").trim().toLowerCase() === n && isoDia <= f.ate && (!f.de || isoDia >= f.de); });
  }
  function semFerias(evs, A, B, isoDia, FIM){
    var fa = deFerias(A, isoDia), fb = deFerias(B, isoDia);
    if(!fa && !fb) return evs;
    if(fa && fb) return [];
    var fim = function(id, s){ return id.slice(-s.length) === s; };
    return evs.filter(function(ev){
      return !(fa && (fim(ev.id, "pre1") || fim(ev.id, "sai1"))) && !(fb && fim(ev.id, "ret2")); }).map(function(ev){
      if(fim(ev.id, "pre2")) return fa
        ? Object.assign({}, ev, {quem: B, msg: "Seu almoço começa às 13h.", lista: "Pré-aviso para " + B,
            fala: "Atenção, por favor. Colaborador " + B + ", seu horário de almoço terá início em cinco minutos. Pedimos que finalize os atendimentos em andamento." + FIM})
        : Object.assign({}, ev, {quem: A, titulo: "Retorno em 5 minutos", destino: "Retorno", horario: "13:00", status: "Retorno em 5 min",
            msg: "Seu retorno é às 13h.", lista: "Pré-aviso de retorno para " + A,
            fala: "Atenção, por favor. Colaborador " + A + ", seu retorno está previsto para daqui a cinco minutos." + FIM});
      if(fim(ev.id, "sai2")) return fa
        ? Object.assign({}, ev, {quem: B, msg: "2º horário · 13h às 14h. Bom almoço!", lista: B + " sai para o almoço",
            fala: "Senhoras e senhores, atenção. Colaborador " + B + ", seu horário de almoço está confirmado, das treze às catorze horas. Almoço imediato pelo portão dois. Desejamos a você um ótimo almoço." + FIM})
        : Object.assign({}, ev, {tipo: "ret", quem: A, destino: "Retorno", horario: "13:00", status: "Retorno do almoço", titulo: "Retorno do almoço",
            msg: "Fim do 1º horário. Escala de almoço de hoje concluída.", lista: A + " retorna · escala concluída",
            fala: "Atenção, por favor. Colaborador " + A + ", informamos o seu horário de retorno do almoço. A escala de almoço de hoje está encerrada." + FIM});
      return ev;
    });
  }

  function eventosAlmoco(d) {
    var e = (cfg.dados.escala || {})[d.getDay()]; if (!e) return [];
    var A = e.a, B = e.b;
    return semFerias([
      {id: "alm-pre1", h: 11, m: 55, tipo: "pre", voo: "V3 1155", portao: "1", destino: "Almoço", horario: "12:00-13:00", status: "Embarque em 5 min",
        titulo: "Última chamada · faltam 5 minutos", quem: A, msg: "Seu almoço começa às 12h. Finalize o atendimento em andamento.",
        fala: "Atenção, por favor. Colaborador " + A + ", seu horário de almoço terá início em cinco minutos. Pedimos que finalize os atendimentos em andamento." + FIM, lista: "Pré-aviso para " + A},
      {id: "alm-sai1", h: 12, m: 0, tipo: "sai", voo: "V3 1200", portao: "1", destino: "Almoço", horario: "12:00-13:00", status: "Almoço imediato",
        titulo: "Almoço imediato · hora do almoço", quem: A, msg: "1º horário · 12h às 13h. Bom almoço!",
        fala: "Senhoras e senhores, boa tarde. Colaborador " + A + ", seu horário de almoço está confirmado, das doze às treze horas. Almoço imediato pelo portão um. Desejamos a você um ótimo almoço." + FIM, lista: A + " sai para o almoço"},
      {id: "alm-pre2", h: 12, m: 55, tipo: "pre", voo: "V3 1255", portao: "2", destino: "Almoço", horario: "13:00-14:00", status: "Embarque em 5 min",
        titulo: "Última chamada · faltam 5 minutos", quem: B, msg: "Seu almoço começa às 13h. " + A + " retorna em 5 minutos.",
        fala: "Atenção, por favor. Colaborador " + B + ", seu horário de almoço terá início em cinco minutos. Colaborador " + A + ", seu retorno está previsto para daqui a cinco minutos." + FIM, lista: "Pré-aviso para " + B + " e " + A},
      {id: "alm-sai2", h: 13, m: 0, tipo: "sai", voo: "V3 1300", portao: "2", destino: "Almoço", horario: "13:00-14:00", status: "Almoço imediato",
        titulo: "Almoço imediato · hora do almoço", quem: B, msg: "2º horário · 13h às 14h. Bom almoço! " + A + ", horário de retorno.",
        fala: "Senhoras e senhores, atenção. Colaborador " + A + ", informamos o seu horário de retorno. Colaborador " + B + ", seu horário de almoço está confirmado, das treze às catorze horas. Almoço imediato pelo portão dois. Desejamos a você um ótimo almoço." + FIM, lista: B + " sai · " + A + " retorna"},
      {id: "alm-ret2", h: 14, m: 0, tipo: "ret", voo: "V3 1400", portao: "2", destino: "Retorno", horario: "14:00", status: "Retorno do almoço",
        titulo: "Retorno do almoço", quem: B, msg: "Fim do 2º horário. Escala de almoço de hoje concluída.",
        fala: "Atenção, por favor. Colaborador " + B + ", informamos o seu horário de retorno do almoço. A escala de almoço de hoje está encerrada." + FIM, lista: B + " retorna · escala concluída"}
    ], A, B, iso(d), FIM);
  }
  function eventosPelinha(d) {
    if (!util(d)) return [];
    var X = pelinhaNome(d); if (!X) return [];
    var hm = hora(), h = hm[0], m = hm[1], ph = m >= 5 ? h : h - 1, pm = (m + 55) % 60, hh = p2(h) + ":" + p2(m);
    var falaHora = h + (m ? " e " + m : "") + " horas";
    return [
      {id: "pel-pre", h: ph, m: pm, tipo: "pre", fonte: "pelinha", voo: "PL " + p2(ph) + p2(pm), portao: "Copa", destino: "Pelinha", horario: hh, status: "Cobrança em 5 min",
        titulo: "Última chamada · faltam 5 minutos", quem: X, msg: "A cobrança da pelinha começa às " + hh.replace(":00", "h") + ". Prepare o pagamento.",
        fala: "Atenção, por favor. Colaborador " + X + ", a cobrança da pelinha terá início em cinco minutos. Pedimos que prepare o pagamento." + FIM, lista: "Pré-aviso da pelinha para " + X},
      {id: "pel-cobra", h: h, m: m, tipo: "deve", fonte: "pelinha", voo: "PL " + p2(h) + p2(m), portao: "Copa", destino: "Pelinha", horario: hh, status: "Cê vai pagar",
        titulo: "Cobrança imediata · hora da pelinha", quem: X, msg: "Hoje é dia de pelinha. Bora pagar, " + X + "!", audio: true,
        fala: "Senhoras e senhores, atenção. Colaborador " + X + ", hoje é dia de pelinha, com cobrança marcada para as " + falaHora + ". Dirija-se imediatamente ao portão da Kombi para efetuar o pagamento." + FIM,
        lista: X + " paga a pelinha"}
    ];
  }
  function eventos(d) {
    var ev = [];
    if (cfg.fontes.indexOf("almoco") > -1) ev = ev.concat(eventosAlmoco(d).map(function (e) { e.fonte = "almoco"; return e; }));
    if (cfg.fontes.indexOf("pelinha") > -1) ev = ev.concat(eventosPelinha(d));
    return ev.sort(function (a, b) { return (a.h * 60 + a.m) - (b.h * 60 + b.m); });
  }
  function ativo(ev, d) {
    if (ev.fonte === "pelinha" && pelinhaReg(d || new Date()).status === "pago") return false;   // já pagou: não cobra
    if (ev.tipo === "pre") return pref.pre;
    if (ev.tipo === "ret") return pref.ret;
    return true;
  }

  // ---------- Tela do alerta (CSS e HTML próprios, para funcionar em qualquer página) ----------
  var CSS = [
    ".av-alerta{position:fixed;inset:0;z-index:9000;display:none;place-items:center;padding:24px;background:rgba(2,6,23,.62);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);font-family:Manrope,ui-sans-serif,system-ui,'Segoe UI',sans-serif;color:#F1F5F9}",
    ".av-alerta.aberto{display:grid}",
    ".av-caixa{width:min(560px,100%);text-align:center;padding:34px 30px 28px;border-radius:24px;background:rgba(16,40,56,.78);border:1px solid rgba(255,255,255,.12);box-shadow:0 20px 60px rgba(0,0,0,.45),0 0 0 1px rgba(0,118,206,.35);backdrop-filter:blur(24px) saturate(140%);-webkit-backdrop-filter:blur(24px) saturate(140%);animation:av-entra .35s ease}",
    "@keyframes av-entra{from{transform:translateY(16px) scale(.97);opacity:0}}",
    ".av-sino{width:76px;height:76px;margin:0 auto 16px;border-radius:24px;background:#0076ce;display:grid;place-items:center;color:#fff;box-shadow:0 0 0 10px rgba(0,118,206,.15);animation:av-balanca 1.2s ease-in-out infinite}",
    ".av-sino svg{width:38px;height:38px}",
    "@keyframes av-balanca{0%,100%{transform:rotate(0)}20%{transform:rotate(-12deg)}40%{transform:rotate(10deg)}60%{transform:rotate(-6deg)}}",
    ".av-alerta h3{font-size:.85rem;font-weight:700;color:#0076ce;margin:0}",
    ".av-quem{font-size:clamp(2rem,6vw,3rem);font-weight:800;letter-spacing:-1px;margin:6px 0 8px;line-height:1.1}",
    ".av-msg{color:#94A3B8;font-size:1rem;margin:0 0 22px;line-height:1.5}",
    ".av-acoes{display:flex;gap:10px;justify-content:center;flex-wrap:wrap}",
    ".av-btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:11px 18px;border-radius:12px;font:800 .875rem Manrope,sans-serif;cursor:pointer;border:0;transition:.2s;color:#F1F5F9}",
    ".av-pri{background:#0076ce;color:#fff}.av-pri:hover{background:#005fa8}",
    ".av-sec{background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.14)}",
    ".av-ok{background:rgba(34,197,94,.18);color:#22C55E;border:1px solid rgba(34,197,94,.45)}",
    ".av-voo{background:#07090c;border-radius:16px;border:1px solid #1f2937;padding:16px;margin:6px 0 16px;text-align:left;box-shadow:inset 0 2px 14px rgba(0,0,0,.7)}",
    ".av-cab{display:flex;justify-content:space-between;align-items:center;color:#FFC400;font:800 .75rem 'JetBrains Mono',ui-monospace,Consolas,monospace;letter-spacing:2px;margin-bottom:14px}",
    ".av-cab span:last-child{color:#94A3B8}",
    ".av-linha{display:grid;grid-template-columns:repeat(2,1fr);gap:12px 14px}",
    ".av-campo small{display:block;font:700 .62rem Manrope,sans-serif;color:#94A3B8;letter-spacing:1.5px;margin-bottom:5px}",
    ".av-campo.grande,.av-campo.status{grid-column:1/-1}",
    ".av-flap{display:flex;flex-wrap:nowrap;gap:2px;perspective:300px;white-space:nowrap;overflow:hidden}",
    ".av-flap i{font:800 1rem 'JetBrains Mono',ui-monospace,Consolas,monospace;font-style:normal;color:#FFC400;background:linear-gradient(#171b21 0 49%,#0d1014 51%);min-width:1.1em;text-align:center;padding:4px 1px;border-radius:3px;position:relative;animation:av-flip .55s ease both}",
    ".av-flap i::after{content:'';position:absolute;left:0;right:0;top:50%;height:1px;background:rgba(0,0,0,.85)}",
    ".av-flap i.esp{background:none}.av-flap i.esp::after{display:none}",
    ".av-campo.grande .av-flap i{font-size:1.5rem}",
    ".av-campo.status .av-flap i{color:#22C55E;font-size:clamp(.8rem,3.4vw,1.15rem)}",
    ".av-campo.status[data-tipo=pre] .av-flap i{color:#FFC400}.av-campo.status[data-tipo=ret] .av-flap i{color:#60A5FA}.av-campo.status[data-tipo=deve] .av-flap i{color:#EF4444}",
    ".av-campo.status.pisca .av-flap i{animation:av-flip .55s ease both,av-piscar 1s steps(2) 1.4s infinite}",
    "@keyframes av-flip{0%{transform:rotateX(90deg);color:#444}60%{transform:rotateX(-14deg)}100%{transform:none}}",
    "@keyframes av-piscar{50%{opacity:.25}}",
    ".av-anuncio{display:flex;align-items:center;justify-content:center;gap:10px;color:#94A3B8;font-size:.82rem;font-weight:600;margin-bottom:14px}",
    ".av-ondas{display:flex;gap:3px;align-items:flex-end;height:16px}.av-ondas b{width:3px;height:4px;background:#0076ce;border-radius:2px}",
    ".av-alerta.falando .av-ondas b{animation:av-eq .9s ease-in-out infinite}",
    ".av-ondas b:nth-child(2){animation-delay:.15s!important}.av-ondas b:nth-child(3){animation-delay:.3s!important}.av-ondas b:nth-child(4){animation-delay:.45s!important}",
    "@keyframes av-eq{0%,100%{height:4px}50%{height:16px}}",
    "@media (max-width:480px){.av-linha{grid-template-columns:1fr}}"
  ].join("\n");
  var el = {};
  function montar() {
    if (el.alerta) return;
    var st = document.createElement("style"); st.textContent = CSS; document.head.appendChild(st);
    if (!document.querySelector("link[href*='JetBrains+Mono']")) {
      var fl = document.createElement("link"); fl.rel = "stylesheet";
      fl.href = "https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@800&display=swap"; document.head.appendChild(fl);
    }
    var d = document.createElement("div");
    d.className = "av-alerta"; d.setAttribute("role", "alertdialog"); d.setAttribute("aria-modal", "true");
    d.innerHTML = '<div class="av-caixa"><div class="av-sino"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg></div>'
      + '<h3 data-av="titulo"></h3><div class="av-quem" data-av="quem"></div>'
      + '<div class="av-voo"><div class="av-cab"><span data-av="cab"></span><span data-av="hora"></span></div><div class="av-linha">'
      + '<div class="av-campo"><small>VOO</small><div class="av-flap" data-av="voo"></div></div>'
      + '<div class="av-campo"><small>PORTÃO</small><div class="av-flap" data-av="portao"></div></div>'
      + '<div class="av-campo grande"><small>DESTINO</small><div class="av-flap" data-av="destino"></div></div>'
      + '<div class="av-campo"><small>HORÁRIO</small><div class="av-flap" data-av="horario"></div></div>'
      + '<div class="av-campo status" data-av="statusBox"><small>STATUS</small><div class="av-flap" data-av="status"></div></div>'
      + '</div></div><div class="av-anuncio"><span class="av-ondas"><b></b><b></b><b></b><b></b></span><span>Anúncio</span></div>'
      + '<p class="av-msg" data-av="msg"></p><div class="av-acoes">'
      + '<button class="av-btn av-ok" data-av="pago">Já pagou</button><button class="av-btn av-pri" data-av="ok">Ok, entendido</button>'
      + '<button class="av-btn av-sec" data-av="repetir">Repetir áudio</button></div></div>';
    document.body.appendChild(d);
    el.alerta = d;
    Array.prototype.forEach.call(d.querySelectorAll("[data-av]"), function (x) { el[x.getAttribute("data-av")] = x; });
    el.ok.onclick = fechar;
    el.repetir.onclick = function () { if (evAberto) tocar(evAberto); };
    el.pago.onclick = function () { if (evAberto && cfg.aoPagar) cfg.aoPagar(evAberto.dia); fechar(); };
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && evAberto) fechar(); });
  }
  function flap(alvo, txt) {
    alvo.innerHTML = "";
    String(txt).toUpperCase().split("").forEach(function (ch, i) {
      var s = document.createElement("i");
      if (ch === " ") { s.className = "esp"; s.innerHTML = "&nbsp;"; } else s.textContent = ch;
      s.style.animationDelay = (i * 0.06) + "s"; alvo.appendChild(s);
    });
  }

  // ---------- Áudio ----------
  var ctx = null, liberado = false, vozPt = null, vozesPt = [], falaSeq = 0, mp3 = null, temMp3 = false;
  var FEM = /francisca|thalita|luciana|maria|fernanda|vit[oó]ria|helo[ií]sa|raquel|leila|let[ií]cia|yara|manuela|brenda|giovanna|elza|female|feminin|google portugu[eê]s/i;
  var MASC = /ant[oô]nio|daniel|felipe|donato|f[aá]bio|j[uú]lio|nicolau|val[eé]rio|humberto|\bmale\b|masculin/i;
  function pontua(v) {
    var p = 0;
    if (/pt[-_]BR/i.test(v.lang)) p += 10;
    if (FEM.test(v.name)) p += 6;
    if (MASC.test(v.name)) p -= 8;
    if (/natural|online|neural/i.test(v.name)) p += 3;
    if (/thalita/i.test(v.name)) p += 40;   // voz padrão de todos os avisos dos dashboards
    return p;
  }
  function carregarVoz() {
    if (!("speechSynthesis" in window)) return;
    vozesPt = speechSynthesis.getVoices().filter(function (v) { return /^pt/i.test(v.lang); });
    vozesPt.sort(function (a, b) { return pontua(b) - pontua(a); });
    vozPt = vozesPt.find(function (v) { return v.name === pref.vozNome; }) || vozesPt[0] || null;
    avisar();
  }
  function liberarSom() {
    try {
      if (!ctx) { var AC = window.AudioContext || window.webkitAudioContext; ctx = new AC(); }
      if (ctx.state === "suspended") ctx.resume();
      liberado = true;
      if (mp3 && temMp3) { mp3.muted = true; mp3.play().then(function () { mp3.pause(); mp3.currentTime = 0; mp3.muted = false; }).catch(function () { mp3.muted = false; }); }
      try { var u = new SpeechSynthesisUtterance(" "); u.volume = 0; speechSynthesis.speak(u); } catch (e) {}
    } catch (e) { liberado = false; }
    avisar();
  }
  function sino(freq, inicio, dur, vol) {
    var g = ctx.createGain(); g.connect(ctx.destination);
    g.gain.setValueAtTime(0.0001, inicio);
    g.gain.exponentialRampToValueAtTime(vol, inicio + 0.015);
    g.gain.exponentialRampToValueAtTime(0.0001, inicio + dur);
    [[1, 1], [2, .32], [3.01, .12], [4.2, .05]].forEach(function (p) {
      var o = ctx.createOscillator(), gp = ctx.createGain();
      o.type = "sine"; o.frequency.value = freq * p[0]; gp.gain.value = p[1];
      o.connect(gp); gp.connect(g); o.start(inicio); o.stop(inicio + dur + .05);
    });
  }
  function campainha() {   // abertura: 4 notas subindo (sol, dó, mi, sol)
    if (!ctx) return 0;
    var v = Math.max(0.0002, pref.vol / 100 * .5), t = ctx.currentTime + .05;
    [392, 523.25, 659.25, 783.99].forEach(function (f, i) { sino(f, t + i * .42, 2.2, v); });
    return 2700;
  }
  function campainhaFinal() {   // encerramento: 3 notas descendo
    if (!ctx) return;
    var v = Math.max(0.0002, pref.vol / 100 * .45), t = ctx.currentTime + .15;
    [783.99, 659.25, 523.25].forEach(function (f, i) { sino(f, t + i * .42, 2, v); });
  }
  function falar(txt, aoFim) {   // 1º a Thalita gerada pela Central (qualquer navegador); sem ela, a voz do navegador
    if (!pref.voz || pref.vol === 0) { if (aoFim) aoFim(); return; }
    if (window.VozCentral && !pref.vozNome) {   // vozNome vazio = Thalita da Central (padrão); escolheu uma do navegador: usa ela
      var minha = ++falaSeq;
      VozCentral.falar(txt, pref.vol / 100, function () { el.alerta.classList.add("falando"); }, function (ok) {
        if (minha !== falaSeq) return;
        el.alerta.classList.remove("falando");
        if (ok) { if (aoFim) aoFim(); } else falarNavegador(txt, aoFim);
      });
      return;
    }
    falarNavegador(txt, aoFim);
  }
  function falarNavegador(txt, aoFim) {
    if (!("speechSynthesis" in window)) { if (aoFim) aoFim(); return; }
    try {
      speechSynthesis.cancel();
      var meu = ++falaSeq, u = new SpeechSynthesisUtterance(txt);
      u.lang = vozPt ? vozPt.lang : "pt-BR"; if (vozPt) u.voice = vozPt;
      u.rate = .88; u.pitch = 1.12; u.volume = pref.vol / 100;   // ritmo calmo de aeromoça
      u.onstart = function () { el.alerta.classList.add("falando"); };
      u.onend = u.onerror = function () { if (meu !== falaSeq) return; el.alerta.classList.remove("falando"); if (aoFim) aoFim(); };
      speechSynthesis.speak(u);
    } catch (e) { if (aoFim) aoFim(); }
  }
  function tocarMp3(meu, aoFim) {
    if (!(mp3 && temMp3 && pref.audio)) return aoFim();
    mp3.volume = pref.vol / 100; mp3.currentTime = 0;
    el.alerta.classList.add("falando");
    var pronto = function () { if (meu !== falaSeq) return; el.alerta.classList.remove("falando"); aoFim(); };
    mp3.onended = pronto;
    mp3.play().catch(pronto);
  }
  var vezes = 0, tocSeq = 0;
  function tocar(ev) {   // em sequência, cada etapa espera a anterior: carrilhão → mp3 (só pelinha) → voz → reforço → carrilhão final → fecha
    if (!liberado) liberarSom();
    var meu = ++tocSeq, vale = function () { return evAberto === ev && meu === tocSeq; };
    falaSeq++;
    try { if (mp3) mp3.pause(); } catch (e) {}
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    if (window.VozCentral) VozCentral.parar();   // "Repetir": recomeça do zero
    setTimeout(function () {
      if (!vale()) return;
      (ev.audio ? tocarMp3 : function (m, f) { f(); })(falaSeq, function () {   // o mp3 da cobrança só no evento da pelinha (audio: true)
        if (!vale()) return;
        falar(ev.fala, function () {
          if (!vale()) return;
          setTimeout(function () {
            if (!vale()) return;
            falar(ev.fala, function () {   // reforço
              if (!vale()) return;
              campainhaFinal();
              setTimeout(function () { if (vale()) fechar(); }, 4500);
            });
          }, 1200);
        });
      });
    }, campainha());
  }

  // ---------- Abrir / fechar ----------
  var evAberto = null, repeticao = null, fecharAuto = null;
  function abrir(ev) {
    montar();
    evAberto = ev;
    el.titulo.textContent = ev.titulo; el.quem.textContent = ev.quem; el.msg.textContent = ev.msg;
    el.cab.textContent = ev.fonte === "pelinha" ? "✈ COBRANÇA · ONEWAY" : "✈ PARTIDAS · ONEWAY";
    flap(el.voo, ev.voo); flap(el.portao, ev.portao); flap(el.destino, ev.destino); flap(el.horario, ev.horario); flap(el.status, ev.status);
    el.statusBox.setAttribute("data-tipo", ev.tipo);
    el.statusBox.classList.toggle("pisca", ev.tipo !== "ret");
    var a = new Date(); el.hora.textContent = p2(a.getHours()) + ":" + p2(a.getMinutes());
    el.pago.style.display = (ev.fonte === "pelinha" && ev.tipo === "deve" && cfg.aoPagar && !ev.teste) ? "" : "none";
    el.alerta.classList.add("aberto"); el.ok.focus();
    vezes = 0; clearTimeout(repeticao); clearTimeout(fecharAuto);
    if (window.AtencaoCentral && !ev.teste) AtencaoCentral.chamar(ev.fonte, (ev.fonte === "pelinha" ? "Pelinha: " : "Almoço: ") + ev.quem, ev.msg);
    tocar(ev);   // o reforço vem dentro da sequência (não mais por relógio, que falava por cima)
    fecharAuto = setTimeout(fechar, 5 * 60 * 1000);
  }
  function fechar() {
    if (!el.alerta) return;
    el.alerta.classList.remove("aberto", "falando");
    if (evAberto && !evAberto.teste && window.AnuncioCentral) AnuncioCentral.liberar();
    evAberto = null; clearTimeout(repeticao); clearTimeout(fecharAuto);
    falaSeq++;
    try { if (mp3) mp3.pause(); } catch (e) {}
    if ("speechSynthesis" in window) speechSynthesis.cancel();
    if (window.VozCentral) VozCentral.parar();
  }

  // ---------- Disparo no horário (uma vez por evento por dia, janela de 3 min) ----------
  function lerDisparos(dia) {
    try { var d = JSON.parse(localStorage.getItem(cfg.chave + "-disparos") || "null"); if (d && d.dia === dia) return d.ids; } catch (e) {}
    return [];
  }
  function preparar() {   // falas de hoje e de amanhã já geradas na Central
    if (!window.VozCentral) return;
    var hoje = new Date(), amanha = new Date(hoje); amanha.setDate(amanha.getDate() + 1);
    VozCentral.preparar(eventos(hoje).concat(eventos(amanha)).map(function (e) { return e.fala; }));
  }
  function verificar() {
    var d = new Date(), dia = iso(d), ja = lerDisparos(dia), agora = d.getTime();
    if (evAberto) return;
    eventos(d).some(function (ev) {
      if (!ativo(ev, d) || ja.indexOf(ev.id) > -1) return false;
      var t = new Date(d); t.setHours(ev.h, ev.m, 0, 0);
      if (agora >= t.getTime() && agora < t.getTime() + 3 * 60 * 1000) {
        var r = window.AnuncioCentral ? AnuncioCentral.reservar((ev.fonte || "almoco") + "-" + ev.id.replace(/^alm-/, "")) : "ok";
        if (r === "espera") return true;   // outra aba está anunciando: tenta de novo no próximo segundo
        ja.push(ev.id);
        try { localStorage.setItem(cfg.chave + "-disparos", JSON.stringify({dia: dia, ids: ja})); } catch (e) {}
        if (r === "feito") return false;   // outra aba já anunciou este evento
        ev.dia = dia; abrir(ev); return true;
      }
      return false;
    });
  }

  window.AvisosEquipe = {
    iniciar: function (o) {
      for (var k in o) cfg[k] = o[k];
      if (cfg.voz && window.VozCentral) VozCentral.usar(cfg.voz);   // a TV usa /tv/voz com a chave
      try { var s = JSON.parse(localStorage.getItem(cfg.chave + "-pref") || "null"); if (s) for (var j in s) pref[j] = s[j]; } catch (e) {}
      if (pref.vozVer !== 3) { pref.vozNome = ""; pref.vozVer = 3; salvarPref(); }   // 03/11/2026: todos voltam para a Thalita da Central
      if (cfg.audio) {
        mp3 = new Audio(cfg.audio); mp3.preload = "auto";
        mp3.addEventListener("canplaythrough", function () { temMp3 = true; avisar(); }, {once: true});
        mp3.addEventListener("error", function () { temMp3 = false; avisar(); });
      }
      if ("speechSynthesis" in window) { carregarVoz(); speechSynthesis.addEventListener("voiceschanged", carregarVoz); }
      document.addEventListener("pointerdown", function () { if (!liberado) liberarSom(); });
      document.addEventListener("keydown", function () { if (!liberado) liberarSom(); });
      if (document.body) montar(); else document.addEventListener("DOMContentLoaded", montar);
      setInterval(verificar, 1000);
      preparar(); setInterval(preparar, 3 * 3600 * 1000);
    },
    atualizar: function (dados) { var mudou = JSON.stringify(dados) !== JSON.stringify(cfg.dados); for (var k in dados) cfg.dados[k] = dados[k]; if (mudou) preparar(); },
    testar: function (fonte) {
      var d = new Date(), base = new Date(d);
      for (var i = 0; i < 14 && !eventos(base).some(function (e) { return e.fonte === fonte; }); i++) base.setDate(base.getDate() + 1);
      var evs = eventos(base).filter(function (e) { return e.fonte === fonte; });
      var ev = evs.find(function (e) { return e.tipo === "sai" || e.tipo === "deve"; }) || evs[0];
      if (!ev) return false;
      liberarSom();
      abrir(Object.assign({}, ev, {titulo: "Teste · " + ev.titulo, teste: true, dia: iso(base)}));
      return true;
    },
    liberarSom: function () { liberarSom(); if (window.AtencaoCentral) AtencaoCentral.pedir(); },
    anunciar: function (txt) { liberarSom(); montar(); setTimeout(function () { falar(txt, campainhaFinal); }, campainha()); },
    eventos: eventos, ativo: ativo,
    pelinhaNome: pelinhaNome, pelinhaAuto: pelinhaAuto, diaExtenso: function (d) { return DIAS_EXT[d.getDay()]; },
    pref: pref, salvarPref: salvarPref,
    vozes: function () { return vozesPt; }, vozAtual: function () { return pref.vozNome ? vozPt : null; },
    escolherVoz: function (nome) { pref.vozNome = nome; salvarPref(); carregarVoz(); falar("Atenção, por favor. Teste de anúncio da OneWay IT."); },
    estado: function () { return {liberado: liberado, temMp3: temMp3, audio: !!cfg.audio}; },
    aoMudar: function (f) { ouvintes.push(f); }
  };
})();
