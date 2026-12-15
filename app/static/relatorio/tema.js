/* Tema claro/escuro: a escolha fica guardada no navegador de cada pessoa.
   O botão mostra o sol no tema escuro (passa para o claro) e a lua no claro. */
(function () {
  var SOL = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg>';
  var LUA = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>';
  function aplicar(t) {
    document.documentElement.setAttribute("data-theme", t);
    var m = document.querySelector('meta[name="theme-color"]');
    if (m) m.setAttribute("content", t === "claro" ? "#f2f5f8" : "#0e1a24");
    var rot = t === "escuro" ? "Tema claro" : "Tema escuro";
    document.querySelectorAll("#btTema, #btnTema").forEach(function (b) {
      b.innerHTML = t === "escuro" ? SOL : LUA;
      b.title = rot;
      b.setAttribute("aria-label", rot);
    });
    try { localStorage.setItem("ow-tema", t); } catch (e) {}
  }
  var salvo = "escuro";
  try { salvo = localStorage.getItem("ow-tema") === "claro" ? "claro" : "escuro"; } catch (e) {}
  aplicar(salvo);
  document.addEventListener("click", function (e) {
    var b = e.target.closest("#btTema, #btnTema");
    if (!b) return;
    aplicar(document.documentElement.getAttribute("data-theme") === "escuro" ? "claro" : "escuro");
  });
})();
