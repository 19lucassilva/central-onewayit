// Notificações do WhatsApp em qualquer tela da Central: aviso do sistema (canto da tela, como o WhatsApp) quando a janela
// não está em foco, e aviso dentro da Central quando está. O sino do topo liga/desliga (fica salvo neste navegador).
(function () {
  const bt = document.getElementById('waSino'), caixa = document.getElementById('waAvisos');
  if (!bt || !caixa) return;
  const K_LIGADO = 'ow-wa-notif', K_ULTIMO = 'ow-wa-notif-ultimo';
  const ler = (k, p) => { try { const v = localStorage.getItem(k); return v === null ? p : JSON.parse(v) } catch (e) { return p } };
  const gravar = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)) } catch (e) {} };
  const suporta = 'Notification' in window;
  let ligado = ler(K_LIGADO, true);

  function pintar() {
    const perm = suporta ? Notification.permission : 'denied';
    bt.classList.toggle('desligado', !ligado);
    bt.querySelector('svg.on').style.display = ligado ? '' : 'none';
    bt.querySelector('svg.off').style.display = ligado ? 'none' : '';
    bt.title = !ligado ? 'Notificações do WhatsApp: desligadas · clique para ligar'
      : perm === 'granted' ? 'Notificações do WhatsApp: ligadas · clique para desligar'
      : perm === 'denied' ? 'Notificações do WhatsApp: ligadas só dentro da Central (o navegador bloqueou os avisos do sistema; libere no cadeado da barra de endereço)'
      : 'Notificações do WhatsApp: ligadas · clique para permitir os avisos no canto da tela';
  }
  bt.addEventListener('click', async () => {
    if (ligado && suporta && Notification.permission === 'default') {
      await Notification.requestPermission(); pintar(); somAgora(); return;
    }
    ligado = !ligado; gravar(K_LIGADO, ligado);
    if (ligado && suporta && Notification.permission === 'default') await Notification.requestPermission();
    pintar();
    mostrarInterno({nome: 'Notificações do WhatsApp', texto: ligado ? 'Ligadas: você recebe um aviso a cada mensagem nova de cliente.' : 'Desligadas neste navegador.', teste: true});
    if (ligado) somAgora();
  });

  // som curto (dois tons, parecido com o do WhatsApp)
  let ctx = null;
  function somAgora() {
    try {
      ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
      const t = ctx.currentTime;
      [[880, 0], [1320, .11]].forEach(([f, d]) => {
        const o = ctx.createOscillator(), g = ctx.createGain(); o.type = 'sine'; o.frequency.value = f;
        g.gain.setValueAtTime(0, t + d); g.gain.linearRampToValueAtTime(.18, t + d + .015); g.gain.exponentialRampToValueAtTime(.001, t + d + .22);
        o.connect(g).connect(ctx.destination); o.start(t + d); o.stop(t + d + .25);
      });
    } catch (e) {}
  }

  const ICONE_WA = '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12.04 2a9.9 9.9 0 0 0-8.5 14.98L2 22l5.17-1.5A9.9 9.9 0 1 0 12.04 2zm5.8 14.1c-.25.7-1.45 1.33-2 1.41-.51.08-1.16.11-1.87-.12a17 17 0 0 1-1.7-.63c-2.98-1.29-4.93-4.29-5.08-4.49-.15-.2-1.21-1.61-1.21-3.07 0-1.47.77-2.19 1.04-2.49.27-.3.59-.37.79-.37h.57c.18 0 .43-.07.67.51.25.6.84 2.06.92 2.21.07.15.12.32.02.52-.1.2-.15.32-.3.5-.15.17-.31.39-.45.52-.15.15-.3.31-.13.61.17.3.77 1.27 1.65 2.06 1.14 1.01 2.1 1.33 2.4 1.48.3.15.47.12.64-.07.18-.2.74-.87.94-1.17.2-.3.4-.25.67-.15.27.1 1.73.82 2.03.97.3.15.5.22.57.35.07.12.07.72-.18 1.41z"/></svg>';
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'})[c]);
  const iniciais = n => (n || '?').split(/\s+/).filter(Boolean).slice(0, 2).map(p => p[0]).join('').toUpperCase();

  function abrirConversa(id) {
    window.focus();
    if (location.pathname === '/conversas' && window.abrirConversaWa) return window.abrirConversaWa(id);
    location.href = '/conversas?c=' + id;
  }
  function mostrarInterno(n) {
    const el = document.createElement('div'); el.className = 'wa-aviso';
    el.innerHTML = `<div class="foto"${n.conversa_id ? ` style="background-image:url('/api/conversas/${n.conversa_id}/foto')"` : ''}>${n.conversa_id ? '' : ICONE_WA}</div>
      <div class="corpo"><div class="topo">${ICONE_WA}WhatsApp${n.empresa ? ' · ' + esc(n.empresa) : ''}<button class="x" title="Fechar">×</button></div>
      <b>${esc(n.nome)}</b><div class="txt">${esc(n.texto)}</div></div>`;
    const foto = el.querySelector('.foto');
    if (n.conversa_id) { const img = new Image(); img.onerror = () => { foto.style.backgroundImage = ''; foto.textContent = iniciais(n.nome) }; img.src = `/api/conversas/${n.conversa_id}/foto` }
    el.onclick = e => { if (e.target.closest('.x')) { el.remove(); return } el.remove(); if (n.conversa_id) abrirConversa(n.conversa_id) };
    caixa.appendChild(el);
    while (caixa.children.length > 4) caixa.firstElementChild.remove();
    setTimeout(() => el.remove(), n.teste ? 4000 : 9000);
  }
  async function mostrarSistema(n) {
    let icone = '/static/ow-logo.png';
    try { const r = await fetch(`/api/conversas/${n.conversa_id}/foto`); if (r.ok) icone = URL.createObjectURL(await r.blob()) } catch (e) {}
    const aviso = new Notification(n.nome + (n.empresa ? ' · ' + n.empresa : ''), {body: n.texto, icon: icone, tag: 'wa-conversa-' + n.conversa_id, renotify: true});
    aviso.onclick = () => { aviso.close(); abrirConversa(n.conversa_id) };
  }

  // número verde no menu "Conversas do WhatsApp" (conversas não lidas ou esperando a equipe), sempre atualizado
  function contador(n) {
    const item = document.querySelector('a.item[data-chave="conversas"]'); if (!item || n === undefined) return;
    let b = item.querySelector('.bolinha');
    if (!n) { b?.remove(); return }
    if (!b) { b = document.createElement('span'); b.className = 'bolinha wa'; item.appendChild(b) }
    b.textContent = n;
    document.title = document.title.replace(/^\(\d+\) /, '');
  }

  // a mesma mensagem não avisa duas vezes (várias abas abertas): o último id visto fica no navegador
  async function conferir() {
    try {
      const desde = ler(K_ULTIMO, 0);
      const r = await fetch('/api/conversas/novas' + (desde ? '?desde=' + desde : ''), {headers: {Accept: 'application/json'}});
      if (!r.ok) return;
      const j = await r.json();
      contador(j.pendentes);
      if (!desde || j.ultimo < desde) { gravar(K_ULTIMO, j.ultimo); return }
      if (!ligado) { gravar(K_ULTIMO, j.ultimo); return }
      const novas = j.novas.filter(n => n.id > ler(K_ULTIMO, 0));
      if (!novas.length) return;
      gravar(K_ULTIMO, Math.max(j.ultimo, ...novas.map(n => n.id)));
      const foco = document.hasFocus() && !document.hidden;
      let tocou = false;
      for (const n of novas) {
        const vendo = foco && location.pathname === '/conversas' && window.conversaWaAberta && window.conversaWaAberta() === n.conversa_id;
        if (vendo) continue;   // já está com essa conversa aberta na tela
        if (!foco && suporta && Notification.permission === 'granted') mostrarSistema(n); else mostrarInterno(n);
        tocou = true;
      }
      if (tocou) somAgora();
    } catch (e) {}
  }
  // destrava o som no primeiro clique (o navegador só toca depois de alguma interação)
  document.addEventListener('click', () => { try { ctx = ctx || new (window.AudioContext || window.webkitAudioContext)(); ctx.resume() } catch (e) {} }, {once: true});
  pintar();
  conferir();
  setInterval(conferir, 5000);
})();
