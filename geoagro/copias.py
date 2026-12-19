"""Baixa (ou atualiza) as cópias locais do CAR e do PRODES da região.

Com elas a ficha sai mesmo quando o servidor do CAR ou o INPE caem.
Uso: python -m geoagro.copias [--so car|prodes]
Destino: variáveis GEOAGRO_CAR_LOCAL e GEOAGRO_PRODES_LOCAL (ver fontes.py).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import time

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio

from . import fontes

# Oeste Paulista / Pontal do Paranapanema (com folga)
REGIAO = (-53.2, -23.0, -50.3, -21.0)


def _gravar(g: gpd.GeoDataFrame, arq: str, camada: str):
    os.makedirs(os.path.dirname(arq) or ".", exist_ok=True)
    tmp = arq[:-5] + ".novo.gpkg" if arq.endswith(".gpkg") else arq + ".novo"
    if os.path.exists(tmp):
        os.remove(tmp)
    pyogrio.write_dataframe(g, tmp, layer=camada, driver="GPKG", metadata={
        "cobertura": ",".join(str(v) for v in REGIAO), "baixado_em": dt.date.today().strftime("%d/%m/%Y")})
    os.replace(tmp, arq)  # só troca a cópia antiga quando a nova está inteira


def baixar_prodes(arq: str | None = None, passo=0.5, log=print):
    arq = arq or fontes._copia_prodes()
    x0, y0, x1, y1 = REGIAO
    partes = []
    for x in np.arange(x0, x1, passo):
        for y in np.arange(y0, y1, passo):
            b = (x, y, min(x + passo, x1), min(y + passo, y1))
            for t in range(3):
                try:
                    partes.append(fontes._prodes_online(b, ("Mata Atlântica", "Cerrado")))
                    break
                except fontes.FonteIndisponivel as e:
                    log(f"PRODES {b}: {e}; tentando de novo")
                    time.sleep(15)
                    fontes._fora_desde.clear()   # aqui vale insistir
            else:
                raise fontes.FonteIndisponivel(f"PRODES não baixou o trecho {b}; cópia antiga mantida")
    g = gpd.GeoDataFrame(pd.concat([p for p in partes if not p.empty], ignore_index=True), crs=4326)
    if "fid" in g.columns:
        g = g.drop_duplicates(subset=["bioma", "fid"]).rename(columns={"fid": "fid_inpe"})
    _gravar(g, arq, "prodes")
    log(f"PRODES: {len(g)} polígonos em {arq}")
    return len(g)


def baixar_car(arq: str | None = None, pasta_tmp: str | None = None, passo=1000, log=print):
    arq = arq or fontes._copia_car()
    pasta_tmp = pasta_tmp or arq + ".paginas"
    os.makedirs(pasta_tmp, exist_ok=True)
    x0, y0, x1, y1 = REGIAO
    filtro = f"BBOX(geo_area_imovel,{x0},{y0},{x1},{y1},'CRS:84')"
    base = {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": "sicar:sicar_imoveis_sp",
            "CQL_FILTER": filtro}
    import re
    r = fontes._get(fontes.CAR_WFS, base | {"resultType": "hits"}, timeout=120)
    total = int(re.search(r'numberMatched="(\d+)"', r.text).group(1))
    log(f"CAR: {total} imóveis na região")
    for ini in range(0, total, passo):
        pg = os.path.join(pasta_tmp, f"{ini:06d}.json")
        if os.path.exists(pg):  # retoma de onde parou
            continue
        r = fontes._get(fontes.CAR_WFS, base | {"outputFormat": "application/json", "count": passo,
                                                "startIndex": ini, "sortBy": "cod_imovel"}, timeout=180)
        with open(pg, "w", encoding="utf-8") as f:
            json.dump(r.json(), f)
        log(f"CAR: {min(ini + passo, total)}/{total}")
    fs = []
    for nome in sorted(os.listdir(pasta_tmp)):
        with open(os.path.join(pasta_tmp, nome), encoding="utf-8") as f:
            j = json.load(f)
        if j.get("features"):
            fs.append(gpd.GeoDataFrame.from_features(j["features"], crs=4326))
    g = gpd.GeoDataFrame(pd.concat(fs, ignore_index=True), crs=4326).drop_duplicates("cod_imovel")
    if len(g) < 0.98 * total:
        raise RuntimeError(f"CAR: só {len(g)} de {total} imóveis; cópia antiga mantida")
    _gravar(g, arq, "car")
    for nome in os.listdir(pasta_tmp):
        os.remove(os.path.join(pasta_tmp, nome))
    os.rmdir(pasta_tmp)
    log(f"CAR: {len(g)} imóveis em {arq}")
    return len(g)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--so", choices=["car", "prodes"])
    a = ap.parse_args(argv)
    if a.so in (None, "prodes"):
        baixar_prodes()
    if a.so in (None, "car"):
        baixar_car()


if __name__ == "__main__":
    main()
