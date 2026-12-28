// Mapa ao fundo, busca e painel. Cada página diz no <body> o que precisa: data-area, data-car, data-atualizar.
const $ = id => document.getElementById(id);
const corpo = document.body, painel = $('painel'), conteudo = $('conteudo');
const marcando = corpo.dataset.area === 'marcar';

function esc(t){return String(t ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function num(v){return Number(v).toLocaleString('pt-BR', {maximumFractionDigits: 2});}
function semAcento(t){return t.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();}

// ---------------------------------------------------------------- o que fica guardado ao trocar de área
let vista = {};
try { vista = JSON.parse(sessionStorage.getItem('geoagro.vista')) || {}; } catch { vista = {}; }
function guardar(mais){
  Object.assign(vista, mais);
  try { sessionStorage.setItem('geoagro.vista', JSON.stringify(vista)); } catch { /* sem espaço: segue sem guardar */ }
}

// ---------------------------------------------------------------- mapa
const mapa = L.map('mapa', {zoomControl: false}).setView(vista.lat ? [vista.lat, vista.lng] : [-22.12, -51.39], vista.z || 9);
L.control.zoom({position: 'topright', zoomInTitle: 'Aproximar', zoomOutTitle: 'Afastar'}).addTo(mapa);
// A Esri não tem foto de perto em todo lugar. Com blankTile=false ela recusa o quadro que falta (em vez de mandar
// um cinza escrito "Map data not yet available") e aqui ele é trocado pelo pedaço ampliado do nível anterior.
const Satelite = L.TileLayer.extend({
  createTile(c, pronto){
    const quadro = document.createElement('div'), img = document.createElement('img'), lado = this.getTileSize().x;
    const zReal = this._getZoomForUrl();
    let sobe = 0;
    quadro.style.overflow = 'hidden';
    img.alt = '';
    const pedir = () => {
      const f = 2 ** sobe, t = lado * f;
      img.style.cssText = `position:absolute;max-width:none;width:${t}px;height:${t}px;left:${-(((c.x % f) + f) % f) * lado}px;top:${-(c.y % f) * lado}px`;
      img.src = L.Util.template(this._url, {z: zReal - sobe, x: Math.floor(c.x / f), y: Math.floor(c.y / f)});
    };
    img.onload = () => pronto(null, quadro);
    img.onerror = () => { if (sobe < 4 && zReal - sobe > 1) { sobe++; pedir(); } else pronto(new Error('sem foto'), quadro); };
    pedir();
    quadro.appendChild(img);
    return quadro;
  },
  _abortLoading(){},          // o original espera que o quadro seja a própria <img>
});
const fundos = {
  satelite: new Satelite('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}?blankTile=false',
    {maxZoom: 20, maxNativeZoom: marcando ? 18 : 19, attribution: 'Imagem: Esri, Maxar, Earthstar Geographics'}),
  ruas: L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    {maxZoom: 20, maxNativeZoom: 19, attribution: '&copy; OpenStreetMap'}),
};
const limites = L.geoJSON(null, {style: {color: '#fff', opacity: .75, weight: 1.2, fillOpacity: 0}, interactive: false});
const escolhido = L.geoJSON(null, {interactive: false, style: {color: '#FFD54A', weight: 3.5, fillColor: '#FFD54A', fillOpacity: .08}});

function usarFundo(k){
  Object.entries(fundos).forEach(([n, c]) => n === k ? c.addTo(mapa) : c.remove());
}
usarFundo(!marcando && vista.fundo === 'ruas' ? 'ruas' : 'satelite');

// Espaço do mapa coberto pelo painel e pelas barras: [esquerda, cima, direita, baixo]
function folga(){
  const m = $('mapa').getBoundingClientRect(), f = [16, corpo.classList.contains('sem-busca') ? 16 : 80, 16, 16];
  const p = painel.getBoundingClientRect(), r = $('respostas')?.getBoundingClientRect();
  if (p.width < m.width * .7) f[0] = p.right - m.left + 16;
  else if (p.top - m.top < 10) f[1] = p.bottom - m.top + 16;
  else f[3] = m.bottom - p.top + 16;
  if (r) f[3] = Math.max(f[3], m.bottom - r.top + 16);
  if (m.width - f[0] - f[2] < 160) f[0] = f[2] = 16;        // painel cobre quase tudo: centraliza na tela
  if (m.height - f[1] - f[3] < 100) f[1] = f[3] = 16;
  return f;
}
function centrar(ll, z){
  const [e, c, d, b] = folga();
  const p = mapa.project(ll, z).subtract([(e - d) / 2, (c - b) / 2]);
  mapa.setView(mapa.unproject(p, z), z, {animate: false});
}
function enquadrar(limite){
  const [e, c, d, b] = folga();
  mapa.fitBounds(limite, {paddingTopLeft: [e, c], paddingBottomRight: [d, b], maxZoom: 17, animate: false});
}
function desenhar(imovel, mover){
  escolhido.clearLayers(); escolhido.addData(imovel.geometria);
  if (mover) enquadrar(escolhido.getBounds());
}

let pedidoLimites = 0;
async function carregarLimites(){
  const n = ++pedidoLimites;
  if (vista.limites === false || mapa.getZoom() < 13) { limites.clearLayers(); return; }
  const b = mapa.getBounds();
  try {
    const r = await fetch(`/mapa/limites?bbox=${b.getWest()},${b.getSouth()},${b.getEast()},${b.getNorth()}`);
    const g = r.ok ? await r.json() : null;
    if (n !== pedidoLimites || !g) return;
    limites.clearLayers(); limites.addData(g);
  } catch { /* programa desligado: fica como está */ }
}

// ---------------------------------------------------------------- painel do imóvel
let vez = 0;               // cada troca de conteúdo do painel cancela as respostas atrasadas

function mostrarPainel(h){
  vez++; delete corpo.dataset.atualizar;
  conteudo.innerHTML = h; painel.classList.remove('largo'); painel.scrollTop = 0; abrirPainel(true);
  document.querySelectorAll('.area').forEach(a =>
    a.dataset.area === 'imovel' ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  corpo.dataset.area = 'imovel';
}
function endereco(url){ if (location.pathname + location.search !== url) history.pushState(null, '', url); }
function recado(t, classe = 'erro'){ mostrarPainel(`<h1>Achar um imóvel</h1><p class="${classe}">${esc(t)}</p><p><a href="/">Começar de novo</a></p>`); }

function painelImoveis(lista){
  const varios = lista.length > 1;
  let h = varios ? `<h1>${lista.length} imóveis passam por este ponto</h1><p class="fraco">Os cadastros se sobrepõem. O primeiro é o menor.</p>` : '';
  lista.forEach((i, k) => {
    const t = varios ? 'h2' : 'h1';
    h += `<div class="item"><${t}>Imóvel em ${esc(i.municipio)}</${t}><div class="cod">${esc(i.car)}</div>
      <div class="dado"><span>Área</span><span>${num(i.area_ha)} ha</span></div>
      <div class="dado"><span>Situação no CAR</span><span>${esc(i.situacao)}</span></div>
      <div class="acoes"><a class="botao principal" href="/ficha?car=${encodeURIComponent(i.car)}">Gerar a ficha e o PRADA</a>
      <form method="post" action="/carteira/incluir"><input type="hidden" name="car" value="${esc(i.car)}"><button>Pôr na carteira</button></form></div>
      <div class="links"><button type="button" class="link" data-cod="${esc(i.car)}">Copiar o código</button>
      ${varios ? `<button type="button" class="link" data-ver="${k}">Ver no mapa</button>` : ''}<a href="/">Outro imóvel</a></div></div>`;
  });
  mostrarPainel(h);
  conteudo.querySelectorAll('[data-cod]').forEach(b => b.onclick = async () => {
    try { await navigator.clipboard.writeText(b.dataset.cod); b.textContent = 'Copiado'; }
    catch { b.textContent = 'Não deu para copiar. Selecione o código acima.'; }
  });
  conteudo.querySelectorAll('[data-ver]').forEach(b => b.onclick = () => {
    const i = lista[+b.dataset.ver]; desenhar(i, true); guardar({car: i.car}); endereco(`/?car=${i.car}`);
  });
}

async function pedir(url){
  const r = await fetch(url), d = await r.json();
  if (!r.ok) throw new Error(d.erro || 'Não deu certo.');
  return d.imoveis;
}
const DESLIGADO = 'O programa não respondeu. Veja se a janela da Ficha Rural continua aberta.';
function motivo(e){ return e instanceof TypeError ? DESLIGADO : e.message; }

function mexido(){      // há texto digitado e ainda não enviado no painel?
  return [...conteudo.querySelectorAll('input[type=text],textarea')].some(i => i.value !== i.defaultValue);
}

let marca = null;
async function abrirPonto(ll){
  if (marca) marca.remove();
  marca = L.circleMarker(ll, {radius: 5, color: '#FFD54A', interactive: false}).addTo(mapa);
  mostrarPainel('<h1>Achar um imóvel</h1><p>Procurando o imóvel neste ponto...</p>');
  const n = vez;
  try {
    const l = await pedir(`/mapa/ponto?lon=${ll.lng}&lat=${ll.lat}`);
    if (n !== vez) return;
    escolhido.clearLayers();
    if (!l.length) {
      guardar({car: ''}); endereco('/');
      recado('Nenhum imóvel do CAR neste ponto. Pode ser área sem cadastro, estrada, cidade ou fora da região guardada (Oeste Paulista).', '');
      return;
    }
    desenhar(l[0]); guardar({car: l[0].car}); endereco(`/?car=${l[0].car}`); painelImoveis(l);
  } catch (e) { if (n === vez) recado(motivo(e)); }
}
if (!marcando) mapa.on('click', e => {
  if (mexido() && !confirm('O que você digitou no painel ainda não foi salvo. Abrir o imóvel mesmo assim?')) return;
  abrirPonto(e.latlng.wrap());
});

// Imóvel pelo código. `painelTambem`: troca o painel pelos dados dele; senão, só desenha no mapa.
async function abrirCodigo(car, painelTambem, mover){
  const n = painelTambem ? (mostrarPainel('<h1>Achar um imóvel</h1><p>Procurando o imóvel...</p>'), vez) : vez;
  try {
    const l = await pedir(`/mapa/imovel?car=${encodeURIComponent(car)}`);
    if (painelTambem && n !== vez) return;
    if (l.length) {
      if (painelTambem) painelImoveis(l);
      desenhar(l[0], mover); guardar({car});
    } else if (painelTambem) {
      escolhido.clearLayers();
      const id = car.split('-').slice(2).join('');
      if (id.length < 32) {   // o código do SICAR termina com 32 letras e números
        mostrarPainel(`<h1>Código incompleto?</h1><div class="cod">${esc(car)}</div>
          <p>O código do CAR termina com 32 letras e números, e este tem ${id.length}. Confira se copiou o código inteiro.</p>
          <a href="/">Começar de novo</a>`);
        return;
      }
      mostrarPainel(`<h1>Imóvel fora da cópia guardada</h1><div class="cod">${esc(car)}</div>
        <p>Este código não está na cópia do Oeste Paulista. A ficha ainda pode ser feita direto no servidor do CAR.</p>
        <div class="acoes"><a class="botao principal" href="/ficha?car=${encodeURIComponent(car)}">Gerar a ficha e o PRADA</a></div>
        <a href="/">Outro imóvel</a>`);
    }
  } catch (e) { if (painelTambem && n === vez) recado(motivo(e)); }
}

// ---------------------------------------------------------------- busca
let municipios = [];
function irMunicipio(m){ centrar([m.lat, m.lon], 13); }
function lerCoordenada(t){
  if (/[a-z]{2}/i.test(t)) return null;
  // decimal com ponto (-22.12, -51.38) ou com vírgula (-22,12 -51,38)
  const n = t.match(/\d\.\d/.test(t) ? /-?\d+(?:\.\d+)?/g : /-?\d+(?:,\d+)?/g);
  if (!n || n.length !== 2) return null;
  let [a, b] = n.map(x => Number(x.replace(',', '.')));
  if (Math.abs(a) > 34) [a, b] = [b, a];                   // longitude veio primeiro
  return Math.abs(a) <= 34 && b >= -75 && b <= -30 ? L.latLng(a, b) : null;
}
function buscar(t){
  t = t.trim();
  if (!t) return;
  const cod = t.replace(/[\s.]/g, '').toUpperCase();
  if (/^[A-Z]{2}-\d{7}-[0-9A-Z]{4,40}$/.test(cod)) { endereco(`/?car=${cod}`); abrirCodigo(cod, true, true); return; }
  const ll = lerCoordenada(t);
  if (ll) { centrar(ll, 16); abrirPonto(ll); return; }
  const s = semAcento(t), m = municipios.find(x => semAcento(x.nome) === s) || municipios.find(x => semAcento(x.nome).startsWith(s));
  if (m) { irMunicipio(m); return; }
  recado(`Não achei "${t}". Use o código do CAR inteiro, o nome de um município do Oeste Paulista ou uma coordenada como -22.12, -51.38.`);
}
$('busca')?.addEventListener('submit', e => { e.preventDefault(); buscar($('campo-busca').value); });

function preencherMunicipios(){
  const s = $('mun');
  if (s && s.options.length < 2) municipios.forEach((m, i) => s.add(new Option(`${m.nome} (${m.n} imóveis)`, i)));
}
if (!marcando) fetch('/mapa/municipios').then(r => r.json()).then(l => {
  municipios = l; preencherMunicipios();
  l.forEach(m => { const o = document.createElement('option'); o.value = m.nome; $('municipios')?.appendChild(o); });
}).catch(() => {});

conteudo.addEventListener('change', e => {
  if (e.target.id === 'mun' && e.target.value !== '') irMunicipio(municipios[+e.target.value]);
  if (e.target.name === 'fundo') { usarFundo(e.target.value); guardar({fundo: e.target.value}); }
  if (e.target.id === 'limites') { guardar({limites: e.target.checked}); carregarLimites(); }
});
conteudo.addEventListener('click', e => {
  if (e.target.id !== 'gps') return;
  if (!navigator.geolocation) { recado('Este aparelho não informa a localização.'); return; }
  const n = vez; e.target.textContent = 'Pegando a sua localização...';
  navigator.geolocation.getCurrentPosition(p => {
    if (n !== vez) return;
    const ll = L.latLng(p.coords.latitude, p.coords.longitude); centrar(ll, 16); abrirPonto(ll);
  }, () => { if (n === vez) recado('Não deu para pegar a localização. Confira se o navegador tem permissão.'); }, {timeout: 20000});
});

// ---------------------------------------------------------------- recolher o painel
function abrirPainel(sim){
  painel.classList.toggle('fechado', !sim);
  $('recolher').textContent = sim ? 'Recolher' : 'Abrir';
  $('recolher').setAttribute('aria-expanded', sim);
}
$('recolher').onclick = () => abrirPainel(painel.classList.contains('fechado'));

// ---------------------------------------------------------------- página que se atualiza sozinha
async function atualizar(){
  const n = vez, url = corpo.dataset.endereco || location.href;
  let falhas = 0;
  while (corpo.dataset.atualizar && n === vez) {
    await new Promise(r => setTimeout(r, 3000));
    if (n !== vez) return;
    if (mexido() || conteudo.contains(document.activeElement) && document.activeElement.matches('input,textarea,select')) continue;
    try {
      const d = new DOMParser().parseFromString(await (await fetch(url)).text(), 'text/html');
      if (n !== vez) return;
      if (!d.getElementById('conteudo')) continue;
      falhas = 0;
      const alto = painel.scrollTop;
      conteudo.innerHTML = d.getElementById('conteudo').innerHTML; painel.scrollTop = alto;
      if (!d.body.dataset.atualizar) delete corpo.dataset.atualizar;
    } catch {
      if (++falhas === 2) conteudo.insertAdjacentHTML('beforeend', `<p class="erro">${DESLIGADO}</p>`);
    }
  }
}

// ---------------------------------------------------------------- início
if (corpo.dataset.endereco) history.replaceState(null, '', corpo.dataset.endereco);   // recarregar não reenvia o formulário
addEventListener('popstate', () => location.reload());
if (!marcando) {
  limites.addTo(mapa); escolhido.addTo(mapa);
  mapa.on('moveend', () => {
    const c = mapa.getCenter(); guardar({lat: c.lat, lng: c.lng, z: mapa.getZoom()}); carregarLimites();
  });
  const inicio = location.pathname === '/' || location.pathname === '/mapa';
  const pedido = corpo.dataset.car || (inicio ? new URLSearchParams(location.search).get('car') : '');
  if (pedido) abrirCodigo(pedido, inicio, pedido !== vista.car || !vista.lat);
  else if (inicio) guardar({car: ''});
  else if (vista.car) abrirCodigo(vista.car, false, false);
  if (conteudo.querySelector('[name=fundo]')) {
    conteudo.querySelector(`[name=fundo][value=${vista.fundo === 'ruas' ? 'ruas' : 'satelite'}]`).checked = true;
    $('limites').checked = vista.limites !== false;
  }
  carregarLimites();
}
if (vista.car && corpo.dataset.area !== 'imovel') document.querySelector('[data-area=imovel].area').href = `/?car=${vista.car}`;
if (corpo.dataset.atualizar) atualizar();

// ---------------------------------------------------------------- mapas de mata por cima da imagem
// Ficam ligados ao trocar de área, menos na área Marcar: lá a pessoa não pode ver o que os mapas dizem.
const camadas = {};
let comparando = null;
function opaco(){ return (vista.opaco ?? 80) / 100; }
const FONTES = {mapbiomas_2025: 'MapBiomas', worldcover_2021: '&copy; ESA WorldCover', io_lulc_2024: 'Esri e Impact Observatory',
  hansen_2024: 'Hansen/UMD/Google/USGS/NASA', altura_meta: 'Meta e WRI',
  inventario_sp_2020: 'Inventário Florestal SP 2020 (SEMIL/IPA)',
  geoagro_s2_2025: 'Contém dados Copernicus Sentinel-2 2025', duvida_s2_2025: 'Contém dados Copernicus Sentinel-2 2025'};
function camada(url, fonte){
  return L.tileLayer(url, {maxZoom: 20, maxNativeZoom: 16, minZoom: 8, opacity: opaco(), zIndex: 5, attribution: fonte});
}
function ligarBase(k, sim){
  if (sim && !camadas[k]) camadas[k] = camada(`/camada/${k}/{z}/{x}/{y}.png`, FONTES[k]).addTo(mapa);
  if (!sim && camadas[k]) { camadas[k].remove(); delete camadas[k]; }
}
function comparar(par){
  if (comparando) { comparando.remove(); comparando = null; }
  if (par) comparando = camada(`/camada/${par[0]}/{z}/{x}/{y}.png?contra=${par[1]}`, `${FONTES[par[0]]}, ${FONTES[par[1]]}`).addTo(mapa);
}
function avisoZoom(){ const a = $('aproxime'); if (a) a.hidden = mapa.getZoom() >= 8; }
function legenda(par){
  const l = $('cmp-legenda'); if (!l) return;
  l.hidden = !par; if (!par) return;
  const nome = k => conteudo.querySelector(`[data-base=${k}]`)?.parentElement.textContent.trim() || k;
  const cor = k => conteudo.querySelector(`[data-base=${k}]`)?.nextElementSibling.style.background;
  l.innerHTML = `<p><span class="cor" style="background:#3DDC84"></span> Os dois dizem mata</p>
    <p><span class="cor" style="background:${cor(par[0])}"></span> Só ${esc(nome(par[0]))} diz mata</p>
    <p><span class="cor" style="background:${cor(par[1])}"></span> Só ${esc(nome(par[1]))} diz mata</p>
    <p class="fraco">Sem cor: nenhum dos dois diz mata.</p>`;
}
if (!marcando) {
  (vista.bases || []).forEach(k => ligarBase(k, true));
  if (vista.comparar) comparar(vista.comparar);
  mapa.on('zoomend', avisoZoom); avisoZoom();
  const cmp = () => [$('cmp-a').value, $('cmp-b').value];
  conteudo.querySelectorAll('[data-base]').forEach(c => { c.checked = !!camadas[c.dataset.base]; });
  if ($('opaco')) $('opaco').value = vista.opaco ?? 80;
  if ($('cmp-ligar')) {
    if (vista.comparar) { $('cmp-a').value = vista.comparar[0]; $('cmp-b').value = vista.comparar[1]; }
    const mostrar = par => { $('cmp-parar').hidden = !par; legenda(par); };
    mostrar(vista.comparar);
    $('cmp-ligar').onclick = () => {
      const par = cmp();
      if (par[0] === par[1]) { $('cmp-legenda').hidden = false; $('cmp-legenda').innerHTML = '<p class="erro">Escolha dois mapas diferentes.</p>'; return; }
      comparar(par); guardar({comparar: par}); mostrar(par);
    };
    $('cmp-parar').onclick = () => { comparar(null); guardar({comparar: null}); mostrar(null); };
  }
  conteudo.addEventListener('change', e => {
    if (e.target.dataset.base) {
      ligarBase(e.target.dataset.base, e.target.checked);
      guardar({bases: Object.keys(camadas)});
    }
  });
  conteudo.addEventListener('input', e => {
    if (e.target.id !== 'opaco') return;
    guardar({opaco: +e.target.value});
    Object.values(camadas).concat(comparando || []).forEach(c => c.setOpacity(opaco()));
  });
}
