import numpy as np
import pytest

from geoagro import estudo, nosso_mapa as nm


def test_foco_igual_conta_direta():
    rng = np.random.default_rng(1)
    a = rng.random((12, 9)).astype(np.float32)
    a[3, 4] = np.nan
    m, dp = nm._foco(a, 5)
    for i, j in [(0, 0), (5, 4), (11, 8), (3, 4)]:
        w = a[max(0, i - 2):i + 3, max(0, j - 2):j + 3]
        assert abs(m[i, j] - np.nanmean(w)) < 1e-5
        assert abs(dp[i, j] - np.nanstd(w)) < 1e-4


def test_medidas_nomes_e_indices():
    img = np.full((20, 7, 7), 1000, np.int16)
    nb = len(nm.BANDAS)
    img[nm.BANDAS.index("nir")] = 4000                    # seca: nir 0,4 e red 0,1 -> NDVI 0,6
    img[nb + nm.BANDAS.index("nir")] = 5000               # chuva: NDVI 4/6
    img[0, 0, 0] = nm.VAZIO
    m = nm.medidas(img)
    assert m.shape == (len(nm.NOMES), 7, 7) and len(nm.NOMES) == 32
    assert abs(m[nm.NOMES.index("seca_ndvi"), 3, 3] - 0.6) < 1e-6
    assert abs(m[nm.NOMES.index("dif_ndvi"), 3, 3] - (4 / 6 - 0.6)) < 1e-6
    assert np.isnan(m[0, 0, 0])
    assert m[nm.NOMES.index("seca_ndvi_desvio100m"), 3, 3] == 0


def test_avaliar_as_cegas_entra_nas_notas(tmp_path):
    pytest.importorskip("sklearn")
    con = estudo.conectar(str(tmp_path / "e.sqlite"))
    con.executemany("INSERT INTO estratos VALUES (?,?,?,?)", [("nativa", "n", 100, 100.0), ("pastagem", "p", 900, 900.0)])
    rng = np.random.default_rng(0)
    pts, med = [], []
    for i in range(80):
        nativa = i < 40
        lon, lat = -53 + (i % 10) * 0.3, -23 + (i // 10) * 0.25
        pts.append((i, lon, lat, "nativa" if nativa else "pastagem", 3 if nativa else 15, None, None, None))
        e_mata = nativa and i % 5 != 0
        for n in nm.NOMES:
            v = rng.normal(0.8 if (e_mata and n == "seca_ndvi") else 0.3, 0.05)
            med.append((i, "X", n, float(v)))
    con.executemany("INSERT INTO pontos VALUES (?,?,?,?,?,?,?,?)", pts)
    con.executemany("INSERT INTO fila VALUES (?,?,0)", [(i, i) for i in range(80)])
    con.execute("CREATE TABLE medidas_s2 (ponto_id INTEGER, quadrado TEXT, medida TEXT, valor REAL)")
    con.executemany("INSERT INTO medidas_s2 VALUES (?,?,?,?)", med)
    for i in range(80):
        estudo.rotular(con, i, "mata" if (i < 40 and i % 5 != 0) else "nao_mata")
    r = nm.avaliar(con, log=lambda *_: None)
    assert r["pontos"] == 80 and r["sem_imagem"] == 0 and r["acerto_simples"] > 0.9
    notas = {d["mapa"]: d for d in estudo.notas(con)}
    assert notas["nosso_s2_2025"]["acerto_geral"] > 0.9 and "ndvi_simples" in notas
    assert con.execute("SELECT COUNT(*) FROM sobre_s2").fetchone()[0] > 3
