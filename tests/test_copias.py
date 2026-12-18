import geopandas as gpd
import pyogrio
from shapely.geometry import box

from geoagro import fontes


def _copia(tmp_path):
    g = gpd.GeoDataFrame({"year": [2015], "bioma": ["Cerrado"]},
                         geometry=[box(-51.01, -22.01, -51.0, -22.0)], crs=4326)
    arq = tmp_path / "prodes.gpkg"
    pyogrio.write_dataframe(g, arq, metadata={"cobertura": "-52,-23,-50,-21", "baixado_em": "01/01/2026"})
    return arq


def test_prodes_usa_copia_quando_inpe_cai(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGRO_PRODES_LOCAL", str(_copia(tmp_path)))

    def falha(*a, **k):
        raise fontes.FonteIndisponivel("fora do ar")
    monkeypatch.setattr(fontes, "_get", falha)
    g = fontes.prodes((-51.05, -22.05, -50.95, -21.95))
    assert len(g) == 1 and g.attrs["da_copia"] and g.attrs["data_copia"] == "01/01/2026"


def test_prodes_fora_da_copia_continua_falhando(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGRO_PRODES_LOCAL", str(_copia(tmp_path)))

    def falha(*a, **k):
        raise fontes.FonteIndisponivel("fora do ar")
    monkeypatch.setattr(fontes, "_get", falha)
    import pytest
    with pytest.raises(fontes.FonteIndisponivel):
        fontes.prodes((-55.0, -22.0, -54.9, -21.9))
