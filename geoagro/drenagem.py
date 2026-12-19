"""Córregos e nascentes tirados do relevo (Copernicus DEM 30 m).

A base de rios do Ibama é regional e deixa de fora córregos pequenos. Aqui o
caminho da água é calculado pelo relevo: preenche buracos falsos (priority-flood),
acha a direção de descida de cada célula (D8) e soma a área que escoa por ela.
Onde essa área passa do limite, nasce um córrego; o ponto mais alto de cada
córrego é uma nascente provável.

Limites: o Copernicus é modelo de superfície (inclui copa de árvore), tem 30 m
e o limite de área é uma escolha. O resultado é "provável" e precisa de
conferência em campo ou em imagem pelo responsável técnico.
"""
from __future__ import annotations

import heapq
import math

import numpy as np

DEM_URL = ("https://copernicus-dem-30m.s3.amazonaws.com/"
           "Copernicus_DSM_COG_10_{ns}{lat:02d}_00_{ew}{lon:03d}_00_DEM/"
           "Copernicus_DSM_COG_10_{ns}{lat:02d}_00_{ew}{lon:03d}_00_DEM.tif")

LIMITE_HA = 20.0  # área de contribuição (ha) a partir da qual se marca córrego
MARGEM_GRAUS = 0.02  # ~2 km em volta: água que vem de fora do imóvel

# 8 vizinhos: (dl, dc)
_VIZ = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]



def _xy(t, col, lin):
    """Coluna/linha da grade -> coordenada (funciona em qualquer versão do affine)."""
    return (t.a * col + t.b * lin + t.c, t.d * col + t.e * lin + t.f)

def preencher(z: np.ndarray) -> np.ndarray:
    """Priority-flood com pequena inclinação (Barnes et al. 2014): tira buracos falsos
    e garante descida até a borda. Células com nan contam como borda (saída)."""
    nl, nc = z.shape
    f = z.copy()
    feito = np.zeros(z.shape, bool)
    fila: list = []
    cont = 0
    for i in range(nl):
        for j in range(nc):
            borda = i in (0, nl - 1) or j in (0, nc - 1)
            if not borda and np.isnan(z[i, j]):
                borda = True
            if borda:
                if np.isnan(f[i, j]):
                    f[i, j] = -1e9
                heapq.heappush(fila, (f[i, j], cont, i, j)); cont += 1
                feito[i, j] = True
    while fila:
        h, _, i, j = heapq.heappop(fila)
        for di, dj in _VIZ:
            a, b = i + di, j + dj
            if 0 <= a < nl and 0 <= b < nc and not feito[a, b]:
                feito[a, b] = True
                novo = f[a, b]
                if np.isnan(novo) or novo <= h:
                    novo = h + 1e-4
                f[a, b] = novo
                heapq.heappush(fila, (novo, cont, a, b)); cont += 1
    return f


def direcoes(f: np.ndarray, dx: float, dy: float) -> np.ndarray:
    """Índice (0-7) do vizinho de maior declive; -1 onde não há descida (borda)."""
    nl, nc = f.shape
    pad = np.pad(f, 1, constant_values=np.inf)
    melhor = np.zeros(f.shape)
    d = np.full(f.shape, -1, np.int8)
    for k, (di, dj) in enumerate(_VIZ):
        dist = math.hypot(di * dy, dj * dx)
        viz = pad[1 + di:1 + di + nl, 1 + dj:1 + dj + nc]
        decl = (f - viz) / dist
        m = decl > melhor
        melhor[m] = decl[m]
        d[m] = k
    return d


def acumular(f: np.ndarray, d: np.ndarray) -> np.ndarray:
    """Número de células que escoam por cada célula (inclui ela mesma)."""
    nl, nc = f.shape
    acc = np.ones(f.size)
    ordem = np.argsort(-f, axis=None, kind="stable")
    dl = np.array([v[0] for v in _VIZ]); dc = np.array([v[1] for v in _VIZ])
    df = d.ravel()
    for idx in ordem:
        k = df[idx]
        if k < 0:
            continue
        i, j = divmod(int(idx), nc)
        a, b = i + dl[k], j + dc[k]
        if 0 <= a < nl and 0 <= b < nc:
            acc[a * nc + b] += acc[idx]
    return acc.reshape(f.shape)


def corregos(z: np.ndarray, dx: float, dy: float, limite_ha: float = LIMITE_HA):
    """Devolve (mascara_corrego, nascentes [(i, j)], acc_ha, direcoes)."""
    f = preencher(z)
    d = direcoes(f, dx, dy)
    acc_ha = acumular(f, d) * dx * dy / 10_000
    rio = acc_ha >= limite_ha
    # na borda a água não tem para onde sair e corre ao longo dela: artefato, descarta
    rio[:2, :] = rio[-2:, :] = False
    rio[:, :2] = rio[:, -2:] = False
    # nascente: célula de córrego sem nenhum vizinho de córrego que escoe para ela
    nl, nc = z.shape
    recebe = np.zeros(z.shape, bool)
    ii, jj = np.nonzero(rio & (d >= 0))
    for i, j in zip(ii, jj):
        di, dj = _VIZ[d[i, j]]
        a, b = i + di, j + dj
        if 0 <= a < nl and 0 <= b < nc:
            recebe[a, b] = True
    nasc = [(int(i), int(j)) for i, j in zip(*np.nonzero(rio & ~recebe))]
    return rio, nasc, acc_ha, d


def linhas(rio: np.ndarray, d: np.ndarray, transform):
    """Córregos como lista de LineStrings (centro das células), em coordenadas do transform."""
    from shapely.geometry import LineString
    nl, nc = rio.shape
    out = []
    for i, j in zip(*np.nonzero(rio & (d >= 0))):
        di, dj = _VIZ[d[i, j]]
        a, b = i + di, j + dj
        if 0 <= a < nl and 0 <= b < nc and rio[a, b]:
            p = _xy(transform, j + 0.5, i + 0.5)
            q = _xy(transform, b + 0.5, a + 0.5)
            out.append(LineString([p, q]))
    return out


def _nome_tile(lat: int, lon: int) -> str:
    """Tiles têm o nome do canto inferior-esquerdo: S23_W052 cobre -23..-22 e -52..-51."""
    return DEM_URL.format(ns="N" if lat >= 0 else "S", lat=abs(lat), ew="E" if lon >= 0 else "W", lon=abs(lon))


def baixar_dem(bounds_4326, margem=MARGEM_GRAUS):
    """Recorte do Copernicus DEM 30 m (cópia oficial na AWS Open Data). Devolve (z, transform)."""
    import rasterio
    from rasterio.merge import merge
    from rasterio.windows import from_bounds
    x0, y0, x1, y1 = bounds_4326
    x0, y0, x1, y1 = x0 - margem, y0 - margem, x1 + margem, y1 + margem
    urls = [_nome_tile(lat, lon) for lat in range(math.floor(y0), math.floor(y1) + 1)
            for lon in range(math.floor(x0), math.floor(x1) + 1)]
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY="3",
                      GDAL_HTTP_TIMEOUT="60"):
        abertos = [rasterio.open("/vsicurl/" + u) for u in urls]
        try:
            if len(abertos) == 1:
                s = abertos[0]
                w = from_bounds(x0, y0, x1, y1, s.transform)
                z = s.read(1, window=w, boundless=True, fill_value=np.nan).astype("f8")
                t = s.window_transform(w)
            else:
                arr, t = merge(abertos, bounds=(x0, y0, x1, y1), nodata=np.nan)
                z = arr[0].astype("f8")
        finally:
            for s in abertos:
                s.close()
    return z, t


def corregos_imovel(imovel, limite_ha: float = LIMITE_HA, dem=None):
    """Córregos prováveis perto do imóvel e nascentes prováveis dentro dele (EPSG:4326).

    `dem` = (z, transform) já lido (para testes); senão baixa o Copernicus.
    Devolve dict(linhas=GeoDataFrame, nascentes=GeoDataFrame, limite_ha=...).
    """
    import geopandas as gpd
    from shapely.geometry import Point, box
    im = imovel.to_crs(4326)
    z, t = dem if dem is not None else baixar_dem(tuple(im.total_bounds))
    if np.isnan(z).all():
        raise ValueError("relevo sem dados")
    lat = float(im.total_bounds[1] + im.total_bounds[3]) / 2
    dy = abs(t.e) * 111_320
    dx = abs(t.a) * 111_320 * math.cos(math.radians(lat))
    rio, nasc, _, d = corregos(z, dx, dy, limite_ha)
    geom = im.union_all()
    perto = box(*geom.buffer(0.005).bounds)
    ls = [l for l in linhas(rio, d, t) if l.intersects(perto)]
    pts = [Point(_xy(t, j + 0.5, i + 0.5)) for i, j in nasc]
    pts = [p for p in pts if geom.contains(p)]
    return {"linhas": gpd.GeoDataFrame(geometry=ls, crs=4326),
            "nascentes": gpd.GeoDataFrame(geometry=pts, crs=4326),
            "limite_ha": limite_ha}
