"""Perguntas ao banco de dados, em SQL: as prontas e as que a pessoa escreve.

O banco é o do estudo (estudo.sqlite). As cópias do CAR e do PRODES são GeoPackage, que é SQLite por dentro, e entram
juntas com ATTACH, como `car` e `prodes`; o banco regional dos imóveis (regiao.py) entra como `regiao`. Tudo abre só para leitura, só SELECT é aceito e uma consulta longa é parada.
"""
from __future__ import annotations

import os
import re
import sqlite3
import time

from . import estudo, fontes

LIMITE_LINHAS = 500
LIMITE_SEGUNDOS = 8

PRONTAS = [
    ("concordancia", "Os mapas concordam entre si?",
     "Para cada par de mapas, em quantos dos 300 pontos os dois dizem a mesma coisa (mata ou não).",
     """SELECT a.mapa AS mapa_1, b.mapa AS mapa_2,
       COUNT(*) AS pontos,
       SUM(a.mata = b.mata) AS iguais,
       ROUND(100.0 * SUM(a.mata = b.mata) / COUNT(*), 1) AS pct_iguais
FROM mapas a
JOIN mapas b ON b.ponto_id = a.ponto_id AND a.mapa < b.mapa
GROUP BY a.mapa, b.mapa
ORDER BY pct_iguais"""),
    ("mata_por_grupo", "Quanto cada mapa chama de mata em cada grupo?",
     "Percentual de pontos que cada mapa chama de mata, por grupo do sorteio. "
     "O grupo foi feito pelo MapBiomas, por isso ele dá 100% em \"nativa\" e 0% nos outros.",
     """SELECT p.estrato AS grupo, COUNT(DISTINCT p.id) AS pontos,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'mapbiomas_2025' THEN m.mata END), 0) AS mapbiomas,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'worldcover_2021' THEN m.mata END), 0) AS worldcover,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'io_lulc_2024' THEN m.mata END), 0) AS esri,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'hansen_2024' THEN m.mata END), 0) AS hansen,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'altura_meta' THEN m.mata END), 0) AS altura_meta,
       ROUND(100.0 * AVG(CASE WHEN m.mapa = 'inventario_sp_2020' THEN m.mata END), 0) AS inventario_sp
FROM pontos p JOIN mapas m ON m.ponto_id = p.id
GROUP BY p.estrato
ORDER BY pontos DESC"""),
    ("discordia", "Onde o MapBiomas fica sozinho?",
     "Pontos em que o MapBiomas diz que não é mata, mas pelo menos 3 dos outros 5 mapas dizem que é.",
     """SELECT p.id AS ponto, p.estrato AS grupo, p.municipio,
       ROUND(p.lat, 5) AS lat, ROUND(p.lon, 5) AS lon,
       SUM(m.mata) AS outros_que_dizem_mata
FROM pontos p
JOIN mapas mb ON mb.ponto_id = p.id AND mb.mapa = 'mapbiomas_2025' AND mb.mata = 0
JOIN mapas m  ON m.ponto_id = p.id AND m.mapa <> 'mapbiomas_2025'
GROUP BY p.id
HAVING SUM(m.mata) >= 3
ORDER BY outros_que_dizem_mata DESC, p.id"""),
    ("respostas", "O que eu respondi até agora?",
     "Suas respostas por tipo, sem contar a segunda vez dos pontos repetidos.",
     """SELECT r.rotulo AS resposta, COUNT(*) AS pontos
FROM rotulos r JOIN fila f ON f.posicao = r.posicao AND f.repeticao = 0
GROUP BY r.rotulo
ORDER BY pontos DESC"""),
    ("acerto_por_mapa", "Cada mapa acerta as minhas respostas?",
     "Para cada mapa, em quantos dos pontos marcados ele concorda com a marcação "
     "(mata e em recuperação contam como mata). Conta simples, sem peso por área. A nota com peso está na área Notas.",
     """SELECT m.mapa, COUNT(*) AS pontos_marcados,
       SUM(m.mata = (c.pessoa = 'mata')) AS concorda,
       ROUND(100.0 * SUM(m.mata = (c.pessoa = 'mata')) / COUNT(*), 1) AS pct_concorda
FROM v_comparacao c JOIN mapas m ON m.ponto_id = c.id
GROUP BY m.mapa
ORDER BY pct_concorda DESC"""),
    ("repetidos", "Respondi igual nos pontos repetidos?",
     "Pontos que apareceram duas vezes na fila e as duas respostas.",
     """SELECT ponto_id AS ponto, primeira, segunda,
       CASE igual WHEN 1 THEN 'sim' ELSE 'não' END AS igual
FROM v_consistencia
ORDER BY igual, ponto_id"""),
    ("perda_imoveis", "Quais imóveis perderam mais mata desde 2008?",
     "Pelo MapBiomas de 2008 e de 2025, com o desmatamento que o PRODES achou dentro do imóvel e os embargos. "
     "É sinal para conferir, não prova: o mapa erra e parte da perda pode ser legal.",
     """SELECT cod_imovel, municipio, ROUND(area_calculada_ha) AS area_ha,
       ROUND(mata_mapbiomas_2008_ha, 1) AS mata_2008_ha,
       ROUND(mata_mapbiomas_2025_ha, 1) AS mata_2025_ha,
       ROUND(mata_mapbiomas_2008_ha - mata_mapbiomas_2025_ha, 1) AS perda_ha,
       COALESCE(prodes_desde_2008_ha, 0) AS prodes_ha, embargos
FROM regiao.v_imovel
WHERE mata_mapbiomas_2008_ha - mata_mapbiomas_2025_ha > 0
ORDER BY perda_ha DESC
LIMIT 30"""),
    ("perda_municipios", "Em quais municípios a mata mais mudou desde 2008?",
     "Mata do MapBiomas em 2008 e 2025 dentro dos imóveis do CAR, somada na união dos imóveis "
     "(a parte em que dois cadastros se sobrepõem conta uma vez só).",
     """SELECT a.municipio, a.imoveis,
       ROUND(a.mata_ha) AS mata_2008_ha, ROUND(b.mata_ha) AS mata_2025_ha,
       ROUND(b.mata_ha - a.mata_ha) AS mudanca_ha,
       (SELECT ROUND(SUM(p.desmate_ha), 1) FROM regiao.prodes_imovel p
          JOIN regiao.imoveis i ON i.cod_imovel = p.cod_imovel WHERE i.municipio = a.municipio) AS prodes_ha
FROM regiao.municipios a
JOIN regiao.municipios b ON b.municipio = a.municipio AND b.mapa = 'mapbiomas_2025'
WHERE a.mapa = 'mapbiomas_2008'
ORDER BY mudanca_ha"""),
    ("mata_municipios", "Quanta mata cada mapa vê em cada município?",
     "Percentual da área dos imóveis do CAR que cada mapa chama de mata, contando a sobreposição uma vez só. "
     "Nos municípios da borda da região, o percentual vale só para a parte dentro da região.",
     """SELECT municipio, MAX(imoveis) AS imoveis, ROUND(MAX(area_uniao_ha)) AS area_ha,
       MAX(CASE mapa WHEN 'mapbiomas_2025' THEN ROUND(pct, 1) END) AS mapbiomas,
       MAX(CASE mapa WHEN 'worldcover_2021' THEN ROUND(pct, 1) END) AS worldcover,
       MAX(CASE mapa WHEN 'io_lulc_2024' THEN ROUND(pct, 1) END) AS esri,
       MAX(CASE mapa WHEN 'hansen_2024' THEN ROUND(pct, 1) END) AS hansen,
       MAX(CASE mapa WHEN 'altura_meta' THEN ROUND(pct, 1) END) AS altura_meta,
       MAX(CASE mapa WHEN 'inventario_sp_2020' THEN ROUND(pct, 1) END) AS inventario_sp,
       MAX(CASE mapa WHEN 'geoagro_s2_2025' THEN ROUND(pct, 1) END) AS mapa_geoagro
FROM regiao.municipios
GROUP BY municipio
ORDER BY area_ha DESC"""),
    ("sobreposicao", "Quanto os cadastros do CAR se sobrepõem?",
     "Soma das áreas dos imóveis contra a área que eles cobrem de fato. A diferença é sobreposição entre cadastros.",
     """SELECT municipio, imoveis, ROUND(area_soma_ha) AS soma_dos_imoveis_ha,
       ROUND(area_uniao_ha) AS area_coberta_ha,
       ROUND(100.0 * (area_soma_ha - area_uniao_ha) / area_uniao_ha, 1) AS sobreposicao_pct
FROM regiao.municipios
WHERE mapa = 'mapbiomas_2025'
ORDER BY sobreposicao_pct DESC"""),
    ("discordancia_imoveis", "Em quais imóveis os mapas mais discordam?",
     "Imóveis de 50 ha ou mais com a maior distância entre o mapa que vê mais mata e o que vê menos. "
     "Ficam fora os imóveis na borda da região, que os mapas cobrem só em parte.",
     """SELECT m.cod_imovel, i.municipio, ROUND(i.area_calculada_ha) AS area_ha,
       ROUND(MIN(m.pct), 1) AS menor_pct, ROUND(MAX(m.pct), 1) AS maior_pct,
       ROUND(MAX(m.pct) - MIN(m.pct), 1) AS diferenca_pontos,
       GROUP_CONCAT(m.mapa || ' ' || ROUND(m.pct), ', ') AS cada_mapa
FROM regiao.mata_imovel m JOIN regiao.imoveis i ON i.cod_imovel = m.cod_imovel
WHERE m.mapa <> 'mapbiomas_2008' AND i.area_calculada_ha >= 50
GROUP BY m.cod_imovel
HAVING COUNT(*) = (SELECT COUNT(DISTINCT mapa) FROM regiao.mata_imovel WHERE mapa <> 'mapbiomas_2008') AND MIN(m.coberto_pct) >= 95   -- fora: imóveis na borda da região, cobertos só em parte
ORDER BY diferenca_pontos DESC
LIMIT 30"""),
    ("pouca_mata", "Quantos imóveis têm menos de 20% de mata em todos os mapas?",
     "Por município, imóveis em que nenhum dos mapas chega a 20% de mata. A Reserva Legal pede 20%, "
     "mas há regras diferentes para imóveis pequenos e para desmatamento antigo: é sinal para conferir.",
     """WITH maior AS (
  SELECT cod_imovel, MAX(pct) AS maior_pct, COUNT(*) AS mapas, MIN(coberto_pct) AS coberto
  FROM regiao.mata_imovel WHERE mapa <> 'mapbiomas_2008' GROUP BY cod_imovel)
SELECT i.municipio, COUNT(*) AS imoveis,
       SUM(maior.maior_pct < 20) AS abaixo_de_20_em_todos,
       ROUND(100.0 * SUM(maior.maior_pct < 20) / COUNT(*), 1) AS pct_dos_imoveis
FROM regiao.imoveis i JOIN maior ON maior.cod_imovel = i.cod_imovel AND maior.mapas = (SELECT COUNT(DISTINCT mapa) FROM regiao.mata_imovel WHERE mapa <> 'mapbiomas_2008') AND maior.coberto >= 95
GROUP BY i.municipio
ORDER BY abaixo_de_20_em_todos DESC"""),
    ("embargos", "Quais imóveis têm embargo?",
     "Embargos do Ibama e do ICMBio que tocam imóveis do CAR da região. O nome do autuado não entra no banco.",
     """SELECT e.orgao, e.numero, e.data, i.cod_imovel, i.municipio, ROUND(i.area_calculada_ha) AS area_ha,
       ROUND(v.mata_mapbiomas_2025_ha, 1) AS mata_2025_ha, COALESCE(v.prodes_desde_2008_ha, 0) AS prodes_ha
FROM regiao.embargo_imovel ei
JOIN regiao.embargos e ON e.id = ei.embargo_id
JOIN regiao.imoveis i ON i.cod_imovel = ei.cod_imovel
JOIN regiao.v_imovel v ON v.cod_imovel = i.cod_imovel
ORDER BY e.data DESC"""),
    ("car_municipios", "Quantos imóveis do CAR há em cada município?",
     "Na cópia do CAR guardada neste computador (Oeste Paulista).",
     """SELECT municipio, COUNT(*) AS imoveis,
       ROUND(SUM(area)) AS area_total_ha,
       ROUND(AVG(area), 1) AS area_media_ha,
       SUM(m_fiscal > 4) AS acima_de_4_modulos_fiscais
FROM car.car
GROUP BY municipio
ORDER BY imoveis DESC"""),
    ("prodes_anos", "Quanto desmatamento o PRODES achou por ano?",
     "Na cópia do PRODES guardada neste computador (Oeste Paulista), por ano e bioma.",
     """SELECT year AS ano, bioma, COUNT(*) AS poligonos,
       ROUND(SUM(area_km) * 100, 1) AS area_ha
FROM prodes.prodes
WHERE year >= 2008
GROUP BY year, bioma
ORDER BY year DESC, bioma"""),
    ("pontos_imoveis", "Em quais imóveis caíram os pontos?",
     "Os imóveis do CAR com mais pontos sorteados, com área e situação no cadastro.",
     """SELECT p.cod_imovel, p.municipio, COUNT(*) AS pontos,
       ROUND(c.area) AS area_ha, c.status_imovel AS situacao
FROM pontos p JOIN car.car c ON c.cod_imovel = p.cod_imovel
GROUP BY p.cod_imovel
ORDER BY pontos DESC
LIMIT 20"""),
]
POR_CHAVE = {k: (t, d, s) for k, t, d, s in PRONTAS}
GRUPOS = [("Os 300 pontos do estudo", ["concordancia", "mata_por_grupo", "discordia", "respostas", "acerto_por_mapa",
                                       "repetidos", "pontos_imoveis"]),
          ("Os 59 mil imóveis e os municípios", ["perda_imoveis", "perda_municipios", "mata_municipios", "sobreposicao",
                                                 "discordancia_imoveis", "pouca_mata", "embargos"]),
          ("Cópias do CAR e do PRODES", ["car_municipios", "prodes_anos"])]

TABELAS = [
    ("pontos", "os 300 pontos sorteados: id, lon, lat, estrato (grupo), classe_mb, classe_mb_2008, cod_imovel, municipio"),
    ("estratos", "os grupos do sorteio: estrato, descricao, area_ha, pixels"),
    ("fila", "a ordem em que os pontos aparecem: posicao, ponto_id, repeticao (0 ou 1)"),
    ("rotulos", "suas respostas: posicao, rotulo, quando, nota"),
    ("mapas", "o que cada mapa diz em cada ponto: ponto_id, mapa, valor, mata (1 ou 0)"),
    ("v_comparacao", "visão: cada ponto marcado com a resposta da marcação e a do MapBiomas"),
    ("v_consistencia", "visão: pontos repetidos e as duas respostas"),
    ("car.car", "imóveis do CAR da região: cod_imovel, municipio, area, m_fiscal, status_imovel, condicao"),
    ("prodes.prodes", "desmatamento do PRODES na região: year, area_km, bioma, image_date"),
    ("regiao.imoveis", "os 59 mil imóveis: cod_imovel, municipio, area_declarada_ha, area_calculada_ha, modulos_fiscais, situacao"),
    ("regiao.mata_imovel", "mata de cada mapa em cada imóvel: cod_imovel, mapa (inclui mapbiomas_2008), mata_ha, pct, coberto_pct"),
    ("regiao.prodes_imovel", "desmatamento do PRODES dentro de cada imóvel: cod_imovel, ano, bioma, desmate_ha"),
    ("regiao.embargos", "embargos Ibama e ICMBio da região, sem nome nem CPF: id, orgao, numero, data, municipio, lon, lat"),
    ("regiao.embargo_imovel", "qual embargo toca qual imóvel: embargo_id, cod_imovel"),
    ("regiao.municipios", "por município e mapa, na união dos imóveis: imoveis, area_soma_ha, area_uniao_ha, mata_ha, pct"),
    ("regiao.v_imovel", "visão: uma linha por imóvel com a mata de cada mapa, PRODES e embargos lado a lado"),
    ("regiao.sobre", "quando o banco regional foi montado e o que falta (mata declarada no CAR: pendente)"),
]

_PERMITIDO = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
if hasattr(sqlite3, "SQLITE_RECURSIVE"):
    _PERMITIDO.add(sqlite3.SQLITE_RECURSIVE)


def _autorizar(acao, *_):
    return sqlite3.SQLITE_OK if acao in _PERMITIDO else sqlite3.SQLITE_DENY


def _ro(caminho: str) -> str:
    """Endereço SQLite só de leitura, também para C:\\... no Windows e nomes com espaço."""
    from urllib.parse import quote
    c = os.path.abspath(caminho).replace("\\", "/")
    return "file:" + ("///" if re.match(r"^[A-Za-z]:", c) else "") + quote(c, safe="/:") + "?mode=ro"


def conectar() -> sqlite3.Connection:
    """Banco do estudo só para leitura, com o CAR e o PRODES juntos. Cria as visões antes, se faltarem."""
    estudo.conectar().close()            # garante tabelas e visões no arquivo
    con = sqlite3.connect(_ro(estudo.arquivo()), uri=True, timeout=10)
    from . import regiao
    for nome, arq in (("car", fontes._copia_car()), ("prodes", _copia_prodes()), ("regiao", regiao.arquivo())):
        if arq and os.path.exists(arq):
            con.execute("ATTACH DATABASE ? AS " + nome, (_ro(arq),))
    con.set_authorizer(_autorizar)
    return con


def _abrir() -> sqlite3.Connection:
    try:
        return conectar()
    except sqlite3.Error:
        raise ValueError(f"Não deu para abrir o banco do estudo ({estudo.arquivo()}). "
                         "Confira se o arquivo estudo.sqlite está na pasta da Ficha Rural.") from None


def _copia_prodes() -> str | None:
    f = getattr(fontes, "_copia_prodes", None)
    return f() if callable(f) else None


def so_select(sql: str) -> str:
    """Tira comentários e ponto e vírgula do fim. Recusa mais de um comando e o que não começa com SELECT ou WITH."""
    s = re.sub(r"--[^\n]*", "", sql)
    s = re.sub(r"/\*.*?\*/", "", s, flags=re.S).strip().rstrip(";").strip()
    if not s:
        raise ValueError("Escreva uma consulta.")
    if ";" in s:
        raise ValueError("Uma consulta por vez (tire o ponto e vírgula do meio).")
    if not re.match(r"(?is)^(select|with)\b", s):
        raise ValueError("Só consultas que começam com SELECT ou WITH. Aqui nada é alterado no banco.")
    return s


_FALTA = {"regiao": "o banco da região (regiao.sqlite, ao lado do estudo.sqlite; monte com: python -m geoagro.regiao)",
          "car": "a cópia dos CARs da região (python -m geoagro.copias --so car)",
          "prodes": "a cópia do PRODES da região (python -m geoagro.copias)"}


def _explicar(erro: str) -> str:
    """Erro do SQLite em frase simples."""
    if "interrupted" in erro:
        return f"A consulta passou de {LIMITE_SEGUNDOS} segundos e foi parada."
    if "not authorized" in erro:
        return "Esse comando não é permitido aqui: só leitura."
    m = re.search(r"no such table: (\w+)\.", erro)
    if m and m.group(1) in _FALTA:
        return f"Esta pergunta usa {_FALTA[m.group(1)]}, que não está neste computador."
    return f"O banco não entendeu: {erro}"


def executar(sql: str) -> dict:
    """Roda a consulta e devolve colunas, linhas (até LIMITE_LINHAS) e o tempo."""
    s = so_select(sql)
    con = _abrir()
    inicio = time.monotonic()
    con.set_progress_handler(lambda: int(time.monotonic() - inicio > LIMITE_SEGUNDOS), 10000)
    try:
        cur = con.execute(s)
        colunas = [d[0] for d in cur.description or []]
        linhas = cur.fetchmany(LIMITE_LINHAS + 1)
    except sqlite3.DatabaseError as e:
        raise ValueError(_explicar(str(e))) from None
    finally:
        con.close()
    return {"colunas": colunas, "linhas": linhas[:LIMITE_LINHAS], "cortado": len(linhas) > LIMITE_LINHAS,
            "segundos": time.monotonic() - inicio}


def _celula(v) -> str:
    import html
    if v is None:
        return '<span class="fraco">vazio</span>'
    if isinstance(v, float):
        t = f"{v:,.5f}" if abs(v) < 1000 else f"{v:,.1f}"
        return t.replace(",", "x").replace(".", ",").replace("x", ".").rstrip("0").rstrip(",")
    if isinstance(v, bytes):
        return '<span class="fraco">(geometria)</span>'
    return html.escape(str(v))


def pagina(chave: str = "", sql: str = "") -> str:
    """Corpo da área Perguntas."""
    import html
    from urllib.parse import quote
    if not sql and not chave:
        chave = PRONTAS[0][0]
    titulo, descricao = "Sua pergunta", ""
    if chave in POR_CHAVE and not sql:
        titulo, descricao, sql = POR_CHAVE[chave]
    item = lambda k: (f'<li><a href="/perguntas?p={k}"{" aria-current=true" if k == chave and sql == POR_CHAVE[k][2] else ""}>'  # noqa: E731
                      f"{html.escape(POR_CHAVE[k][0])}</a></li>")
    lista = "".join(f'<li class="grupo">{html.escape(g)}<ul>{"".join(item(k) for k in ks)}</ul></li>' for g, ks in GRUPOS)
    try:
        r = executar(sql)
        if r["linhas"]:
            cab = "".join(f'<th scope="col">{html.escape(c)}</th>' for c in r["colunas"])
            corpo = "".join("<tr>" + "".join(f"<td>{_celula(v)}</td>" for v in linha) + "</tr>" for linha in r["linhas"])
            tabela = f'<div class="tabela"><table><thead><tr>{cab}</tr></thead><tbody>{corpo}</tbody></table></div>'
        else:
            tabela = "<p>Nenhuma linha. Se a pergunta depende das suas respostas, marque alguns pontos primeiro.</p>"
        n = len(r["linhas"])
        tempo = f"{r['segundos']:.2f}".replace(".", ",")
        resposta = (f'<p class="fraco">{n} linha{"s" if n != 1 else ""}{" (mostrando as primeiras)" if r["cortado"] else ""}, '
                    f'em {tempo} s. <a href="/perguntas.csv?sql={quote(sql)}">Baixar em CSV</a> (abre no Excel)</p>{tabela}')
    except ValueError as e:
        resposta = f'<p class="erro">{html.escape(str(e))}</p>'
    prog = _progresso()
    aviso = ("" if prog is None or prog["feitos"] >= prog["total"] else
             f'<p class="alerta">Você marcou {prog["feitos"]} de {prog["total"]} pontos. Até terminar, evite as perguntas '
             "que mostram o que os mapas dizem em cada ponto (como \"Onde o MapBiomas fica sozinho?\"): saber a resposta "
             "dos mapas pode puxar a sua.</p>")
    tabelas = "".join(f"<li><code>{t}</code>: {html.escape(d)}</li>" for t, d in TABELAS)
    return (f"<h1>Perguntas ao banco de dados</h1>"
            "<p>Escolha uma pergunta pronta ou escreva a sua em SQL. O banco só é lido, nada é alterado.</p>"
            f"{aviso}"
            f'<details open><summary>Perguntas prontas</summary><ul class="perguntas">{lista}</ul></details>'
            f"<h2>{html.escape(titulo)}</h2>{f'<p>{html.escape(descricao)}</p>' if descricao else ''}"
            '<form method="get" action="/perguntas"><label for="sql">SQL usado (pode mudar e rodar de novo)</label>'
            f'<textarea id="sql" name="sql" rows="10" spellcheck="false" class="sql">{html.escape(sql)}</textarea>'
            '<button type="submit" class="principal">Rodar</button></form>'
            f"<h2>Resposta</h2>{resposta}"
            f"<details><summary>Tabelas do banco</summary><ul>{tabelas}</ul>"
            '<p class="fraco">Banco SQLite do estudo, com as cópias do CAR e do PRODES (GeoPackage) ligadas por ATTACH.</p></details>')


def _progresso():
    try:
        con = estudo.conectar()
        try:
            return estudo.progresso(con)
        finally:
            con.close()
    except sqlite3.Error:
        return None


def csv_bytes(sql: str) -> bytes:
    """Resposta inteira em CSV com ponto e vírgula, que o Excel em português abre direto."""
    import csv
    import io
    s = so_select(sql)
    con = _abrir()
    inicio = time.monotonic()
    con.set_progress_handler(lambda: int(time.monotonic() - inicio > 3 * LIMITE_SEGUNDOS), 10000)
    try:
        cur = con.execute(s)
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow([d[0] for d in cur.description or []])
        for linha in cur:
            w.writerow([("" if v is None else "(geometria)" if isinstance(v, bytes)
                         else str(v).replace(".", ",") if isinstance(v, float) else v) for v in linha])
    except sqlite3.Error as e:
        raise ValueError(f"O banco não entendeu: {e}") from None
    finally:
        con.close()
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
