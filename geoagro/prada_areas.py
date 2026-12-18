"""Áreas do rascunho do PRADA como polígonos (KML) para abrir no Google Earth/QGIS
e lançar no SiCAR-SP (módulo PRA/AgroLegal), uma linha por área."""
from __future__ import annotations

import geopandas as gpd
import numpy as np
from rasterio.features import shapes
from shapely.geometry import shape

from .analise import ALBERS_BR

MIN_HA = 0.05   # pedaços menores que isso são ruído de pixel
JUNTAR_M = 100  # pedaços do mesmo tipo a menos disso viram uma área só (um formulário no SiCAR-SP)


def poligonos(px_app: np.ndarray, sug: np.ndarray, transform, crs, app_geom=None) -> gpd.GeoDataFrame:
    """Uma linha por área (pedaços próximos juntos): APP a recompor e Reserva Legal sugerida.

    `app_geom` (Albers): faixa de APP exata; recorta os pixels da APP, que passam da faixa."""
    linhas = []
    for tipo, m in (("APP a recompor", px_app), ("Reserva Legal sugerida", sug & ~px_app)):
        if not m.any():
            continue
        partes = [shape(g) for g, v in shapes(m.astype(np.uint8), mask=m, transform=transform) if v == 1]
        if not partes:
            continue
        g = gpd.GeoDataFrame(geometry=partes, crs=crs).dissolve().to_crs(ALBERS_BR)
        if tipo.startswith("APP") and app_geom is not None:
            g = g.clip(app_geom)
        g = g.explode(index_parts=False)
        g = g[g.geom_type.isin(["Polygon", "MultiPolygon"])]
        g = g[g.area / 10_000 >= MIN_HA]
        if g.empty:
            continue
        grupos = gpd.GeoDataFrame(geometry=list(getattr(u := g.buffer(JUNTAR_M / 2).union_all(), "geoms", [u])),
                                  crs=ALBERS_BR)
        grupos["grupo"] = range(len(grupos))
        g = gpd.sjoin(g, grupos, predicate="within", how="left").dissolve(by="grupo").reset_index()
        g["tipo"] = tipo
        linhas.append(g[["tipo", "geometry"]].to_crs(crs))
    if not linhas:
        return gpd.GeoDataFrame({"id": [], "tipo": [], "area_ha": []}, geometry=[], crs=4326)
    g = gpd.GeoDataFrame(np.concatenate([x.values for x in linhas]), columns=["tipo", "geometry"],
                         geometry="geometry", crs=crs)
    g["area_ha"] = g.to_crs(ALBERS_BR).area / 10_000
    g = g[g["area_ha"] >= MIN_HA].sort_values(["tipo", "area_ha"], ascending=[True, False]).reset_index(drop=True)
    pref = {"APP a recompor": "APP", "Reserva Legal sugerida": "RL"}
    cont: dict[str, int] = {}
    ids = []
    for t in g["tipo"]:
        cont[t] = cont.get(t, 0) + 1
        ids.append(f"{pref[t]}-{cont[t]:02d}")
    g.insert(0, "id", ids)
    g = g.to_crs(4326)
    c = g.to_crs(ALBERS_BR).centroid.to_crs(4326)
    g["lat"], g["lon"] = c.y.round(6), c.x.round(6)
    return g


def gravar_kml(g: gpd.GeoDataFrame, caminho: str) -> str:
    """Grava KML (Google Earth); se o KML não existir na máquina, grava GeoJSON."""
    import pyogrio
    out = g.copy()
    out["Name"] = out["id"]
    out["Description"] = [f"{t} - {a:.2f} ha".replace(".", ",") for t, a in zip(out["tipo"], out["area_ha"])]
    out = out[["Name", "Description", "tipo", "area_ha", "geometry"]]
    if "KML" in pyogrio.list_drivers(write=True):
        pyogrio.write_dataframe(out, caminho, driver="KML")
        return caminho
    alt = caminho.rsplit(".", 1)[0] + ".geojson"
    pyogrio.write_dataframe(out, alt, driver="GeoJSON")
    return alt
