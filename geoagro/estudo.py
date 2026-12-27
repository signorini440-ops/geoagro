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
   MapBiomas: "mata", "não é mata" ou "não dá para saber".
5. Acerto calculado em SQL, com peso de cada estrato pela sua área (assim a estimativa vale para a
   região toda, e não só para a amostra).

Tudo fica num banco SQLite (biblioteca padrão do Python): estudo.sqlite.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3

import numpy as np

from . import fontes, usosolo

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
ROTULOS = ("mata", "nao_mata", "incerto")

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
    municipio  TEXT,
    ordem      INTEGER NOT NULL          -- ordem de apresentação (sorteada, mistura os estratos)
);
CREATE TABLE IF NOT EXISTS rotulos (
    ponto_id INTEGER PRIMARY KEY REFERENCES pontos(id),
    rotulo   TEXT NOT NULL CHECK (rotulo IN ('mata', 'nao_mata', 'incerto')),
    quando   TEXT NOT NULL,
    nota     TEXT
);
CREATE TABLE IF NOT EXISTS sorteio (chave TEXT PRIMARY KEY, valor TEXT);

-- MapBiomas x pessoa, ponto a ponto (só pontos com resposta certa: mata ou não mata)
CREATE VIEW IF NOT EXISTS v_comparacao AS
SELECT p.id, p.estrato, p.classe_mb,
       CASE WHEN p.estrato = 'nativa' THEN 'mata' ELSE 'nao_mata' END AS mapa,
       r.rotulo AS pessoa
FROM pontos p JOIN rotulos r ON r.ponto_id = p.id
WHERE r.rotulo <> 'incerto';
"""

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
                                                            "/mnt/project-files/geoagro/cache_car")))
    return os.environ.get("GEOAGRO_ESTUDO", os.path.join(pasta, "estudo.sqlite"))


def conectar(caminho: str | None = None) -> sqlite3.Connection:
    con = sqlite3.connect(caminho or arquivo(), timeout=10)
    con.row_factory = sqlite3.Row
    con.executescript(ESQUEMA)
    return con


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
    with rasterio.open(arqs[2025][0]) as src:
        w = from_bounds(*bbox, transform=src.transform).round_offsets().round_lengths()
        classe = src.read(1, window=w)
        tr = src.window_transform(w)
    with rasterio.open(arqs[2008][0]) as src:
        c2008 = src.read(1, window=from_bounds(*bbox, transform=src.transform).round_offsets().round_lengths())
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
    ordem = rng.permutation(len(linhas))
    _imoveis(linhas)
    for o, (lon, lat, nome, cl, cl08, cod, mun) in zip(ordem, linhas):
        con.execute("INSERT INTO pontos (lon, lat, estrato, classe_mb, classe_mb_2008, cod_imovel, municipio, ordem)"
                    " VALUES (?,?,?,?,?,?,?,?)", (lon, lat, nome, cl, cl08, cod, mun, int(o)))
    con.executemany("INSERT OR REPLACE INTO sorteio VALUES (?,?)", [
        ("semente", str(semente)), ("data", dt.date.today().isoformat()), ("regiao", ",".join(map(str, bbox))),
        ("mapbiomas", os.path.basename(arqs[2025][0]))])
    con.commit()
    return len(linhas)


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


# ------------------------------------------------------------------ classificação

def proximo(con) -> sqlite3.Row | None:
    return con.execute("SELECT p.* FROM pontos p LEFT JOIN rotulos r ON r.ponto_id = p.id "
                       "WHERE r.ponto_id IS NULL ORDER BY p.ordem LIMIT 1").fetchone()


def rotular(con, ponto_id: int, rotulo: str, nota: str = "") -> None:
    if rotulo not in ROTULOS:
        raise ValueError(f"Rótulo inválido: {rotulo}")
    if not con.execute("SELECT 1 FROM pontos WHERE id = ?", (int(ponto_id),)).fetchone():
        raise ValueError(f"Ponto inexistente: {ponto_id}")
    con.execute("INSERT OR REPLACE INTO rotulos VALUES (?,?,?,?)",
                (int(ponto_id), rotulo, dt.datetime.now().isoformat(timespec="seconds"), nota[:200]))
    con.commit()


def desfazer(con) -> int | None:
    """Apaga a última resposta (para corrigir um clique errado). Devolve o id do ponto."""
    r = con.execute("SELECT ponto_id FROM rotulos ORDER BY quando DESC, rowid DESC LIMIT 1").fetchone()
    if r:
        con.execute("DELETE FROM rotulos WHERE ponto_id = ?", (r[0],))
        con.commit()
        return r[0]
    return None


def progresso(con) -> dict:
    tot = con.execute("SELECT COUNT(*) FROM pontos").fetchone()[0]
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
    return {"estratos": linhas, "pronto": True, "area_total_ha": area_tot, "mapa_mata_ha": mapa_mata,
            "mata_estimada_ha": mata_est, "erro_padrao_ha": var ** 0.5, "acerto_usuario": usuario,
            "acerto_produtor": produtor,
            "faltam_estratos": [l["estrato"] for l in linhas if not l["pontos"]]}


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
