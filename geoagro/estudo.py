"""Estudo de acerto do mapa de mata (MapBiomas) no Oeste Paulista.

Pergunta: o MapBiomas acerta onde há mata nativa dentro dos imóveis do CAR?
Motivo: nos imóveis de teste, o MapBiomas mostrou cerca de metade da mata que o CAR declara.

Desenho (amostragem estratificada, como em Olofsson et al. 2014, "Good practices for estimating
area and assessing accuracy of land change"):
1. Área de estudo: pixels de 30 m do MapBiomas 2025 que caem dentro de algum imóvel do CAR da região.
2. Estratos, a partir da classe do MapBiomas (cada pixel cai em um só):
   - nativa: formações naturais (floresta, savana, campo, áreas úmidas);
   - perto_da_mata: não nativa a até 2 pixels (~60 m) de nativa, onde a mata estreita de beira de
     rio e a mata em recuperação tendem a ser perdidas;
   - mosaico: "mosaico de usos" (21), longe da mata;
   - pastagem (15), lavoura (cana, soja, café...), silvicultura (9) e outros, longe da mata.
3. Sorteio aleatório com semente fixa: um número fixo de pontos por estrato.
4. Cada ponto é classificado por uma pessoa olhando a imagem de satélite, SEM ver a classe do
   MapBiomas: mata, mata em recuperação, plantação, não é mata ou não sei.
5. Acerto calculado em SQL, com peso de cada estrato pela sua área (assim a estimativa vale para a
   região toda, e não só para a amostra).

Tudo fica num banco SQLite (biblioteca padrão do Python): estudo.sqlite.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3

import numpy as np

from . import CACHE_CAR_PADRAO, fontes, usosolo

REGIAO = (-53.2, -23.0, -50.3, -21.0)
SEMENTE = 20261227
LAVOURA = {9: "silvicultura"} | {c: "lavoura" for c in (20, 39, 40, 41, 46, 47, 48, 62, 35, 36)}
AMOSTRA = {"nativa": 80, "perto_da_mata": 60, "mosaico": 50, "pastagem": 40, "lavoura": 40,
           "silvicultura": 15, "outros": 15}
DESCRICAO = {
    "nativa": "MapBiomas diz vegetação nativa",
    "perto_da_mata": "MapBiomas diz não nativa, a até ~60 m de nativa",
    "mosaico": "Mosaico de usos, longe da mata",
    "pastagem": "Pastagem, longe da mata",
    "lavoura": "Lavoura (cana, soja, café, citros...), longe da mata",
    "silvicultura": "Silvicultura (eucalipto, pinus), longe da mata",
    "outros": "Outros usos (água, cidade, solo exposto), longe da mata",
}
ROTULOS = ("mata", "recuperacao", "plantacao", "nao_mata", "incerto")
MATA = ("mata", "recuperacao")   # quando a pergunta é só "mata ou não", as duas somam
REPETIDOS = 20        # pontos mostrados 2 vezes, para medir se a classificação é consistente
DISTANCIA_REPETICAO = 30

ESQUEMA = """
CREATE TABLE IF NOT EXISTS estratos (
    estrato   TEXT PRIMARY KEY,
    descricao TEXT NOT NULL,
    pixels    INTEGER NOT NULL,          -- pixels de 30 m do estrato dentro dos imóveis
    area_ha   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS pontos (
    id         INTEGER PRIMARY KEY,
    lon        REAL NOT NULL,
    lat        REAL NOT NULL,
    estrato    TEXT NOT NULL REFERENCES estratos(estrato),
    classe_mb  INTEGER NOT NULL,         -- classe do MapBiomas 2025 no ponto
    classe_mb_2008 INTEGER,
    cod_imovel TEXT,
    municipio  TEXT
);
-- Ordem em que os pontos aparecem (sorteada, mistura os estratos). Alguns pontos aparecem
-- de novo mais adiante (repeticao = 1), sem aviso, para medir a consistência de quem classifica.
CREATE TABLE IF NOT EXISTS fila (
    posicao   INTEGER PRIMARY KEY,
    ponto_id  INTEGER NOT NULL REFERENCES pontos(id),
    repeticao INTEGER NOT NULL DEFAULT 0 CHECK (repeticao IN (0, 1)),
    UNIQUE (ponto_id, repeticao)
);
CREATE TABLE IF NOT EXISTS rotulos (
    posicao INTEGER PRIMARY KEY REFERENCES fila(posicao),
    rotulo  TEXT NOT NULL CHECK (rotulo IN ('mata', 'recuperacao', 'plantacao', 'nao_mata', 'incerto')),
    quando  TEXT NOT NULL,
    nota    TEXT
);
CREATE TABLE IF NOT EXISTS sorteio (chave TEXT PRIMARY KEY, valor TEXT);

-- O que cada mapa diz em cada ponto (formato longo: fácil de comparar mapas com SQL)
CREATE TABLE IF NOT EXISTS mapas (
    ponto_id INTEGER NOT NULL REFERENCES pontos(id),
    mapa     TEXT NOT NULL,              -- ex.: mapbiomas_2025, worldcover_2021
    valor    REAL,                       -- classe ou medida original do mapa
    mata     INTEGER NOT NULL CHECK (mata IN (0, 1)),
    PRIMARY KEY (ponto_id, mapa)
);

"""

VISOES = """
DROP VIEW IF EXISTS v_comparacao;
DROP VIEW IF EXISTS v_consistencia;
-- Resposta da pessoa por ponto (1ª vez que viu), em 2 classes: mata e mata em recuperação somam
-- como "mata"; plantação conta como "não é mata". Pontos "não dá para saber" ficam de fora.
CREATE VIEW v_comparacao AS
SELECT p.id, p.estrato, p.classe_mb,
       CASE WHEN p.estrato = 'nativa' THEN 'mata' ELSE 'nao_mata' END AS mapa,
       CASE WHEN r.rotulo IN ('mata', 'recuperacao') THEN 'mata' ELSE 'nao_mata' END AS pessoa,
       r.rotulo AS resposta
FROM pontos p
JOIN fila f ON f.ponto_id = p.id AND f.repeticao = 0
JOIN rotulos r ON r.posicao = f.posicao
WHERE r.rotulo <> 'incerto';

-- Pontos vistos 2 vezes: a resposta foi a mesma?
CREATE VIEW v_consistencia AS
SELECT f1.ponto_id, r1.rotulo AS primeira, r2.rotulo AS segunda, (r1.rotulo = r2.rotulo) AS igual
FROM fila f1 JOIN rotulos r1 ON r1.posicao = f1.posicao
JOIN fila f2 ON f2.ponto_id = f1.ponto_id AND f2.repeticao = 1
JOIN rotulos r2 ON r2.posicao = f2.posicao
WHERE f1.repeticao = 0;
"""

def _separar_visoes(texto):
    import re as _re
    sem_coment = "\n".join(l for l in texto.splitlines() if not l.strip().startswith("--"))
    out = []
    for parte in sem_coment.split(";"):
        m = _re.search(r"CREATE VIEW (\w+) AS", parte)
        if m:
            out.append((m.group(1), parte.strip()))
    return out


_VISOES_SQL = _separar_visoes(VISOES)

# Proporção de "mata" segundo a pessoa em cada estrato, e a área de mata estimada.
SQL_POR_ESTRATO = """
SELECT e.estrato, e.descricao, e.area_ha,
       COUNT(c.id)                                         AS pontos,
       SUM(c.pessoa = 'mata')                              AS mata,
       1.0 * SUM(c.pessoa = 'mata') / NULLIF(COUNT(c.id), 0) AS prop_mata
FROM estratos e LEFT JOIN v_comparacao c ON c.estrato = e.estrato
GROUP BY e.estrato ORDER BY e.area_ha DESC
"""


def arquivo() -> str:
    pasta = os.path.dirname(os.path.normpath(os.environ.get("GEOAGRO_CACHE_CAR",
                                                            CACHE_CAR_PADRAO)))
    return os.environ.get("GEOAGRO_ESTUDO", os.path.join(pasta, "estudo.sqlite"))


def conectar(caminho: str | None = None) -> sqlite3.Connection:
    con = sqlite3.connect(caminho or arquivo(), timeout=10)
    con.row_factory = sqlite3.Row
    con.executescript(ESQUEMA)
    _migrar(con)
    _visoes(con)
    return con


def _visoes(con):
    """Refaz as visões só quando mudaram, numa transação: várias páginas abrem o banco ao mesmo tempo, e
    apagar e criar sem trava fazia uma delas falhar ("view already exists")."""
    def iguais():
        tem = {r[0]: r[1] for r in con.execute("SELECT name, sql FROM sqlite_master WHERE type = 'view'")}
        return all(" ".join(tem.get(n, "").split()) == " ".join(q.split()) for n, q in _VISOES_SQL)
    if iguais():
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        if not iguais():
            for n, q in _VISOES_SQL:
                con.execute(f"DROP VIEW IF EXISTS {n}")
                con.execute(q)
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def _migrar(con):
    """Banco criado antes da opção "em recuperação": refaz a tabela de respostas, mantendo-as."""
    sql = con.execute("SELECT sql FROM sqlite_master WHERE name = 'rotulos'").fetchone()[0]
    if "recuperacao" in sql:
        return
    novo = ESQUEMA[ESQUEMA.index("CREATE TABLE IF NOT EXISTS rotulos"):]
    novo = novo[:novo.index(");") + 2].replace("IF NOT EXISTS rotulos", "rotulos_novo")
    con.executescript(f"""
        BEGIN;
        DROP VIEW IF EXISTS v_comparacao;
        DROP VIEW IF EXISTS v_consistencia;
        {novo}
        INSERT INTO rotulos_novo SELECT * FROM rotulos;
        DROP TABLE rotulos;
        ALTER TABLE rotulos_novo RENAME TO rotulos;
        COMMIT;""")


# ------------------------------------------------------------------ sorteio

def _perto(nat: np.ndarray, px: int = 2) -> np.ndarray:
    """Pixels a até `px` pixels de algum pixel nativo (dilatação quadrada, só numpy)."""
    out = nat.copy()
    for dy in range(-px, px + 1):
        for dx in range(-px, px + 1):
            if dy == 0 and dx == 0:
                continue
            sh = np.zeros_like(nat)
            ys = slice(max(dy, 0), nat.shape[0] + min(dy, 0))
            yd = slice(max(-dy, 0), nat.shape[0] + min(-dy, 0))
            xs = slice(max(dx, 0), nat.shape[1] + min(dx, 0))
            xd = slice(max(-dx, 0), nat.shape[1] + min(-dx, 0))
            sh[yd, xd] = nat[ys, xs]
            out |= sh
    return out


def estratos(classe: np.ndarray, valido: np.ndarray) -> np.ndarray:
    """Código de estrato por pixel (0 = fora). Ordem dos códigos = ordem de AMOSTRA."""
    nomes = list(AMOSTRA)
    nat = np.isin(classe, list(usosolo.NATIVA))
    perto = _perto(nat) & ~nat
    e = np.zeros(classe.shape, dtype=np.uint8)
    lav = np.zeros(classe.shape, dtype=bool)
    sil = classe == 9
    for c, n in LAVOURA.items():
        if n == "lavoura":
            lav |= classe == c
    longe = ~nat & ~perto
    regras = {"nativa": nat, "perto_da_mata": perto, "mosaico": longe & (classe == 21),
              "pastagem": longe & (classe == 15), "lavoura": longe & lav, "silvicultura": longe & sil}
    regras["outros"] = longe & ~(classe == 21) & ~(classe == 15) & ~lav & ~sil & (classe > 0)
    for i, n in enumerate(nomes, start=1):
        e[regras[n] & valido] = i
    return e


def _mascara_car(shape, transform, bbox):
    import pyogrio
    from rasterio.features import rasterize
    g = pyogrio.read_dataframe(fontes._copia_car(), bbox=bbox, columns=["cod_imovel"])
    return rasterize(((geom, 1) for geom in g.geometry), out_shape=shape, transform=transform,
                     fill=0, dtype="uint8").astype(bool)


def sortear(caminho: str | None = None, amostra: dict | None = None, semente: int = SEMENTE,
            bbox=REGIAO, log=print) -> int:
    """Sorteia os pontos e grava no banco. Não sorteia de novo se já houver pontos."""
    import rasterio
    from rasterio.windows import from_bounds
    amostra = amostra or AMOSTRA
    con = conectar(caminho)
    if con.execute("SELECT COUNT(*) FROM pontos").fetchone()[0]:
        log("Já existem pontos sorteados; nada feito.")
        return 0
    arqs = usosolo.arquivos_por_ano()
    from rasterio.windows import Window
    with rasterio.open(arqs[2025][0]) as src:
        # a janela é cortada no limite do arquivo: sem isso a leitura começa no pixel 0 e as
        # coordenadas ficam deslocadas
        w = from_bounds(*bbox, transform=src.transform).round_offsets().round_lengths()
        w = w.intersection(Window(0, 0, src.width, src.height))
        classe = src.read(1, window=w)
        tr = src.window_transform(w)
    with rasterio.open(arqs[2008][0]) as src:
        col, lin = ~src.transform * (tr.c, tr.f)  # mesmo canto da janela de 2025
        w08 = Window(round(col), round(lin), classe.shape[1], classe.shape[0])
        c2008 = src.read(1, window=w08, boundless=True, fill_value=0)
    log(f"MapBiomas lido: {classe.shape[1]} x {classe.shape[0]} pixels")
    dentro = _mascara_car(classe.shape, tr, bbox)
    log(f"Pixels dentro de imóveis do CAR: {int(dentro.sum()):,}")
    est = estratos(classe, dentro)
    lat_media = (bbox[1] + bbox[3]) / 2
    ha_px = (tr.a * 111_320 * np.cos(np.radians(lat_media))) * (abs(tr.e) * 110_574) / 1e4
    rng = np.random.default_rng(semente)
    nomes = list(AMOSTRA)
    linhas = []
    for i, nome in enumerate(nomes, start=1):
        idx = np.flatnonzero(est.ravel() == i)
        con.execute("INSERT INTO estratos VALUES (?,?,?,?)",
                    (nome, DESCRICAO[nome], int(idx.size), float(idx.size * ha_px)))
        n = min(amostra.get(nome, 0), idx.size)
        for k in rng.choice(idx, size=n, replace=False):
            r, c = divmod(int(k), est.shape[1])
            lon, lat = tr * (c + 0.5, r + 0.5)
            linhas.append([float(lon), float(lat), nome, int(classe[r, c]), int(c2008[r, c])])
        log(f"  {nome}: {idx.size:,} pixels, {n} pontos")
    _imoveis(linhas)
    ids = []
    for lon, lat, nome, cl, cl08, cod, mun in linhas:
        cur = con.execute("INSERT INTO pontos (lon, lat, estrato, classe_mb, classe_mb_2008, cod_imovel, municipio)"
                          " VALUES (?,?,?,?,?,?,?)", (lon, lat, nome, cl, cl08, cod, mun))
        ids.append(cur.lastrowid)
    _montar_fila(con, ids, rng)
    con.executemany("INSERT OR REPLACE INTO sorteio VALUES (?,?)", [
        ("semente", str(semente)), ("data", dt.date.today().isoformat()), ("regiao", ",".join(map(str, bbox))),
        ("mapbiomas", os.path.basename(arqs[2025][0]))])
    con.commit()
    return len(linhas)


def _montar_fila(con, ids, rng, repetidos=REPETIDOS, distancia=DISTANCIA_REPETICAO):
    """Ordem sorteada; `repetidos` pontos voltam pelo menos `distancia` posições depois."""
    fila = [(int(i), 0) for i in rng.permutation(ids)]
    if len(fila) > distancia + 1:
        candidatos = [k for k in range(len(fila) - distancia)]
        for k in sorted(rng.choice(candidatos, size=min(repetidos, len(candidatos)), replace=False), reverse=True):
            onde = int(rng.integers(k + distancia, len(fila) + 1))
            fila.insert(onde, (fila[k][0], 1))
    con.executemany("INSERT INTO fila (posicao, ponto_id, repeticao) VALUES (?,?,?)",
                    [(n, pid, rep) for n, (pid, rep) in enumerate(fila)])


def _imoveis(linhas):
    """Acrescenta a cada ponto o código do CAR e o município (o menor imóvel que contém o ponto)."""
    import geopandas as gpd
    import pyogrio
    pts = gpd.GeoDataFrame({"i": range(len(linhas))},
                           geometry=gpd.points_from_xy([l[0] for l in linhas], [l[1] for l in linhas]), crs=4326)
    b = pts.total_bounds
    car = pyogrio.read_dataframe(fontes._copia_car(), bbox=tuple(b), columns=["cod_imovel", "municipio", "area"])
    j = gpd.sjoin(pts, car.set_crs(4326, allow_override=True), predicate="within").sort_values("area")
    j = j.drop_duplicates("i").set_index("i")
    for i, l in enumerate(linhas):
        l += [j.cod_imovel.get(i), j.municipio.get(i)] if i in j.index else [None, None]


# ------------------------------------------------------------------ outros mapas

# Regra de "mata" de cada mapa no quadrado de 30 m do ponto (o nome e a descrição de cada base ficam em bases.py).
MAPAS = {
    "mapbiomas_2025": "classe do pixel é formação natural",
    "worldcover_2021": "metade ou mais do quadrado na classe árvores",
    "io_lulc_2024": "metade ou mais do quadrado na classe árvores",
    "hansen_2024": "copa ≥ 30% em 2000 e sem perda até 2024 no pixel",
    "altura_meta": "altura mediana ≥ 3 m no quadrado",
    "inventario_sp_2020": "metade ou mais do quadrado dentro de polígono de vegetação nativa",
}
from .bases import HANSEN, IO_LULC, META, WORLDCOVER  # noqa: E402
MEIO_PX = 0.00026949458523585647 / 2   # meio pixel do MapBiomas, em graus


def _tile_wc(lon, lat):
    import math
    la, lo = math.floor(lat / 3) * 3, math.floor(lon / 3) * 3
    return f"{'S' if la < 0 else 'N'}{abs(la):02d}{'W' if lo < 0 else 'E'}{abs(lo):03d}"


def _janela(src, lon, lat, crs_ponto="EPSG:4326"):
    """Lê os pixels do mapa dentro do quadrado de 30 m do ponto."""
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds
    b = (lon - MEIO_PX, lat - MEIO_PX, lon + MEIO_PX, lat + MEIO_PX)
    if src.crs.to_string() != crs_ponto:
        b = transform_bounds(crs_ponto, src.crs, *b)
    w = from_bounds(*b, transform=src.transform).round_offsets().round_lengths()
    return src.read(1, window=w, boundless=True, fill_value=0)


def _ler_mapbiomas(pts):
    return {p["id"]: (p["classe_mb"], int(p["classe_mb"] in usosolo.NATIVA)) for p in pts}


def _ler_worldcover(pts):
    import rasterio
    out, abertos = {}, {}
    for p in pts:
        t = _tile_wc(p["lon"], p["lat"])
        if t not in abertos:
            abertos[t] = rasterio.open("/vsicurl/" + WORLDCOVER.format(t=t))
        a = _janela(abertos[t], p["lon"], p["lat"])
        frac = float((a == 10).mean()) if a.size else 0.0
        out[p["id"]] = (frac, int(frac >= 0.5))
    return out


def _ler_io(pts):
    import rasterio
    out = {}
    with rasterio.open("/vsicurl/" + IO_LULC.format(ano=2024)) as src:
        for p in pts:
            a = _janela(src, p["lon"], p["lat"])
            frac = float((a == 2).mean()) if a.size else 0.0
            out[p["id"]] = (frac, int(frac >= 0.5))
    return out


def _ler_hansen(pts):
    import rasterio
    with rasterio.open("/vsicurl/" + HANSEN.format(c="treecover2000")) as tc, \
         rasterio.open("/vsicurl/" + HANSEN.format(c="lossyear")) as ly:
        xy = [(p["lon"], p["lat"]) for p in pts]
        cob = [int(v[0]) for v in tc.sample(xy)]
        perda = [int(v[0]) for v in ly.sample(xy)]
    return {p["id"]: (c, int(c >= 30 and pe == 0)) for p, c, pe in zip(pts, cob, perda)}


def _ler_altura(pts):
    import geopandas as gpd
    import rasterio
    tiles = gpd.read_file(f"{META}/tiles.geojson")
    g = gpd.GeoDataFrame({"id": [p["id"] for p in pts]},
                         geometry=gpd.points_from_xy([p["lon"] for p in pts], [p["lat"] for p in pts]), crs=4326)
    j = gpd.sjoin(g, tiles.to_crs(4326), predicate="within").drop_duplicates("id").set_index("id")
    out = {}
    por = {p["id"]: p for p in pts}
    for tile, grupo in j.groupby("tile"):
        with rasterio.open(f"/vsicurl/{META}/chm/{tile}.tif") as src:
            for i in grupo.index:
                a = _janela(src, por[i]["lon"], por[i]["lat"])
                h = float(np.median(a)) if a.size else 0.0
                out[i] = (h, int(h >= 3))
    return out


def _ler_inventario(pts):
    """Da cópia regional em 10 m (bases.preparar_inventario). Fora de SP: valor -1, sem dado."""
    import rasterio
    from . import bases
    out = {}
    with rasterio.open(bases.copia("inventario_sp_2020")) as src:
        for p in pts:
            a = _janela(src, p["lon"], p["lat"])
            a = a[a != bases.SEM_DADO] if a.size else a
            if not a.size:
                continue
            frac = float((a == 1).mean())
            out[p["id"]] = (frac, int(frac >= 0.5))
    return out


LEITORES = {"mapbiomas_2025": _ler_mapbiomas, "worldcover_2021": _ler_worldcover, "io_lulc_2024": _ler_io,
            "hansen_2024": _ler_hansen, "altura_meta": _ler_altura,
            "inventario_sp_2020": _ler_inventario}


def cruzar(con, mapas=None, log=print) -> dict:
    """Lê o que cada mapa diz em cada ponto e grava na tabela `mapas`. Refaz só o que faltar."""
    pts = [dict(r) for r in con.execute("SELECT id, lon, lat, classe_mb FROM pontos")]
    feitos = {}
    for nome in mapas or LEITORES:
        tem = {r[0] for r in con.execute("SELECT ponto_id FROM mapas WHERE mapa = ?", (nome,))}
        faltam = [p for p in pts if p["id"] not in tem]
        if not faltam:
            continue
        try:
            res = LEITORES[nome](faltam)
        except Exception as e:  # noqa: BLE001 (um mapa fora do ar não impede os outros)
            log(f"{nome}: não lido ({str(e)[:100]})")
            continue
        con.executemany("INSERT OR REPLACE INTO mapas VALUES (?,?,?,?)",
                        [(i, nome, float(v), int(m)) for i, (v, m) in res.items()])
        con.commit()
        feitos[nome] = len(res)
        log(f"{nome}: {len(res)} pontos")
    return feitos


# ------------------------------------------------------------------ classificação

def proximo(con) -> sqlite3.Row | None:
    """Próxima posição da fila ainda sem resposta (sem a classe do mapa: a pessoa não deve vê-la)."""
    return con.execute("SELECT f.posicao, p.lon, p.lat FROM fila f JOIN pontos p ON p.id = f.ponto_id "
                       "LEFT JOIN rotulos r ON r.posicao = f.posicao "
                       "WHERE r.posicao IS NULL ORDER BY f.posicao LIMIT 1").fetchone()


def rotular(con, posicao: int, rotulo: str, nota: str = "") -> None:
    if rotulo not in ROTULOS:
        raise ValueError(f"Rótulo inválido: {rotulo}")
    if not con.execute("SELECT 1 FROM fila WHERE posicao = ?", (int(posicao),)).fetchone():
        raise ValueError(f"Posição inexistente: {posicao}")
    con.execute("INSERT OR REPLACE INTO rotulos VALUES (?,?,?,?)",
                (int(posicao), rotulo, dt.datetime.now().isoformat(timespec="seconds"), (nota or "")[:200]))
    con.commit()


def desfazer(con) -> int | None:
    """Apaga a última resposta (para corrigir um clique errado). Devolve a posição."""
    r = con.execute("SELECT posicao FROM rotulos ORDER BY quando DESC, posicao DESC LIMIT 1").fetchone()
    if r:
        con.execute("DELETE FROM rotulos WHERE posicao = ?", (r[0],))
        con.commit()
        return r[0]
    return None


def progresso(con) -> dict:
    tot = con.execute("SELECT COUNT(*) FROM fila").fetchone()[0]
    feitos = con.execute("SELECT COUNT(*) FROM rotulos").fetchone()[0]
    return {"total": tot, "feitos": feitos}


# ------------------------------------------------------------------ resultado

def resultado(con) -> dict:
    """Acerto do MapBiomas para 'mata', com peso de área por estrato.

    - área de mata estimada = soma (área do estrato x proporção de mata vista pela pessoa);
    - acerto do usuário (quando o mapa diz mata, é mata?) = proporção de mata no estrato nativa;
    - acerto do produtor (da mata que existe, quanto o mapa mostra?) = mata no estrato nativa /
      mata estimada no total;
    - erro-padrão pela fórmula de amostragem estratificada (Olofsson et al. 2014, eq. 5).
    """
    linhas = [dict(r) for r in con.execute(SQL_POR_ESTRATO)]
    area_tot = sum(l["area_ha"] for l in linhas)
    com = [l for l in linhas if l["pontos"]]
    if not com:
        return {"estratos": linhas, "pronto": False}
    mata_est = sum(l["area_ha"] * (l["prop_mata"] or 0) for l in com)
    var = sum((l["area_ha"] ** 2) * (l["prop_mata"] * (1 - l["prop_mata"])) / max(l["pontos"] - 1, 1)
              for l in com)
    nat = next((l for l in com if l["estrato"] == "nativa"), None)
    mapa_mata = next((l["area_ha"] for l in linhas if l["estrato"] == "nativa"), 0.0)
    usuario = nat["prop_mata"] if nat else None
    produtor = (mapa_mata * usuario / mata_est) if (nat and mata_est) else None
    rep = con.execute("SELECT COUNT(*), SUM(igual) FROM v_consistencia").fetchone()
    return {"estratos": linhas, "pronto": True,
            "repetidos": rep[0], "repetidos_iguais": rep[1] or 0, "area_total_ha": area_tot, "mapa_mata_ha": mapa_mata,
            "mata_estimada_ha": mata_est, "erro_padrao_ha": var ** 0.5, "acerto_usuario": usuario,
            "acerto_produtor": produtor,
            "faltam_estratos": [l["estrato"] for l in linhas if not l["pontos"]]}


# ------------------------------------------------------------------ nota de cada mapa

SQL_NOTAS = """
SELECT p.id, p.estrato, m.mapa, m.mata AS mapa_mata, r.rotulo
FROM pontos p
JOIN fila f ON f.ponto_id = p.id AND f.repeticao = 0
JOIN rotulos r ON r.posicao = f.posicao
JOIN mapas m ON m.ponto_id = p.id
WHERE r.rotulo <> 'incerto'
ORDER BY p.id
"""


def _razao(grupos, area):
    """Estimador de razão para amostra estratificada (Stehman 2014, eq. 27 e 28): R = soma(N_h * média y_h) /
    soma(N_h * média x_h), com o erro-padrão. Serve para qualquer mapa, mesmo que os estratos venham de outro mapa."""
    Y = sum(area[h] * np.mean(g[0]) for h, g in grupos.items())
    X = sum(area[h] * np.mean(g[1]) for h, g in grupos.items())
    if X == 0:
        return None, None
    R = Y / X
    v = 0.0
    for h, (y, x) in grupos.items():
        n = len(y)
        if n < 2:
            continue
        y, x = np.asarray(y, float), np.asarray(x, float)
        sy, sx = np.var(y, ddof=1), np.var(x, ddof=1)
        sxy = np.cov(y, x, ddof=1)[0, 1]
        v += area[h] ** 2 * (sy + R ** 2 * sx - 2 * R * sxy) / n
    return R, (v ** 0.5) / X


def _media(grupos, area):
    """Total estimado (soma N_h * média) e o erro-padrão (Stehman 2014, eq. 3 e 25)."""
    t = sum(area[h] * np.mean(v) for h, v in grupos.items())
    v = sum(area[h] ** 2 * np.var(v, ddof=1) / len(v) for h, v in grupos.items() if len(v) > 1)
    return t, v ** 0.5


def notas(con, so_mata_madura: bool = False) -> list[dict]:
    """Nota de cada mapa contra as respostas da pessoa, com peso pela área de cada estrato.

    Por mapa: acerto geral, acerto do usuário (quando o mapa diz mata, é mata?), acerto do produtor (da mata que
    existe, quanto o mapa mostra?), área de mata que o mapa mostra e área estimada pelos pontos, cada um com a margem
    de 95% (1,96 x erro-padrão). Mata em recuperação conta como mata; com `so_mata_madura`, não conta. Plantação nunca
    conta. Os estratos foram feitos pelo MapBiomas; para os outros mapas o estimador de Stehman (2014) corrige isso.
    """
    area = {r["estrato"]: r["area_ha"] for r in con.execute("SELECT estrato, area_ha FROM estratos")}
    ref_mata = ("mata",) if so_mata_madura else MATA
    dados: dict[str, dict[str, list]] = {}
    for r in con.execute(SQL_NOTAS):
        dados.setdefault(r["mapa"], {}).setdefault(r["estrato"], []).append(
            (int(r["mapa_mata"]), int(r["rotulo"] in ref_mata), r["rotulo"], r["id"]))
    saida = []
    for mapa, por in dados.items():
        if set(por) != set(area) or any(len(v) < 2 for v in por.values()):
            continue
        g = lambda f: {h: [f(*t[:3]) for t in v] for h, v in por.items()}  # noqa: E731
        geral, ep_geral = _media(g(lambda m, p, _: int(m == p)), area)
        tot = sum(area.values())
        ua, ep_ua = _razao({h: ([t[0] * t[1] for t in v], [t[0] for t in v]) for h, v in por.items()}, area)
        pa, ep_pa = _razao({h: ([t[0] * t[1] for t in v], [t[1] for t in v]) for h, v in por.items()}, area)
        area_mapa, ep_am = _media(g(lambda m, p, _: m), area)
        area_ref, ep_ar = _media(g(lambda m, p, _: p), area)
        plant = [t[0] for v in por.values() for t in v if t[2] == "plantacao"]
        saida.append({"_acertos": {h: {t[3]: int(t[0] == t[1]) for t in v} for h, v in por.items()},
            "mapa": mapa, "pontos": sum(len(v) for v in por.values()),
            "acerto_geral": geral / tot, "margem_geral": 1.96 * ep_geral / tot,
            # conta simples, sem pesar pela área: o método ingênuo que a conta com peso corrige
            "acerto_simples": float(np.mean([t[0] == t[1] for v in por.values() for t in v])),
            "acerto_usuario": ua, "margem_usuario": None if ep_ua is None else 1.96 * ep_ua,
            "acerto_produtor": pa, "margem_produtor": None if ep_pa is None else 1.96 * ep_pa,
            "mata_no_mapa_ha": area_mapa, "margem_mapa_ha": 1.96 * ep_am,
            "mata_estimada_ha": area_ref, "margem_estimada_ha": 1.96 * ep_ar,
            "plantacao_como_mata": (sum(plant), len(plant)),
        })
    # Diferença para o MapBiomas nos mesmos pontos (pareada): mais justa que comparar as duas margens.
    acertos = {d["mapa"]: d.pop("_acertos") for d in saida}
    base = acertos.get("mapbiomas_2025")
    tot = sum(area.values())
    for d in saida:
        d["dif_mapbiomas"] = d["margem_dif"] = None
        if base is not None and d["mapa"] != "mapbiomas_2025":
            t, ep = _media({h: [v[i] - base[h][i] for i in v if i in base.get(h, {})]
                            for h, v in acertos[d["mapa"]].items()}, area)
            d["dif_mapbiomas"], d["margem_dif"] = t / tot, 1.96 * ep / tot
    return sorted(saida, key=lambda d: -d["acerto_geral"])


def consistencia(con) -> dict:
    """Pontos vistos 2 vezes: a mesma resposta exata e a mesma resposta de mata ou não."""
    linhas = [tuple(r) for r in con.execute("SELECT primeira, segunda FROM v_consistencia")]
    bin_ = lambda r: r in MATA  # noqa: E731
    return {"pares": len(linhas), "iguais": sum(a == b for a, b in linhas),
            "iguais_mata_ou_nao": sum(bin_(a) == bin_(b) for a, b in linhas if "incerto" not in (a, b)),
            "pares_sem_incerto": sum("incerto" not in (a, b) for a, b in linhas)}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="geoagro.estudo", description="Sorteio e resultado do estudo de acerto da mata")
    ap.add_argument("acao", choices=["sortear", "resultado"])
    a = ap.parse_args(argv)
    if a.acao == "sortear":
        print(f"{sortear()} pontos sorteados em {arquivo()}")
    else:
        import json
        print(json.dumps(resultado(conectar()), ensure_ascii=False, indent=1, default=float))


if __name__ == "__main__":
    main()
