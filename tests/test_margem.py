import math

from geoagro import margem


def test_estimar_soma_por_grupo_e_margem():
    areas = {"nativa": 100.0, "pastagem": 900.0, "lavoura": 0.0}
    prop = {"nativa": (0.8, 10), "pastagem": (0.1, 10)}          # lavoura sem área: não precisa de pontos
    r = margem.estimar(areas, prop)
    assert abs(r["mata_ha"] - (80 + 90)) < 1e-9
    var = 100 ** 2 * 0.8 * 0.2 / 9 + 900 ** 2 * 0.1 * 0.9 / 9
    assert abs(r["margem_ha"] - 1.96 * math.sqrt(var)) < 1e-9
    assert r["de_ha"] == max(0, r["mata_ha"] - r["margem_ha"]) and r["ate_ha"] > r["mata_ha"]
    assert [g["estrato"] for g in r["grupos"]] == ["nativa", "pastagem"]


def test_estimar_sem_resposta_no_grupo():
    assert margem.estimar({"nativa": 10.0, "outros": 5.0}, {"nativa": (0.5, 10)}) is None
    assert margem.estimar({"nativa": 10.0}, {"nativa": (0.5, 1)}) is None


def test_area_do_pixel_em_web_mercator(tmp_path):
    """A cópia da Meta está em Web Mercator: o pixel de 9,55 m 'do mapa' tem bem menos área no chão a 22° S."""
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin
    from shapely.geometry import box
    from pyproj import Transformer
    t = Transformer.from_crs(4326, 3857, always_xy=True)
    x0, y0 = t.transform(-51.40, -22.10)
    caminho = str(tmp_path / "m.tif")
    with rasterio.open(caminho, "w", driver="GTiff", width=400, height=400, count=1, dtype="uint8", crs="EPSG:3857",
                       transform=from_origin(x0, y0, 10, 10), nodata=255) as d:
        d.write(np.ones((1, 400, 400), "uint8"))
    lon1, lat1 = Transformer.from_crs(3857, 4326, always_xy=True).transform(x0 + 2000, y0 - 2000)
    g = box(-51.40 + 0.002, lat1 + 0.002, lon1 - 0.002, -22.10 - 0.002)
    a, dentro, px_ha = margem._janela(caminho, g)
    area_chao = dentro.sum() * px_ha
    # área "de verdade" da caixa em graus
    lat = math.radians((g.bounds[1] + g.bounds[3]) / 2)
    real = (g.bounds[2] - g.bounds[0]) * 111_320 * math.cos(lat) * (g.bounds[3] - g.bounds[1]) * 110_574 / 1e4
    assert abs(area_chao - real) / real < 0.03
