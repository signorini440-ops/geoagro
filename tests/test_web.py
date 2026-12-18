import threading
import time
import urllib.request
import urllib.error
from types import SimpleNamespace

from geoagro import web

COD = "SP-3541406-89F96C1155B2471A9A1EF8AD591E9B8A"


def _falso_gerar(cod, pdf, js):
    with open(pdf, "wb") as f:
        f.write(b"%PDF-1.4 teste")
    with open(js, "w") as f:
        f.write("{}")
    with open(pdf[:-4] + "-PRADA.docx", "wb") as f:
        f.write(b"PK docx")
    return SimpleNamespace(area_calculada_ha=80.7, avisos=[],
                           checagens=[{"nome": "Embargo Ibama", "encontrados": 1}])


def _get(url):
    try:
        with urllib.request.urlopen(url) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_normalizar():
    assert web.normalizar(" sp-3541406-89f9 6c11 ") == "SP-3541406-89F96C11"
    assert web.normalizar("SP-123") is None
    assert web.normalizar("SP-3541406-ABCD' OR 1=1") is None


def test_pagina_gera_e_baixa(tmp_path):
    srv = web.criar_servidor(0, str(tmp_path), gerar=_falso_gerar)
    porta = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{porta}"
    try:
        s, corpo = _get(base + "/")
        assert s == 200 and "Código do CAR" in corpo.decode()
        s, corpo = _get(base + "/ficha?car=xx")
        assert s == 400 and "inválido" in corpo.decode()
        for _ in range(50):
            s, corpo = _get(base + f"/ficha?car={COD.lower()}")
            if "Baixar a ficha" in corpo.decode():
                break
            time.sleep(0.1)
        texto = corpo.decode()
        assert "Baixar a ficha" in texto and "Embargo Ibama" in texto and "80,70 ha" in texto
        s, pdf = _get(base + f"/baixar/{COD}.pdf")
        assert s == 200 and pdf.startswith(b"%PDF")
        assert "Rascunho do PRADA" in texto
        s, dx = _get(base + f"/baixar/{COD}-PRADA.docx")
        assert s == 200 and dx.startswith(b"PK")
        s, _ = _get(base + "/baixar/..%2Fetc.pdf")
        assert s == 404
    finally:
        srv.shutdown()


def test_aviso_sem_endereco():
    a = "PRODES: fonte fora do ar no momento (https://terrabrasilis.dpi.inpe.br/geoserver/x/ows: HTTP 5)"
    assert web._sem_endereco(a) == "PRODES: fonte fora do ar no momento"
