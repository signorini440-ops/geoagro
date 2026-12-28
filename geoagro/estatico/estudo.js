// Marcar pontos: mostra um ponto por vez e grava a resposta. O servidor não manda a resposta dos mapas.
const PX = 0.00026949458523585647;   // lado do quadrado de 30 m (graus)
const TECLAS = {'1': 'mata', '2': 'recuperacao', '3': 'plantacao', '4': 'nao_mata', '5': 'incerto'};
let atual = null, quadro = null, ocupado = true, longe = false;

function mostrar(){
  if (atual) centrar([atual.lat, atual.lon], longe ? 16 : 18);
  $('volta').setAttribute('aria-pressed', longe);
}
function travar(sim){
  ocupado = sim;
  document.querySelectorAll('[data-r]').forEach(b => b.disabled = sim || !atual);
}
async function chamar(url, dados){
  const r = await fetch(url, dados === undefined ? {} : {method: 'POST', body: new URLSearchParams(dados)});
  if (!r.ok) throw new Error('recusado');
  return r.json();
}
async function carregar(){
  const d = await chamar('/estudo/proximo');
  $('prog').textContent = `${d.feitos} de ${d.total} pontos marcados`;
  $('barra').style.width = (100 * d.feitos / Math.max(d.total, 1)) + '%';
  if (quadro) quadro.remove();
  atual = d.ponto; longe = false; $('nota').value = '';
  $('desfazer').disabled = !d.feitos;
  if (!atual) {
    $('recado').innerHTML = d.total ? '<b>Pronto! Todos os pontos foram marcados.</b> <a href="/estudo/resultado">Ver as notas</a>'
                                    : 'Ainda não há pontos sorteados neste computador.';
    return;
  }
  $('recado').innerHTML = RECADO;
  const h = PX / 2;
  quadro = L.rectangle([[atual.lat - h, atual.lon - h], [atual.lat + h, atual.lon + h]],
                       {color: '#FFD54A', weight: 3, fill: false, interactive: false}).addTo(mapa);
  mostrar();
}
// Um pedido por vez: enquanto o próximo ponto não chega, clique ou tecla repetida não vale.
async function fazer(url, dados){
  if (ocupado) return;
  travar(true);
  try {
    if (url) await chamar(url, dados);
    await carregar();
  } catch {
    $('recado').innerHTML = '<span class="erro">O programa não respondeu e a resposta pode não ter sido salva. Veja se a janela da Ficha Rural continua aberta e recarregue a página.</span>';
  }
  travar(false);
}
const RECADO = $('recado').innerHTML;
const responder = r => atual && fazer('/estudo/rotular', {posicao: atual.posicao, rotulo: r, nota: $('nota').value});
const desfazer = () => fazer('/estudo/desfazer', {});
const emVolta = () => { longe = !longe; mostrar(); };

document.querySelectorAll('[data-r]').forEach(b => b.onclick = () => { b.blur(); responder(b.dataset.r); });
$('desfazer').onclick = desfazer;
$('volta').onclick = emVolta;
document.addEventListener('keydown', e => {
  if (e.target.matches('input') || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;   // digitando ou atalho do navegador
  const k = e.key.toLowerCase();
  if (TECLAS[k]) responder(TECLAS[k]);
  else if (k === 'z') desfazer();
  else if (k === 'v') emVolta();
});
if (matchMedia('(max-width:720px)').matches) $('regra').open = false;
mapa.on('resize', mostrar);
$('regra').addEventListener('toggle', mostrar);
$('recolher').addEventListener('click', mostrar);
ocupado = false; fazer();
