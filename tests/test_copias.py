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


def _copia_car(tmp_path):
    g = gpd.GeoDataFrame({"cod_imovel": ["SP-3541406-AAAA1111", "SP-3541406-BBBB2222"], "municipio": ["X", "X"]},
                         geometry=[box(-51.01, -22.01, -51.0, -22.0), box(-51.0, -22.01, -50.99, -22.0)], crs=4326)
    arq = tmp_path / "car.gpkg"
    pyogrio.write_dataframe(g, arq, metadata={"cobertura": "-52,-23,-50,-21", "baixado_em": "01/01/2026"})
    return arq


def test_car_usa_copia_da_regiao(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGRO_CAR_LOCAL", str(_copia_car(tmp_path)))
    monkeypatch.setenv("GEOAGRO_CACHE_CAR", str(tmp_path / "vazio"))

    def falha(*a, **k):
        raise fontes.FonteIndisponivel("fora do ar")
    monkeypatch.setattr(fontes, "_get", falha)
    g = fontes.car_por_codigo("SP-3541406-BBBB2222")
    assert len(g) == 1 and g.attrs["do_cache"]
    v = fontes.car_vizinhos((-51.02, -22.02, -50.98, -21.99), "sp", excluir="SP-3541406-BBBB2222")
    assert list(v["cod_imovel"]) == ["SP-3541406-AAAA1111"]
    assert fontes.car_local(cod="SP-3541406-ZZZZ9999").empty
    assert fontes.car_local(cod="x' OR 1=1 --") is None


def test_copias_baixa_prodes_por_trechos(tmp_path, monkeypatch):
    from geoagro import copias
    monkeypatch.setattr(copias, "REGIAO", (-51.0, -22.0, -50.0, -21.5))
    chamadas = []

    def falso(b, biomas):
        chamadas.append(b)
        return gpd.GeoDataFrame({"fid": [1], "bioma": ["Cerrado"], "year": [2015]},
                                geometry=[box(-50.6, -21.9, -50.5, -21.8)], crs=4326)
    monkeypatch.setattr(fontes, "_prodes_online", falso)
    arq = tmp_path / "p.gpkg"
    assert copias.baixar_prodes(str(arq), log=lambda *_: None) == 1   # repetido nos trechos: 1 só
    assert len(chamadas) == 2
    monkeypatch.setenv("GEOAGRO_PRODES_LOCAL", str(arq))
    assert len(fontes.prodes_local((-50.7, -21.95, -50.4, -21.7))) == 1


def test_servidor_que_caiu_nao_e_insistido(monkeypatch):
    import requests
    chamadas = []

    def falha(*a, **k):
        chamadas.append(1)
        raise requests.ConnectionError("caiu")
    monkeypatch.setattr(fontes.SESSAO, "get", falha)
    monkeypatch.setattr(fontes.time, "sleep", lambda s: None)
    monkeypatch.setattr(fontes, "_fora_desde", {})
    import pytest
    with pytest.raises(fontes.FonteIndisponivel):
        fontes._get("https://exemplo.gov.br/wfs", tentativas=3)
    assert len(chamadas) == 3
    with pytest.raises(fontes.FonteIndisponivel):
        fontes._get("https://exemplo.gov.br/outra", tentativas=3)
    assert len(chamadas) == 3                      # nem tentou: caiu há pouco
    monkeypatch.setattr(fontes, "PAUSA_FORA_S", 0)
    with pytest.raises(fontes.FonteIndisponivel):
        fontes._get("https://exemplo.gov.br/wfs", tentativas=1)
    assert len(chamadas) == 4                      # passou a pausa: tenta de novo
