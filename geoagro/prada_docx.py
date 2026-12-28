"""Rascunho do PRADA em Word (.docx), para a consultoria editar, completar e assinar."""
from __future__ import annotations

import io

import numpy as np


def _br(v, casas=1):
    return f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def cronograma(app_ha: float, rl_ha: float, etapas: int = 10, anos_por_etapa: int = 2) -> list[dict]:
    """1/10 da área a cada 2 anos, em 20 anos, começando pela APP (art. 28, p. único, Lei SP 15.684/2015)."""
    total = app_ha + rl_ha
    if total <= 0:
        return []
    passo = total / etapas
    linhas, feito_app, feito_rl = [], 0.0, 0.0
    for i in range(1, etapas + 1):
        resta = passo
        a = min(resta, app_ha - feito_app)
        feito_app += a
        resta -= a
        b = min(resta, rl_ha - feito_rl)
        feito_rl += b
        linhas.append({"etapa": i, "ate_ano": i * anos_por_etapa, "app_ha": a, "rl_ha": b,
                       "acumulado_ha": feito_app + feito_rl})
    return linhas


def _mapa_png(nat, app, sug, dentro, depois, transform, imovel, rios, corregos=None) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap
    from matplotlib.patches import Patch

    img = np.zeros(dentro.shape, np.uint8)
    img[dentro & (depois > 0)] = 1
    img[nat] = 2
    img[sug] = 3
    img[app] = 4
    t = transform
    h, w = dentro.shape
    ext = (t.c, t.c + t.a * w, t.f + t.e * h, t.f)
    fig, ax = plt.subplots(figsize=(6.5, 6.0), dpi=150)
    ax.imshow(img, cmap=ListedColormap(["#ffffff", "#e0e0e0", "#2e7d32", "#ffb74d", "#c62828"]),
              vmin=0, vmax=4, interpolation="nearest", extent=ext)
    if rios is not None and not rios.empty:
        rios.to_crs(4326).plot(ax=ax, color="#1565c0", linewidth=0.8)
    if corregos is not None and not corregos["linhas"].empty:
        corregos["linhas"].plot(ax=ax, color="#29b6f6", linewidth=0.6)
        if not corregos["nascentes"].empty:
            corregos["nascentes"].plot(ax=ax, color="#0d47a1", markersize=6)
    imovel.to_crs(4326).boundary.plot(ax=ax, color="black", linewidth=0.8)
    ax.set_xlim(ext[0], ext[1])
    ax.set_ylim(ext[2], ext[3])
    ax.set_axis_off()
    ax.legend(handles=[Patch(color="#2e7d32", label="Vegetação nativa hoje"),
                       Patch(color="#c62828", label="APP a recompor"),
                       Patch(color="#ffb74d", label="Sugestão para a Reserva Legal"),
                       Patch(color="#e0e0e0", label="Uso atual")],
              loc="upper center", bbox_to_anchor=(0.5, -0.01), ncol=2, fontsize=8, frameon=False)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def gerar(r, d, extras, caminho: str):
    from docx import Document
    from docx.shared import Cm, Pt

    p = r.prada
    nat, app, sug, t = extras["prada"]
    _, depois, dentro, _ = extras["uso"]
    doc = Document()
    estilo = doc.styles["Normal"]
    estilo.font.name = "Calibri"
    estilo.font.size = Pt(10.5)

    from . import config
    cfg = config.ler()
    if cfg["consultoria"]:
        sec = doc.sections[0]
        cab = sec.header.paragraphs[0]
        cab.text = cfg["consultoria"] + (f" · {cfg['contato']}" if cfg["contato"] else "")
    doc.add_heading("Projeto de Recomposição de Áreas Degradadas e Alteradas (PRADA)", level=1)
    doc.add_paragraph().add_run("RASCUNHO gerado automaticamente pela Ficha Rural a partir de bases públicas. "
                                "Deve ser conferido em campo, completado e assinado pelo responsável técnico.").italic = True

    doc.add_heading("1. Identificação do imóvel", level=2)
    tab = doc.add_table(rows=0, cols=2)
    tab.style = "Light Grid Accent 1"
    for k, v in [("Código do CAR", r.cod_imovel), ("Município/UF", f"{r.municipio}/{r.uf}"),
                 ("Área do imóvel (calculada)", f"{_br(r.area_calculada_ha, 2)} ha"),
                 ("Área declarada no CAR", f"{_br(r.area_declarada_ha, 2)} ha"),
                 ("Módulos fiscais", _br(r.modulos_fiscais)), ("Situação do CAR", r.situacao_car),
                 ("Proprietário / possuidor", "[preencher]"), ("Matrícula / CCIR", "[preencher]")]:
        c = tab.add_row().cells
        c[0].text, c[1].text = k, str(v)

    doc.add_heading("2. Diagnóstico", level=2)
    u = r.uso_solo or {}
    conv = u.get("conversao", {})
    doc.add_paragraph(
        f"Vegetação nativa em {u.get('ano_antes', 2008)}: {_br(p['nativa_2008_ha'])} ha. "
        f"Vegetação nativa em {u.get('ano_depois', 'hoje')}: {_br(p['nativa_hoje_ha'])} ha "
        f"(MapBiomas). Nativa de 2008 que virou uso: {_br(conv.get('perdida_ha', 0))} ha.")
    alertas = [c for c in r.checagens if c.get("encontrados")]
    if alertas:
        doc.add_paragraph("Alertas das bases públicas (ver ficha do imóvel):")
        for c in alertas:
            doc.add_paragraph(f"{c['nome']}: {c['situacao']}", style="List Bullet")

    doc.add_heading("3. Áreas a recompor", level=2)
    tab = doc.add_table(rows=1, cols=2)
    tab.style = "Light Grid Accent 1"
    tab.rows[0].cells[0].text, tab.rows[0].cells[1].text = "Item", "Área"
    for k, v in [
        (f"Faixa de APP de rio em área consolidada ({_br(p['modulos'])} MF)", f"{p['faixa_app_m']:.0f} m"),
        ("Nascentes estimadas no imóvel", str(p.get("nascentes", 0))),
        *([(f"Lagoas naturais prováveis (faixa de {p['faixa_lagoa_m']:.0f} m em área consolidada)",
             f"{p['lagoas']} ({_br(p['lagoas_ha'])} ha de espelho d'água)")] if p.get("lagoas") else []),
        ("APP total dentro do imóvel", f"{_br(p['app_ha'])} ha"),
        *([("  dos quais em córregos prováveis tirados do relevo", f"{_br(p['app_relevo_ha'])} ha")]
          if p.get("usa_relevo") else []),
        ("Vegetação nativa dentro da APP", f"{_br(p['nativa_app_ha'])} ha"),
        ("APP a recompor (área consolidada)", f"{_br(p['app_recompor_consolidada_ha'])} ha"),
        ("APP a recompor (mata tirada depois de 22/07/2008)", f"{_br(p['app_recompor_pos2008_ha'])} ha"),
        ("Total de APP a recompor", f"{_br(p['app_recompor_ha'])} ha"),
        ("Reserva Legal exigida" + (" (até 4 MF: nativa de 2008)" if p["modulos"] <= 4 else " (20%)"),
         f"{_br(p['rl_meta_ha'])} ha"),
        ("Déficit de Reserva Legal (APP recomposta já computada)", f"{_br(p['rl_deficit_ha'])} ha"),
    ]:
        c = tab.add_row().cells
        c[0].text, c[1].text = k, v
    if p.get("agua_ha", 0) >= 1:
        from .ficha import _texto_agua
        doc.add_paragraph(_texto_agua(p))

    doc.add_heading("4. Localização proposta", level=2)
    doc.add_picture(io.BytesIO(_mapa_png(nat, app, sug, dentro, depois, t, d["imovel"], d["rios"],
                                          d.get("corregos"))), width=Cm(15))
    doc.add_paragraph("A área sugerida para a Reserva Legal fica junto à vegetação e à APP existentes, para "
                      "formar corredores. Ela pode ser trocada por compensação fora do imóvel (art. 66 da Lei "
                      "12.651/2012), quando couber.")

    doc.add_heading("5. Método de recomposição", level=2)
    doc.add_paragraph("[Escolher e justificar: condução da regeneração natural, plantio de nativas em área "
                      "total, enriquecimento ou plantio intercalado com exóticas (até 50% da área, art. 29 "
                      "da Lei SP 15.684/2015). Indicar espécies, espaçamento, cercamento e manutenção.]")

    doc.add_heading("6. Cronograma", level=2)
    doc.add_paragraph("Recomposição em até 20 anos, com no mínimo 1/10 da área a cada 2 anos, começando pela "
                      "APP (art. 28, parágrafo único, Lei SP 15.684/2015).")
    linhas = cronograma(p["app_recompor_ha"], p["rl_deficit_ha"])
    if linhas:
        tab = doc.add_table(rows=1, cols=5)
        tab.style = "Light Grid Accent 1"
        for i, h in enumerate(["Etapa", "Até o ano", "APP (ha)", "Reserva Legal (ha)", "Acumulado (ha)"]):
            tab.rows[0].cells[i].text = h
        for ln in linhas:
            c = tab.add_row().cells
            c[0].text, c[1].text = str(ln["etapa"]), f"{ln['ate_ano']}º"
            c[2].text, c[3].text, c[4].text = _br(ln["app_ha"]), _br(ln["rl_ha"]), _br(ln["acumulado_ha"])
    else:
        doc.add_paragraph("Não foi estimada área a recompor.")

    doc.add_heading("7. Lançamento no SiCAR-SP (módulo PRA)", level=2)
    doc.add_paragraph("No SiCAR-SP, o PRADA tem um formulário por área a recompor (diagnóstico, ao menos uma foto "
                      "panorâmica, estratégia e cronograma) e um cronograma de monitoramento. As áreas abaixo "
                      "estão no arquivo KML que acompanha este rascunho (abre no Google Earth e no QGIS). Pedaços a "
                      "menos de 100 m entre si foram juntados numa área só. Por seguir os pixels do mapa, a soma "
                      "do KML pode diferir alguns por cento da tabela da seção 3.")
    areas = extras.get("prada_areas")
    if areas is not None and len(areas):
        tab = doc.add_table(rows=1, cols=5)
        tab.style = "Light Grid Accent 1"
        for i, h in enumerate(["Área", "Tipo", "Área (ha)", "Latitude", "Longitude"]):
            tab.rows[0].cells[i].text = h
        mostrar = areas.head(40)
        for _, a in mostrar.iterrows():
            c = tab.add_row().cells
            c[0].text, c[1].text, c[2].text = a["id"], a["tipo"], _br(a["area_ha"])
            c[3].text, c[4].text = f"{a['lat']:.5f}".replace(".", ","), f"{a['lon']:.5f}".replace(".", ",")
        if len(areas) > len(mostrar):
            doc.add_paragraph(f"(mais {len(areas) - len(mostrar)} áreas pequenas no arquivo KML)")
    else:
        doc.add_paragraph("Não há área a recompor estimada.")
    doc.add_paragraph("Monitoramento (Manual de Monitoramento do PRADA, SiCAR-SP): até 6 monitoramentos em até 20 "
                      "anos. No 1º (2 anos) informa-se só o percentual de cobertura do solo com vegetação nativa; "
                      "nos seguintes, os demais indicadores do grupo de vegetação (Grupo 1: florestas ombrófilas e "
                      "estacionais; Grupo 2: cerradão e cerrado; Grupo 3: campos). Parcelas de 4 x 25 m, desenhadas "
                      "no mapa, com fotos datadas. O envio não pode ser editado depois.")
    tab = doc.add_table(rows=1, cols=3)
    tab.style = "Light Grid Accent 1"
    for i, h in enumerate(["Monitoramento", "Ano", "O que informar"]):
        tab.rows[0].cells[i].text = h
    for n, ano, o in [(1, 2, "Cobertura do solo com vegetação nativa (%)"), (2, 4, "[indicadores do grupo]"),
                      (3, 6, "[indicadores do grupo]"), (4, 10, "[indicadores do grupo]"),
                      (5, 15, "[indicadores do grupo]"), (6, 20, "[indicadores do grupo]")]:
        c = tab.add_row().cells
        c[0].text, c[1].text, c[2].text = f"{n}º", f"{ano}º", o
    doc.add_paragraph("Grupo de vegetação: [preencher]. Datas sugeridas: ajustar ao Termo de Compromisso.")

    doc.add_heading("8. Limitações deste rascunho", level=2)
    if p.get("usa_relevo"):
        lim = (d.get("corregos") or {}).get("limite_ha", 20)
        rios_txt = ("Rios da base do Ibama somados aos córregos prováveis tirados do relevo (Copernicus DEM 30 m, "
                    f"onde a água de mais de {lim:.0f} ha se junta), todos com até 10 m de largura. Nascentes = "
                    "cabeceiras desses córregos. O relevo é modelo de superfície e pode errar sob mata ou em "
                    "área plana: conferir cada córrego e nascente em campo ou em imagem.")
    else:
        rios_txt = ("Rios da base do Ibama (escala regional: córregos pequenos podem faltar), considerados com até "
                    "10 m de largura; nascentes estimadas pelas pontas dos trechos de rio. Conferir em campo.")
    for t_ in [rios_txt,
               "Uso do solo do MapBiomas, pixel de 30 m: faixas estreitas têm erro maior.",
               "Não considera veredas, topos de morro nem a dispensa de Reserva Legal por supressão "
               "feita conforme a lei da época (art. 27 da Lei SP 15.684/2015).",
               "Não substitui vistoria, levantamento topográfico nem a análise do órgão ambiental."]:
        doc.add_paragraph(t_, style="List Bullet")

    doc.add_heading("9. Responsável técnico", level=2)
    for k, v in [("Nome:", cfg["responsavel"]), ("Formação / registro no conselho (CREA ou CRBio):", cfg["registro"]),
                 ("Empresa:", cfg["consultoria"]), ("ART nº:", ""), ("Data e assinatura:", "")]:
        if k == "Empresa:" and not v:
            continue
        doc.add_paragraph(f"{k} {v or '______________________________'}")
    doc.add_paragraph().add_run(f"Fontes: CAR (SICAR), Ibama, INPE (PRODES), MapBiomas, Copernicus DEM (ESA). Gerado em {r.gerado_em}.").italic = True
    doc.save(caminho)
