"""Monitor de carteira: checa uma lista de imóveis e avisa o que apareceu de novo.

Fontes: PRODES (desmate anual), DETER Cerrado (alertas quase diários), embargos
Ibama e ICMBio. Guarda o que já foi visto em cada imóvel; na próxima checagem,
só o que não estava lá vira aviso.

Uso: python -m geoagro.monitor            (checa a carteira e grava o relatório)
     python -m geoagro.monitor --incluir SP-... --nome "Fazenda X"
Arquivo: GEOAGRO_CARTEIRA (padrão: <pasta do cache do CAR>/../carteira.json)
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re

import shapely

from . import analise, fontes

PADRAO_COD = re.compile(r"^[A-Z]{2}-\d{7}-[0-9A-Z]{4,40}$")
MIN_HA = 0.1   # desmate/alerta menor que isso é ruído de borda


def arquivo() -> str:
    pasta = os.path.dirname(os.path.normpath(os.environ.get("GEOAGRO_CACHE_CAR",
                                                            "/mnt/project-files/geoagro/cache_car")))
    return os.environ.get("GEOAGRO_CARTEIRA", os.path.join(pasta, "carteira.json"))


def ler(arq: str | None = None) -> dict:
    arq = arq or arquivo()
    if not os.path.exists(arq):
        return {"imoveis": [], "visto": {}, "historico": []}
    with open(arq, encoding="utf-8") as f:
        c = json.load(f)
    c.setdefault("imoveis", []); c.setdefault("visto", {}); c.setdefault("historico", [])
    return c


def gravar(c: dict, arq: str | None = None):
    arq = arq or arquivo()
    os.makedirs(os.path.dirname(arq) or ".", exist_ok=True)
    tmp = arq + ".novo"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=1)
    os.replace(tmp, arq)


def incluir(c: dict, cod: str, nome: str = "") -> bool:
    cod = cod.strip().upper()
    if not PADRAO_COD.match(cod):
        raise ValueError(f"Código do CAR inválido: {cod}")
    if any(i["car"] == cod for i in c["imoveis"]):
        return False
    c["imoveis"].append({"car": cod, "nome": nome.strip()[:80], "incluido_em": dt.date.today().isoformat()})
    return True


def remover(c: dict, cod: str) -> bool:
    n = len(c["imoveis"])
    c["imoveis"] = [i for i in c["imoveis"] if i["car"] != cod]
    c["visto"].pop(cod, None)
    return len(c["imoveis"]) < n


def _id(geom) -> str:
    """Identidade estável de um polígono da fonte (geometria arredondada)."""
    g = shapely.set_precision(geom, 1e-6)
    return hashlib.sha1(shapely.to_wkb(g, hex=False)).hexdigest()[:16]


def _data(row, campos) -> str:
    for c in campos:
        v = row.get(c)
        if v is None or str(v) in ("", "nan", "None"):
            continue
        if isinstance(v, (int, float)) and v > 1e11:      # ArcGIS: milissegundos desde 1970
            return dt.datetime.fromtimestamp(v / 1000, dt.timezone.utc).strftime("%Y-%m-%d")
        return str(v)[:10]
    return ""


def _prodes(b):
    """PRODES sai uma vez por ano: a cópia da região (atualizada por geoagro.copias) basta
    e não depende do INPE estar de pé. Sem cópia, consulta o INPE."""
    g = fontes.prodes_local(b)
    return g if g is not None else fontes.prodes(b)


def _imovel(cod):
    """Limite do imóvel: cópia guardada primeiro (muda pouco); servidor do CAR só se faltar."""
    import os
    import geopandas as gpd
    pasta = os.environ.get("GEOAGRO_CACHE_CAR", "/mnt/project-files/geoagro/cache_car")
    arq = os.path.join(pasta, f"{re.sub(r'[^A-Z0-9-]', '', cod)}.geojson")
    if os.path.exists(arq):
        return gpd.read_file(arq)
    g = fontes.car_local(cod=cod)
    if g is not None and not g.empty:
        return g
    return fontes.car_por_codigo(cod)


FONTES = {
    # nome: (função, campos de data, rótulo)
    "PRODES": (lambda b: _prodes(b), ("image_date", "year"), "Desmatamento PRODES"),
    "DETER": (lambda b: fontes.deter(b), ("view_date",), "Alerta DETER (Cerrado)"),
    "Embargo Ibama": (lambda b: fontes.arcgis(fontes.CAMADAS_RESTRICAO["Embargo Ibama"], b), ("dat_embargo",),
                      "Embargo Ibama"),
    "Embargo ICMBio": (lambda b: fontes.arcgis(fontes.CAMADAS_RESTRICAO["Embargo ICMBio"], b), ("data", "dt_embargo"),
                       "Embargo ICMBio"),
}


def checar_imovel(cod: str, ja_visto: dict | None = None) -> dict:
    """Devolve {"achados": {fonte: [{id, data, area_ha}]}, "falhas": [fonte], "novos": [...]}."""
    ja_visto = ja_visto or {}
    imovel = _imovel(cod)
    bbox = tuple(imovel.total_bounds)
    achados, falhas, novos = {}, [], []
    for nome, (fn, campos, rotulo) in FONTES.items():
        try:
            camada = fn(bbox)
        except (fontes.FonteIndisponivel, OSError, ValueError, KeyError) as e:
            falhas.append(f"{nome}: {str(e)[:60]}")
            continue
        lista = []
        if not camada.empty:
            camada = camada.copy()
            camada["_id"] = [_id(g) for g in camada.geometry]
            hits = analise.recortar(imovel, camada)
            minimo = 0.0 if nome.startswith("Embargo") else MIN_HA   # embargo: qualquer toque conta
            for _, row in hits.iterrows():
                if row["area_ha"] < minimo:
                    continue
                lista.append({"id": row["_id"], "data": _data(row, campos), "area_ha": round(float(row["area_ha"]), 2)})
        achados[nome] = lista
        vistos = set(ja_visto.get(nome, []))
        primeira = nome not in ja_visto
        for a in lista:
            if a["id"] not in vistos:
                novos.append({"fonte": rotulo, "data": a["data"], "area_ha": a["area_ha"], "primeira_checagem": primeira})
    return {"achados": achados, "falhas": falhas, "novos": novos}


def checar_carteira(c: dict, log=print) -> dict:
    """Checa todos os imóveis, atualiza c["visto"] e c["historico"]; devolve o relatório."""
    rel = {"data": dt.datetime.now().strftime("%d/%m/%Y %H:%M"), "imoveis": []}
    for im in c["imoveis"]:
        cod = im["car"]
        try:
            r = checar_imovel(cod, c["visto"].get(cod))
        except Exception as e:  # um imóvel com problema não para os outros
            rel["imoveis"].append({"car": cod, "nome": im.get("nome", ""), "erro": str(e)[:120], "novos": []})
            log(f"{cod}: erro {e}")
            continue
        visto = c["visto"].setdefault(cod, {})
        for fonte, lista in r["achados"].items():
            visto[fonte] = sorted(set(visto.get(fonte, [])) | {a["id"] for a in lista})
        rel["imoveis"].append({"car": cod, "nome": im.get("nome", ""), "novos": r["novos"], "falhas": r["falhas"]})
        log(f"{cod}: {len(r['novos'])} novo(s)")
    rel["total_novos"] = sum(1 for i in rel["imoveis"] for n in i["novos"] if not n["primeira_checagem"])
    c["historico"] = ([rel] + c["historico"])[:20]
    c["ultima"] = rel["data"]
    return rel


def texto(rel: dict) -> str:
    """Resumo em português simples, para a página ou um e-mail."""
    linhas = [f"Checagem da carteira em {rel['data']}"]
    for i in rel["imoveis"]:
        nome = f"{i['nome']} ({i['car']})" if i.get("nome") else i["car"]
        if i.get("erro"):
            linhas.append(f"- {nome}: não foi possível checar ({i['erro']})")
            continue
        novos = [n for n in i["novos"] if not n["primeira_checagem"]]
        base = [n for n in i["novos"] if n["primeira_checagem"]]
        if novos:
            linhas.append(f"- {nome}: ATENÇÃO, {len(novos)} novidade(s):")
            for n in novos:
                linhas.append(f"    {n['fonte']} {n['data']} - {str(n['area_ha']).replace('.', ',')} ha")
        else:
            linhas.append(f"- {nome}: nada novo")
        if base:
            linhas.append(f"    (1ª checagem: {len(base)} ocorrência(s) já existentes registradas)")
        if i.get("falhas"):
            linhas.append(f"    não consultado: {', '.join(f.split(':')[0] for f in i['falhas'])}")
    return "\n".join(linhas)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Monitor de carteira do GeoAgro")
    ap.add_argument("--incluir", metavar="CAR")
    ap.add_argument("--nome", default="")
    ap.add_argument("--remover", metavar="CAR")
    ap.add_argument("--aviso", metavar="ARQUIVO",
                    help="se houver novidade, grava o resumo neste arquivo (ex.: na Área de Trabalho)")
    a = ap.parse_args(argv)
    c = ler()
    if a.incluir:
        print("incluído" if incluir(c, a.incluir, a.nome) else "já estava na carteira")
        gravar(c)
        return
    if a.remover:
        print("removido" if remover(c, a.remover.strip().upper()) else "não estava na carteira")
        gravar(c)
        return
    rel = checar_carteira(c)
    gravar(c)
    print(texto(rel))
    if a.aviso and rel["total_novos"]:
        with open(a.aviso, "w", encoding="utf-8") as f:
            f.write(texto(rel) + "\n\nVeja os detalhes em http://localhost:8000/carteira\n")


if __name__ == "__main__":
    main()
