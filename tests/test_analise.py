"""Testes sem internet: dados inventados com respostas conhecidas."""
import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import Point, box

from geoagro import analise, ficha

# ~1 km x 1 km perto de Presidente Prudente (≈ 100 ha)
X0, Y0 = -51.40, -22.10
DX = 1000 / (111_320 * np.cos(np.radians(Y0)))
DY = 1000 / 110_574
IMOVEL_GEOM = box(X0, Y0, X0 + DX, Y0 + DY)


def gdf(geoms, **cols):
    return gpd.GeoDataFrame(cols | {"geometry": geoms}, crs=4326)


@pytest.fixture
def imovel():
    return gdf([IMOVEL_GEOM], cod_imovel=["SP-3541406-TESTE"], area=[100.0], municipio=["Presidente Prudente"],
               uf=["SP"], m_fiscal=[4.5], status_imovel=["AT"], condicao=["Aguardando análise"])


def test_area_do_quadrado_de_1km_e_100ha(imovel):
    assert analise.area_ha(imovel).sum() == pytest.approx(100, rel=0.01)


def test_prodes_separa_antes_e_depois_do_marco(imovel):
    meio = box(X0, Y0, X0 + DX / 2, Y0 + DY / 2)          # 25 ha dentro
    fora = box(X0 + 2 * DX, Y0, X0 + 3 * DX, Y0 + DY)     # fora
    metade_dentro = box(X0 + DX / 2, Y0 + DY / 2, X0 + DX * 1.5, Y0 + DY)  # 25 ha dentro
    p = gdf([meio, fora, metade_dentro], year=[2006, 2015, 2012])
    t = analise.prodes_por_ano(imovel, p)
    assert t["ano"].tolist() == [2006, 2012]
    assert t["area_ha"].tolist() == pytest.approx([25, 25], rel=0.02)
    assert t["apos_marco_2008"].tolist() == [False, True]


def test_ano_2009_ja_conta_como_depois_do_marco():
    assert analise.ANO_MARCO_2008 == 2009


def test_embargo_em_ponto_e_detectado_com_limite_zero(imovel):
    ponto = Point(X0 + DX / 2, Y0 + DY / 2).buffer(1e-6)  # círculo minúsculo, como vem do Ibama
    emb = gdf([ponto], num_tad=["123"])
    assert analise.checar_sobreposicao("Embargo", imovel, emb, min_ha=0.0).encontrados == 1
    # com o limite padrão ele sumiria: por isso a ficha usa 0 para embargos
    assert analise.checar_sobreposicao("Embargo", imovel, emb, min_ha=0.01).encontrados == 0


def test_camada_nao_consultada_nao_vira_nada_encontrado(imovel):
    c = analise.checar_sobreposicao("UC", imovel, None)
    assert c.situacao == "NÃO CONSULTADO"


def test_vizinho_sobreposto(imovel):
    viz = gdf([box(X0 + DX * 0.9, Y0, X0 + DX * 2, Y0 + DY), box(X0 + DX * 3, Y0, X0 + DX * 4, Y0 + DY)],
              cod_imovel=["SP-VIZ-1", "SP-VIZ-2"])
    v = analise.vizinhos_sobrepostos(imovel, viz)
    assert v["cod_imovel"].tolist() == ["SP-VIZ-1"]
    assert v["pct"].iloc[0] == pytest.approx(10, rel=0.03)


def test_classes_ndvi_somam_o_total():
    a = np.array([[0.1, 0.3], [0.5, 0.8], [np.nan, 0.9]])
    t = analise.classes_ndvi(a, pixel_ha=0.01)
    assert t["area_ha"].sum() == pytest.approx(0.05)
    assert t["area_ha"].tolist() == pytest.approx([0.01, 0.01, 0.01, 0.02])
    assert t["pct"].sum() == pytest.approx(100)


def test_ficha_pdf_sem_internet(imovel, tmp_path):
    d = dict(
        imovel=imovel, bbox=(X0 - 0.01, Y0 - 0.01, X0 + DX + 0.01, Y0 + DY + 0.01),
        camadas={"Embargo Ibama": gdf([Point(X0 + DX / 2, Y0 + DY / 2).buffer(1e-4)], num_tad=["999"],
                                      dat_embargo=[1.6e12]),
                 "Terra indígena": None},
        prodes=gdf([box(X0, Y0, X0 + DX / 2, Y0 + DY / 2)], year=[2015]),
        vizinhos=gdf([box(X0 + DX * 0.9, Y0, X0 + DX * 2, Y0 + DY)], cod_imovel=["SP-VIZ-1"]),
        rios=None, cena=None, avisos=["Rios: fonte fora do ar"],
    )
    r, extras = ficha.analisar(d)
    nomes = {c["nome"]: c for c in r.checagens}
    assert nomes["Embargo Ibama"]["encontrados"] == 1
    assert nomes["Terra indígena"]["situacao"] == "NÃO CONSULTADO"
    assert nomes["Desmatamento PRODES após jul/2008"]["area_ha"] == pytest.approx(25, rel=0.02)
    assert nomes["Sobreposição com outro CAR (> 0,1 ha)"]["encontrados"] == 1
    pdf = tmp_path / "f.pdf"
    ficha.desenhar(r, d, extras, pdf)
    assert pdf.read_bytes()[:4] == b"%PDF"
    assert pdf.stat().st_size > 10_000


def test_codigo_car_invalido():
    from geoagro import fontes
    with pytest.raises(ValueError):
        fontes.car_por_codigo("SP-123' OR '1'='1")
