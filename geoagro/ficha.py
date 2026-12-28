"""Gera a Ficha do Imóvel (PDF de até 6 páginas) a partir do código do CAR."""
from __future__ import annotations

import datetime as dt
import json
import textwrap
from dataclasses import asdict, dataclass, field

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.colors import ListedColormap, BoundaryNorm  # noqa: E402

from . import analise, fontes  # noqa: E402

VERSAO = "0.1"
MARGEM_GRAUS = 0.01  # ~1 km em volta do imóvel


@dataclass
class Resultado:
    cod_imovel: str
    municipio: str
    uf: str
    area_declarada_ha: float
    area_calculada_ha: float
    modulos_fiscais: float
    situacao_car: str
    condicao_car: str
    gerado_em: str
    checagens: list = field(default_factory=list)
    prodes: list = field(default_factory=list)
    vizinhos: list = field(default_factory=list)
    ndvi: list = field(default_factory=list)
    cena: dict | None = None
    comparacao_2008: dict | None = None
    uso_solo: dict | None = None
    prada: dict | None = None
    mata_margem: dict | None = None
    avisos: list = field(default_factory=list)


def _tenta(avisos, nome, fn, *a, **k):
    try:
        return fn(*a, **k)
    except fontes.FonteIndisponivel as e:
        avisos.append(f"{nome}: fonte fora do ar no momento ({str(e)[:80]})")
        return None


def coletar(cod_imovel: str, com_imagem=True):
    imovel = fontes.car_por_codigo(cod_imovel)
    p = imovel.iloc[0]
    minx, miny, maxx, maxy = imovel.total_bounds
    bbox = (minx - MARGEM_GRAUS, miny - MARGEM_GRAUS, maxx + MARGEM_GRAUS, maxy + MARGEM_GRAUS)
    bbox_justo = tuple(imovel.total_bounds)
    avisos: list[str] = []
    if imovel.attrs.get("do_cache"):
        avisos.append("Servidor do CAR fora do ar: limite do imóvel tirado da cópia guardada")

    camadas = {}
    for nome, svc in fontes.CAMADAS_RESTRICAO.items():
        camadas[nome] = _tenta(avisos, nome, fontes.arcgis, svc, bbox_justo)
    prodes_gdf = _tenta(avisos, "PRODES", fontes.prodes, bbox_justo)
    if prodes_gdf is not None and prodes_gdf.attrs.get("da_copia"):
        avisos.append("PRODES: site do INPE fora do ar; usada a cópia da região guardada em "
                      f"{prodes_gdf.attrs.get('data_copia') or 'data anterior'}")
    vizinhos = _tenta(avisos, "CAR vizinhos", fontes.car_vizinhos, bbox, p["uf"], p["cod_imovel"])
    rios = _tenta(avisos, "Rios", fontes.rios, bbox)
    from . import drenagem
    try:  # complemento: sem ele a APP usa só a base do Ibama
        from . import config
        lim = config.limite_relevo()
        corregos = None if lim is None else drenagem.corregos_imovel(imovel, limite_ha=lim)
    except Exception as e:
        corregos = None
        avisos.append(f"Relevo (córregos pequenos) não consultado: {str(e)[:80]}")

    cena = None
    if com_imagem:
        try:
            cena = fontes.sentinel_recente(bbox)
            if cena is None:
                avisos.append("Sem imagem Sentinel-2 com pouca nuvem nos últimos 120 dias")
        except fontes.FonteIndisponivel as e:
            avisos.append(f"Sentinel-2: {e}")

    l08 = lhoje = None
    if com_imagem:
        hoje = dt.date.today()
        ano_recente = hoje.year if hoje.month >= 10 else hoje.year - 1
        l08 = _tenta(avisos, "Landsat 2008", fontes.landsat_seca, bbox, 2008)
        lhoje = _tenta(avisos, f"Landsat {ano_recente}", fontes.landsat_seca, bbox, ano_recente,
                       perto_de=l08.data if l08 else None)
        if l08 is None or lhoje is None:
            avisos.append("Comparação 2008 x hoje não feita: faltou imagem sem nuvem da estação seca")

    return dict(imovel=imovel, bbox=bbox, camadas=camadas, prodes=prodes_gdf,
                vizinhos=vizinhos, rios=rios, corregos=corregos, cena=cena, avisos=avisos, l08=l08, lhoje=lhoje)


def _desc_embargo(row):
    partes = []
    if row.get("num_tad"):
        partes.append(f"TAD {row.get('num_tad')}")
    if row.get("dat_embargo"):
        try:
            partes.append(dt.datetime.fromtimestamp(row["dat_embargo"] / 1000).strftime("%d/%m/%Y"))
        except (TypeError, ValueError, OSError):
            pass
    partes.append(f"{_ha(row['area_ha'])}")
    return " · ".join(partes)


def _desc_nome(campo_opcoes):
    def f(row):
        for c in campo_opcoes:
            if c in row and isinstance(row[c], str) and row[c]:
                return f"{row[c]} ({_ha(row['area_ha'])})"
        return f"{_ha(row['area_ha'])}"
    return f


DESCRITORES = {
    "Embargo Ibama": _desc_embargo,
    "Embargo ICMBio": _desc_nome(["num_tei", "numero_emb", "processo"]),
    "Unidade de conservação federal": _desc_nome(["nomeuc", "nome_uc", "nome"]),
    "Unidade de conservação estadual": _desc_nome(["nomeuc", "nome_uc", "nome"]),
    "Terra indígena": _desc_nome(["terrai_nom", "nome"]),
    "Assentamento INCRA": _desc_nome(["nome_proje", "nome_projeto", "nome"]),
    "Floresta pública": _desc_nome(["nome", "orgao"]),
}


def analisar(d) -> tuple[Resultado, dict]:
    imovel = d["imovel"]
    p = imovel.iloc[0]
    r = Resultado(
        cod_imovel=p["cod_imovel"], municipio=p["municipio"], uf=p["uf"],
        area_declarada_ha=float(p["area"]), area_calculada_ha=float(analise.area_ha(imovel).sum()),
        modulos_fiscais=float(p["m_fiscal"]),
        situacao_car={"AT": "Ativo", "PE": "Pendente", "SU": "Suspenso", "CA": "Cancelado"}.get(p["status_imovel"], p["status_imovel"]),
        condicao_car=p.get("condicao") or "-",
        gerado_em=dt.datetime.now().strftime("%d/%m/%Y %H:%M"),
        avisos=list(d["avisos"]),
    )
    for nome, camada in d["camadas"].items():
        # embargos costumam vir como um ponto (círculo minúsculo): qualquer toque conta
        min_ha = 0.0 if nome.startswith("Embargo") else 0.01
        c = analise.checar_sobreposicao(nome, imovel, camada, min_ha=min_ha, descrever=DESCRITORES.get(nome))
        r.checagens.append(asdict(c) | {"situacao": c.situacao})

    extras = {}
    if d["prodes"] is not None:
        t = analise.prodes_por_ano(imovel, d["prodes"])
        r.prodes = t.to_dict("records")
        c = analise.Checagem("Desmatamento PRODES após jul/2008", True,
                             int(t["apos_marco_2008"].sum()), float(t.loc[t["apos_marco_2008"], "area_ha"].sum()))
        c.detalhes = [f"{int(x.ano)}: {_ha(x.area_ha)}" for x in t[t["apos_marco_2008"]].itertuples()]
        r.checagens.insert(0, asdict(c) | {"situacao": c.situacao})
    else:
        r.checagens.insert(0, asdict(analise.Checagem("Desmatamento PRODES após jul/2008", False)) | {"situacao": "NÃO CONSULTADO"})

    if d["vizinhos"] is not None:
        v = analise.vizinhos_sobrepostos(imovel, d["vizinhos"])
        r.vizinhos = v.to_dict("records")
        c = analise.Checagem("Sobreposição com outro CAR (> 0,1 ha)", True, len(v), float(v["area_ha"].sum()) if len(v) else 0.0)
        c.detalhes = [f"{x.cod_imovel}: {_ha(x.area_ha)}" for x in v.head(6).itertuples()]
        sit = c.situacao
        pct = c.area_ha / r.area_calculada_ha * 100 if r.area_calculada_ha else 0
        leve = c.encontrados and pct < 1
        if leve:
            sit = f"Pequena: {c.area_ha:.2f} ha ({'menos de 0,1' if pct < 0.1 else f'{pct:.1f}'}%), comum em divisas".replace(".", ",")
        r.checagens.append(asdict(c) | {"situacao": sit, "leve": bool(leve)})

    if d["cena"] is not None:
        from . import imagem
        cena = d["cena"]
        r.cena = asdict(cena)
        try:
            extras["rgb"] = imagem.rgb(cena, d["bbox"])
            v, transf, crs = imagem.ndvi(cena, tuple(imovel.total_bounds))
            m = imagem.mascara_imovel(imovel.geometry.iloc[0], v.shape, transf, crs)
            vm = np.where(m, v, np.nan)
            px_ha = abs(transf.a * transf.e) / 10_000
            r.ndvi = analise.classes_ndvi(vm, px_ha).to_dict("records")
            extras["ndvi"] = (vm, transf, crs)
        except Exception as e:  # imagem é complemento: não derruba a ficha
            r.avisos.append(f"Imagem de satélite não processada: {str(e)[:100]}")

    if d.get("l08") is not None and d.get("lhoje") is not None:
        from . import imagem
        try:
            a = imagem.landsat(d["l08"], d["bbox"])
            b = imagem.landsat(d["lhoje"], d["bbox"], grade=(a["shape"], a["transform"], a["crs"]))
            comp = {"data_antes": d["l08"].data, "data_depois": d["lhoje"].data,
                     "cena_antes": d["l08"].id, "cena_depois": d["lhoje"].id}
            r.comparacao_2008 = comp
            extras["comp"] = (a, b, None)
        except Exception as e:  # complemento: não derruba a ficha
            r.avisos.append(f"Comparação 2008 x hoje não processada: {str(e)[:100]}")

    from . import usosolo
    try:
        u = usosolo.analisar(imovel.geometry.iloc[0])
    except Exception as e:  # complemento: não derruba a ficha
        u = None
        r.avisos.append(f"Mapa do MapBiomas não processado: {str(e)[:100]}")
    try:
        from . import margem
        r.mata_margem = margem.calcular(imovel.geometry.iloc[0])
        if r.mata_margem:
            extras["margem"] = True
    except Exception as e:  # complemento: não derruba a ficha
        r.avisos.append(f"Mata com margem de erro não calculada: {str(e)[:100]}")
    if u is not None:
        extras["uso"] = u.pop("_mapas")
        grade = u.pop("_grade")
        r.uso_solo = u
        try:
            from . import prada
            a_, b_, dentro_, _ = extras["uso"]
            t_, crs_, px_ = grade
            pr = prada.analisar(imovel, d["rios"], r.modulos_fiscais, a_, b_, dentro_, px_, t_, crs_,
                                corregos=d.get("corregos"))
            extras["prada"] = pr.pop("_mapa") + (t_,)
            extras["prada_crs"] = crs_
            extras["prada_app_geom"] = pr.pop("_app_geom", None)
            r.prada = pr
        except Exception as e:  # complemento: não derruba a ficha
            r.avisos.append(f"Rascunho do PRADA não processado: {str(e)[:100]}")
        perdida = u["conversao"]["perdida_ha"]
        c = analise.Checagem(f"Vegetação nativa que virou uso ({u['ano_antes']}→{u['ano_depois']}, MapBiomas)",
                             True, int(perdida >= 1), perdida if perdida >= 1 else 0.0)
        pct = perdida / r.area_calculada_ha * 100 if r.area_calculada_ha else 0
        leve = perdida >= 1 and pct < 0.5  # manchas pequenas em imóvel grande: costuma ser borda de pixel
        sit = f"Pequena: {perdida:.1f} ha ({pct:.2f}%), conferir na imagem".replace(".", ",") if leve else c.situacao
        r.checagens.insert(1, asdict(c) | {"situacao": sit, "leve": bool(leve)})
    return r, extras


# ------------------------------------------------------------------ desenho
VERDE, VERMELHO, CINZA, AMARELO = "#2e7d32", "#c62828", "#757575", "#ef6c00"


def _cabecalho(fig, r: Resultado, pagina, total=2):
    fig.text(0.06, 0.965, "FICHA DO IMÓVEL RURAL", fontsize=15, weight="bold")
    fig.text(0.94, 0.965, f"pág. {pagina}/{total}", fontsize=8, ha="right", color=CINZA)
    fig.text(0.06, 0.945, f"CAR {r.cod_imovel}", fontsize=8.5, family="monospace")
    fig.text(0.06, 0.93, f"{r.municipio}/{r.uf} · gerada em {r.gerado_em} · Ficha Rural v{VERSAO}",
             fontsize=8, color=CINZA)


def _mapa(ax, d, extras):
    imovel = d["imovel"]
    minx, miny, maxx, maxy = d["bbox"]
    if "rgb" in extras:
        img, ext, *_ = extras["rgb"]
        ax.imshow(img, extent=ext, origin="upper")
    if d["vizinhos"] is not None and not d["vizinhos"].empty:
        d["vizinhos"].boundary.plot(ax=ax, color="white", linewidth=0.4, alpha=0.7)
    if d["rios"] is not None and not d["rios"].empty:
        d["rios"].plot(ax=ax, color="#4fc3f7", linewidth=1.2)
    if d["prodes"] is not None and not d["prodes"].empty:
        pr = d["prodes"]
        pr[pr["year"] >= analise.ANO_MARCO_2008].plot(ax=ax, facecolor="none", edgecolor="#ff1744", linewidth=1, hatch="///")
    emb = d["camadas"].get("Embargo Ibama")
    if emb is not None and not emb.empty:
        emb.plot(ax=ax, facecolor="#ff6d00", alpha=0.45, edgecolor="#ff6d00")
    imovel.boundary.plot(ax=ax, color="yellow", linewidth=2)
    ax.set_xlim(minx, maxx)
    ax.set_ylim(miny, maxy)
    ax.set_aspect(1 / np.cos(np.radians((miny + maxy) / 2)))
    ax.tick_params(labelsize=6)
    ax.set_xlabel("Longitude", fontsize=7)
    ax.set_ylabel("Latitude", fontsize=7)
    _escala(ax, minx, maxx, miny, maxy)
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    leg = [Line2D([], [], color="yellow", lw=2, label="Imóvel (CAR)"),
           Line2D([], [], color="white", lw=0.8, label="Imóveis vizinhos (CAR)"),
           Line2D([], [], color="#4fc3f7", lw=1.2, label="Rios (base DNIT)"),
           Patch(facecolor="none", edgecolor="#ff1744", hatch="///", label="Desmatamento PRODES após 2008"),
           Patch(facecolor="#ff6d00", alpha=0.45, label="Embargo Ibama")]
    ax.legend(handles=leg, loc="lower left", fontsize=6, framealpha=0.85)


def _escala(ax, minx, maxx, miny, maxy):
    """Barra de escala simples (500 m ou 1 km) no canto inferior direito."""
    lat = (miny + maxy) / 2
    m_por_grau = 111_320 * np.cos(np.radians(lat))
    largura_m = (maxx - minx) * m_por_grau
    passo = 1000 if largura_m > 4000 else 500
    dx = passo / m_por_grau
    x1 = maxx - (maxx - minx) * 0.05
    y = miny + (maxy - miny) * 0.04
    ax.plot([x1 - dx, x1], [y, y], color="white", lw=3, solid_capstyle="butt")
    ax.plot([x1 - dx, x1], [y, y], color="black", lw=1.2, solid_capstyle="butt")
    ax.text(x1 - dx / 2, y + (maxy - miny) * 0.012, f"{passo // 1000} km" if passo >= 1000 else f"{passo} m",
            ha="center", fontsize=6.5, color="white", weight="bold")


def _semaforo(fig, r: Resultado, y0):
    fig.text(0.06, y0, "Checagens automáticas", fontsize=11, weight="bold")
    y = y0 - 0.025
    for c in r.checagens:
        cor = CINZA if not c["consultado"] else (VERDE if c["encontrados"] == 0 else (AMARELO if c.get("leve") else VERMELHO))
        fig.text(0.06, y, "●", color=cor, fontsize=11, va="center")
        fig.text(0.085, y, c["nome"], fontsize=8.5, va="center")
        fig.text(0.50, y, c["situacao"], fontsize=8.5, va="center", color=cor, weight="bold")
        y -= 0.02
        for det in c.get("detalhes", [])[:3]:
            fig.text(0.10, y, "– " + det, fontsize=7, va="center", color="#424242")
            y -= 0.016
    return y


def desenhar(r: Resultado, d, extras, caminho_pdf):
    with PdfPages(caminho_pdf) as pdf:
        # ---------------- página 1
        fig = plt.figure(figsize=(8.27, 11.69))
        total = 2 + ("comp" in extras) + ("uso" in extras) + ("margem" in extras) + ("prada" in extras)
        _cabecalho(fig, r, 1, total)
        dados = [
            ("Área declarada no CAR", f"{r.area_declarada_ha:,.2f} ha".replace(",", "X").replace(".", ",").replace("X", ".")),
            ("Área do polígono (calculada)", f"{r.area_calculada_ha:,.2f} ha".replace(",", "X").replace(".", ",").replace("X", ".")),
            ("Módulos fiscais", f"{r.modulos_fiscais:.1f}".replace(".", ",")),
            ("Situação do CAR", r.situacao_car),
            ("Condição", r.condicao_car),
        ]
        y = 0.905
        for k, v in dados:
            linhas = textwrap.wrap(str(v), 75) or ["-"]
            fig.text(0.06, y, k, fontsize=8.5, color=CINZA)
            for ln in linhas:
                fig.text(0.36, y, ln, fontsize=8.5)
                y -= 0.016
            y -= 0.002
        ax = fig.add_axes([0.06, 0.40, 0.88, 0.39])
        _mapa(ax, d, extras)
        if r.cena:
            ax.set_title(f"Imagem Sentinel-2 de {dt.date.fromisoformat(r.cena['data']).strftime('%d/%m/%Y')} "
                         f"({r.cena['nuvens']:.0f}% de nuvem na cena)", fontsize=8)
        _semaforo(fig, r, 0.37)
        pdf.savefig(fig)
        plt.close(fig)

        # ---------------- página 2
        fig = plt.figure(figsize=(8.27, 11.69))
        _cabecalho(fig, r, 2, total)
        y = 0.90
        if "ndvi" in extras:
            vm, transf, crs = extras["ndvi"]
            ax = fig.add_axes([0.06, 0.55, 0.50, 0.33])
            cmap = ListedColormap(["#a1887f", "#fff176", "#9ccc65", "#1b5e20"])
            norm = BoundaryNorm([-1, 0.2, 0.4, 0.6, 1.01], cmap.N)
            ax.imshow(vm, cmap=cmap, norm=norm, interpolation="nearest")
            ax.set_axis_off()
            ax.set_title("Vigor da vegetação hoje (índice NDVI, 10 m)", fontsize=9)
            fig.text(0.60, 0.86, "Faixa", fontsize=8, weight="bold")
            fig.text(0.92, 0.86, "ha (%)", fontsize=8, weight="bold", ha="right")
            yy = 0.84
            cores = ["#a1887f", "#fff176", "#9ccc65", "#1b5e20"]
            for cor, row in zip(cores, r.ndvi):
                fig.text(0.60, yy, "■", color=cor, fontsize=10, va="center")
                fig.text(0.62, yy, "\n".join(textwrap.wrap(row["faixa"], 28)), fontsize=7, va="center")
                fig.text(0.92, yy, f"{row['area_ha']:.1f} ({row['pct']:.0f}%)", fontsize=7.5, ha="right", va="center")
                yy -= 0.04
            fig.text(0.60, yy - 0.01, "\n".join(textwrap.wrap(
                "Mede o verde da imagem, não o tipo de uso. Pasto seco e lavoura colhida aparecem como "
                "vegetação rala. Serve de apoio à análise, não como mapa de uso do solo.", 40)),
                fontsize=6.5, color=CINZA, va="top")
            y = 0.51
        fig.text(0.06, y, "Desmatamento PRODES dentro do imóvel, por ano", fontsize=11, weight="bold")
        y -= 0.022
        if r.prodes:
            for row in r.prodes:
                marca = "após o marco de jul/2008" if row["apos_marco_2008"] else "antes do marco de 2008"
                fig.text(0.08, y, f"{row['ano']}", fontsize=8.5)
                fig.text(0.18, y, f"{_ha(row['area_ha'])}", fontsize=8.5)
                fig.text(0.34, y, marca, fontsize=8, color=VERMELHO if row["apos_marco_2008"] else CINZA)
                y -= 0.017
        else:
            fig.text(0.08, y, "Nenhum polígono do PRODES dentro do imóvel." if d["prodes"] is not None
                     else "PRODES não consultado (fonte fora do ar).", fontsize=8.5)
            y -= 0.017

        y -= 0.02
        fig.text(0.06, y, "Fontes consultadas", fontsize=11, weight="bold")
        y -= 0.02
        fontes_txt = [
            "CAR: base pública do SICAR (geoserver.car.gov.br), consultada na data da ficha.",
            "Córregos prováveis (pág. do PRADA): relevo do Copernicus DEM 30 m (ESA, cópia AWS Open Data).",
            "PRODES Mata Atlântica e Cerrado: INPE/TerraBrasilis. Ano PRODES N = ago/(N-1) a jul/N.",
            "Embargos Ibama e ICMBio, UCs, terras indígenas, assentamentos INCRA, florestas públicas "
            "e rios: Ibama (pamgia.ibama.gov.br).",
            "Imagem: Sentinel-2 nível 2A (ESA/Copernicus), via Earth Search.",
            "Áreas calculadas em projeção equivalente (Albers, SIRGAS 2000/GRS80).",
        ]
        for t in fontes_txt:
            for linha in textwrap.wrap("• " + t, 110):
                fig.text(0.06, y, linha, fontsize=7.5)
                y -= 0.015
        if r.avisos:
            y -= 0.01
            fig.text(0.06, y, "Avisos desta geração", fontsize=9, weight="bold", color=VERMELHO)
            y -= 0.018
            for a in r.avisos:
                for linha in textwrap.wrap("• " + a, 110):
                    fig.text(0.06, y, linha, fontsize=7.5, color=VERMELHO)
                    y -= 0.015
        aviso = ("Documento de apoio gerado automaticamente a partir de bases públicas. Não é laudo técnico, "
                 "não substitui vistoria nem a análise de profissional habilitado com ART, e não tem valor "
                 "jurídico por si só. As bases públicas podem conter erros e defasagens.")
        fig.text(0.06, 0.04, "\n".join(textwrap.wrap(aviso, 120)), fontsize=7, color=CINZA)
        pdf.savefig(fig)
        plt.close(fig)

        if "comp" in extras:
            _pagina_2008(pdf, r, d, extras, total)
        if "uso" in extras:
            _pagina_uso(pdf, r, d, extras, total, pagina=total - ("prada" in extras) - ("margem" in extras))
        if "margem" in extras:
            _pagina_margem(pdf, r, total, pagina=total - ("prada" in extras))
        if "prada" in extras:
            _pagina_prada(pdf, r, d, extras, total, pagina=total)


def _br(n):
    return f"{n:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _pagina_2008(pdf, r: Resultado, d, extras, total):
    """Imagens lado a lado, mesma época do ano. Sem números de área: o índice de verde muda
    entre satélites (Landsat 5 x 8/9) e com fumaça de queimada, e um limite fixo erra feio.
    Os hectares por tipo de uso entram quando tivermos o mapa do MapBiomas."""
    a, b, _ = extras["comp"]
    c = r.comparacao_2008
    fig = plt.figure(figsize=(8.27, 11.69))
    _cabecalho(fig, r, 3, total)
    fig.text(0.06, 0.905, "Como estava em 2008 e como está hoje", fontsize=12, weight="bold")
    contorno = d["imovel"].to_crs(a["crs"])
    h, w = a["shape"]
    t = a["transform"]
    ext = (t.c, t.c + t.a * w, t.f + t.e * h, t.f)
    da = dt.date.fromisoformat(c["data_antes"]).strftime("%d/%m/%Y")
    dd = dt.date.fromisoformat(c["data_depois"]).strftime("%d/%m/%Y")
    for i, (img, tit) in enumerate([(a["rgb"], f"Landsat 5 ({da})"), (b["rgb"], f"Landsat 8/9 ({dd})")]):
        ax = fig.add_axes([0.10, 0.50 - i * 0.42, 0.80, 0.38])
        ax.imshow(img, extent=ext)
        contorno.boundary.plot(ax=ax, color="yellow", linewidth=1.5)
        ax.set_axis_off()
        ax.set_title(tit, fontsize=9)
    expl = ("Como ler: as duas imagens são do auge da seca (julho e agosto), em datas próximas do ano, "
            "quando o pasto está seco e a mata continua verde. Compare as manchas escuras de mata e o "
            "desenho dos talhões dentro da linha amarela. Pixel de 30 m: faixas estreitas, como APP de "
            "rio, podem não aparecer. Fumaça de queimada deixa a imagem de 2008 mais clara.")
    y = 0.065
    for ln in textwrap.wrap(expl, 120):
        fig.text(0.06, y, ln, fontsize=7.5, color="#424242")
        y -= 0.014
    fig.text(0.06, 0.012, f"Imagens: {c['cena_antes']} e {c['cena_depois']} (USGS/NASA, via Microsoft Planetary Computer).",
             fontsize=6.5, color=CINZA)
    pdf.savefig(fig)
    plt.close(fig)


CORES_USO = {3: "#1f8d49", 4: "#7dc975", 9: "#7a5900", 11: "#519799", 12: "#d6bc74", 15: "#edde8e",
             20: "#db7093", 21: "#ffefc3", 24: "#d4271e", 25: "#db4d4f", 33: "#2532e4", 39: "#f5b3c8",
             41: "#f54ca9", 46: "#d68fe2", 47: "#9932cc", 48: "#e6ccff", 62: "#ff69b4"}


def _pagina_uso(pdf, r: Resultado, d, extras, total, pagina):
    from matplotlib.colors import ListedColormap as LC
    a, b, dentro, nomes = extras["uso"]
    u = r.uso_solo
    fig = plt.figure(figsize=(8.27, 11.69))
    _cabecalho(fig, r, pagina, total)
    fig.text(0.06, 0.905, f"Uso do solo: {u['ano_antes']} x {u['ano_depois']} (MapBiomas)", fontsize=12, weight="bold")
    lut = np.zeros((256, 4))
    for c, cor in CORES_USO.items():
        lut[c] = matplotlib.colors.to_rgba(cor)
    cmap = LC(lut)
    for i, (arr, ano) in enumerate([(a, u["ano_antes"]), (b, u["ano_depois"])]):
        ax = fig.add_axes([0.06 + i * 0.45, 0.56, 0.43, 0.32])
        m = np.where(dentro, arr, 0)
        ax.imshow(m, cmap=cmap, vmin=0, vmax=255, interpolation="nearest")
        ax.set_axis_off()
        ax.set_title(str(ano), fontsize=10)
    y = 0.53
    fig.text(0.06, y, "Classe", fontsize=8.5, weight="bold")
    fig.text(0.62, y, f"{u['ano_antes']} (ha)", fontsize=8.5, weight="bold", ha="right")
    fig.text(0.80, y, f"{u['ano_depois']} (ha)", fontsize=8.5, weight="bold", ha="right")
    fig.text(0.94, y, "Diferença", fontsize=8.5, weight="bold", ha="right")
    y -= 0.02
    for row in u["tabela"][:14]:
        va, vd = row[u["ano_antes"]], row[u["ano_depois"]]
        if va < 0.05 and vd < 0.05:
            continue
        fig.text(0.06, y, "■", color=CORES_USO.get(row["codigo"], "#bdbdbd"), fontsize=10, va="center")
        fig.text(0.085, y, row["classe"] + (" (nativa)" if row["nativa"] else ""), fontsize=8, va="center")
        fig.text(0.62, y, _br(va), fontsize=8, ha="right", va="center")
        fig.text(0.80, y, _br(vd), fontsize=8, ha="right", va="center")
        dif = vd - va
        fig.text(0.94, y, ("+" if dif > 0 else "") + _br(dif), fontsize=8, ha="right", va="center")
        y -= 0.018
    c = u["conversao"]
    y -= 0.015
    fig.text(0.06, y, "Vegetação nativa", fontsize=11, weight="bold")
    y -= 0.024
    for k, v, cor in [(f"Em {u['ano_antes']}", c["nativa_antes_ha"], "black"),
                      (f"Em {u['ano_depois']}", c["nativa_depois_ha"], "black"),
                      (f"Nativa em {u['ano_antes']} que virou uso", c["perdida_ha"],
                       VERMELHO if c["perdida_ha"] >= 1 else "black"),
                      (f"Uso em {u['ano_antes']} que virou nativa", c["recuperada_ha"], "black")]:
        fig.text(0.08, y, k, fontsize=9)
        fig.text(0.62, y, f"{_br(v)} ha", fontsize=9, ha="right", color=cor)
        y -= 0.02
    expl = ("Fonte: MapBiomas, mapas anuais de cobertura e uso da terra, pixel de 30 m. Imóveis pequenos e "
            "faixas estreitas (APP de rio) têm erro maior. A comparação ajuda a ver o que mudou depois do marco "
            "de julho de 2008 do Código Florestal, mas não substitui a análise do profissional.")
    y -= 0.01
    for ln in textwrap.wrap(expl, 118):
        fig.text(0.06, y, ln, fontsize=7.2, color="#424242")
        y -= 0.014
    pdf.savefig(fig)
    plt.close(fig)


def _ha(v) -> str:
    return f"{v:.2f}".replace(".", ",") + " ha"


def _pagina_margem(pdf, r: Resultado, total, pagina):
    """Quanta mata há no imóvel: a mata de cada mapa e a estimativa corrigida pelos pontos do estudo, com margem."""
    m = r.mata_margem
    e, f = m["estimativa"], m["so_mata_formada"]
    fig = plt.figure(figsize=(8.27, 11.69))
    _cabecalho(fig, r, pagina, total)
    fig.text(0.06, 0.905, "Quanta mata há no imóvel? (com margem de erro)", fontsize=12, weight="bold")
    resumo = (f"Mata estimada: entre {_br(e['de_ha'])} e {_br(e['ate_ha'])} ha "
              f"(mais provável: {_br(e['mata_ha'])} ha)")
    fig.text(0.06, 0.875, resumo, fontsize=11, color=VERDE, weight="bold")
    fig.text(0.06, 0.855, f"O MapBiomas sozinho mostra {_br(m['mapbiomas_ha'])} ha. Só a mata já formada, sem a mata "
             f"em recuperação: entre {_br(f['de_ha'])} e {_br(f['ate_ha'])} ha." if f else "", fontsize=8.5)
    # gráfico: cada mapa e a faixa estimada
    mapas = sorted(m["mapas"], key=lambda x: x["mata_ha"])
    ax = fig.add_axes([0.32, 0.50, 0.60, 0.32])
    ys = np.arange(len(mapas))
    ax.axvspan(e["de_ha"], e["ate_ha"], color="#c8e6c9", zorder=0, label="faixa")
    ax.axvline(e["mata_ha"], color=VERDE, linewidth=1.5, zorder=1)
    cores = [x["cor"] if x["cor"].upper() not in ("#F1F4F0",) else "#9e9e9e" for x in mapas]
    ax.barh(ys, [x["mata_ha"] for x in mapas], color=cores, edgecolor="#424242", linewidth=0.5, zorder=2, height=0.6)
    for y, x in zip(ys, mapas):
        ax.text(x["mata_ha"], y, f" {_br(x['mata_ha'])} ha" + ("" if x["coberto_pct"] >= 95 else
                f" (cobre {x['coberto_pct']:.0f}%)"), va="center", fontsize=7.5)
    ax.set_yticks(ys, [f"{x['nome']}" for x in mapas], fontsize=8)
    ax.set_xlabel("hectares de mata dentro do imóvel", fontsize=8)
    ax.tick_params(axis="x", labelsize=7)
    ax.set_xlim(0, max([x["mata_ha"] for x in mapas] + [e["ate_ha"]]) * 1.25 or 1)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    fig.text(0.32, 0.828, "Barras: mata de cada mapa. Faixa verde: mata estimada pelos pontos do estudo (95%); "
             "linha: o valor mais provável.", fontsize=7.2, color="#424242")
    # tabela por grupo
    y = 0.45
    fig.text(0.06, y, "Como a conta foi feita", fontsize=10, weight="bold")
    y -= 0.022
    for col, x, ha in (("Grupo (pelo MapBiomas)", 0.06, "left"), ("Área", 0.64, "right"),
                       ("Mata nos pontos", 0.79, "right"), ("Mata estimada", 0.94, "right")):
        fig.text(x, y, col, fontsize=8, weight="bold", ha=ha)
    y -= 0.019
    for g in e["grupos"]:
        fig.text(0.06, y, g["descricao"][:60], fontsize=8)
        fig.text(0.64, y, f"{_br(g['area_ha'])} ha", fontsize=8, ha="right")
        fig.text(0.79, y, f"{100 * g['prop_mata']:.0f}% de {g['pontos']}", fontsize=8, ha="right")
        fig.text(0.94, y, f"{_br(g['mata_ha'])} ha", fontsize=8, ha="right")
        y -= 0.017
    fig.text(0.06, y, "Total", fontsize=8, weight="bold")
    fig.text(0.94, y, f"{_br(e['mata_ha'])} ± {_br(e['margem_ha'])} ha", fontsize=8, ha="right", weight="bold")
    y -= 0.03
    expl = ("Como ler: cada mapa de mata dá um número diferente para o mesmo imóvel. Para saber qual acreditar, "
            f"um estudo conferiu {m['pontos_do_estudo']} pontos sorteados nos imóveis do CAR do Oeste Paulista, um a um, "
            "na imagem de satélite. Os pontos mostram, em cada tipo de lugar do MapBiomas, quanto era mata de "
            "verdade (por exemplo: perto da mata, parte do que o MapBiomas chama de pasto era mata). Aplicando essas "
            "proporções às áreas do imóvel chega-se à faixa verde. Mata em recuperação conta como mata; plantação "
            "de eucalipto ou seringueira não conta.")
    limite = ("Limites: a faixa supõe que o MapBiomas erra neste imóvel como erra, em média, na região, e mede só a "
              "incerteza de termos visto poucos pontos. Num imóvel em particular o erro pode ser maior, porque os "
              "erros se juntam em manchas. Para uma decisão (PRADA, Reserva Legal), confira na imagem e em campo.")
    for bloco, cor in ((expl, "#424242"), (limite, VERMELHO)):
        for ln in textwrap.wrap(bloco, 118):
            fig.text(0.06, y, ln, fontsize=7.4, color=cor)
            y -= 0.0145
        y -= 0.008
    fonte = ("Contas: estimativa por estratos (Olofsson e outros, 2014). Mapas: MapBiomas, ESA WorldCover, "
             "Esri/Impact Observatory, Hansen/UMD, Meta/WRI, Inventário Florestal SP e o mapa próprio da Ficha Rural (contém dados "
             "Copernicus Sentinel-2 2025).")
    for i, ln in enumerate(textwrap.wrap(fonte, 140)):
        fig.text(0.06, 0.04 - i * 0.012, ln, fontsize=6.5, color=CINZA)
    pdf.savefig(fig)
    plt.close(fig)


def caminho_docx_prada(caminho_pdf: str) -> str:
    return caminho_pdf[:-4] + "-PRADA.docx" if caminho_pdf.endswith(".pdf") else caminho_pdf + "-PRADA.docx"


def gerar(cod_imovel: str, caminho_pdf: str, caminho_json: str | None = None, com_imagem=True) -> Resultado:
    d = coletar(cod_imovel, com_imagem=com_imagem)
    r, extras = analisar(d)
    desenhar(r, d, extras, caminho_pdf)
    if r.prada and "prada" in extras:
        try:
            from . import prada_docx
            from . import prada_areas
            nat, app, sug, t_ = extras["prada"]
            crs_ = extras.get("prada_crs", "EPSG:4326")
            try:
                extras["prada_areas"] = prada_areas.poligonos(app, sug, t_, crs_, extras.get("prada_app_geom"))
                prada_areas.gravar_kml(extras["prada_areas"], caminho_pdf[:-4] + "-PRADA-areas.kml")
            except Exception as e:  # noqa: BLE001
                r.avisos.append(f"Mapa das áreas do PRADA (KML) não gerado: {str(e)[:100]}")
            prada_docx.gerar(r, d, extras, caminho_docx_prada(caminho_pdf))
        except Exception as e:  # complemento: não derruba a ficha
            r.avisos.append(f"Rascunho do PRADA em Word não gerado: {str(e)[:100]}")
    if caminho_json:
        with open(caminho_json, "w", encoding="utf-8") as f:
            json.dump(asdict(r), f, ensure_ascii=False, indent=2, default=_json_default)
    return r


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return str(o)


def _texto_agua(p) -> str:
    """Explica como a água do imóvel foi tratada (lagoa natural x represa)."""
    partes = [f"Há {_br(p['agua_ha'])} ha de água no imóvel."]
    if p.get("lagoas"):
        partes.append(f"{p['lagoas']} corpo(s) d'água isolado(s) de córrego foram tratados como lagoa natural "
                      f"(APP de {p['faixa_lagoa_m']:.0f} m em área consolidada; 50 m cheia).")
    if p.get("represas"):
        partes.append(f"{p['represas']} no caminho de rio ou córrego foram tratados como represa: "
                      "a APP é a da licença (art. 4º, III).")
    partes.append("Conferir em campo se cada um é natural ou artificial.")
    return " ".join(partes)


def _pagina_prada(pdf, r: Resultado, d, extras, total, pagina):
    from matplotlib.colors import ListedColormap as LC
    from matplotlib.patches import Patch
    nat, app, sug, t = extras["prada"]
    _, depois, dentro, _ = extras["uso"]
    p = r.prada
    fig = plt.figure(figsize=(8.27, 11.69))
    _cabecalho(fig, r, pagina, total)
    fig.text(0.06, 0.905, "Rascunho do PRADA (para revisão do profissional)", fontsize=12, weight="bold")
    img = np.zeros(dentro.shape, np.uint8)
    img[dentro & (depois > 0)] = 1
    img[nat] = 2
    img[sug] = 3
    img[app] = 4
    cmap = LC(["#ffffff", "#e0e0e0", "#2e7d32", "#ffb74d", "#c62828"])
    h, w = dentro.shape
    ext = (t.c, t.c + t.a * w, t.f + t.e * h, t.f)
    ax = fig.add_axes([0.10, 0.50, 0.80, 0.38])
    ax.imshow(img, cmap=cmap, vmin=0, vmax=4, interpolation="nearest", extent=ext)
    if d["rios"] is not None and not d["rios"].empty:
        d["rios"].to_crs(4326).plot(ax=ax, color="#1565c0", linewidth=0.9)
    cg = d.get("corregos")
    if cg is not None and not cg["linhas"].empty:
        cg["linhas"].plot(ax=ax, color="#29b6f6", linewidth=0.6)
        if not cg["nascentes"].empty:
            cg["nascentes"].plot(ax=ax, color="#0d47a1", markersize=5)
    d["imovel"].to_crs(4326).boundary.plot(ax=ax, color="black", linewidth=0.8)
    ax.set_xlim(ext[0], ext[1]); ax.set_ylim(ext[2], ext[3])
    ax.set_axis_off()
    ax.legend(handles=[Patch(color="#2e7d32", label="Vegetação nativa hoje"),
                       Patch(color="#c62828", label="APP de rio a recompor"),
                       Patch(color="#ffb74d", label="Sugestão de área para a Reserva Legal"),
                       Patch(color="#e0e0e0", label="Uso atual (lavoura, pasto etc.)")]
              + ([Patch(color="#29b6f6", label="Córrego provável (relevo) e nascente")] if p.get("usa_relevo") else []),
              loc="upper center", bbox_to_anchor=(0.5, -0.01), ncol=2, fontsize=7.5, frameon=False)
    y = 0.43
    linhas = [
        ("APP de rio", None),
        (f"Faixa a recompor em área consolidada ({_br(p['modulos'])} módulos fiscais)", f"{p['faixa_app_m']:.0f} m"),
        ("Nascentes estimadas no imóvel (raio de 15 m a recompor)", f"{p.get('nascentes', 0)}"),
        *([(f"Lagoas naturais prováveis (1 ha ou mais; faixa de {p['faixa_lagoa_m']:.0f} m)", f"{p['lagoas']}")]
          if p.get("lagoas") else []),
        ("APP total (rios 30 m, nascentes e lagoas 50 m, dentro do imóvel)", f"{_br(p['app_ha'])} ha"),
        *([("   dos quais em córregos prováveis tirados do relevo", f"{_br(p['app_relevo_ha'])} ha")]
          if p.get("usa_relevo") else []),
        ("Vegetação nativa dentro da APP hoje", f"{_br(p['nativa_app_ha'])} ha"),
        ("A recompor: faixa de área consolidada", f"{_br(p['app_recompor_consolidada_ha'])} ha"),
        ("A recompor: mata tirada depois de jul/2008 (faixa cheia)", f"{_br(p['app_recompor_pos2008_ha'])} ha"),
        ("Total de APP a recompor", f"{_br(p['app_recompor_ha'])} ha"),
        ("Reserva Legal", None),
        ("Exigida" + (" (até 4 MF: a nativa de 2008, limitada a 20%)" if p["modulos"] <= 4 else " (20% da área)"),
         f"{_br(p['rl_meta_ha'])} ha"),
        ("Vegetação nativa hoje no imóvel", f"{_br(p['nativa_hoje_ha'])} ha"),
        ("Falta (já contando a APP recomposta, art. 15)", f"{_br(p['rl_deficit_ha'])} ha"),
    ]
    for k, v in linhas:
        if v is None:
            y -= 0.006
            fig.text(0.06, y, k, fontsize=9.5, weight="bold")
        else:
            destaque = k.startswith(("Total", "Falta"))
            fig.text(0.08, y, k, fontsize=8.5, weight="bold" if destaque else "normal")
            fig.text(0.92, y, v, fontsize=8.5, ha="right", weight="bold" if destaque else "normal",
                     color=VERMELHO if destaque and not v.startswith("0,0") else "black")
        y -= 0.02
    if not p["tem_rios"]:
        fig.text(0.08, y, "Nenhum rio ou córrego foi achado no imóvel: confira nascentes e córregos em campo.",
                 fontsize=8, color=AMARELO)
        y -= 0.02
    if p.get("agua_ha", 0) >= 1:
        txt = _texto_agua(p)
        for ln in textwrap.wrap(txt, 110):
            fig.text(0.08, y, ln, fontsize=8, color=AMARELO)
            y -= 0.016
    if p["rl_deficit_ha"] > 0:
        for ln in textwrap.wrap("A sugestão laranja junta a nova RL à mata e à APP que já existem, formando "
                                "corredores. A RL também pode ser compensada fora do imóvel (art. 66).", 105):
            fig.text(0.08, y, ln, fontsize=8)
            y -= 0.016
    fonte_rios = ("rios da base do Ibama mais córregos prováveis tirados do relevo (Copernicus DEM 30 m; nascentes "
                  "= cabeceiras desses córregos, a conferir)" if p.get("usa_relevo") else
                  "rios da base do Ibama (nascentes = pontas de rio da base)")
    expl = ("Como foi feito: " + fonte_rios + ", uso do solo do MapBiomas (pixel de 30 m) e as regras dos "
            "arts. 4º, 12, 15, 61-A e 67 da Lei 12.651/2012 e 14, 27, 28 e 32 da Lei SP 15.684/2015 (PRA paulista), "
            "com rios de até 10 m de largura. Lagoas: água do MapBiomas isolada de córrego. Não entram veredas, "
            "topos de morro nem a dispensa de RL por desmate legal na época (art. 27 da lei paulista). Os números são uma "
            "estimativa para começar o projeto: o profissional responsável deve conferir em campo, ajustar e assinar.")
    ys = 0.012 + 0.012 * len(textwrap.wrap(expl, 135))   # texto termina no pé da página
    y = min(ys, y - 0.01)
    for ln in textwrap.wrap(expl, 135):
        fig.text(0.06, y, ln, fontsize=6.6, color="#424242")
        y -= 0.012
    pdf.savefig(fig)
    plt.close(fig)
