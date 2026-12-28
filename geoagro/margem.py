"""Parte 5 do estudo: quanta mata há no imóvel, com margem de erro.

Cada mapa dá um número só de hectares de mata, e os mapas discordam entre si. Os pontos marcados no estudo
mostram quanto o MapBiomas erra em cada tipo de lugar (os 7 grupos do sorteio). Aqui:

1. o imóvel é dividido nos mesmos 7 grupos, pelo MapBiomas 2025 (com a mesma regra do sorteio);
2. a área de cada grupo é multiplicada pela proporção de mata que a pessoa viu nos pontos daquele grupo;
3. a soma é a mata estimada, e a margem (95%) vem do número de pontos de cada grupo.

Isso é a estimativa por estratos aplicada a um imóvel (a mesma conta de `estudo.resultado`, só que com as áreas do
imóvel). Ela supõe que o MapBiomas erra no imóvel como erra, em média, na região. A margem mede só a incerteza de
termos visto 300 pontos: num imóvel em particular o erro pode ser maior, porque os erros se juntam em manchas.

Também lista a mata de cada mapa dentro do imóvel, lido das cópias regionais (`geoagro.bases`).
"""
from __future__ import annotations

import math

import numpy as np

from . import bases, estudo

Z95 = 1.96


def _janela(caminho, geom_4326, margem_px=0):
    """(valores, dentro, área do pixel em ha) da cópia `caminho` no imóvel, ou None se não cobre."""
    import geopandas as gpd
    import rasterio
    from rasterio.features import geometry_mask
    from rasterio.windows import Window, from_bounds
    with rasterio.open(caminho) as src:
        g = gpd.GeoSeries([geom_4326], crs=4326).to_crs(src.crs).iloc[0]
        b = src.bounds
        if g.bounds[2] < b.left or g.bounds[0] > b.right or g.bounds[3] < b.bottom or g.bounds[1] > b.top:
            return None
        w = from_bounds(*g.bounds, transform=src.transform).round_offsets().round_lengths()
        w = Window(w.col_off - margem_px, w.row_off - margem_px, w.width + 2 * margem_px + 1,
                   w.height + 2 * margem_px + 1)
        vazio = 0 if src.nodata is None else src.nodata
        a = src.read(1, window=w, boundless=True, fill_value=vazio)
        t = src.window_transform(w)
        dentro = geometry_mask([g], out_shape=a.shape, transform=t, invert=True)
        if src.crs.is_geographic:
            lat = (g.bounds[1] + g.bounds[3]) / 2
            px_ha = abs(t.a) * 111_320 * math.cos(math.radians(lat)) * abs(t.e) * 110_574 / 10_000
        elif src.crs.to_epsg() == 3857:            # Web Mercator: o metro do mapa encolhe com a latitude
            lat = (geom_4326.bounds[1] + geom_4326.bounds[3]) / 2
            px_ha = abs(t.a * t.e) * math.cos(math.radians(lat)) ** 2 / 10_000
        else:
            px_ha = abs(t.a * t.e) / 10_000
        return a, dentro, px_ha


def mata_dos_mapas(geom_4326) -> list[dict]:
    """Hectares de mata de cada mapa dentro do imóvel, e quanto do imóvel o mapa cobre."""
    saida = []
    for b in bases.MAPAS_DE_MATA:
        cam = bases.arquivo(b.chave)
        if not cam:
            continue
        j = _janela(cam, geom_4326)
        if j is None:
            continue
        a, dentro, px_ha = j
        m = bases.para_mata(b.chave, a)
        n = int(dentro.sum())
        if not n:
            continue
        coberto = dentro & (m != bases.SEM_DADO)
        saida.append({"chave": b.chave, "nome": b.nome, "ano": b.ano, "cor": b.cor,
                      "mata_ha": float(((m == 1) & dentro).sum() * px_ha),
                      "coberto_pct": float(100 * coberto.sum() / n)})
    return saida


def _proporcoes(con, so_madura=False):
    """Por grupo: (proporção de mata vista nos pontos, número de pontos)."""
    ref = ("mata",) if so_madura else estudo.MATA
    lin = con.execute("""
        SELECT p.estrato, r.rotulo FROM pontos p
        JOIN fila f ON f.ponto_id = p.id AND f.repeticao = 0
        JOIN rotulos r ON r.posicao = f.posicao
        WHERE r.rotulo <> 'incerto'""").fetchall()
    por: dict[str, list[int]] = {}
    for est, rot in lin:
        por.setdefault(est, []).append(int(rot in ref))
    return {e: (float(np.mean(v)), len(v)) for e, v in por.items()}


def estimar(areas: dict[str, float], prop: dict[str, tuple[float, int]]) -> dict | None:
    """Soma de área x proporção, com a margem de 95%. None se falta resposta em algum grupo presente."""
    total, var, partes = 0.0, 0.0, []
    for e, a in areas.items():
        if a <= 0:
            continue
        if e not in prop or prop[e][1] < 2:
            return None
        p, n = prop[e]
        total += a * p
        var += a * a * p * (1 - p) / (n - 1)
        partes.append({"estrato": e, "descricao": estudo.DESCRICAO.get(e, e), "area_ha": a, "prop_mata": p,
                       "pontos": n, "mata_ha": a * p})
    m = Z95 * math.sqrt(var)
    return {"mata_ha": total, "margem_ha": m, "de_ha": max(0.0, total - m), "ate_ha": total + m, "grupos": partes}


def calcular(geom_4326, con=None) -> dict | None:
    """Mata do imóvel com margem, e a mata de cada mapa. None se não há MapBiomas ou o estudo não está completo."""
    import os
    from . import usosolo
    cam = bases.arquivo("mapbiomas_2025")
    if not cam or (con is None and not os.path.exists(estudo.arquivo())):   # não cria um banco vazio
        return None
    j = _janela(cam, geom_4326, margem_px=3)      # 3 pixels a mais: o grupo "perto da mata" olha os vizinhos
    if j is None:
        return None
    classe, dentro, px_ha = j
    e = estudo.estratos(classe, dentro & (classe > 0))
    nomes = list(estudo.AMOSTRA)
    areas = {n: float((e == i).sum() * px_ha) for i, n in enumerate(nomes, start=1)}
    fechar = con is None
    con = con or estudo.conectar()
    try:
        principal = estimar(areas, _proporcoes(con))
        madura = estimar(areas, _proporcoes(con, so_madura=True))
        pontos = con.execute("SELECT COUNT(*) FROM pontos").fetchone()[0]
    finally:
        if fechar:
            con.close()
    if principal is None:
        return None
    mb = float(np.isin(classe[dentro], list(usosolo.NATIVA)).sum() * px_ha)
    return {"estimativa": principal, "so_mata_formada": madura, "mapbiomas_ha": mb,
            "mapas": mata_dos_mapas(geom_4326), "pontos_do_estudo": pontos}
