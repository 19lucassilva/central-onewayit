/* Voz dos avisos dos Dashboards: a Thalita (a mesma do Microsoft Edge), gerada pela Central em mp3, para soar igual em
   qualquer navegador. VozCentral.falar(texto, volume, aoIniciar, aoFim(ok)) — ok = false: a tela usa a voz do navegador. */
window.VozCentral = (function () {
  "use strict";
  var base = "/dashboards/voz", audio = new Audio(), vez = 0;
  audio.preload = "auto";
  return {
    usar: function (url) { base = url; },
    falar: function (txt, vol, aoIniciar, aoFim) {
      var meu = ++vez, feito = false;
      function fim(ok) { if (feito || meu !== vez) return; feito = true; clearTimeout(limite); if (aoFim) aoFim(ok); }
      var limite = setTimeout(function () { if (audio.paused) { audio.pause(); fim(false); } }, 15000);   // demorou: voz do navegador
      audio.onplaying = function () { if (meu === vez && aoIniciar) aoIniciar(); };
      audio.onended = function () { fim(true); };
      audio.onerror = function () { fim(false); };
      audio.volume = Math.max(0, Math.min(1, vol));
      audio.src = base + (base.indexOf("?") > -1 ? "&" : "?") + "t=" + encodeURIComponent(txt);
      var p = audio.play(); if (p && p.catch) p.catch(function () { fim(false); });
    },
    preparar: function (txts) {   // gera antes (cache da Central): na hora do aviso a fala sai sem esperar
      var fila = (txts || []).filter(Boolean).slice(0, 30);
      (function prox() { var t = fila.shift(); if (!t) return;
        fetch(base + (base.indexOf("?") > -1 ? "&" : "?") + "t=" + encodeURIComponent(t), {credentials: "same-origin"}).catch(function () {}).then(prox); })();
    },
    parar: function () { vez++; try { audio.pause(); } catch (e) {} }
  };
})();

/* Chamar atenção quando um alerta dispara (almoço, pelinha, novo chamado): a página não consegue trazer a própria aba para frente,
   então: notificação do sistema (clicar traz a aba), título da aba piscando e um sinal para a extensão que roda os dashboards.
   Extensão: ouvir window "message" com data.ow === "alerta" (ou o evento "ow-alerta") e ativar a aba (chrome.tabs.update). */
window.AtencaoCentral = (function () {
  "use strict";
  var original = document.title, pisca = null;
  function parar() { clearInterval(pisca); pisca = null; document.title = original; }
  window.addEventListener("focus", parar);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) parar(); });
  return {
    pedir: function () {   // no clique de "Ativar aviso": o navegador só pergunta a partir de um clique
      try { if ("Notification" in window && Notification.permission === "default") Notification.requestPermission(); } catch (e) {}
    },
    chamar: function (tipo, titulo, texto) {
      var info = {ow: "alerta", tipo: tipo, titulo: titulo, texto: texto || "", url: location.href};
      try { window.postMessage(info, "*"); window.dispatchEvent(new CustomEvent("ow-alerta", {detail: info})); } catch (e) {}
      try { window.focus(); } catch (e) {}
      try {
        if ("Notification" in window && Notification.permission === "granted") {
          var n = new Notification(titulo, {body: texto || "", tag: "ow-" + tipo, requireInteraction: true, silent: true});   // sem o som do Windows: o anúncio já tem sino e fala
          n.onclick = function () { try { window.focus(); } catch (e) {} n.close(); };
        }
      } catch (e) {}
      if (document.hidden || !document.hasFocus()) {
        original = pisca ? original : document.title; clearInterval(pisca); var on = false;
        pisca = setInterval(function () { on = !on; document.title = on ? "🔔 " + titulo : original; }, 1000);
      }
    }
  };
})();

/* Um anúncio por vez entre as abas (Escala de almoço, Planilha da Pelinha e Painel da TV abertos no mesmo navegador):
   reservar(chave) → "ok" (esta aba anuncia), "espera" (outra aba está falando: tenta no próximo segundo) ou "feito"
   (outra aba já anunciou este evento hoje). liberar() ao fechar o alerta. */
window.AnuncioCentral = (function () {
  "use strict";
  var ABA = Math.random().toString(36).slice(2), LOCK = "ow-anuncio-ativo", FEITOS = "ow-anuncio-feitos", segura = null;
  function ler(k) { try { return JSON.parse(localStorage.getItem(k) || "null"); } catch (e) { return null; } }
  function gravar(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
  function hoje() { var d = new Date(); return d.getFullYear() + "-" + (d.getMonth() + 1) + "-" + d.getDate(); }
  return {
    reservar: function (chave) {
      var f = ler(FEITOS); if (!f || f.dia !== hoje()) f = {dia: hoje(), chaves: []};
      if (f.chaves.indexOf(chave) > -1) return "feito";
      var l = ler(LOCK);
      if (l && l.aba !== ABA && l.ate > Date.now()) return "espera";
      gravar(LOCK, {aba: ABA, ate: Date.now() + 90000});
      f.chaves.push(chave); gravar(FEITOS, f);
      clearInterval(segura);   // renova enquanto o alerta está aberto; se a aba fechar, a reserva vence em 90 s
      segura = setInterval(function () { var x = ler(LOCK); if (x && x.aba === ABA) gravar(LOCK, {aba: ABA, ate: Date.now() + 90000}); }, 20000);
      return "ok";
    },
    liberar: function () {
      clearInterval(segura); segura = null;
      var l = ler(LOCK); if (l && l.aba === ABA) try { localStorage.removeItem(LOCK); } catch (e) {}
    }
  };
})();
