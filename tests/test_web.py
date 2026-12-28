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
    with open(pdf[:-4] + "-PRADA-areas.kml", "w") as f:
        f.write("<kml/>")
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
        assert "Google Earth" in texto
        s, km = _get(base + f"/baixar/{COD}-PRADA-areas.kml")
        assert s == 200 and km.startswith(b"<kml")
        s, _ = _get(base + "/baixar/..%2Fetc.pdf")
        assert s == 404
    finally:
        srv.shutdown()


def test_aviso_sem_endereco():
    a = "PRODES: fonte fora do ar no momento (https://terrabrasilis.dpi.inpe.br/geoserver/x/ows: HTTP 5)"
    assert web._sem_endereco(a) == "PRODES: fonte fora do ar no momento"


def _post(url, dados, origem=None):
    import urllib.parse
    req = urllib.request.Request(url, data=urllib.parse.urlencode(dados).encode(), method="POST")
    if origem:
        req.add_header("Origin", origem)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_pagina_carteira(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGRO_CARTEIRA", str(tmp_path / "carteira.json"))

    def checar(c, log=None):
        rel = {"data": "18/12/2026 10:00", "imoveis": [
            {"car": i["car"], "nome": i["nome"], "falhas": [],
             "novos": [{"fonte": "Alerta DETER (Cerrado)", "data": "2026-12-01", "area_ha": 2.5,
                        "primeira_checagem": False}]} for i in c["imoveis"]], "total_novos": 1}
        c["historico"] = [rel]
        c["ultima"] = rel["data"]
        return rel
    srv = web.criar_servidor(0, str(tmp_path), gerar=_falso_gerar, checar=checar)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        st, corpo = _get(base + "/carteira")
        assert st == 200 and "Nenhum imóvel" in corpo.decode()
        st, corpo = _post(base + "/carteira/incluir", {"car": COD.lower(), "nome": "Fazenda <b>X</b>"})
        assert st == 200 and "Incluído" in corpo.decode()
        assert "Fazenda &lt;b&gt;X&lt;/b&gt;" in corpo.decode()
        st, _ = _post(base + "/carteira/incluir", {"car": "lixo"})
        assert st == 400
        st, _ = _post(base + "/carteira/incluir", {"car": COD}, origem="http://site-malicioso.com")
        assert st == 403
        st, corpo = _post(base + "/carteira/checar", {})
        for _ in range(50):
            if not web._checagem["rodando"]:
                break
            time.sleep(0.05)
        st, corpo = _get(base + "/carteira")
        t = corpo.decode()
        assert "NOVO: Alerta DETER (Cerrado) 2026-12-01" in t and "18/12/2026 10:00" in t
        _post(base + "/carteira/remover", {"car": COD})
        st, corpo = _get(base + "/carteira")
        assert "Nenhum imóvel" in corpo.decode()
    finally:
        srv.shutdown()


def test_dados_do_escritorio(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGRO_CONFIG", str(tmp_path / "config.json"))
    srv = web.criar_servidor(0, str(tmp_path), gerar=_falso_gerar)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        st, corpo = _post(base + "/escritorio", {"consultoria": "Verde Consultoria", "responsavel": "Ana <x>",
                                                 "registro": "CREA 123", "relevo": "nao"})
        assert st == 200 and "Salvo" in corpo.decode() and "Ana &lt;x&gt;" in corpo.decode()
        from geoagro import config
        assert config.ler()["consultoria"] == "Verde Consultoria"
        assert config.limite_relevo() is None and 'value="nao" selected' in corpo.decode()
        config.gravar({"relevo": "xyz"})
        assert config.limite_relevo() == 20.0
    finally:
        srv.shutdown()


def test_ler_lote():
    bons, ruins = web.ler_lote("sp-3541406-AAAA1111\nSP-3541406-AAAA1111, xx; SP-3538303-BBBB2222")
    assert bons == ["SP-3541406-AAAA1111", "SP-3538303-BBBB2222"] and ruins == ["xx"]


def test_varios_imoveis_e_zip(tmp_path):
    import io
    import time
    import urllib.parse
    import zipfile
    srv = web.criar_servidor(0, str(tmp_path), gerar=_falso_gerar)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        lista = "SP-3541406-LOTE0001\nSP-3541406-LOTE0002\nerrado"
        url = base + "/lote?cars=" + urllib.parse.quote(lista)
        for _ in range(50):
            st, corpo = _get(url)
            if "Baixar tudo" in corpo.decode():
                break
            time.sleep(0.1)
        txt = corpo.decode()
        assert st == 200 and "Baixar tudo" in txt and "errado" in txt
        st, dados = _get(base + "/lote/baixar?cars=SP-3541406-LOTE0001,SP-3541406-LOTE0002")
        z = zipfile.ZipFile(io.BytesIO(dados))
        nomes = z.namelist()
        assert "resumo.csv" in nomes and "SP-3541406-LOTE0002/SP-3541406-LOTE0002-PRADA.docx" in nomes
        assert z.read("resumo.csv").decode("utf-8-sig").count("\n") == 3
        st, _ = _get(base + "/lote?cars=" + urllib.parse.quote("\n".join(f"SP-3541406-X{i:04d}" for i in range(31))))
        assert st == 400
    finally:
        srv.shutdown()


def test_lote_vai_para_carteira(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOAGRO_CARTEIRA", str(tmp_path / "carteira.json"))
    srv = web.criar_servidor(0, str(tmp_path), gerar=_falso_gerar)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        st, corpo = _post(base + "/carteira/incluir_lote", {"cars": "SP-3541406-CART0001,SP-3541406-CART0002,xx"})
        assert st == 200 and "2 imóvel(is) incluído(s)" in corpo.decode()
        st, corpo = _post(base + "/carteira/incluir_lote", {"cars": "SP-3541406-CART0001"})
        assert "0 imóvel(is)" in corpo.decode() and "já estava" in corpo.decode()
        from geoagro import monitor
        assert [i["car"] for i in monitor.ler()["imoveis"]] == ["SP-3541406-CART0001", "SP-3541406-CART0002"]
    finally:
        srv.shutdown()


def test_mapa_acha_o_car_no_ponto(tmp_path, monkeypatch):
    import json
    import geopandas as gpd
    from shapely.geometry import box
    from geoagro import mapa
    g = gpd.GeoDataFrame({"cod_imovel": ["SP-3541406-MAPA0001", "SP-3541406-MAPA0002"], "municipio": ["Presidente Prudente"] * 2,
                          "area": [1.0, 2.0], "condicao": ["x"] * 2, "status_imovel": ["AT"] * 2},
                         geometry=[box(-51.40, -22.13, -51.39, -22.12), box(-51.41, -22.14, -51.38, -22.11)], crs=4326)
    (tmp_path / "cache_car").mkdir()
    g.to_file(tmp_path / "cache_car" / "car_oeste_sp.gpkg", driver="GPKG")
    monkeypatch.setenv("GEOAGRO_CACHE_CAR", str(tmp_path / "cache_car"))
    monkeypatch.setattr(mapa, "_municipios", None)
    srv = web.criar_servidor(0, str(tmp_path), gerar=_falso_gerar)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        st, corpo = _get(base + "/mapa")
        assert st == 200 and b"leaflet.js" in corpo
        st, corpo = _get(base + "/estatico/leaflet.js")
        assert st == 200 and len(corpo) > 100_000
        assert _get(base + "/estatico/../web.py")[0] == 404
        st, corpo = _get(base + "/mapa/ponto?lon=-51.395&lat=-22.125")
        r = json.loads(corpo)
        assert [i["car"] for i in r["imoveis"]] == ["SP-3541406-MAPA0001", "SP-3541406-MAPA0002"]  # menor primeiro
        assert json.loads(_get(base + "/mapa/ponto?lon=-50&lat=-20")[1])["imoveis"] == []
        st, corpo = _get(base + "/mapa/limites?bbox=-51.42,-22.15,-51.37,-22.10")
        assert len(json.loads(corpo)["features"]) == 2
        assert json.loads(_get(base + "/mapa/limites?bbox=-55,-25,-50,-20")[1])["muitos"] is True
        assert json.loads(_get(base + "/mapa/municipios")[1]) == []  # menos de 5 imóveis: fora do menu
        assert _get(base + "/mapa/ponto?lon=abc&lat=1")[0] == 400
        assert _get(base + "/mapa/imovel?car=abc")[0] == 400
        r = json.loads(_get(base + "/mapa/imovel?car=sp-3541406-mapa0002")[1])
        assert [i["car"] for i in r["imoveis"]] == ["SP-3541406-MAPA0002"]
        assert json.loads(_get(base + "/mapa/imovel?car=SP-3541406-NADA0001")[1])["imoveis"] == []
    finally:
        srv.shutdown()


def _servidor(tmp_path, gerar=_falso_gerar):
    srv = web.criar_servidor(0, str(tmp_path), gerar=gerar)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_cinco_areas_e_arquivos_da_tela(tmp_path, monkeypatch):
    import re
    monkeypatch.setenv("GEOAGRO_ESTUDO", str(tmp_path / "e.sqlite"))
    srv, base = _servidor(tmp_path)
    try:
        for url in ("/", "/mapa", "/mapas", "/perguntas", "/lote"):
            s, corpo = _get(base + url)
            texto = corpo.decode()
            assert s == 200 and texto.count('class="area"') == 5 and texto.count("aria-current=page") == 1
            for arq in re.findall(r'(?:src|href)="(/estatico/[^"]+)"', texto):
                assert _get(base + arq)[0] == 200, arq
        for peso in (400, 500, 600):
            assert _get(base + f"/estatico/barlow-{peso}.woff2")[1][:4] == b"wOF2"
        texto = _get(base + "/perguntas")[1].decode()
        assert "Perguntas prontas" in texto and "em breve" not in texto
        texto = _get(base + "/mapas")[1].decode()
        assert "WorldCover" in texto and "Inventário Florestal de SP" in texto
        assert texto.count("<input type=\"radio\"") == 2     # só liga o que já existe
        assert _get(base + "/estatico/..%2Fweb.py")[0] == 404
        # sem isto a Esri manda um quadro cinza onde não tem foto de perto (44% dos pontos do estudo)
        assert b"?blankTile=false" in _get(base + "/estatico/app.js")[1]
    finally:
        srv.shutdown()


def test_lote_nao_repete_falha_sozinho(tmp_path):
    cod, vezes = "SP-3541406-FA1AFA1AFA1A", []

    def falha(c, pdf, js):
        vezes.append(c)
        raise RuntimeError("servidor fora")

    srv, base = _servidor(tmp_path, falha)
    try:
        def esperar():
            for _ in range(50):
                texto = _get(base + f"/lote?cars={cod}")[1].decode()
                if "não deu certo" in texto:
                    return texto
                time.sleep(0.05)
            raise AssertionError("a lista não terminou")
        texto = esperar()
        assert "Tentar de novo os que falharam" in texto and 'data-atualizar' not in texto
        esperar()
        assert len(vezes) == 1
        _get(base + f"/lote?cars={cod}&de_novo=1")
        esperar()
        assert len(vezes) == 2
    finally:
        srv.shutdown()


def test_resumo_da_ficha_na_tela(tmp_path):
    import json
    arq = tmp_path / "x.json"
    arq.write_text(json.dumps({
        "municipio": "Piquerobi", "uso_solo": {"ano_depois": 2025, "conversao": {"nativa_depois_ha": 1234.5}},
        "prada": {"app_recompor_ha": 0.0}, "checagens": [{"nome": "Embargo <b>", "encontrados": 1}]}), encoding="utf-8")
    municipio, linhas = web._resumo(str(arq))
    assert municipio == "Piquerobi" and "1.234,50 ha" in linhas and "0,00 ha" in linhas
    assert "Reserva legal" not in linhas and "Embargo &lt;b&gt;" in linhas
    assert web._resumo(str(tmp_path / "nao-existe.json")) == ("", "")


def test_entradas_estranhas_nao_derrubam(tmp_path, monkeypatch):
    """Ponto com nan, tamanho inválido e nome de site de fora: resposta clara, sem cortar a conexão."""
    import http.client
    monkeypatch.setenv("GEOAGRO_ESTUDO", str(tmp_path / "e.sqlite"))
    srv = web.criar_servidor(0, str(tmp_path))
    porta = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        def pedir(metodo, rota, cab=None, corpo=None):
            c = http.client.HTTPConnection("127.0.0.1", porta, timeout=10)
            c.request(metodo, rota, body=corpo, headers=cab or {})
            r = c.getresponse()
            r.read()
            return r.status
        assert pedir("GET", "/mapa/ponto?lon=nan&lat=inf") == 400
        assert pedir("GET", "/mapa/ponto?lon=-51.4&lat=-95") == 400
        assert pedir("POST", "/carteira/incluir", {"Content-Length": "abc"}) == 400
        assert pedir("GET", "/", {"Host": "site-de-fora.com"}) == 403
        assert pedir("GET", "/", {"Host": "localhost:8000"}) == 200
    finally:
        srv.shutdown()


def test_segunda_copia_avisa_e_sai(tmp_path, capsys):
    srv = web.criar_servidor(0, str(tmp_path))
    try:
        porta = srv.server_address[1]
        if not web._Servidor.allow_reuse_address:
            assert web.main(["--porta", str(porta), "--pasta", str(tmp_path)]) == 0
            assert "já está aberta" in capsys.readouterr().out
    finally:
        srv.server_close()


def test_ficha_guardada_aparece_sem_gerar_de_novo(tmp_path):
    """Depois de religar o programa, a ficha que já está na pasta aparece pronta (não recomeça do zero)."""
    import json as _json
    cod = "SP-3541406-A8C1EAD4E3314CE4BEA1C5D60BE78F49"
    (tmp_path / f"{cod}.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / f"{cod}.json").write_text(_json.dumps({"area_calculada_ha": 965.9, "municipio": "Presidente Prudente",
                                                       "checagens": [], "avisos": []}), encoding="utf-8")
    chamadas = []
    web._trabalhos.pop(cod, None)
    srv = web.criar_servidor(0, str(tmp_path), gerar=lambda *a: chamadas.append(a))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        corpo = urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/ficha?car={cod}").read().decode()
        assert "Baixar a ficha" in corpo and not chamadas
    finally:
        srv.shutdown()
        web._trabalhos.pop(cod, None)
