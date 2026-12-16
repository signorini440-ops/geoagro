"""Cálculos sobre o imóvel: áreas, sobreposições, desmatamento por ano.

Funções puras (sem rede), para serem testadas com dados de exemplo.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import geopandas as gpd
import pandas as pd

# Albers equivalente para o Brasil (preserva área). Usado em todo cálculo de hectares.
ALBERS_BR = ("+proj=aea +lat_0=-12 +lon_0=-54 +lat_1=-2 +lat_2=-22 "
             "+x_0=5000000 +y_0=10000000 +ellps=GRS80 +units=m +no_defs")

# Ano PRODES N cobre ago/(N-1) a jul/N. Marco do Código Florestal: 22/07/2008.
# Logo, ano PRODES >= 2009 é desmatamento detectado depois do marco.
ANO_MARCO_2008 = 2009


def area_ha(gdf: gpd.GeoDataFrame) -> pd.Series:
    if gdf.empty:
        return pd.Series(dtype=float)
    return gdf.to_crs(ALBERS_BR).area / 10_000


def recortar(imovel: gpd.GeoDataFrame, camada: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Parte da camada que cai dentro do imóvel, com a área em ha."""
    if camada.empty:
        out = camada.copy()
        out["area_ha"] = []
        return out
    geom = imovel.geometry.union_all() if hasattr(imovel.geometry, "union_all") else imovel.unary_union
    camada = camada.copy()
    camada["geometry"] = camada.geometry.make_valid()
    hits = camada[camada.intersects(geom)].copy()
    if hits.empty:
        hits["area_ha"] = []
        return hits
    hits["geometry"] = hits.geometry.intersection(geom)
    hits = hits[~hits.geometry.is_empty]
    hits["area_ha"] = area_ha(hits)
    return hits


@dataclass
class Checagem:
    nome: str
    consultado: bool
    encontrados: int = 0
    area_ha: float = 0.0
    detalhes: list[str] = field(default_factory=list)

    @property
    def situacao(self) -> str:
        if not self.consultado:
            return "NÃO CONSULTADO"
        if self.encontrados == 0:
            return "Nada encontrado"
        return f"ATENÇÃO: {self.encontrados} ocorrência(s), {self.area_ha:.2f} ha".replace(".", ",")


def checar_sobreposicao(nome, imovel, camada, min_ha=0.01, descrever=None) -> Checagem:
    if camada is None:
        return Checagem(nome, consultado=False)
    r = recortar(imovel, camada)
    r = r[r["area_ha"] >= min_ha] if not r.empty else r
    c = Checagem(nome, True, len(r), float(r["area_ha"].sum()) if not r.empty else 0.0)
    if descrever and not r.empty:
        c.detalhes = [descrever(row) for _, row in r.iterrows()]
    return c


def prodes_por_ano(imovel, prodes_gdf) -> pd.DataFrame:
    """Hectares de desmatamento PRODES dentro do imóvel, por ano."""
    r = recortar(imovel, prodes_gdf)
    if r.empty:
        return pd.DataFrame(columns=["ano", "area_ha", "apos_marco_2008"])
    r = r[r["area_ha"] >= 0.01]
    t = r.groupby("year", as_index=False)["area_ha"].sum().rename(columns={"year": "ano"})
    t["ano"] = t["ano"].astype(int)
    t["apos_marco_2008"] = t["ano"] >= ANO_MARCO_2008
    return t.sort_values("ano").reset_index(drop=True)


def vizinhos_sobrepostos(imovel, vizinhos, min_ha=0.1) -> pd.DataFrame:
    """Outros CARs que invadem o polígono do imóvel."""
    r = recortar(imovel, vizinhos)
    if r.empty:
        return pd.DataFrame(columns=["cod_imovel", "area_ha", "pct"])
    total = float(area_ha(imovel).sum())
    r = r[r["area_ha"] >= min_ha]
    out = r[["cod_imovel", "area_ha"]].copy()
    out["pct"] = out["area_ha"] / total * 100
    return out.sort_values("area_ha", ascending=False).reset_index(drop=True)


def classes_ndvi(ndvi, pixel_ha: float) -> pd.DataFrame:
    """Divide o índice de vegetação em faixas e devolve hectares de cada uma."""
    import numpy as np
    v = ndvi[np.isfinite(ndvi)]
    faixas = [
        ("Solo exposto / água / construção", -1.0, 0.2),
        ("Vegetação rala (pasto seco, palhada)", 0.2, 0.4),
        ("Vegetação média (pasto, lavoura)", 0.4, 0.6),
        ("Vegetação densa (mata, cana, lavoura vigorosa)", 0.6, 1.01),
    ]
    linhas = []
    for nome, a, b in faixas:
        n = int(((v >= a) & (v < b)).sum())
        linhas.append({"faixa": nome, "area_ha": n * pixel_ha})
    df = pd.DataFrame(linhas)
    tot = df["area_ha"].sum()
    df["pct"] = df["area_ha"] / tot * 100 if tot else 0
    return df


LIMIAR_VEG_DENSA = 0.55  # NDVI Landsat na estação seca: mata e capoeira ficam acima; pasto seco abaixo


def comparar_vegetacao(ndvi_antes, ndvi_depois, pixel_ha: float, dentro=None, limiar=LIMIAR_VEG_DENSA) -> dict:
    """Compara vegetação densa entre duas datas, pixel a pixel, só onde as duas imagens estão limpas."""
    import numpy as np
    ok = np.isfinite(ndvi_antes) & np.isfinite(ndvi_depois)
    if dentro is not None:
        total = int(dentro.sum())
        ok &= dentro
    else:
        total = int(ok.size)
    a = (ndvi_antes >= limiar) & ok
    d = (ndvi_depois >= limiar) & ok
    return {
        "densa_antes_ha": float(a.sum() * pixel_ha),
        "densa_depois_ha": float(d.sum() * pixel_ha),
        "perda_ha": float((a & ~d).sum() * pixel_ha),
        "ganho_ha": float((~a & d).sum() * pixel_ha),
        "sem_dado_pct": float(100 * (1 - ok.sum() / total)) if total else 100.0,
        "limiar": limiar,
    }
