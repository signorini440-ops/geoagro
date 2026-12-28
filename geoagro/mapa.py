"""Mapa para achar o CAR: busca na cópia local dos CARs da região (cache_car/car_oeste_sp.gpkg)."""
from __future__ import annotations

import json
import os
import re
import threading

from . import fontes

SITUACAO = {"AT": "Ativo", "PE": "Pendente", "SU": "Suspenso", "CA": "Cancelado"}
_CODIGO = re.compile(r"^[A-Z]{2}-\d{7}-[0-9A-Z]{4,40}$")
LIMITE_CAIXA = 800      # contornos mandados de uma vez para a tela
_trava = threading.Lock()
_municipios: list | None = None


def _arq() -> str | None:
    a = fontes._copia_car()
    return a if os.path.exists(a) else None


def _ler(bbox, colunas=("cod_imovel", "municipio", "area", "condicao", "status_imovel"), max_linhas=None):
    import pyogrio
    a = _arq()
    if a is None:
        return None
    g = pyogrio.read_dataframe(a, bbox=tuple(bbox), columns=list(colunas), max_features=max_linhas)
    return g if g.crs else g.set_crs(4326)


def no_ponto(lon: float, lat: float) -> list[dict] | None:
    """Imóveis do CAR que contêm o ponto, do menor para o maior. None se não há cópia."""
    from shapely.geometry import Point
    d = 0.0005
    g = _ler((lon - d, lat - d, lon + d, lat + d))
    if g is None:
        return None
    g = g[g.geometry.intersects(Point(lon, lat))]
    if g.empty:
        return []
    return _lista(g)


def pelo_codigo(cod: str) -> list[dict] | None:
    """O imóvel com esse código (lista vazia se não está na cópia da região). None se não há cópia."""
    import geopandas as gpd
    import pyogrio
    a = _arq()
    if a is not None and _CODIGO.match(cod):
        g = pyogrio.read_dataframe(a, where=f"cod_imovel = '{cod}'")
        if not g.empty:
            return _lista(g if g.crs else g.set_crs(4326))
    # fora da região: a ficha guarda o limite de cada imóvel que já consultou
    solto = os.path.join(os.path.dirname(fontes._copia_car()), f"{cod}.geojson")
    if _CODIGO.match(cod) and os.path.exists(solto):
        g = gpd.read_file(solto)
        if not g.empty and {"municipio", "status_imovel", "condicao"} <= set(g.columns):
            return _lista(g)
    return None if a is None else []


def _lista(g) -> list[dict]:
    ha = g.to_crs(5880).area / 1e4
    g = g.assign(ha=ha).sort_values("ha")
    return [{"car": r.cod_imovel, "municipio": r.municipio, "area_ha": round(float(r.ha), 2),
             "situacao": SITUACAO.get(r.status_imovel, r.status_imovel), "condicao": r.condicao,
             "geometria": json.loads(_geojson(r.geometry))} for r in g.itertuples()]


def _geojson(geom) -> str:
    import shapely
    return shapely.to_geojson(geom)


def na_caixa(bbox) -> dict | None:
    """Contornos dos imóveis na área vista (simplificados). Se forem muitos, devolve só a contagem."""
    import shapely
    g = _ler(bbox, colunas=("cod_imovel",), max_linhas=LIMITE_CAIXA + 1)
    if g is None:
        return None
    if len(g) > LIMITE_CAIXA:
        return {"type": "FeatureCollection", "features": [], "muitos": True}
    geoms = shapely.simplify(g.geometry.values, 0.00005, preserve_topology=True)
    feats = [{"type": "Feature", "properties": {"car": c}, "geometry": json.loads(shapely.to_geojson(s))}
             for c, s in zip(g.cod_imovel, geoms)]
    return {"type": "FeatureCollection", "features": feats, "muitos": False}


def municipios() -> list[dict]:
    """Municípios da cópia com o centro da área dos seus imóveis (para o menu 'ir para')."""
    global _municipios
    with _trava:
        if _municipios is None:
            import pyogrio
            a = _arq()
            if a is None:
                return []
            g = pyogrio.read_dataframe(a, columns=["municipio"])
            b = g.geometry.bounds.assign(m=g.municipio.values)
            r = b.groupby("m").agg(x0=("minx", "median"), y0=("miny", "median"), x1=("maxx", "median"),
                                   y1=("maxy", "median"), n=("minx", "size"))
            _municipios = [{"nome": m, "lon": round(float(v.x0 + v.x1) / 2, 4), "lat": round(float(v.y0 + v.y1) / 2, 4),
                            "n": int(v.n)} for m, v in r.iterrows() if m and v.n >= 5]
            _municipios.sort(key=lambda x: x["nome"])
        return _municipios
