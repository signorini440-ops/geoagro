"""Uso do solo por ano a partir dos mapas do MapBiomas baixados da plataforma.

Os arquivos ficam numa pasta (padrão: /mnt/project-files/geoagro/mapbiomas, ou a variável
GEOAGRO_MAPBIOMAS), com o ano no começo do nome, como a plataforma entrega:
"2008_coverage_....tif" (+ ".tif.aux.xml" com os nomes das classes).
"""
from __future__ import annotations

import glob
import os
import re

import numpy as np
import pandas as pd

PASTA_PADRAO = "/mnt/project-files/geoagro/mapbiomas"

# Vegetação nativa (formações naturais) na legenda do MapBiomas.
NATIVA = {1, 3, 4, 5, 6, 49, 10, 11, 12, 13, 29, 32, 50}

# Nomes curtos para quando o .aux.xml não vier junto.
NOMES = {
    3: "Formação Florestal", 4: "Formação Savânica", 5: "Mangue", 6: "Floresta Alagável",
    9: "Silvicultura", 11: "Campo Alagado e Área Pantanosa", 12: "Formação Campestre",
    15: "Pastagem", 20: "Cana", 21: "Mosaico de Usos", 24: "Área Urbanizada",
    25: "Outras Áreas não Vegetadas", 30: "Mineração", 31: "Aquicultura", 33: "Rio, Lago e Oceano",
    39: "Soja", 40: "Arroz", 41: "Outras Lavouras Temporárias", 46: "Café", 47: "Citrus",
    48: "Outras Lavouras Perenes", 49: "Restinga Arbórea", 62: "Algodão",
}


def pasta() -> str:
    return os.environ.get("GEOAGRO_MAPBIOMAS", PASTA_PADRAO)


def arquivos_por_ano(diretorio: str | None = None) -> dict[int, list[str]]:
    """Ano -> lista de .tif daquele ano (pode haver vários recortes)."""
    out: dict[int, list[str]] = {}
    for p in glob.glob(os.path.join(diretorio or pasta(), "**", "*.tif"), recursive=True):
        m = re.match(r"(\d{4})_", os.path.basename(p))
        if m:
            out.setdefault(int(m.group(1)), []).append(p)
    return out


def nomes_classes(tif: str) -> dict[int, str]:
    nomes = dict(NOMES)
    aux = tif + ".aux.xml"
    if os.path.exists(aux) and os.path.getsize(aux) < 1_000_000:
        # leitura simples por texto: o arquivo vem de fora, não usamos parser XML
        txt = open(aux, encoding="utf-8", errors="replace").read()
        bloco = re.search(r"<CategoryNames>(.*?)</CategoryNames>", txt, re.S)
        if bloco:
            cats = re.findall(r"<Category\s*/>|<Category>(.*?)</Category>", bloco.group(1), re.S)
            for i, c in enumerate(cats):
                if c and c.strip():
                    nomes[i] = c.strip()
    return nomes


def _ler(tif, geom_4326):
    """Recorte do mapa no imóvel: (classes, área do pixel em ha) ou None se não cobre."""
    import geopandas as gpd
    import rasterio
    from rasterio.features import geometry_mask
    from rasterio.windows import from_bounds
    from shapely.geometry import box

    with rasterio.open(tif) as src:
        g = gpd.GeoSeries([geom_4326], crs=4326).to_crs(src.crs).iloc[0]
        if not box(*src.bounds).contains(g):
            return None
        win = from_bounds(*g.bounds, transform=src.transform).round_offsets().round_lengths()
        arr = src.read(1, window=win, boundless=True, fill_value=0)
        t = src.window_transform(win)
        dentro = geometry_mask([g], out_shape=arr.shape, transform=t, invert=True)
        if src.crs.is_geographic:
            lat = (g.bounds[1] + g.bounds[3]) / 2
            px_ha = abs(t.a) * 111_320 * np.cos(np.radians(lat)) * abs(t.e) * 110_574 / 10_000
        else:
            px_ha = abs(t.a * t.e) / 10_000
        return arr, dentro, px_ha, t, src.crs


def tabela(classes_por_ano: dict[int, np.ndarray], dentro: np.ndarray, px_ha: float,
           nomes: dict[int, str]) -> pd.DataFrame:
    """Hectares por classe em cada ano (colunas = anos)."""
    linhas = {}
    for ano, arr in classes_por_ano.items():
        v = arr[dentro]
        cods, n = np.unique(v[v > 0], return_counts=True)
        for c, k in zip(cods, n):
            linhas.setdefault(int(c), {})[ano] = k * px_ha
    df = pd.DataFrame.from_dict(linhas, orient="index").fillna(0.0)
    if df.empty:
        return df
    df = df[sorted(df.columns)]
    df.insert(0, "classe", [nomes.get(c, f"Classe {c}") for c in df.index])
    df["nativa"] = [c in NATIVA for c in df.index]
    return df.sort_values(df.columns[-2], ascending=False)


def conversao_nativa(antes: np.ndarray, depois: np.ndarray, dentro: np.ndarray, px_ha: float) -> dict:
    """Vegetação nativa no ano antigo que virou uso (ou o contrário) no ano recente."""
    validos = dentro & (antes > 0) & (depois > 0)
    na = np.isin(antes, list(NATIVA)) & validos
    nd = np.isin(depois, list(NATIVA)) & validos
    return {
        "nativa_antes_ha": float(na.sum() * px_ha),
        "nativa_depois_ha": float(nd.sum() * px_ha),
        "perdida_ha": float((na & ~nd).sum() * px_ha),
        "recuperada_ha": float((~na & nd).sum() * px_ha),
    }


def analisar(geom_4326, ano_antes=2008, diretorio=None) -> dict | None:
    """Uso do solo do imóvel em 2008 e no ano mais recente disponível. None se não houver mapa."""
    por_ano = arquivos_por_ano(diretorio)
    if ano_antes not in por_ano or len(por_ano) < 2:
        return None
    ano_depois = max(por_ano)
    lidos = {}
    for ano in (ano_antes, ano_depois):
        for tif in por_ano[ano]:
            r = _ler(tif, geom_4326)
            if r is not None:
                lidos[ano] = (tif, *r)
                break
    if len(lidos) < 2:
        return None
    (tif_a, a, dentro, px_ha, transf, crs), (_, b, *_resto) = lidos[ano_antes], lidos[ano_depois]
    if a.shape != b.shape:
        return None
    nomes = nomes_classes(tif_a)
    t = tabela({ano_antes: a, ano_depois: b}, dentro, px_ha, nomes)
    return {
        "ano_antes": ano_antes, "ano_depois": ano_depois,
        "tabela": t.reset_index(names="codigo").to_dict("records"),
        "conversao": conversao_nativa(a, b, dentro, px_ha),
        "_mapas": (a, b, dentro, nomes),
        "_grade": (transf, crs, px_ha),
    }
