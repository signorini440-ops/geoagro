"""Moldura das páginas no visual "Mapa aberto": mapa ao fundo, cinco áreas ao lado e um painel por cima.

Cada página continua sendo montada no servidor e tem o seu endereço. O navegador (estatico/app.js) cuida do
mapa e guarda o lugar em que a pessoa estava ao trocar de área.
"""
from __future__ import annotations

import html
import os

ESTATICO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "estatico")

_ICONES = {
    "imovel": "M4 5l6-2 4 2 6-2v16l-6 2-4-2-6 2zM10 3v16M14 5v16",
    "mapas": "M12 3l9 5-9 5-9-5zM3 12.5l9 5 9-5M3 17l9 5 9-5",
    "marcar": "M12 2v5M12 17v5M2 12h5M17 12h5M12 9a3 3 0 100 6 3 3 0 000-6z",
    "notas": "M4 20V10M10 20V4M16 20v-7M21 20H2",
    "perguntas": "M4 6c0-4 16-4 16 0v12c0 4-16 4-16 0zM4 6c0 4 16 4 16 0M4 12c0 4 16 4 16 0",
    "busca": "M11 4a7 7 0 100 14 7 7 0 000-14zM16 16l5 5",
}
# (chave, nome, endereço, pronta?)
AREAS = [("imovel", "Imóvel", "/", True), ("mapas", "Mapas", "/mapas", True), ("marcar", "Marcar", "/estudo", True),
         ("notas", "Notas", "/estudo/resultado", True), ("perguntas", "Perguntas", "/perguntas", True)]


def icone(nome: str) -> str:
    return ('<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="{_ICONES[nome]}"/></svg>')


def _versao(nome: str) -> str:
    """Endereço do arquivo com a data dele, para o navegador não usar uma cópia velha depois de atualizar."""
    return f"/estatico/{nome}?v={int(os.path.getmtime(os.path.join(ESTATICO, nome)))}"


def _busca(valor: str) -> str:
    return (f'<form class="busca" id="busca" method="get" action="/ficha">{icone("busca")}'
            '<input type="text" name="car" id="campo-busca" list="municipios" autocomplete="off" '
            f'aria-label="Código do CAR, município ou coordenada" value="{html.escape(valor)}" '
            'placeholder="Código do CAR, município ou coordenada"><datalist id="municipios"></datalist>'
            '<button type="submit">Buscar</button></form>')


def montar(corpo: str, area: str = "imovel", titulo: str = "", largo: bool = False, atualizar: bool = False,
           endereco: str = "", car: str = "", busca: str | None = "", extra: str = "", scripts=()) -> bytes:
    """Página inteira. `busca=None` tira o campo de busca; `endereco` é onde a página mora (para se atualizar e
    para não repetir um envio de formulário ao recarregar)."""
    nav = "".join(
        f'<a class="area" href="{url}" data-area="{k}"{" aria-current=page" if k == area else ""}>{icone(k)}{nome}'
        f'{"" if pronta else "<small>em breve</small>"}</a>' for k, nome, url, pronta in AREAS)
    dados = "".join(f' data-{k}="{html.escape(v)}"' for k, v in
                    (("area", area), ("endereco", endereco), ("car", car), ("atualizar", "1" if atualizar else "")) if v)
    classes = " ".join(c for c in (area, "sem-busca" if busca is None else "") if c)
    js = "".join(f'<script src="{_versao(s)}"></script>' for s in ("leaflet.js", "app.js", *scripts))
    sem_js = '<noscript><meta http-equiv="refresh" content="5"></noscript>' if atualizar else ""
    return (
        '<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">{sem_js}'
        f'<title>{html.escape(titulo + " – " if titulo else "")}Ficha Rural</title>'
        f'<link rel="stylesheet" href="{_versao("leaflet.css")}"><link rel="stylesheet" href="{_versao("app.css")}"></head>'
        f'<body class="{classes}"{dados}><div class="raiz">'
        f'<nav class="trilho" aria-label="Áreas"><a class="marca" href="/">Ficha Rural</a>{nav}</nav>'
        f'<main><div id="mapa"></div>{"" if busca is None else _busca(busca)}'
        f'<section class="painel{" largo" if largo else ""}" id="painel">'
        '<button type="button" class="recolher pequeno" id="recolher" aria-expanded="true" aria-controls="conteudo">Recolher</button>'
        f'<div id="conteudo">{corpo}</div></section>{extra}</main></div>{js}</body></html>').encode("utf-8")


# ------------------------------------------------------------------ área Mapas

# (chave, nome, fonte, ano, detalhe, para que serve, limite)
_NO_MAPA = [
    ("satelite", "Imagem de satélite", "Esri", "data varia por lugar", "menos de 1 m a poucos metros",
     "Ver de perto o que existe no terreno.", "A foto pode ter alguns anos."),
    ("ruas", "Mapa de ruas", "OpenStreetMap", "atualizado por voluntários", "ruas e estradas",
     "Achar estradas, cidades e nomes de lugares.", "Estradas de terra podem faltar."),
]
_LIMITES = ("limites", "Limites dos imóveis", "CAR (SICAR)", "cópia guardada neste computador", "divisa declarada",
            "Ver a divisa de cada imóvel e clicar para abrir.",
            "É o que o dono declarou, e pode se sobrepor ao vizinho. Aparece só com o mapa bem de perto.")
def _detalhe(fonte, ano, det, serve, limite) -> str:
    return (f'<p class="fraco">Fonte: {fonte}. Ano: {ano}. Detalhe: {det}.</p>'
            f"<p>{serve} <span class=\"fraco\">{limite}</span></p>")


def _base_html(s: dict) -> str:
    from html import escape as e
    b = s["base"]
    marca = (f'<input type="checkbox" data-base="{b.chave}"{"" if s["pronta"] else " disabled"}>'
             f'<span class="cor" style="background:{b.cor}"></span>{e(b.nome)}')
    aviso = "" if s["pronta"] else f'<p><span class="selo">fora do mapa</span> {e(s["motivo"])}</p>'
    return (f'<div class="base"><label>{marca}</label>{aviso}'
            f'<p class="fraco">Fonte: {e(b.fonte)}. Ano: {e(b.ano)}. Detalhe: {e(b.detalhe)}.</p>'
            f"<p>{e(b.serve)}</p><details><summary>Mais sobre este mapa</summary>"
            f"<p><b>Conta como mata:</b> {e(b.regra)}</p><p><b>Limite:</b> {e(b.limite)}</p>"
            f'<p class="fraco">Licença: {e(b.licenca)}. <a href="{e(b.link)}" target="_blank" rel="noopener">Página da base</a></p>'
            "</details></div>")


def mapas_html() -> str:
    from . import bases
    fundo = "".join(f'<div class="base"><label><input type="radio" name="fundo" value="{k}"'
                    f'{" checked" if k == "satelite" else ""}>{nome}</label>{_detalhe(*d)}</div>'
                    for k, nome, *d in _NO_MAPA)
    k, nome, *d = _LIMITES
    lim = f'<div class="base"><label><input type="checkbox" id="{k}" checked>{nome}</label>{_detalhe(*d)}</div>'
    sit = bases.situacao()
    prontas = [s["base"] for s in sit if s["pronta"] and not s["base"].extra.get("so_ver")]
    opcoes = lambda sel: "".join(f'<option value="{b.chave}"{" selected" if b.chave == sel else ""}>{html.escape(b.nome)}</option>'  # noqa: E731
                                 for b in prontas)
    comparar = ("" if len(prontas) < 2 else
                '<h2>Comparar dois mapas</h2><p>Mostra onde os dois concordam e onde só um vê mata.</p>'
                f'<label for="cmp-a">Primeiro mapa</label><select id="cmp-a">{opcoes(prontas[0].chave)}</select>'
                f'<label for="cmp-b">Segundo mapa</label><select id="cmp-b">{opcoes(prontas[1].chave)}</select>'
                '<div class="acoes"><button type="button" class="principal" id="cmp-ligar">Comparar no mapa</button>'
                '<button type="button" id="cmp-parar" hidden>Parar de comparar</button></div>'
                '<div id="cmp-legenda" hidden></div>')
    return (f"<h1>Mapas</h1><p>Escolha o que aparece no mapa.</p>{fundo}{lim}"
            "<h2>Mapas de mata</h2><p>Ligue um ou mais. Cada um pinta na sua cor o que ele chama de mata.</p>"
            '<p id="aproxime" class="fraco" hidden>Aproxime o mapa para ver os mapas de mata.</p>'
            '<label for="opaco">Força da cor</label><input type="range" id="opaco" min="20" max="100" value="80">'
            f"{''.join(_base_html(s) for s in sit)}{comparar}"
            '<p class="fraco">Todos cobrem o Oeste Paulista (a mesma região das cópias do CAR). '
            "Os mapas ficam guardados neste computador.</p>")


# ------------------------------------------------------------------ área Marcar

_CLASSES = [("mata", "É mata", "#1E7A46"), ("recuperacao", "Em recuperação", "#8CC63F"),
            ("plantacao", "Plantação de árvores", "#C77DFF"), ("nao_mata", "Não é mata", "#F2A65A"),
            ("incerto", "Não dá para saber", "#9AA5A8")]

ESTUDO = """<h1>É mata?</h1>
<div id="prog" role="status">Carregando...</div><div class="progresso"><div id="barra" style="width:0"></div></div>
<p id="recado">Olhe só o <b>quadrado amarelo</b> (30 x 30 m) e responda pelo que cobre a maior parte dele.</p>
<details id="regra" open><summary>O que conta como mata?</summary>
<h3>1. É mata</h3><ul>
<li>Mata nativa fechada, de beira de rio ou de morro: copas grandes e de tamanhos diferentes, textura irregular, sombra escura entre as copas</li>
<li>Cerrado e cerradão com árvores formando um conjunto</li>
<li>Mata de brejo e várzea com vegetação natural</li></ul>
<h3>2. Mata em recuperação</h3><ul>
<li>Capoeira: arbustos e árvores baixas, copas pequenas e parecidas, ainda com falhas mostrando o chão ou capim</li>
<li>Faixa nova na beira de rio ou de nascente que está fechando, muitas vezes ao lado de mata mais velha</li>
<li>Pasto abandonado que virou "sujo" denso, com árvores nascendo por toda parte (não só algumas soltas)</li>
<li>Na dúvida entre 1 e 2: se as copas já formam um teto fechado e alto, é 1</li></ul>
<h3>3. Plantação de árvores</h3><ul>
<li>Eucalipto, pinus, seringueira: fileiras retas, copas iguais</li>
<li>Pomar (laranja, manga) e café</li>
<li>Reflorestamento em linhas retas também é plantação, mesmo com espécies nativas</li></ul>
<h3>4. Não é mata</h3><ul>
<li>Pasto, mesmo com árvores soltas</li><li>Cana, soja, milho, solo arado</li>
<li>Estrada, casa, curral, represa, rio aberto</li></ul>
<h3>5. Não dá para saber</h3><ul>
<li>Imagem com nuvem, sombra forte ou borrada</li>
<li>Quadrado dividido meio a meio entre coisas diferentes</li></ul>
<p class="fraco">A imagem é da Esri (foto de satélite recente, a data varia por lugar). Use "Ver em volta" para entender o lugar.</p>
</details>"""


def estudo_html() -> bytes:
    bot = "".join(f'<button type="button" data-r="{k}" disabled><span class="cor" style="background:{cor}"></span>{nome}'
                  f'<span class="tecla">{i}</span></button>' for i, (k, nome, cor) in enumerate(_CLASSES, start=1))
    barra = (f'<div class="respostas" id="respostas"><div class="fila">{bot}</div><div class="fila">'
             '<input type="text" id="nota" aria-label="Observação (opcional)" placeholder="Observação (opcional)" maxlength="200">'
             '<button type="button" id="volta" aria-pressed="false">Ver em volta <span class="tecla">V</span></button>'
             '<button type="button" id="desfazer">Desfazer <span class="tecla">Z</span></button></div></div>')
    return montar(ESTUDO, area="marcar", titulo="Marcar pontos", busca=None, extra=barra, scripts=("estudo.js",))
