import geopandas as gpd
import pytest
from shapely.geometry import box

from geoagro import fontes, monitor

PASSO = 0.001
IMOVEL = box(-51.0, -22.0, -50.99, -21.99)  # ~1 km x 1 km


def _gdf(polys, **cols):
    return gpd.GeoDataFrame(cols, geometry=polys, crs=4326) if polys else gpd.GeoDataFrame(geometry=[], crs=4326)


@pytest.fixture
def fontes_falsas(monkeypatch):
    estado = {"prodes": [], "deter": [], "embargo": []}
    monkeypatch.setattr(monitor, "_imovel", lambda cod: gpd.GeoDataFrame(geometry=[IMOVEL], crs=4326))
    monkeypatch.setattr(fontes, "prodes_local", lambda b: None)
    monkeypatch.setattr(fontes, "prodes", lambda b: _gdf(estado["prodes"], year=[2020] * len(estado["prodes"])))
    monkeypatch.setattr(fontes, "deter", lambda b: _gdf(estado["deter"], view_date=["2026-12-01"] * len(estado["deter"])))

    def arc(svc, b):
        if svc == fontes.CAMADAS_RESTRICAO["Embargo Ibama"]:
            return _gdf(estado["embargo"], dat_embargo=[1765000000000] * len(estado["embargo"]))
        return _gdf([])
    monkeypatch.setattr(fontes, "arcgis", arc)
    return estado


def test_carteira_avisa_so_o_que_e_novo(tmp_path, fontes_falsas):
    arq = tmp_path / "carteira.json"
    c = monitor.ler(str(arq))
    assert monitor.incluir(c, "sp-3541406-ABCD1234", "Fazenda Teste")
    assert not monitor.incluir(c, "SP-3541406-ABCD1234")
    with pytest.raises(ValueError):
        monitor.incluir(c, "qualquer coisa")
    fontes_falsas["prodes"] = [box(-50.999, -21.999, -50.996, -21.996)]       # ~10 ha, já existia
    r1 = monitor.checar_carteira(c, log=lambda *_: None)
    assert r1["total_novos"] == 0 and r1["imoveis"][0]["novos"][0]["primeira_checagem"]
    monitor.gravar(c, str(arq))

    c = monitor.ler(str(arq))
    fontes_falsas["deter"] = [box(-50.995, -21.995, -50.993, -21.993)]        # alerta novo
    fontes_falsas["embargo"] = [box(-50.9951, -21.9951, -50.995, -21.995)]    # embargo minúsculo: conta
    fontes_falsas["deter"].append(box(-51.5, -22.5, -51.49, -22.49))          # fora do imóvel: ignora
    r2 = monitor.checar_carteira(c, log=lambda *_: None)
    novos = r2["imoveis"][0]["novos"]
    assert r2["total_novos"] == 2
    assert {n["fonte"] for n in novos} == {"Alerta DETER (Cerrado)", "Embargo Ibama"}
    assert all(not n["primeira_checagem"] for n in novos)
    emb = [n for n in novos if n["fonte"] == "Embargo Ibama"][0]
    assert emb["data"].startswith("2025-12")
    t = monitor.texto(r2)
    assert "ATENÇÃO, 2 novidade(s)" in t and "Fazenda Teste" in t

    r3 = monitor.checar_carteira(c, log=lambda *_: None)                     # nada mudou
    assert r3["total_novos"] == 0 and "nada novo" in monitor.texto(r3)


def test_fonte_fora_do_ar_nao_vira_novidade(tmp_path, fontes_falsas, monkeypatch):
    c = monitor.ler(str(tmp_path / "c.json"))
    monitor.incluir(c, "SP-3541406-ABCD1234")
    monitor.checar_carteira(c, log=lambda *_: None)

    def falha(b):
        raise fontes.FonteIndisponivel("fora")
    monkeypatch.setattr(fontes, "deter", falha)
    r = monitor.checar_carteira(c, log=lambda *_: None)
    assert r["total_novos"] == 0
    assert "não consultado: DETER" in monitor.texto(r)


def test_linha_de_comando_grava_aviso(tmp_path, fontes_falsas, monkeypatch):
    monkeypatch.setenv("GEOAGRO_CARTEIRA", str(tmp_path / "c.json"))
    aviso = tmp_path / "aviso.txt"
    monitor.main(["--incluir", "SP-3541406-ABCD1234", "--nome", "Faz"])
    monitor.main(["--aviso", str(aviso)])
    assert not aviso.exists()                       # 1ª checagem: nada é novidade
    fontes_falsas["deter"] = [box(-50.995, -21.995, -50.993, -21.993)]
    monitor.main(["--aviso", str(aviso)])
    assert "ATENÇÃO" in aviso.read_text(encoding="utf-8")
