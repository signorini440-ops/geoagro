"""Banco regional: os 59 mil imóveis do CAR da cópia guardada, ligados aos mapas de mata, ao MapBiomas de 2008 e de
2025, ao desmatamento do PRODES e aos embargos do Ibama e do ICMBio. Fica em regiao.sqlite, ao lado do estudo.

    pip install exactextract          # só para montar; o site e as perguntas não precisam dele
    python -m geoagro.regiao          # monta tudo (uns 10 minutos)

Cuidados:
- Os imóveis do CAR se sobrepõem. Somar a mata de todos os imóveis de um município conta a sobreposição duas vezes.
  Por isso há a tabela `municipios`, com as contas feitas na união dos imóveis (cada hectare uma vez só).
- Dos embargos, ficam só número, data, órgão e o ponto. Nome e CPF/CNPJ do autuado não entram no banco.
- Discordância entre mapas é sinal para conferir, não prova de irregularidade.
- A mata declarada no CAR (camadas de vegetação do SICAR) ainda não entra: o servidor do CAR está fora.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import time
import warnings

import numpy as np

from . import bases, estudo, fontes, usosolo

# Albers do IBGE para o Brasil: área em hectares sem a distorção das coordenadas em graus.
ALBERS = "+proj=aea +lat_0=-12 +lon_0=-54 +lat_1=-2 +lat_2=-22 +x_0=5000000 +y_0=10000000 +ellps=GRS80 +units=m +no_defs"
MAPAS_REGIAO = [b.chave for b in bases.MAPAS_DE_MATA] + ["mapbiomas_2008"]

ESQUEMA = """
CREATE TABLE IF NOT EXISTS imoveis (
    cod_imovel TEXT PRIMARY KEY, municipio TEXT, cod_municipio_ibge INTEGER,
    area_declarada_ha REAL, area_calculada_ha REAL, modulos_fiscais REAL,
    situacao TEXT, condicao TEXT, tipo TEXT, lon REAL, lat REAL);
-- mata de cada mapa dentro do imóvel; pct conta só a parte do imóvel coberta pelo mapa (Inventário: só SP)
CREATE TABLE IF NOT EXISTS mata_imovel (
    cod_imovel TEXT, mapa TEXT, mata_ha REAL, pct REAL, coberto_pct REAL, PRIMARY KEY (cod_imovel, mapa));
CREATE TABLE IF NOT EXISTS prodes_imovel (
    cod_imovel TEXT, ano INTEGER, bioma TEXT, desmate_ha REAL, PRIMARY KEY (cod_imovel, ano, bioma));
CREATE TABLE IF NOT EXISTS embargos (
    id TEXT PRIMARY KEY, orgao TEXT, numero TEXT, data TEXT, municipio TEXT, uf TEXT, area_ha REAL, lon REAL, lat REAL);
CREATE TABLE IF NOT EXISTS embargo_imovel (embargo_id TEXT, cod_imovel TEXT, PRIMARY KEY (embargo_id, cod_imovel));
CREATE TABLE IF NOT EXISTS municipios (
    municipio TEXT, mapa TEXT, imoveis INTEGER, area_soma_ha REAL, area_uniao_ha REAL, mata_ha REAL, pct REAL,
    PRIMARY KEY (municipio, mapa));
CREATE TABLE IF NOT EXISTS sobre (chave TEXT PRIMARY KEY, valor TEXT);
"""

VISOES = """
DROP VIEW IF EXISTS v_imovel;
-- uma linha por imóvel, com a mata de cada mapa lado a lado
CREATE VIEW v_imovel AS
SELECT i.*,
  MAX(CASE WHEN m.mapa = 'mapbiomas_2008' THEN m.mata_ha END)     AS mata_mapbiomas_2008_ha,
  MAX(CASE WHEN m.mapa = 'mapbiomas_2025' THEN m.mata_ha END)     AS mata_mapbiomas_2025_ha,
  MAX(CASE WHEN m.mapa = 'worldcover_2021' THEN m.mata_ha END)    AS mata_worldcover_ha,
  MAX(CASE WHEN m.mapa = 'io_lulc_2024' THEN m.mata_ha END)       AS mata_esri_ha,
  MAX(CASE WHEN m.mapa = 'hansen_2024' THEN m.mata_ha END)        AS mata_hansen_ha,
  MAX(CASE WHEN m.mapa = 'altura_meta' THEN m.mata_ha END)        AS mata_altura_meta_ha,
  MAX(CASE WHEN m.mapa = 'inventario_sp_2020' THEN m.mata_ha END) AS mata_inventario_ha,
  (SELECT ROUND(SUM(p.desmate_ha), 2) FROM prodes_imovel p WHERE p.cod_imovel = i.cod_imovel) AS prodes_desde_2008_ha,
  (SELECT COUNT(*) FROM embargo_imovel e WHERE e.cod_imovel = i.cod_imovel) AS embargos
FROM imoveis i LEFT JOIN mata_imovel m ON m.cod_imovel = i.cod_imovel
GROUP BY i.cod_imovel;
"""


def arquivo() -> str:
    return os.path.join(os.path.dirname(estudo.arquivo()), "regiao.sqlite")


def conectar(caminho: str | None = None) -> sqlite3.Connection:
    con = sqlite3.connect(caminho or arquivo(), timeout=10)
    con.executescript(ESQUEMA)
    con.executescript(VISOES)
    return con


def _so_poligonos(geoms):
    """make_valid pode devolver coleção com linhas soltas; fica só a parte de área."""
    tipos = geoms.geom_type
    fora = ~tipos.isin(["Polygon", "MultiPolygon"])
    if fora.any():
        geoms = geoms.copy()
        geoms[fora] = geoms[fora].buffer(0)
    return geoms


def _carregar_car():
    import pyogrio
    car = pyogrio.read_dataframe(fontes._copia_car(), columns=[
        "cod_imovel", "municipio", "cod_municipio_ibge", "area", "m_fiscal", "status_imovel", "condicao", "tipo_imovel"])
    car = car.set_crs(4326, allow_override=True)
    car = car[car.geometry.notna() & ~car.geometry.is_empty].copy()
    # Precisão de 1e-8 grau (~1 mm): alguns desenhos do CAR têm vértices quase repetidos que fazem o
    # exactextract pedir memória sem fim (achado em SP-3519204-4855...).
    car["geometry"] = _so_poligonos(car.geometry.make_valid().set_precision(1e-8))
    car = car[~car.geometry.is_empty].drop_duplicates("cod_imovel")
    car["area_calc"] = car.to_crs(ALBERS).area / 1e4
    return car


def _fracao(caminho, gdf, nativa=None, lote=2000):
    """Fração de mata em cada polígono e fração do polígono coberta pelo mapa (sem dado fica fora da conta)."""
    import rasterio
    from exactextract import exact_extract
    from shapely.geometry import box
    with rasterio.open(caminho) as src:
        crs, limite = src.crs, box(*src.bounds)
    g = gdf[["geometry"]].to_crs(crs).reset_index(drop=True)
    # o exactextract ignora a parte do imóvel fora do arquivo; esta é a fração de dentro
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")       # razão de áreas: o grau como unidade não atrapalha
        gv = g.geometry.make_valid()
        dentro = (gv.intersection(limite).area / gv.area).fillna(0).clip(0, 1).to_numpy()
    uu, ff = [], []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for i in range(0, len(g), lote):      # em lotes, para caber na memória
            # default_value: o pixel sem dado entra como 255, para saber quanto do imóvel o mapa cobre
            r = exact_extract(caminho, g.iloc[i:i + lote], ["unique(default_value=255)", "frac(default_value=255)"],
                              output="pandas")
            uu += list(r.iloc[:, 0])
            ff += list(r.iloc[:, 1])
    mata, coberto = np.full(len(g), np.nan), np.zeros(len(g))
    for k, (u, f) in enumerate(zip(uu, ff)):
        u, f = np.asarray(u), np.asarray(f)
        validos = u != bases.SEM_DADO
        if nativa is not None:            # MapBiomas: 0 é fora do Estado
            validos &= u != 0
        tot = f[validos].sum()
        if tot <= 0:
            continue
        sim = np.isin(u, list(nativa)) if nativa is not None else u == 1
        mata[k] = f[validos & sim].sum() / tot
        coberto[k] = tot * dentro[k]
    return mata, coberto


def _mapas(car, log):
    arqs = {b.chave: bases.arquivo(b.chave) for b in bases.MAPAS_DE_MATA}
    por_ano = usosolo.arquivos_por_ano()
    arqs["mapbiomas_2008"] = por_ano.get(2008, [None])[0]
    linhas = []
    for mapa, arq in arqs.items():
        if not arq:
            log(f"{mapa}: arquivo não encontrado, fica de fora")
            continue
        t = time.time()
        nat = usosolo.NATIVA if mapa.startswith("mapbiomas") else None
        frac, cob = _fracao(arq, car, nat)
        for cod, a, f, c in zip(car.cod_imovel, car.area_calc, frac, cob):
            if not np.isnan(f):
                linhas.append((cod, mapa, round(float(f * a * c), 3), round(100 * float(f), 2), round(100 * float(c), 1)))
        log(f"{mapa}: {int((~np.isnan(frac)).sum())} imóveis em {time.time() - t:.0f} s")
    return linhas, arqs


def _prodes(car):
    import geopandas as gpd
    import pyogrio
    p = pyogrio.read_dataframe(fontes._copia_prodes(), columns=["year", "bioma"], where="year >= 2008")
    p = p.set_crs(4326, allow_override=True).to_crs(ALBERS)
    p["geometry"] = _so_poligonos(p.geometry.make_valid())
    c = car[["cod_imovel", "geometry"]].to_crs(ALBERS)
    j = gpd.sjoin(c, p, predicate="intersects")
    out = {}
    pg = p.geometry
    for cg, cod, ip, ano, bioma in zip(j.geometry, j.cod_imovel, j.index_right, j.year, j.bioma):
        a = cg.intersection(pg.loc[ip]).area / 1e4
        if a > 0:
            k = (cod, int(ano), bioma)
            out[k] = out.get(k, 0.0) + a
    return [(k[0], k[1], k[2], round(v, 3)) for k, v in out.items()]


def _embargos(car, log):
    import geopandas as gpd
    import pandas as pd
    partes = []
    for orgao, campos in (("Ibama", ("num_tad", "serie_tad", "dat_embargo", "qtd_area_embargada")),
                          ("ICMBio", ("numero_ai", "serie", "data_auto", None))):
        try:
            g = fontes.arcgis(fontes.CAMADAS_RESTRICAO[f"Embargo {orgao}"], bases.REGIAO)
        except Exception as e:  # noqa: BLE001 — servidor do Ibama fora: o resto do banco segue
            log(f"embargos {orgao}: não lidos ({str(e)[:80]})")
            continue
        if g.empty:
            continue
        num, serie, data, area = campos
        d = pd.DataFrame({
            "id": [f"{orgao}-{o}" for o in g["objectid"]], "orgao": orgao,
            "numero": [f"{n}{s or ''}".strip() for n, s in zip(g[num], g[serie])],
            "data": [dt.datetime.fromtimestamp(v / 1000, dt.timezone.utc).date().isoformat() if pd.notna(v) else None
                     for v in g[data]],
            "municipio": g["municipio"], "uf": g["uf"],
            "area_ha": g[area] if area else None})
        partes.append(gpd.GeoDataFrame(d, geometry=g.geometry.make_valid().values, crs=4326))
    if not partes:
        return [], []
    e = gpd.GeoDataFrame(pd.concat(partes, ignore_index=True), crs=4326)
    pt = e.geometry.representative_point()
    linhas = [(r.id, r.orgao, r.numero, r.data, r.municipio, r.uf,
               None if pd.isna(r.area_ha) else float(r.area_ha), p.x, p.y) for r, p in zip(e.itertuples(), pt)]
    j = gpd.sjoin(e[["id", "geometry"]], car[["cod_imovel", "geometry"]], predicate="intersects")
    return linhas, sorted(set(zip(j["id"], j["cod_imovel"])))


def _municipios(car, arqs, log):
    """Contas na união dos imóveis de cada município: cada hectare entra uma vez, mesmo com sobreposição."""
    import geopandas as gpd
    c = car.to_crs(ALBERS)
    grupos = c.groupby("municipio")
    uniao = gpd.GeoDataFrame({"municipio": list(grupos.groups)},
                             geometry=[g.geometry.union_all() for _, g in grupos], crs=ALBERS)
    uniao["area_uniao"] = uniao.area / 1e4
    soma = grupos["area_calc"].sum()
    n = grupos.size()
    linhas = []
    for mapa, arq in arqs.items():
        if not arq:
            continue
        nat = usosolo.NATIVA if mapa.startswith("mapbiomas") else None
        frac, cob = _fracao(arq, uniao.to_crs(4326), nat)
        for m, a, f, cb in zip(uniao.municipio, uniao.area_uniao, frac, cob):
            if not np.isnan(f):
                linhas.append((m, mapa, int(n[m]), round(float(soma[m]), 1), round(float(a), 1),
                               round(float(f * a * cb), 1), round(100 * float(f), 2)))
    log(f"municípios: {len(uniao)}")
    return linhas


def montar(caminho: str | None = None, log=print) -> dict:
    t0 = time.time()
    car = _carregar_car()
    log(f"imóveis: {len(car)}")
    mata, arqs = _mapas(car, log)
    prodes = _prodes(car)
    log(f"PRODES: {len(prodes)} pedaços de desmatamento dentro de imóveis")
    emb, emb_im = _embargos(car, log)
    log(f"embargos: {len(emb)}, ligados a {len(set(c for _, c in emb_im))} imóveis")
    mun = _municipios(car, arqs, log)
    pt = car.geometry.representative_point()
    imoveis = [(r.cod_imovel, r.municipio, None if r.cod_municipio_ibge is None else int(r.cod_municipio_ibge),
                r.area, round(float(r.area_calc), 3), r.m_fiscal, r.status_imovel, r.condicao, r.tipo_imovel, p.x, p.y)
               for r, p in zip(car.itertuples(), pt)]
    destino = caminho or arquivo()
    tmp = destino + ".novo"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = conectar(tmp)
    with con:
        con.executemany("INSERT INTO imoveis VALUES (?,?,?,?,?,?,?,?,?,?,?)", imoveis)
        con.executemany("INSERT INTO mata_imovel VALUES (?,?,?,?,?)", mata)
        con.executemany("INSERT INTO prodes_imovel VALUES (?,?,?,?)", prodes)
        con.executemany("INSERT INTO embargos VALUES (?,?,?,?,?,?,?,?,?)", emb)
        con.executemany("INSERT INTO embargo_imovel VALUES (?,?)", emb_im)
        con.executemany("INSERT INTO municipios VALUES (?,?,?,?,?,?,?)", mun)
        con.executemany("INSERT INTO sobre VALUES (?,?)", [
            ("montado_em", dt.datetime.now().isoformat(timespec="seconds")),
            ("mapas", ",".join(k for k, v in arqs.items() if v)),
            ("mata_declarada_car", "pendente: servidor do CAR fora"),
            ("area", "hectares em Albers do IBGE; imóveis sobrepostos contam duas vezes em somas de imóveis")])
        for i in ("mata_imovel(mapa)", "prodes_imovel(cod_imovel)", "embargo_imovel(cod_imovel)", "imoveis(municipio)"):
            con.execute(f"CREATE INDEX IF NOT EXISTS ix_{i.split('(')[0]}_{i.split('(')[1][:-1]} ON {i}")
    con.close()
    os.replace(tmp, destino)
    r = {"imoveis": len(imoveis), "mata": len(mata), "prodes": len(prodes), "embargos": len(emb),
         "municipios": len(mun), "segundos": round(time.time() - t0)}
    log(str(r))
    return r


if __name__ == "__main__":
    montar()
