import json
import threading

import numpy as np

from geoagro import estudo, web


def test_estratos_separam_mata_borda_e_usos():
    c = np.full((7, 7), 15, dtype=np.uint8)   # pastagem
    c[3, 3] = 3                                # um pixel de floresta no meio
    c[0, 0] = 21                               # mosaico longe
    c[6, 6] = 20                               # cana longe
    e = estudo.estratos(c, np.ones_like(c, dtype=bool))
    nomes = ["fora"] + list(estudo.AMOSTRA)
    assert nomes[e[3, 3]] == "nativa"
    assert nomes[e[1, 1]] == "perto_da_mata" and nomes[e[5, 5]] == "perto_da_mata"
    assert nomes[e[0, 0]] == "mosaico" and nomes[e[6, 6]] == "lavoura" and nomes[e[0, 6]] == "pastagem"
    assert (e > 0).all()


def _banco(tmp_path):
    con = estudo.conectar(str(tmp_path / "e.sqlite"))
    con.executemany("INSERT INTO estratos VALUES (?,?,?,?)",
                    [("nativa", "n", 100, 100.0), ("pastagem", "p", 900, 900.0)])
    pts = [(i, -51.0, -22.0, "nativa" if i < 10 else "pastagem", 3 if i < 10 else 15, None, None, None, i)
           for i in range(20)]
    con.executemany("INSERT INTO pontos VALUES (?,?,?,?,?,?,?,?,?)", pts)
    con.commit()
    return con


def test_resultado_pesa_pela_area(tmp_path):
    con = _banco(tmp_path)
    for i in range(10):                       # 8 de 10 "nativa" são mata
        estudo.rotular(con, i, "mata" if i < 8 else "nao_mata")
    for i in range(10, 20):                   # 1 de 10 "pastagem" é mata; 1 incerto (fora da conta)
        estudo.rotular(con, i, "mata" if i == 10 else ("incerto" if i == 11 else "nao_mata"))
    r = estudo.resultado(con)
    assert abs(r["acerto_usuario"] - 0.8) < 1e-9
    esperado = 100 * 0.8 + 900 * (1 / 9)      # área de mata estimada
    assert abs(r["mata_estimada_ha"] - esperado) < 1e-6
    assert abs(r["acerto_produtor"] - 80 / esperado) < 1e-9
    assert r["erro_padrao_ha"] > 0
    assert estudo.desfazer(con) == 19 and estudo.progresso(con)["feitos"] == 19


def test_pagina_do_estudo(tmp_path, monkeypatch):
    import urllib.request
    _banco(tmp_path).close()
    monkeypatch.setenv("GEOAGRO_ESTUDO", str(tmp_path / "e.sqlite"))
    srv = web.criar_servidor(0, str(tmp_path))
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert b"quadrado amarelo" in urllib.request.urlopen(base + "/estudo").read()
        d = json.loads(urllib.request.urlopen(base + "/estudo/proximo").read())
        assert d["total"] == 20 and d["feitos"] == 0 and d["ponto"]["id"] == 0
        assert "classe" not in json.dumps(d)  # a página não recebe a resposta do MapBiomas
        req = urllib.request.Request(base + "/estudo/rotular", data=b"id=0&rotulo=mata", method="POST")
        urllib.request.urlopen(req)
        assert json.loads(urllib.request.urlopen(base + "/estudo/proximo").read())["ponto"]["id"] == 1
        req = urllib.request.Request(base + "/estudo/rotular", data=b"id=999&rotulo=mata", method="POST")
        try:
            urllib.request.urlopen(req)
            assert False
        except urllib.error.HTTPError as e:
            assert e.code == 400
        assert "Estudo" in urllib.request.urlopen(base + "/estudo/resultado").read().decode()
    finally:
        srv.shutdown()
