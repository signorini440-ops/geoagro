"""Leitura do recorte da imagem Sentinel-2 em volta do imóvel."""
from __future__ import annotations

import os

import numpy as np
import rasterio
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds

os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("AWS_NO_SIGN_REQUEST", "YES")


def _ler(href, bbox4326, max_px=1200, bands=None):
    with rasterio.open(href) as src:
        b = transform_bounds("EPSG:4326", src.crs, *bbox4326)
        win = from_bounds(*b, transform=src.transform).round_offsets().round_lengths()
        escala = max(1.0, max(win.width, win.height) / max_px)
        shape = (int(win.height / escala), int(win.width / escala))
        idx = bands or list(range(1, src.count + 1))
        dados = src.read(idx, window=win, out_shape=(len(idx), *shape), boundless=True, fill_value=0)
        transf = src.window_transform(win) * rasterio.Affine.scale(win.width / shape[1], win.height / shape[0])
        return dados, transf, src.crs


def rgb(cena, bbox4326):
    """Devolve (imagem HxWx3 uint8, extent em lon/lat) para desenhar com matplotlib."""
    dados, transf, crs = _ler(cena.visual, bbox4326, bands=[1, 2, 3])
    img = np.moveaxis(dados, 0, -1)
    h, w = img.shape[:2]
    x0, y0 = transf * (0, 0)
    x1, y1 = transf * (w, h)
    ext = transform_bounds(crs, "EPSG:4326", x0, y1, x1, y0)
    return img, (ext[0], ext[2], ext[1], ext[3]), crs, transf


def ndvi(cena, bbox4326):
    """Índice de vegetação (NDVI) a 10 m. Devolve (array, transform, crs)."""
    red, transf, crs = _ler(cena.red, bbox4326, max_px=4000)
    nir, _, _ = _ler(cena.nir, bbox4326, max_px=4000)
    red = red[0].astype("float32")
    nir = nir[0].astype("float32")
    with np.errstate(invalid="ignore", divide="ignore"):
        v = (nir - red) / (nir + red)
    v[(red == 0) & (nir == 0)] = np.nan
    return v, transf, crs


def mascara_imovel(geom_4326, shape, transf, crs):
    """True onde o pixel está dentro do imóvel."""
    import geopandas as gpd
    from rasterio.features import geometry_mask
    g = gpd.GeoSeries([geom_4326], crs=4326).to_crs(crs).iloc[0]
    return geometry_mask([g], out_shape=shape, transform=transf, invert=True)
