// tema claro/escuro (sol / lua com nuvem, canto superior direito)
function salvarPref(d){try{fetch('/conta/pref',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d),credentials:'same-origin'}).catch(()=>{})}catch(e){}}
function alternarTema(){const h=document.documentElement;const n=h.dataset.theme==='claro'?'escuro':'claro';h.dataset.theme=n;try{localStorage.setItem('ow-tema',n)}catch(e){}
  if(document.getElementById('lateral'))salvarPref({tema:n});
  const m=document.querySelector('meta[name="theme-color"]');if(m)m.setAttribute('content',n==='claro'?'#f2f5f8':'#0e1a24');}
try{const t=localStorage.getItem('ow-tema');if(t)document.documentElement.dataset.theme=t}catch(e){}

// menu lateral recolhível (botão no topo); a escolha fica no navegador
(function(){
  const lat=document.getElementById('lateral'),bt=document.getElementById('btnMenu');
  if(!lat||!bt)return;
  function aplicar(r){lat.classList.toggle('recolhida',r);const rot=r?'Expandir menu':'Recolher menu';bt.title=rot;bt.setAttribute('aria-label',rot);bt.setAttribute('aria-expanded',r?'false':'true');
    try{localStorage.setItem('ow-menu',r?'recolhido':'aberto')}catch(e){}}
  // a escolha fica no perfil (Minhas configurações › Personalização); o navegador é só reserva
  let salvo=lat.dataset.menu==='recolhido';if(!lat.dataset.menu){try{salvo=localStorage.getItem('ow-menu')==='recolhido'}catch(e){}}
  if(lat.closest('.menu-h'))salvo=false;   // menu horizontal: as seções abrem ao passar o mouse, não há recolher
  aplicar(salvo);bt.addEventListener('click',()=>{const r=!lat.classList.contains('recolhida');aplicar(r);salvarPref({menu:r?'recolhido':'aberto'})});
})();

// gravação de áudio no navegador -> vira anexo do formulário
let gravador=null, pedacos=[];
async function gravar(btn, inputId, infoId){
  const info=document.getElementById(infoId);
  if(gravador && gravador.state==='recording'){gravador.stop();btn.textContent='🎙 Gravar áudio';btn.classList.remove('gravando');return;}
  try{
    const stream=await navigator.mediaDevices.getUserMedia({audio:true});
    gravador=new MediaRecorder(stream);pedacos=[];
    gravador.ondataavailable=e=>pedacos.push(e.data);
    gravador.onstop=()=>{
      const blob=new Blob(pedacos,{type:gravador.mimeType||'audio/webm'});
      const ext=(gravador.mimeType||'audio/webm').includes('ogg')?'ogg':'webm';
      const arq=new File([blob],'audio-'+new Date().toISOString().slice(0,19).replace(/[:T]/g,'-')+'.'+ext,{type:blob.type});
      const dt=new DataTransfer();const inp=document.getElementById(inputId);
      for(const f of inp.files)dt.items.add(f);dt.items.add(arq);inp.files=dt.files;
      info.textContent='Áudio anexado ('+Math.round(blob.size/1024)+' KB). Envie o formulário: a transcrição aparece no chamado em instantes.';
      stream.getTracks().forEach(t=>t.stop());
    };
    gravador.start();btn.textContent='⏹ Parar';btn.classList.add('gravando');info.textContent='Gravando… toque em Parar quando terminar.';
  }catch(e){info.textContent='Não foi possível acessar o microfone.';}
}
// 🎤 Ditar: o navegador (Chrome/Edge) transforma a fala em texto direto no campo do formulário, enquanto a pessoa fala
(function(){
  const SR=window.SpeechRecognition||window.webkitSpeechRecognition;if(!SR)return;   // Firefox/iPhone: o botão fica escondido
  let rec=null,btAtivo=null;
  document.querySelectorAll('[data-ditar]').forEach(b=>b.hidden=false);
  function parar(){if(rec){rec.onend=null;rec.stop();rec=null}if(btAtivo){btAtivo.textContent='🎤 Ditar';btAtivo.classList.remove('gravando');btAtivo=null}}
  document.addEventListener('click',e=>{
    const b=e.target.closest('[data-ditar]');if(!b)return;
    if(btAtivo===b){parar();return}parar();
    const campo=b.closest('form').querySelector('textarea');if(!campo)return;
    rec=new SR();rec.lang='pt-BR';rec.continuous=true;rec.interimResults=true;
    const base=campo.value&&!/\s$/.test(campo.value)?campo.value+' ':campo.value;let fixo='';
    rec.onresult=ev=>{let prov='';for(let i=ev.resultIndex;i<ev.results.length;i++){const t=ev.results[i][0].transcript;
        if(ev.results[i].isFinal){fixo+=t.trim()+' '}else{prov+=t}}
      campo.value=base+fixo+prov;campo.dispatchEvent(new Event('input',{bubbles:true}))};
    rec.onerror=ev=>{if(ev.error==='not-allowed')alert('O navegador bloqueou o microfone. Libere o microfone para este site e tente de novo.');parar()};
    rec.onend=()=>{if(rec)try{rec.start()}catch(x){parar()}};   // o Chrome encerra sozinho após silêncio: continua até clicar em Parar
    rec.start();btAtivo=b;b.textContent='⏹ Parar ditado';b.classList.add('gravando');campo.focus();
  });
  document.addEventListener('submit',parar);
})();

// transcrição do áudio anexado: o servidor transcreve em segundo plano; a tela atualiza sozinha
(function(){
  const els=[...document.querySelectorAll('[data-transcrevendo]')];if(!els.length)return;
  const t=setInterval(()=>{const pend=els.filter(e=>e.dataset.transcrevendo);if(!pend.length){clearInterval(t);return}
    pend.forEach(el=>fetch('/anexos/'+el.dataset.transcrevendo+'/transcricao',{credentials:'same-origin'}).then(r=>r.json()).then(d=>{
      if(d.estado==='pendente')return;delete el.dataset.transcrevendo;el.className='transcricao '+d.estado;
      el.innerHTML='<b>Transcrição</b> ';el.append(d.texto)}).catch(()=>{}))},5000);
})();

/* Arquivos escolhidos para enviar (acompanhamento, tarefa, novo chamado): cada um vira uma etiqueta com × para tirar antes de enviar.
   Escolher mais arquivos soma aos que já estavam (antes substituía), sem repetir o mesmo arquivo (23/11/2026). */
function listarArquivos(inp, infoId){
  const box=document.getElementById(infoId);if(!box)return;
  const chave=f=>f.name+'|'+f.size+'|'+f.lastModified;
  if(!inp._interno&&inp._ant&&inp._ant.length){const dt=new DataTransfer(),vistos=new Set();
    [...inp._ant,...inp.files].forEach(f=>{if(!vistos.has(chave(f))){vistos.add(chave(f));dt.items.add(f);}});inp.files=dt.files;}
  inp._interno=false;inp._ant=[...inp.files];
  const form=inp.closest('form'),av=form&&form.querySelector('.colado-aviso');if(av)av.remove();
  (box._urls||[]).forEach(u=>URL.revokeObjectURL(u));box._urls=[];box.innerHTML='';box.classList.toggle('arquivos-escolhidos',inp.files.length>0);
  const tam=b=>b<1024?b+' B':b<1048576?Math.round(b/1024)+' KB':(b/1048576).toFixed(1).replace('.',',')+' MB';
  [...inp.files].forEach((f,i)=>{const c=document.createElement('span');c.className='arq-chip';c.title=f.name+' ('+tam(f.size)+')';
    if(f.type.startsWith('image/')){const u=URL.createObjectURL(f);box._urls.push(u);const im=document.createElement('img');im.src=u;im.alt='';c.append(im);}
    const nm=document.createElement('span');nm.className='arq-nome';nm.textContent=f.name;c.append(nm);
    const x=document.createElement('button');x.type='button';x.className='arq-tirar';x.textContent='×';x.title='Tirar este anexo';x.setAttribute('aria-label','Tirar o anexo '+f.name);
    x.onclick=()=>{const dt=new DataTransfer();[...inp.files].forEach((g,j)=>{if(j!==i)dt.items.add(g);});inp._interno=true;inp.files=dt.files;inp.dispatchEvent(new Event('change',{bubbles:true}));};
    c.append(x);box.append(c);});
}

// copiar para a área de transferência
function copiar(txt, bt){
  const ok=()=>{if(!bt)return;const o=bt.innerHTML;bt.classList.add('copiado');bt.setAttribute('data-o',o);bt.textContent='Copiado';setTimeout(()=>{bt.innerHTML=o;bt.classList.remove('copiado')},1400)};
  if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(txt).then(ok)}
  else{const t=document.createElement('textarea');t.value=txt;document.body.appendChild(t);t.select();try{document.execCommand('copy');ok()}catch(e){}t.remove()}
}
function mostrarChave(bt){const c=bt.parentNode.querySelector('code');if(c.classList.toggle('oculta')){c.textContent=c.dataset.chave.slice(0,4)+'••••••'+(c.dataset.chave.length>8?c.dataset.chave.slice(-4):'')}else{c.textContent=c.dataset.chave}}
function filtrarTabela(inp,id){const q=inp.value.toLowerCase();document.querySelectorAll('#'+id+' tbody tr').forEach(tr=>{tr.hidden=q&&!tr.textContent.toLowerCase().includes(q)})}

// compositor do chamado: Acompanhamento | Tarefa | Solução | Documento
(function(){
  const c=document.getElementById('compositor');if(!c)return;
  c.querySelectorAll('.comp-abas button').forEach(b=>b.addEventListener('click',()=>{
    c.querySelectorAll('.comp-abas button').forEach(x=>x.classList.toggle('on',x===b));
    c.querySelectorAll('.comp-painel').forEach(p=>p.hidden=p.dataset.painel!==b.dataset.aba);
    const f=c.querySelector('.comp-painel:not([hidden]) textarea, .comp-painel:not([hidden]) input[type=file]');if(f)f.focus();
  }));
  const h=document.getElementById('horaTarefa');
  const hhmm=d=>String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0');
  if(h&&!h.value)h.value=hhmm(new Date(Date.now()-5*60000));   // padrão: começou há 5 min (duração padrão)
  const ag=document.getElementById('horaAgora');
  if(h&&ag)ag.addEventListener('click',()=>{h.value=hhmm(new Date());const dt=h.form&&h.form.querySelector('input[name=data]');
    if(dt){const n=new Date();dt.value=n.getFullYear()+'-'+String(n.getMonth()+1).padStart(2,'0')+'-'+String(n.getDate()).padStart(2,'0')}});
})();

// abrir chamado: tipo -> serviço -> item (catálogo ITIL) e localização
(function(){
  const f=document.getElementById('fNovo');if(!f||!window.SERVICOS)return;
  const S=window.SERVICOS,boxS=document.getElementById('servicos'),boxI=document.getElementById('itens'),
        cat=document.getElementById('categoria_id'),info=document.getElementById('catEscolhida'),busca=document.getElementById('buscaCat');
  let servAtual=null;
  const tipo=()=>(f.querySelector('input[name=tipo]:checked')||{}).value||'incidente';
  const esc=s=>s.replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  function escolher(it,nomeServ){cat.value=it.id;info.innerHTML='Categoria: <b>'+esc(nomeServ)+' › '+esc(it.nome)+'</b> · <a href="#" id="limparCat">trocar</a>';
    document.getElementById('limparCat').onclick=e=>{e.preventDefault();cat.value=0;info.textContent='Se não encontrar, siga em frente: a equipe classifica para você.';desenhar()};
    boxI.querySelectorAll('button').forEach(b=>b.classList.toggle('on',+b.dataset.id===it.id));
    const t=document.getElementById('titulo');if(t&&!t.value)t.placeholder=it.nome+' — resuma em uma frase';}
  function itensDe(s){const t=tipo();return s.itens.filter(i=>i.tipo===t)}
  function desenharItens(lista,titulo){
    boxI.hidden=!lista.length;
    boxI.innerHTML=(titulo?'<div class="itens-tit">'+esc(titulo)+'</div>':'')+lista.map(x=>'<button type="button" data-id="'+x.it.id+'" class="'+(+cat.value===x.it.id?'on':'')+'">'+esc(x.it.nome)+(x.serv&&!titulo?'<small>'+esc(x.serv)+'</small>':'')+'</button>').join('');
    boxI.querySelectorAll('button').forEach((b,i)=>b.onclick=()=>escolher(lista[i].it,lista[i].serv));
  }
  function desenhar(){
    const q=(busca.value||'').trim().toLowerCase(),t=tipo();
    if(q){boxS.innerHTML='';const r=[];S.forEach(s=>s.itens.forEach(it=>{if((it.nome+' '+s.nome+' '+s.desc).toLowerCase().includes(q))r.push({it,serv:s.nome})}));
      r.sort((a,b)=>(a.it.tipo===t?0:1)-(b.it.tipo===t?0:1));desenharItens(r.slice(0,24),'');if(!r.length){boxI.hidden=false;boxI.innerHTML='<div class="mini">Nada encontrado — descreva no assunto que a equipe classifica.</div>'}return}
    const vis=S.filter(s=>itensDe(s).length);
    boxS.innerHTML=vis.map(s=>'<button type="button" data-id="'+s.id+'" class="'+(servAtual===s.id?'on':'')+'"><b>'+esc(s.nome)+'</b><span>'+esc(s.desc)+'</span></button>').join('');
    boxS.querySelectorAll('button').forEach((b,i)=>b.onclick=()=>{servAtual=vis[i].id;desenhar()});
    const s=vis.find(x=>x.id===servAtual);
    if(s)desenharItens(itensDe(s).map(it=>({it,serv:s.nome})),s.nome+' — escolha o item');else{boxI.hidden=true}
  }
  f.querySelectorAll('input[name=tipo]').forEach(r=>r.addEventListener('change',()=>{cat.value=0;info.textContent='Se não encontrar, siga em frente: a equipe classifica para você.';desenhar()}));
  busca.addEventListener('input',desenhar);
  busca.addEventListener('keydown',e=>{if(e.key==='Enter')e.preventDefault()});
  desenhar();
  // localização aproximada (opcional, com permissão do navegador)
  const geo=document.getElementById('enviarGeo');
  let enviando=false;
  f.addEventListener('submit',e=>{
    if(enviando||!geo||!geo.checked||!navigator.geolocation)return;
    e.preventDefault();enviando=true;const bt=document.getElementById('btEnviar');if(bt){bt.disabled=true;bt.textContent='Enviando…'}
    let feito=false;const seguir=()=>{if(feito)return;feito=true;f.submit()};
    setTimeout(seguir,7000);
    navigator.geolocation.getCurrentPosition(p=>{f.geo_lat.value=p.coords.latitude.toFixed(6);f.geo_lon.value=p.coords.longitude.toFixed(6);f.geo_prec.value=Math.round(p.coords.accuracy);seguir()},seguir,{enableHighAccuracy:true,timeout:6000,maximumAge:300000});
  });
})();

// lembrar o que foi recolhido (cartões do chamado e seções do menu)
function _lembra(chave, padrao){try{const v=localStorage.getItem(chave);return v===null?padrao:v==='1'}catch(e){return padrao}}
function _guarda(chave, v){try{localStorage.setItem(chave, v?'1':'0')}catch(e){}}
document.querySelectorAll('details.dobra[data-dobra]').forEach(d=>{
  const k='ow-dobra-'+d.dataset.dobra; d.open=_lembra(k,true);
  d.addEventListener('toggle',()=>_guarda(k,d.open));
});
// menu recolhido: posiciona a cascata na altura da seção (sem sair da tela)
document.querySelectorAll('.menu-secao').forEach(sec=>{
  sec.addEventListener('mouseenter',()=>{
    const lat=document.getElementById('lateral');if(!lat||!lat.classList.contains('recolhida'))return;
    const itens=sec.querySelector('.menu-itens'),r=sec.getBoundingClientRect();
    itens.style.setProperty('--cascata-top',r.top+'px');
    requestAnimationFrame(()=>{const h=itens.offsetHeight,max=window.innerHeight-h-8;if(r.top>max)itens.style.setProperty('--cascata-top',Math.max(8,max)+'px')});
  });
});
document.querySelectorAll('.menu-secao').forEach(sec=>{
  const k='ow-menu-'+sec.dataset.secao, bt=sec.querySelector('.menu-rot');
  const tem=sec.querySelector('.item.on');
  const aplicar=a=>{sec.classList.toggle('fechada',!a);bt.setAttribute('aria-expanded',a?'true':'false')};
  aplicar(tem?true:_lembra(k,true));
  bt.addEventListener('click',()=>{const a=sec.classList.contains('fechada');aplicar(a);_guarda(k,a)});
});

// tipo de solução com texto padrão: preenche o campo (sem apagar o que o técnico já escreveu por conta própria)
document.addEventListener('change',e=>{const s=e.target.closest&&e.target.closest('select[data-texto-solucao]');if(!s)return;
  const ta=s.form&&s.form.querySelector('textarea[name=texto]');if(!ta)return;const novo=s.selectedOptions[0].dataset.texto||'';
  if(!ta.value.trim()||ta.value===ta.dataset.padrao){ta.value=novo;ta.dataset.padrao=novo}});

// modelo de solução: preenche o tipo e o texto da solução
document.addEventListener('change',e=>{const s=e.target.closest&&e.target.closest('select[data-modelo-solucao]');if(!s||!s.value)return;
  const o=s.selectedOptions[0],f=s.form,tipo=f.querySelector('select[name=solucao_tipo]'),ta=f.querySelector('textarea[name=texto]');
  if(tipo&&[...tipo.options].some(x=>x.value===o.dataset.tipo))tipo.value=o.dataset.tipo;
  if(ta){ta.value=o.dataset.texto||'';ta.dataset.padrao=ta.value;ta.focus()}});

// modelo de tarefa: preenche tipo, texto, duração e privacidade
(function(){
  const sel=document.getElementById('modeloTarefa'),f=document.getElementById('fTarefa');if(!sel||!f)return;
  sel.addEventListener('change',()=>{const o=sel.selectedOptions[0];if(!o||!o.value)return;
    f.descricao.value=o.dataset.desc||'';const min=Math.max(0,+o.dataset.min||0),sd=f.querySelector('select[name=minutos]');if(sd){if(![...sd.options].some(x=>+x.value===min)){const n=new Option(min<60?min+' min':Math.floor(min/60)+'h'+(min%60?String(min%60).padStart(2,'0'):''),min);sd.add(n,[...sd.options].find(x=>+x.value>min)||null)}sd.value=String(min)}
    if(o.dataset.tipo){const r=f.querySelector('input[name=tipo_id][value="'+o.dataset.tipo+'"]');if(r)r.checked=true}
    f.privada.checked=o.dataset.priv==='1';f.descricao.focus()});
})();

// busca no estilo GLPI: campo -> operadores -> valor
(function(){
  const B=window.BUSCA,box=document.getElementById('linhas');if(!B||!box)return;
  const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  function montar(linha){
    const c=linha.querySelector('.campo-sel').value,def=B.campos[c],tipo=def[1],ops=def[2];
    const os=linha.querySelector('.op-sel'),atualO=os.dataset.atual||os.value;
    os.innerHTML=ops.map(o=>'<option value="'+o+'"'+(o===atualO?' selected':'')+'>'+esc(B.ops[o])+'</option>').join('');os.dataset.atual='';
    const v=linha.querySelector('.valor');if(v._lista){v._lista.remove();v._lista=null}
    const atual=v.dataset.atual!==undefined&&v.dataset.atual!==''?v.dataset.atual:(v.querySelector('[name=v]')||{}).value||'';v.dataset.atual='';
    const op=os.value;
    if(op==='vazio'){v.innerHTML='<input type="hidden" name="v" value="">';return}
    const lista=B.opcoes[tipo];
    if(tipo==='empresa'&&lista){multi(v,lista,atual);return}   // Empresa: várias de uma vez (ids separados por vírgula)
    if(lista&&op!=='contem'){v.innerHTML='<select name="v">'+lista.map(([a,b])=>'<option value="'+esc(a)+'"'+(String(a)===String(atual)?' selected':'')+'>'+esc(b)+'</option>').join('')+'</select>'}
    else{const t=tipo==='data'?'date':(tipo==='numero'?'number':'text');v.innerHTML='<input name="v" type="'+t+'" value="'+esc(atual)+'" placeholder="valor">'}
  }
  function multi(v,lista,atual){   // empresas escolhidas ficam dentro do campo; as demais aparecem na lista abaixo dele
    const nomes=new Map(lista.map(([a,b])=>[String(a),b]));let sel=String(atual||'').split(',').filter(x=>nomes.has(x)),foco=-1;
    const norm=t=>String(t).normalize('NFD').replace(/[̀-ͯ]/g,'').toLowerCase();
    v.innerHTML='<div class="multi-emp"><input type="hidden" name="v"><div class="multi-caixa"><span class="multi-chips"></span><input class="multi-busca" type="text" autocomplete="off" aria-label="Adicionar empresa" role="combobox" aria-expanded="false"></div><div class="multi-lista" role="listbox" hidden></div></div>';
    const w=v.querySelector('.multi-emp'),h=w.querySelector('[name=v]'),ch=w.querySelector('.multi-chips'),inp=w.querySelector('.multi-busca'),ls=w.querySelector('.multi-lista');
    document.body.appendChild(ls);v._lista=ls;   // a lista fica no body: o cartão dos critérios (vidro) prende camadas e corta o que passa da borda
    const restantes=()=>{const q=norm(inp.value.trim());return lista.filter(([a,b])=>!sel.includes(String(a))&&(!q||norm(b).includes(q)))};
    const lista_=()=>{const r=restantes();foco=Math.min(foco,r.length-1);
      ls.innerHTML=r.length?r.map(([a,b],i)=>'<button type="button" role="option" class="multi-op'+(i===foco?' on':'')+'" data-id="'+esc(a)+'">'+esc(b)+'</button>').join(''):'<div class="multi-vazio">'+(sel.length===lista.length?'Todas as empresas já estão no campo.':'Nenhuma empresa com esse nome.')+'</div>';
      const o=ls.querySelector('.multi-op.on');if(o)o.scrollIntoView({block:'nearest'})};
    const cx=w.querySelector('.multi-caixa');
    const posiciona=()=>{if(ls.hidden)return;const r=cx.getBoundingClientRect(),baixo=innerHeight-r.bottom-12,cima=r.top-12,acima=baixo<180&&cima>baixo;   // flutua sobre a página: o cartão dos critérios corta o que passa da borda
      ls.style.left=r.left+'px';ls.style.width=r.width+'px';ls.style.maxHeight=Math.max(120,Math.min(300,acima?cima:baixo))+'px';
      if(acima){ls.style.top='';ls.style.bottom=(innerHeight-r.top+4)+'px'}else{ls.style.bottom='';ls.style.top=(r.bottom+4)+'px'}};
    const abrir=()=>{ls.hidden=false;inp.setAttribute('aria-expanded','true');lista_();posiciona()};
    addEventListener('scroll',posiciona,true);addEventListener('resize',posiciona);
    const fechar=()=>{ls.hidden=true;inp.setAttribute('aria-expanded','false');foco=-1};
    const pinta=()=>{h.value=sel.join(',');ch.innerHTML=sel.map(id=>'<span class="etiqueta multi-chip" title="'+esc(nomes.get(id))+'"><span class="multi-nome">'+esc(nomes.get(id))+'</span><button type="button" data-id="'+esc(id)+'" title="Tirar" aria-label="Tirar '+esc(nomes.get(id))+'">×</button></span>').join('');
      inp.placeholder=sel.length?'+ empresa':'Escolha as empresas…';if(!ls.hidden){lista_();posiciona()}};
    const add=id=>{if(id&&!sel.includes(id))sel.push(id);inp.value='';foco=-1;pinta();inp.focus()};
    w.querySelector('.multi-caixa').addEventListener('mousedown',e=>{if(!e.target.closest('button')){e.preventDefault();inp.focus();abrir()}});
    inp.addEventListener('focus',abrir);
    inp.addEventListener('input',()=>{foco=0;abrir()});
    inp.addEventListener('keydown',e=>{const r=restantes();
      if(e.key==='ArrowDown'){e.preventDefault();if(ls.hidden)abrir();foco=Math.min(foco+1,r.length-1);lista_()}
      else if(e.key==='ArrowUp'){e.preventDefault();foco=Math.max(foco-1,0);lista_()}
      else if(e.key==='Enter'){e.preventDefault();if(!ls.hidden&&r.length)add(String(r[Math.max(foco,0)][0]))}
      else if(e.key==='Escape'){fechar()}
      else if(e.key==='Backspace'&&!inp.value&&sel.length){sel.pop();pinta()}});
    ls.addEventListener('mousedown',e=>e.preventDefault());
    ls.addEventListener('click',e=>{const b=e.target.closest('.multi-op');if(b)add(b.dataset.id)});
    ch.addEventListener('click',e=>{const b=e.target.closest('button[data-id]');if(b){sel=sel.filter(x=>x!==b.dataset.id);pinta();inp.focus()}});
    document.addEventListener('mousedown',e=>{if(!w.contains(e.target)&&!ls.contains(e.target))fechar()});
    inp.addEventListener('blur',()=>setTimeout(()=>{if(!w.contains(document.activeElement))fechar()},120));
    pinta();
  }
  function ligar(linha){
    linha.querySelector('.campo-sel').addEventListener('change',()=>{linha.querySelector('.op-sel').dataset.atual='';linha.querySelector('.valor').dataset.atual='';montar(linha)});
    linha.querySelector('.op-sel').addEventListener('change',()=>montar(linha));
    linha.querySelector('.remover').addEventListener('click',()=>{if(box.children.length>1){const vl=linha.querySelector('.valor');if(vl&&vl._lista)vl._lista.remove();linha.remove();const p=box.querySelector('.lig');if(p)p.style.visibility='hidden'}});
    montar(linha);
  }
  box.querySelectorAll('.crit-linha').forEach(ligar);
  document.getElementById('addCrit').addEventListener('click',()=>{
    const n=box.querySelector('.crit-linha').cloneNode(true);n.querySelector('.lig').style.visibility='visible';n.querySelector('.lig').value='and';
    n.querySelector('.campo-sel').value='titulo';n.querySelector('.op-sel').dataset.atual='';n.querySelector('.valor').dataset.atual='';n.querySelector('.valor').innerHTML='';
    box.appendChild(n);ligar(n);const i=n.querySelector('[name=v]');if(i)i.focus();
  });
})();

// editor de formulário: nova pergunta
(function(){
  const bt=document.getElementById('addPerg'),tb=document.getElementById('perguntas');if(!bt||!tb)return;
  let n=0,ordem=+bt.dataset.ordem||10;const tipos=JSON.parse(bt.dataset.tipos);
  bt.addEventListener('click',()=>{const k='n_'+(n++);const ult=tb.querySelector('tr:last-child [name$=_secao]');
    const tr=document.createElement('tr');tr.innerHTML='<td><input name="'+k+'_ordem" type="number" value="'+ordem+'" style="width:70px"></td><td><input name="'+k+'_secao" value="'+(ult?ult.value.replace(/"/g,'&quot;'):'')+'"></td><td><input name="'+k+'_rotulo" placeholder="Pergunta"><input name="'+k+'_ajuda" placeholder="texto de ajuda" class="mini-in"></td><td><select name="'+k+'_tipo">'+Object.entries(tipos).map(([a,b])=>'<option value="'+a+'">'+b+'</option>').join('')+'</select></td><td><textarea name="'+k+'_opcoes" rows="2"></textarea></td><td><input type="checkbox" name="'+k+'_obrigatoria" value="1"></td><td></td>';
    tb.appendChild(tr);ordem+=10;tr.querySelector('[name$=_rotulo]').focus()});
})();

// notificações: pré-visualizar o layout sem salvar
(function(){
  const bt=document.getElementById('btPrevia'),f=document.getElementById('layout'),fr=document.getElementById('previa');if(!bt||!f||!fr)return;
  const montar=()=>{const p=new URLSearchParams();new FormData(f).forEach((v,k)=>p.set(k,v));if(!f.mostrar_resumo.checked)p.set('mostrar_resumo','');fr.src='/admin/email-modelo?'+p.toString()};
  bt.addEventListener('click',montar);f.querySelectorAll('input[type=color]').forEach(i=>i.addEventListener('change',montar));
})();

// seletor de pessoas com busca (observadores das regras)
document.querySelectorAll('.seletor-pessoas').forEach(box=>{
  const inp=box.querySelector('.busca-pessoa'),dl=box.querySelector('datalist'),chips=box.querySelector('.chips-sel'),nome=box.dataset.nome;
  const ligar=c=>c.querySelector('button').addEventListener('click',()=>c.remove());
  chips.querySelectorAll('.chip-sel').forEach(ligar);
  inp.addEventListener('change',()=>{const o=[...dl.options].find(x=>x.value===inp.value);if(!o)return;
    if(!chips.querySelector('[data-id="'+o.dataset.id+'"]')){const c=document.createElement('span');c.className='chip-sel';c.dataset.id=o.dataset.id;
      c.textContent=o.value.split(' · ')[0];c.insertAdjacentHTML('beforeend','<input type="hidden" name="'+nome+'" value="'+o.dataset.id+'"><button type="button">×</button>');chips.appendChild(c);ligar(c)}
    inp.value=''});
});

// Categorias ITIL: busca nos cartões de serviço (com atalho direto para a categoria) e ações em massa na lista
(function(){
  const busca=document.getElementById('buscaCatGlobal'),grade=document.getElementById('gradeServicos');
  if(busca&&grade){
    const vazio=grade.querySelector('.vazio-grade'),dl=document.getElementById('dlCats');
    const filtrar=()=>{const q=busca.value.toLowerCase().trim();let n=0;
      grade.querySelectorAll('.cartao-srv').forEach(c=>{const ok=!q||(c.dataset.busca||'').includes(q);c.hidden=!ok;if(ok)n++});
      if(vazio)vazio.hidden=n>0};
    busca.addEventListener('input',()=>{const o=dl&&[...dl.options].find(o=>o.value===busca.value);if(o){location.href=o.dataset.href;return}filtrar()});
  }
  const f=document.getElementById('fMassaCat');if(!f)return;
  const caixas=()=>[...f.querySelectorAll('input[name=ids]')],cont=document.getElementById('nMarcadasCat'),todas=document.getElementById('marcarTodasCat');
  const contar=()=>{if(cont)cont.textContent=caixas().filter(c=>c.checked).length};
  if(todas)todas.addEventListener('change',()=>{caixas().forEach(c=>c.checked=todas.checked);contar()});
  f.addEventListener('change',e=>{if(e.target.name==='ids')contar()});
  f.querySelectorAll('[data-massa]').forEach(b=>b.addEventListener('click',e=>{
    if(!caixas().some(c=>c.checked)){e.preventDefault();alert('Marque as categorias primeiro.');return}
    if(b.dataset.massa&&!confirm(b.dataset.massa))e.preventDefault()}));
  contar();
})();

// topo no padrão do GLPI: um menu aberto por vez, fecha ao clicar fora ou com Esc
(function(){
  const menus=[...document.querySelectorAll('.topo-menu')];if(!menus.length)return;
  menus.forEach(m=>m.addEventListener('toggle',()=>{if(m.open){menus.forEach(o=>{if(o!==m)o.open=false});const f=m.querySelector('.topo-filtro');if(f)setTimeout(()=>f.focus(),30)}}));
  document.addEventListener('click',e=>{menus.forEach(m=>{if(m.open&&!m.contains(e.target))m.open=false})});
  document.addEventListener('keydown',e=>{if(e.key==='Escape')menus.forEach(m=>m.open=false)});
})();
function filtrarEntidades(inp){const t=inp.value.trim().toLowerCase();inp.parentNode.querySelectorAll('.topo-op[data-nome]').forEach(b=>{b.hidden=!!t&&!b.dataset.nome.includes(t)})}
function abrirSobre(){document.querySelectorAll('.topo-menu').forEach(m=>m.open=false);const d=document.getElementById('sobre');if(d&&d.showModal)d.showModal()}
document.getElementById('sobre')?.addEventListener('click',e=>{if(e.target.id==='sobre')e.target.close()});

// guia da plataforma: convite na primeira visita e passos concluídos ao abrir cada tela (fica no navegador)
(function(){
  const pop=document.getElementById('guiaPopup');if(!pop)return;
  const uid=pop.dataset.usuario,kv='ow-guia-visto:'+uid,kp='ow-guia:'+uid;
  const ler=(k,p)=>{try{const v=localStorage.getItem(k);return v===null?p:JSON.parse(v)}catch(e){return p}};
  const gravar=(k,v)=>{try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}};
  const vistas=ler(kp,[]);const aqui=location.pathname;if(!vistas.includes(aqui)){vistas.push(aqui);gravar(kp,vistas)}
  if(pop.dataset.pagina!=='guia'&&!ler(kv,false))pop.hidden=false;
  if(pop.dataset.pagina==='guia')gravar(kv,true);
  pop.querySelectorAll('[data-guia-fechar]').forEach(b=>b.addEventListener('click',()=>{gravar(kv,true);pop.hidden=true}));
  const lista=document.querySelector('[data-guia-passos]');
  if(lista){const itens=[...lista.querySelectorAll('li')];let feitos=0;
    itens.forEach(li=>{if(vistas.includes(li.dataset.rota.split('?')[0])){li.classList.add('feito');feitos++}});
    const b=document.querySelector('[data-guia-barra]');if(b)b.style.width=(itens.length?100*feitos/itens.length:0)+'%';
    const t=document.querySelector('[data-guia-texto]');if(t)t.textContent=feitos+' de '+itens.length+' concluídos';}
  document.querySelector('[data-guia-recomecar]')?.addEventListener('click',()=>{gravar(kp,['/guia']);location.reload()});
})();

// fechamento de horas: pop-up só no expediente (padrão 8h–18h), uma vez em cada faixa de N horas (8h, 11h, 14h, 17h)
(function(){
  const p=document.getElementById('fechPopup');if(!p)return;
  const int=+p.dataset.intervaloH||3,ini=+p.dataset.ini||8,fim=+p.dataset.fim||18;
  const faixa=()=>{const br=new Date(Date.now()-3*3600e3),h=br.getUTCHours();
    return h>=ini&&h<fim?br.toISOString().slice(0,10)+':'+Math.floor((h-ini)/int):null};
  const mostrar=()=>{const f=faixa();if(!f)return;const k='ow-fech:'+p.dataset.chave+':'+f;
    let visto=false;try{visto=localStorage.getItem(k)==='1'}catch(e){}
    if(!visto){p.hidden=false;try{localStorage.setItem(k,'1')}catch(e){}}};
  mostrar();setInterval(mostrar,60e3);
  p.querySelectorAll('[data-fech-fechar]').forEach(b=>b.addEventListener('click',()=>{p.hidden=true}));
})();

// faixa do fechamento: quanto falta para o limite de hoje (hora de Brasília)
(function(){
  const els=document.querySelectorAll('.faixa-resta[data-prazo]');if(!els.length)return;
  const pintar=()=>els.forEach(el=>{const prazo=Date.parse(el.dataset.prazo+'-03:00'),ms=prazo-Date.now();
    if(ms<=0){el.textContent='prazo encerrado';return}
    const h=Math.floor(ms/3600e3),m=Math.floor(ms%3600e3/60e3);el.textContent='faltam '+(h?h+'h ':'')+String(m).padStart(h?2:1,'0')+'min'});
  pintar();setInterval(pintar,30000);
})();

// Notificações: pré-visualização do e-mail em tela cheia (Esc ou o mesmo botão saem)
function previaTelaCheia(){
  const c=document.getElementById('previaCartao');if(!c)return;
  if(document.fullscreenElement){document.exitFullscreen();return}
  if(c.requestFullscreen)c.requestFullscreen();else window.open(document.getElementById('previa').src,'_blank');
}
document.addEventListener('fullscreenchange',()=>{const b=document.querySelector('#btTelaCheia span');if(b)b.textContent=document.fullscreenElement?'Sair da tela cheia':'Tela cheia'});

// paleta de comandos (Ctrl+K / ⌘K): telas e ações; número abre o chamado, texto busca nos chamados
function abrirPaleta(){const p=document.getElementById('paleta');if(!p)return;p.hidden=false;const i=document.getElementById('paletaIn');i.value='';filtrarPaleta();setTimeout(()=>i.focus(),20)}
function fecharPaleta(){const p=document.getElementById('paleta');if(p)p.hidden=true}
function filtrarPaleta(){
  const i=document.getElementById('paletaIn'),l=document.getElementById('paletaLista');if(!i||!l)return;
  const t=i.value.trim().toLowerCase();l.querySelectorAll('.paleta-din').forEach(x=>x.remove());
  let vis=[...l.querySelectorAll('.paleta-op')].filter(a=>{const ok=!t||a.dataset.txt.includes(t);a.hidden=!ok;return ok});
  if(t){const n=t.replace('#','');const a=document.createElement('a');a.className='paleta-op paleta-din';
    a.href=/^\d+$/.test(n)?'/chamados/'+n:'/chamados?q='+encodeURIComponent(i.value.trim());
    a.innerHTML='<span>'+(/^\d+$/.test(n)?'Abrir o chamado #'+n:'Buscar chamados por “'+i.value.trim().replace(/</g,'&lt;')+'”')+'</span><kbd>↵</kbd>';
    l.prepend(a);vis=[a,...vis]}
  l.querySelectorAll('.paleta-op').forEach(a=>a.classList.remove('sel'));if(vis[0])vis[0].classList.add('sel');
}
(function(){
  const p=document.getElementById('paleta');if(!p)return;const i=document.getElementById('paletaIn');
  document.addEventListener('keydown',e=>{
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();p.hidden?abrirPaleta():fecharPaleta();return}
    if(p.hidden)return;
    if(e.key==='Escape'){fecharPaleta();return}
    const ops=[...p.querySelectorAll('.paleta-op:not([hidden])')],at=ops.findIndex(a=>a.classList.contains('sel'));
    if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();const n=ops[(at+(e.key==='ArrowDown'?1:-1)+ops.length)%ops.length];ops.forEach(a=>a.classList.remove('sel'));if(n){n.classList.add('sel');n.scrollIntoView({block:'nearest'})}}
    if(e.key==='Enter'&&ops[at]){e.preventDefault();location.href=ops[at].href}
  });
  i.addEventListener('input',filtrarPaleta);
  p.addEventListener('click',e=>{if(e.target===p)fecharPaleta()});
})();

// sino: ponto laranja quando há atividade nova nos meus chamados desde a última vez que abri
(function(){
  const s=document.getElementById('topoSino');if(!s||!s.dataset.ultimo)return;
  const k='ow-sino-visto',ponto=s.querySelector('.sino-ponto');let visto='';try{visto=localStorage.getItem(k)||''}catch(e){}
  if(s.dataset.ultimo>visto&&ponto)ponto.hidden=false;
  s.addEventListener('toggle',()=>{if(s.open){try{localStorage.setItem(k,s.dataset.ultimo)}catch(e){}if(ponto)ponto.hidden=true}});
})();

// visualizador das imagens anexadas ao chamado: abre grande na própria tela (setas trocam, Esc fecha)
(function(){
  const fotos=()=>[...document.querySelectorAll('a.miniatura')];if(!fotos().length)return;
  const v=document.createElement('div');v.className='visor';v.hidden=true;
  v.innerHTML='<div class="visor-barra"><span></span><a target="_blank" rel="noopener">Abrir original</a><button type="button">Fechar</button></div><button type="button" class="visor-nav ant" aria-label="Anterior">‹</button><img alt=""><button type="button" class="visor-nav prox" aria-label="Próxima">›</button>';
  document.body.appendChild(v);let at=0;
  const mostrar=i=>{const l=fotos();at=(i+l.length)%l.length;const a=l[at],img=a.querySelector('img');
    v.querySelector('img').src=a.href;v.querySelector('.visor-barra span').textContent=(img&&img.alt||'')+(l.length>1?'  ·  '+(at+1)+' de '+l.length:'');
    v.querySelector('.visor-barra a').href=a.dataset.original||a.href;v.querySelectorAll('.visor-nav').forEach(b=>b.hidden=l.length<2);v.hidden=false};
  document.addEventListener('click',e=>{const a=e.target.closest('a.miniatura');if(a&&!e.ctrlKey&&!e.metaKey){e.preventDefault();mostrar(fotos().indexOf(a))}});
  v.addEventListener('click',e=>{if(e.target===v||e.target.matches('.visor-barra button'))v.hidden=true});
  v.querySelector('.ant').addEventListener('click',()=>mostrar(at-1));v.querySelector('.prox').addEventListener('click',()=>mostrar(at+1));
  document.addEventListener('keydown',e=>{if(v.hidden)return;if(e.key==='Escape')v.hidden=true;if(e.key==='ArrowLeft')mostrar(at-1);if(e.key==='ArrowRight')mostrar(at+1)});
})();

// miniatura que não carregou (arquivo corrompido, formato que nem o servidor converte): vira cartão para baixar
function anexoQuebrado(img){const a=img.closest('a');if(!a||a.classList.contains('anexo'))return;
  const n=img.alt||'arquivo',e=n.includes('.')?n.split('.').pop().slice(0,6):'';
  const c=document.createElement('a');c.className='anexo';c.href=(a.dataset.original||a.href.split('?')[0])+'?baixar=1';c.title='Baixar '+n;
  c.innerHTML=(e?'<b class="ext"></b>':'')+'<span class="nm"></span> <span>(baixar)</span>';if(e)c.querySelector('.ext').textContent=e;c.querySelector('.nm').textContent=n;
  a.replaceWith(c);}

// colar print (Ctrl+V) no texto de um formulário com anexos: a imagem entra como anexo
document.addEventListener('paste',e=>{
  const alvo=e.target.closest&&e.target.closest('form');if(!alvo)return;
  const inp=alvo.querySelector('input[type=file][name=arquivos]');if(!inp)return;
  const imgs=[...(e.clipboardData&&e.clipboardData.items||[])].filter(i=>i.kind==='file'&&i.type.startsWith('image/'));if(!imgs.length)return;
  e.preventDefault();const dt=new DataTransfer();[...inp.files].forEach(f=>dt.items.add(f));
  imgs.forEach((i,n)=>{const f=i.getAsFile();const ext=(f.type.split('/')[1]||'png').replace('jpeg','jpg');
    dt.items.add(new File([f],'print-'+new Date().toISOString().slice(0,19).replace(/[:T]/g,'-')+(n?'-'+n:'')+'.'+ext,{type:f.type}))});
  inp.files=dt.files;inp.dispatchEvent(new Event('change',{bubbles:true}));
  if((inp.getAttribute('onchange')||'').includes('listarArquivos'))return;   // a lista de anexos já mostra o print colado, com × para tirar
  let av=alvo.querySelector('.colado-aviso');if(!av){av=document.createElement('div');av.className='colado-aviso';inp.insertAdjacentElement('afterend',av)}
  av.textContent='✓ '+imgs.length+' imagem(ns) colada(s) como anexo · '+inp.files.length+' arquivo(s) no total';
});

// ações em massa (lista de chamados): seleção, janela de ações com busca e campos de cada ação
(function(){
  const bt=document.getElementById('btAcoes');if(!bt)return;
  const marcas=()=>[...document.querySelectorAll('.sel-ch')],todos=document.getElementById('selTodos');
  const contar=()=>{const n=marcas().filter(c=>c.checked).length;bt.disabled=!n;document.getElementById('nSel').textContent=n?'('+n+')':'';
    if(todos){todos.checked=n&&n===marcas().length;todos.indeterminate=n>0&&n<marcas().length}
    marcas().forEach(c=>c.closest('tr').classList.toggle('selecionada',c.checked))};
  document.addEventListener('change',e=>{if(e.target.classList&&e.target.classList.contains('sel-ch'))contar()});
  if(todos)todos.addEventListener('change',()=>{marcas().forEach(c=>c.checked=todos.checked);contar()});
  contar();
})();
function abrirAcoesMassa(){const d=document.getElementById('dlgMassa');if(!d)return;
  const n=[...document.querySelectorAll('.sel-ch')].filter(c=>c.checked).length;document.getElementById('massaQtd').textContent=n+' chamado(s) selecionado(s)';
  mostrarCamposMassa();d.showModal()}
function filtrarAcoes(inp){const t=inp.value.trim().toLowerCase();document.querySelectorAll('.massa-op').forEach(o=>o.hidden=!!t&&!o.dataset.txt.includes(t))}
function mostrarCamposMassa(){
  const a=(document.querySelector('input[name=acao]:checked')||{}).value||'';
  document.querySelectorAll('.massa-op').forEach(o=>o.classList.toggle('on',o.querySelector('input').checked));
  document.querySelectorAll('.massa-campos').forEach(c=>{const vale=c.dataset.acao.split(' ').includes(a);c.hidden=!vale;
    c.querySelectorAll('input,select,textarea').forEach(x=>x.disabled=!vale)});
  document.querySelectorAll('.massa-campos [data-so]').forEach(x=>{const vale=x.dataset.so.split(' ').includes(a);x.hidden=!vale;
    x.querySelectorAll('input,select,textarea').forEach(y=>y.disabled=!vale||x.closest('.massa-campos').hidden)});
  const rot=document.getElementById('massaTextoRot');if(rot)rot.textContent={acompanhamento:'Acompanhamento',tarefa:'Descrição da tarefa',resolver:'Descrição da solução'}[a]||'Texto';
  const ta=document.querySelector('.massa-campos textarea[name=texto]');if(ta)ta.required=['acompanhamento','resolver'].includes(a);
  const ok=document.getElementById('btMassaOk');if(ok){ok.classList.toggle('perigo',a==='lixeira');ok.textContent=a==='lixeira'?'Colocar na lixeira':'Executar'}
  mostrarValorMassa();
}
function mostrarValorMassa(){
  const c=document.querySelector('select[name=campo]');if(!c)return;let ativo=null;
  document.querySelectorAll('select[data-campo]').forEach(s=>{const vale=s.dataset.campo.split(' ').includes(c.value);s.hidden=!vale;if(vale)ativo=s});
  const v=document.getElementById('massaValor');const sinc=()=>{if(v&&ativo)v.value=ativo.value};sinc();
  document.querySelectorAll('select[data-campo]').forEach(s=>s.onchange=sinc);
}
document.getElementById('fMassa')?.addEventListener('submit',e=>{
  const a=(document.querySelector('input[name=acao]:checked')||{}).value;
  if(a==='lixeira'&&!confirm('Colocar os chamados selecionados na lixeira?')){e.preventDefault();return}
  mostrarValorMassa();
});

/* Lista com busca: <select data-busca> vira um campo onde se digita para filtrar (categorias e listas longas).
   O <select> original continua no formulário (escondido) e recebe o valor escolhido. */
(function(){
  const sem=s=>(s||'').normalize('NFD').replace(/[̀-ͯ]/g,'').toLowerCase();
  function montar(sel){
    if(sel.dataset.buscaPronta)return; sel.dataset.buscaPronta='1';
    const caixa=document.createElement('div'); caixa.className='sel-busca';
    const inp=document.createElement('input'); inp.type='text'; inp.autocomplete='off'; inp.className='sel-busca-in';
    inp.placeholder=sel.dataset.busca||'Digite para buscar…'; inp.setAttribute('role','combobox'); inp.setAttribute('aria-expanded','false');
    const lista=document.createElement('div'); lista.className='sel-busca-lista'; lista.setAttribute('role','listbox'); lista.hidden=true;
    sel.hidden=true; sel.parentNode.insertBefore(caixa,sel); caixa.append(inp,lista,sel);
    const itens=[...sel.options].map(o=>({o,grupo:o.parentNode.tagName==='OPTGROUP'?o.parentNode.label:'',txt:o.textContent.trim()}));
    let vis=[],ativo=-1;
    const rotulo=()=>{const i=itens.find(x=>x.o.value===sel.value);return i&&i.o.value!=='0'&&i.o.value!==''?(i.grupo?i.grupo+' › ':'')+i.txt:'';};
    inp.value=rotulo();
    function desenhar(){
      const termos=sem(inp.value===rotulo()?'':inp.value).split(/\s+/).filter(Boolean);
      vis=itens.filter(x=>termos.every(t=>sem(x.grupo+' '+x.txt).includes(t)));
      lista.innerHTML=''; let g=null;
      if(!vis.length){const v=document.createElement('div');v.className='sel-busca-vazio';v.textContent='Nada encontrado';lista.append(v);}
      vis.slice(0,300).forEach((x,i)=>{
        if(x.grupo&&x.grupo!==g){g=x.grupo;const h=document.createElement('div');h.className='sel-busca-grupo';h.textContent=g;lista.append(h);}
        const d=document.createElement('div'); d.className='sel-busca-op'+(x.o.value===sel.value?' sel':''); d.setAttribute('role','option');
        d.textContent=x.txt; d.dataset.i=i; d.onmousedown=e=>{e.preventDefault();escolher(i);}; lista.append(d);
      });
      ativo=-1;
    }
    function abrir(){desenhar();lista.hidden=false;inp.setAttribute('aria-expanded','true');}
    function fechar(){lista.hidden=true;inp.setAttribute('aria-expanded','false');inp.value=rotulo();}
    function escolher(i){const x=vis[i];if(!x)return;sel.value=x.o.value;sel.dispatchEvent(new Event('change',{bubbles:true}));fechar();}
    function marcar(n){const ops=lista.querySelectorAll('.sel-busca-op');if(!ops.length)return;ativo=(n+ops.length)%ops.length;
      ops.forEach(o=>o.classList.remove('ativo'));ops[ativo].classList.add('ativo');ops[ativo].scrollIntoView({block:'nearest'});}
    inp.addEventListener('focus',()=>{if(lista.hidden){inp.select();abrir();}});   // voltar o foco depois da rolagem não redesenha (perderia a posição)
    inp.addEventListener('input',abrir);
    // Clicar ou arrastar a barra de rolagem da lista não pode tirar o foco do campo (fechava a lista e perdia o que foi digitado, 23/11/2026)
    lista.tabIndex=-1; lista.addEventListener('mousedown',e=>{e.preventDefault();if(document.activeElement!==inp)inp.focus({preventScroll:true});});
    inp.addEventListener('blur',()=>setTimeout(()=>{if(caixa.contains(document.activeElement)&&document.activeElement!==inp){inp.focus({preventScroll:true});return;}if(document.activeElement!==inp)fechar();},120));
    inp.addEventListener('keydown',e=>{
      if(e.key==='ArrowDown'){e.preventDefault();lista.hidden?abrir():marcar(ativo+1);}
      else if(e.key==='ArrowUp'){e.preventDefault();marcar(ativo-1);}
      else if(e.key==='Enter'){if(!lista.hidden){e.preventDefault();const op=lista.querySelectorAll('.sel-busca-op')[ativo<0?0:ativo];if(op)escolher(+op.dataset.i);}}
      else if(e.key==='Escape'){fechar();inp.blur();}
    });
  }
  // Barra de rolagem de uma área que contém o campo (janela, painel): clicar nela não tira o foco do campo de busca
  document.addEventListener('mousedown',e=>{const a=document.activeElement,t=e.target;
    if(!a||!a.classList||!a.classList.contains('sel-busca-in')||!(t instanceof Element)||!t.contains(a))return;
    if(e.offsetX>=t.clientWidth||e.offsetY>=t.clientHeight)e.preventDefault();},true);
  const iniciar=()=>document.querySelectorAll('select[data-busca]').forEach(montar);
  document.readyState==='loading'?document.addEventListener('DOMContentLoaded',iniciar):iniciar();
})();

// celular: tabelas viram cartões (CSS em app.css, só abaixo de 640 px); cada célula recebe o nome da coluna
(function(){
  const pular='.matriz-perm,.editor-perg,.sem-cartoes';
  const marcar=()=>document.querySelectorAll('table.tab:not(.tab-cartoes)').forEach(t=>{
    if(t.matches(pular)||t.querySelector('.sel-mini')||!t.tHead||!t.tHead.rows.length)return;
    const rots=[];[...t.tHead.rows[0].cells].forEach(th=>{const r=th.textContent.replace(/[▾▴]/g,'').replace(/\s+/g,' ').trim();for(let i=0;i<(th.colSpan||1);i++)rots.push(r)});
    if(rots.length<3)return;
    t.classList.add('tab-cartoes');
    [...t.tBodies].forEach(b=>[...b.rows].forEach(tr=>{let c=0;[...tr.cells].forEach(td=>{if((td.colSpan||1)===1&&rots[c]&&!td.dataset.rot)td.dataset.rot=rots[c];c+=td.colSpan||1})}));
  });
  document.readyState==='loading'?document.addEventListener('DOMContentLoaded',marcar):marcar();
})();

// Celular (16/10/2026): barra de navegação no rodapé, folha "Mais" (o menu lateral sobe do rodapé),
// tema em segmento sol/lua e data por extenso no título da tela inicial
function definirTema(t){if(document.documentElement.dataset.theme!==t)alternarTema()}
function abrirMais(sim){const b=document.body;if(sim===undefined)sim=!b.classList.contains('menu-aberto');b.classList.toggle('menu-aberto',sim);
  document.querySelectorAll('.bi-mais').forEach(x=>x.setAttribute('aria-expanded',sim?'true':'false'));}
(function(){
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&document.body.classList.contains('menu-aberto'))abrirMais(false)});
  const preencher=()=>{const agora=new Date(),lang=document.documentElement.lang||'pt-BR';
    document.querySelectorAll('.sc-data').forEach(d=>{try{d.textContent=agora.toLocaleDateString(lang,{weekday:'long',day:'numeric',month:'long'})}catch(e){}});
    document.querySelectorAll('.saudacao-celular[data-nome]').forEach(sc=>{const h=agora.getHours(),h1=sc.querySelector('h1');
      const c=h<5?'Boa noite':h<12?'Bom dia':h<18?'Boa tarde':'Boa noite';if(h1&&lang.startsWith('pt'))h1.textContent=c+', '+sc.dataset.nome;});};
  document.readyState==='loading'?document.addEventListener('DOMContentLoaded',preencher):preencher();
})();

/* Chamado: a lateral rola sozinha; o topo dela fica logo abaixo das barras fixas da página. */
(()=>{const g=document.querySelector('.chamado-grade');if(!g)return;
  const ajustar=()=>{let b=0;document.querySelectorAll('.topbar,.barra-mobile,.app.menu-h .lateral').forEach(e=>{const r=e.getBoundingClientRect();
    if(getComputedStyle(e).position==='sticky'&&r.top<=1&&r.height)b=Math.max(b,r.bottom);});g.style.setProperty('--fixo-topo',(b+16)+'px');};
  ajustar();addEventListener('resize',ajustar);})();

/* Listas e Kanban: parar o mouse sobre o assunto mostra o texto da solicitação num balão (carregado só quando pedido, 23/11/2026). */
(()=>{const sel='table.glpi a.abre.assunto, .kanban a.cartao.tk';if(!document.querySelector(sel)||!matchMedia('(hover:hover)').matches)return;
  const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  const cache=new Map();let bal=null,timer=0,alvo=null;
  const fechar=()=>{clearTimeout(timer);alvo=null;if(bal){bal.remove();bal=null;}};
  const posicionar=(el)=>{const r=el.getBoundingClientRect(),b=bal.getBoundingClientRect();
    let x=Math.min(Math.max(8,r.left),innerWidth-b.width-8),y=r.bottom+8;
    if(y+b.height>innerHeight-8)y=Math.max(8,r.top-b.height-8);bal.style.left=x+'px';bal.style.top=y+'px';};
  const mostrar=(el,d)=>{if(alvo!==el)return;if(bal)bal.remove();bal=document.createElement('div');bal.className='previa-ch';bal.setAttribute('role','tooltip');
    bal.innerHTML='<div class="previa-topo"><b>#'+d.id+'</b> · '+esc(d.solicitante||'')+(d.aberto_em?' · '+esc(d.aberto_em):'')+'</div>'
      +(d.texto?'<div class="previa-texto">'+esc(d.texto)+'</div>':'<div class="previa-texto vazio">Sem descrição.</div>')
      +(d.anexos?'<div class="previa-rodape">'+d.anexos+(d.anexos>1?' anexos':' anexo')+'</div>':'');
    document.body.appendChild(bal);posicionar(el);};
  document.addEventListener('mouseover',e=>{const el=e.target.closest(sel);if(!el||el===alvo)return;
    fechar();const m=(el.getAttribute('href')||'').match(/\/chamados\/(\d+)/);if(!m)return;alvo=el;const id=m[1];
    timer=setTimeout(()=>{if(cache.has(id))return mostrar(el,cache.get(id));
      fetch('/chamados/'+id+'/previa',{credentials:'same-origin'}).then(r=>r.ok?r.json():null).then(d=>{if(d){cache.set(id,d);mostrar(el,d);}}).catch(()=>{});},350);});
  document.addEventListener('mouseout',e=>{const el=e.target.closest(sel);if(el&&el===alvo&&!el.contains(e.relatedTarget))fechar();});
  addEventListener('scroll',fechar,true);addEventListener('keydown',e=>{if(e.key==='Escape')fechar();});})();

// Chamados e Fila: atualizam sozinhos a cada minuto, mas só com a pessoa parada
// (sem digitar, sem chamados marcados, sem janela/menu aberto, sem texto selecionado, aba visível)
(function(){
  const m=document.querySelector('[data-auto-atualizar]');if(!m)return;
  const seg=(+m.dataset.autoAtualizar||60)*1000;let mexeu=0,sujo=false,devido=Date.now()+seg;
  ['pointerdown','keydown','wheel','touchstart'].forEach(ev=>addEventListener(ev,()=>{mexeu=Date.now()},{passive:true,capture:true}));
  document.addEventListener('input',e=>{if(e.target.closest('form'))sujo=true},true);
  const parado=()=>{
    if(document.visibilityState!=='visible'||sujo)return false;
    if(Date.now()-mexeu<10000)return false;
    if(document.querySelector('dialog[open],details[open],.sel-ch:checked,#paleta:not([hidden]),a[href^="/chamados/"]:hover'))return false;
    const a=document.activeElement;if(a&&(a.matches('input,textarea,select')||a.isContentEditable))return false;
    const s=getSelection&&getSelection();if(s&&String(s).trim())return false;
    return true};
  setInterval(()=>{if(Date.now()>=devido&&parado())location.reload()},5000);
})();
