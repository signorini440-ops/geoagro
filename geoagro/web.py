"""Páginas do GeoAgro no navegador: ficha, PRADA, carteira, vários imóveis, mapas e estudo da mata.

Uso: python -m geoagro.web [--porta 8000] [--pasta fichas_web]
Depois abra http://localhost:8000 no navegador.
Usa só a biblioteca padrão do Python (sem dependências novas).
"""
import argparse
import csv
import html
import io
import json
import os
import re
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import bases, config, estudo, ficha, mapa, monitor, perguntas, tela

CODIGO = re.compile(r"^[A-Z]{2}-\d{7}-[0-9A-Z]{4,40}$")
MAX_SIMULTANEAS = 2

_trabalhos: dict[str, dict] = {}  # código -> {"estado": "gerando"|"pronto"|"erro", ...}
_trava = threading.Lock()
_vagas = threading.Semaphore(MAX_SIMULTANEAS)


def normalizar(texto: str) -> str | None:
    cod = re.sub(r"[\s.]", "", (texto or "")).upper()
    return cod if CODIGO.match(cod) else None


def _rodar(cod: str, pasta: str, gerar):
    with _vagas:
        base = os.path.join(pasta, cod)
        try:
            r = gerar(cod, base + ".pdf", base + ".json")
            alertas = [c["nome"] for c in r.checagens if c["encontrados"]]
            info = {"estado": "pronto", "area": r.area_calculada_ha, "alertas": alertas, "avisos": list(r.avisos),
                    "prada": os.path.exists(base + "-PRADA.docx"),
                    "kml": os.path.exists(base + "-PRADA-areas.kml")}
        except Exception as e:  # noqa: BLE001
            info = {"estado": "erro", "erro": str(e)}
    with _trava:
        _trabalhos[cod].update(info, fim=time.time())


def iniciar(cod: str, pasta: str, gerar=None) -> dict:
    """Começa a gerar a ficha (se ainda não estiver gerando) e devolve o estado."""
    gerar = gerar or ficha.gerar
    with _trava:
        t = _trabalhos.get(cod)
        if t and t["estado"] == "gerando":
            return t
        _trabalhos[cod] = {"estado": "gerando", "inicio": time.time()}
    threading.Thread(target=_rodar, args=(cod, pasta, gerar), daemon=True).start()
    return _trabalhos[cod]


def ja_feita(cod: str, pasta: str, dias: float = 7) -> dict | None:
    """Ficha guardada na pasta (feita há menos de `dias`), para mostrar depois de o programa ser religado em vez de
    gerar tudo de novo. None se não houver."""
    base = os.path.join(pasta, cod)
    if not (os.path.exists(base + ".pdf") and os.path.exists(base + ".json")):
        return None
    if time.time() - os.path.getmtime(base + ".json") > dias * 86400:
        return None
    try:
        with open(base + ".json", encoding="utf-8") as f:
            d = json.load(f)
        return {"estado": "pronto", "area": d["area_calculada_ha"],
                "alertas": [c["nome"] for c in d.get("checagens", []) if c.get("encontrados")],
                "avisos": list(d.get("avisos", [])), "prada": os.path.exists(base + "-PRADA.docx"),
                "kml": os.path.exists(base + "-PRADA-areas.kml"), "inicio": os.path.getmtime(base + ".json")}
    except (OSError, ValueError, KeyError):
        return None


_checagem = {"rodando": False, "erro": ""}


def _checar_fundo(checar=None):
    checar = checar or monitor.checar_carteira
    try:
        with _trava:
            c = monitor.ler()
        checar(c, log=lambda *_: None)
        with _trava:
            atual = monitor.ler()          # junta com o que foi incluído durante a checagem
            atual["visto"].update(c["visto"])
            atual["historico"], atual["ultima"] = c["historico"], c.get("ultima")
            monitor.gravar(atual)
        _checagem["erro"] = ""
    except Exception as e:  # noqa: BLE001
        _checagem["erro"] = str(e)[:200]
    finally:
        _checagem["rodando"] = False


def _carteira_html(msg: str = "") -> tuple[str, bool]:
    with _trava:
        c = monitor.ler()
    ult = c["historico"][0] if c["historico"] else None
    novos = {}
    if ult:
        for i in ult["imoveis"]:
            novos[i["car"]] = i
    linhas = []
    for im in c["imoveis"]:
        cod = html.escape(im["car"])
        nome = html.escape(im.get("nome") or "")
        r = novos.get(im["car"])
        if r is None:
            sit = "<small>ainda não checado</small>"
        elif r.get("erro"):
            sit = '<span class="erro">não foi possível checar</span>'
        else:
            nv = [n for n in r["novos"] if not n["primeira_checagem"]]
            sit = ("".join(f'<div class="alerta">NOVO: {html.escape(n["fonte"])} {html.escape(n["data"])} · '
                           f'{str(n["area_ha"]).replace(".", ",")} ha</div>' for n in nv)
                   or '<span class="ok">nada novo</span>')
            if r.get("falhas"):
                sit += f'<div><small>não consultado: {html.escape(", ".join(f.split(":")[0] for f in r["falhas"]))}</small></div>'
        linhas.append(
            f'<div class="linha"><div>{f"<b>{nome}</b><br>" if nome else ""}<small>{cod}</small></div><div>{sit}</div>'
            f'<div class="lado"><a href="/?car={cod}">no mapa</a><a href="/ficha?car={cod}">ficha</a>'
            f'<form method="post" action="/carteira/remover"><input type="hidden" name="car" value="{cod}">'
            f'<button class="link" type="submit">tirar</button></form></div></div>')
    tabela = "".join(linhas) or "<p>Nenhum imóvel na carteira ainda.</p>"
    rodando = _checagem["rodando"]
    topo = (f'<p>Última checagem: <b>{html.escape(c.get("ultima") or "nunca")}</b></p>'
            + ('<p role="status">Checando os imóveis... <small>a página se atualiza sozinha</small></p>' if rodando else
               '<form method="post" action="/carteira/checar" class="acoes">'
               '<button type="submit" class="principal">Checar agora</button></form>' if linhas else "")
            + (f'<p class="erro">{html.escape(_checagem["erro"])}</p>' if _checagem["erro"] else ""))
    form = ('<h2>Incluir imóvel</h2><form method="post" action="/carteira/incluir">'
            '<label for="c-car">Código do CAR</label><input type="text" id="c-car" name="car" placeholder="SP-3541406-...">'
            '<label for="c-nome">Nome (opcional)</label><input type="text" id="c-nome" name="nome" placeholder="Fazenda Boa Vista">'
            '<button type="submit" class="principal">Incluir</button></form>')
    expl = ("<h2>O que é checado</h2><p><small>Desmatamento novo (PRODES e alertas DETER do INPE) e embargos novos "
            "(Ibama e ICMBio) dentro de cada imóvel. Na primeira vez, o que já existe fica registrado e não vira "
            "aviso. Depois, só aparece o que for novo.</small></p>")
    return f"<h1>Minha carteira</h1>{msg}{topo}{tabela}{form}{expl}{LINKS}", rodando


def _pct(v):
    return "–" if v is None else f"{100 * v:.0f}%"


def _estudo_html(r: dict, prog: dict, notas=None, madura=None, cons=None) -> str:
    """Área Notas: a nota de cada mapa contra os pontos marcados (contas em estudo.notas e estudo.resultado)."""
    ha = lambda v: f"{v:,.0f}".replace(",", ".")  # noqa: E731
    pp = lambda v, m: f"{100 * v:.0f}%" + (f" <small>± {100 * m:.0f}</small>" if m is not None else "")  # noqa: E731
    extra = {"ndvi_simples": "Método simples (só o verde na seca)"}
    nome = lambda k: html.escape(bases.POR_CHAVE[k].nome if k in bases.POR_CHAVE else extra.get(k, k))  # noqa: E731
    titulo = "<h1>Notas dos mapas de mata</h1>"
    topo = (f"<p>{prog['feitos']} de {prog['total']} pontos marcados. "
            + ("Obrigado: todos os pontos foram vistos.</p>" if prog["feitos"] >= prog["total"]
               else '<a href="/estudo">Continuar marcando</a></p>'))
    if not r["pronto"]:
        return f"{titulo}{topo}<p>As notas aparecem aqui depois das suas primeiras respostas.</p>"
    poucos = [e["estrato"] for e in r["estratos"] if (e["pontos"] or 0) < 2]
    if poucos or not notas:
        return (f"{titulo}{topo}<p class=\"alerta\">{len(poucos)} de {len(r['estratos'])} grupos ainda têm menos de 2 "
                "respostas. As notas aparecem quando todos tiverem pelo menos 2.</p>")

    def veredito(d):
        if d["dif_mapbiomas"] is None:
            return '<span class="fraco">referência</span>'
        dif, m = d["dif_mapbiomas"], d["margem_dif"]
        txt = f"{100 * dif:+.1f} <small>± {100 * m:.1f}</small>".replace(".", ",")
        if dif - m > 0:
            return f'<span class="ok">{txt} melhor</span>'
        if dif + m < 0:
            return f'<span class="alerta">{txt} pior</span>'
        return f"{txt} <small>empate</small>"
    linhas = "".join(
        f"<tr><td>{nome(d['mapa'])}</td><td>{pp(d['acerto_geral'], d['margem_geral'])}</td>"
        f"<td>{veredito(d)}</td><td>{pp(d['acerto_usuario'], d['margem_usuario'])}</td>"
        f"<td>{pp(d['acerto_produtor'], d['margem_produtor'])}</td></tr>" for d in notas)
    tabela = ('<div class="tabela"><table><thead><tr><th scope="col">Mapa</th><th scope="col">Acerto geral</th>'
              '<th scope="col">Contra o MapBiomas</th><th scope="col">Quando diz mata, é mata</th>'
              f'<th scope="col">Da mata que existe, mostra</th></tr></thead><tbody>{linhas}</tbody></table></div>')
    linhas2 = "".join(
        f"<tr><td>{nome(d['mapa'])}</td><td>{ha(d['mata_no_mapa_ha'])} ha</td><td>{100 * d['acerto_simples']:.0f}%</td>"
        f"<td>{d['plantacao_como_mata'][0]} de {d['plantacao_como_mata'][1]}</td></tr>" for d in notas)
    tabela2 = ('<h2>Mais sobre cada mapa</h2><div class="tabela"><table><thead><tr><th scope="col">Mapa</th>'
               '<th scope="col">Mata no mapa</th><th scope="col">Conta simples</th>'
               f'<th scope="col">Plantação que chama de mata</th></tr></thead><tbody>{linhas2}</tbody></table></div>')
    est = notas[0]
    resumo = (f'<div class="dado"><span>Mata estimada pelos seus pontos</span><span>{ha(est["mata_estimada_ha"])} ha '
              f'<small>± {ha(est["margem_estimada_ha"])}</small></span></div>'
              f'<div class="dado"><span>Área estudada (imóveis do CAR no Oeste Paulista)</span><span>{ha(r["area_total_ha"])} ha</span></div>')
    if cons and cons["pares"]:
        resumo += (f'<div class="dado"><span>Pontos vistos 2 vezes: mesma resposta</span><span>{cons["iguais"]} de {cons["pares"]}'
                   f'</span></div><div class="dado"><span>Pontos vistos 2 vezes: mesmo "é mata ou não"</span>'
                   f'<span>{cons["iguais_mata_ou_nao"]} de {cons["pares_sem_incerto"]}</span></div>')
    sens = ""
    if madura:
        sens = ("<h2>E se mata em recuperação não contasse?</h2><p>Mesmas contas, contando só a mata formada.</p>"
                '<div class="tabela"><table><thead><tr><th scope="col">Mapa</th><th scope="col">Quando diz mata, é mata</th>'
                '<th scope="col">Da mata que existe, mostra</th></tr></thead><tbody>'
                + "".join(f"<tr><td>{nome(d['mapa'])}</td><td>{pp(d['acerto_usuario'], d['margem_usuario'])}</td>"
                          f"<td>{pp(d['acerto_produtor'], d['margem_produtor'])}</td></tr>" for d in madura)
                + f"</tbody></table></div><p class=\"fraco\">Mata formada estimada: {ha(madura[0]['mata_estimada_ha'])} ha "
                f"± {ha(madura[0]['margem_estimada_ha'])}.</p>")
    grupos = "".join(
        f"<tr><td>{html.escape(e['descricao'])}</td><td>{ha(e['area_ha'])} ha</td><td>{e['pontos']}</td>"
        f"<td>{_pct(e['prop_mata'])}</td></tr>" for e in r["estratos"])
    return (f"{titulo}{topo}<p>Cada mapa foi comparado com o que você viu na imagem, nos mesmos pontos. "
            f"O número depois do ± é a margem de erro (95%).</p>{tabela}{resumo}{tabela2}"
            "<h2>Como ler</h2><ul>"
            "<li><b>Acerto geral</b>: em quanto da área o mapa acerta se é mata ou não. Fica alto em todos porque a maior "
            "parte da região é pasto e lavoura, fácil de acertar.</li>"
            "<li><b>Contra o MapBiomas</b>: diferença no acerto geral, em pontos percentuais, medida nos mesmos pontos. "
            "\"Empate\" quer dizer que a diferença cabe na margem de erro.</li>"
            "<li><b>Conta simples</b>: só a porcentagem de pontos certos, sem pesar pela área. Erra porque sorteamos "
            "mais pontos onde há mata (para medir melhor a mata), e lá os mapas erram mais.</li>"
            "<li><b>Quando diz mata, é mata</b>: das áreas que o mapa pinta de mata, quanto é mata de verdade.</li>"
            "<li><b>Da mata que existe, mostra</b>: da mata que você viu, quanto o mapa pinta.</li>"
            "<li><b>Nosso mapa</b> e <b>método simples</b>: foram testados às cegas. Cada ponto foi julgado por um "
            "modelo treinado sem ele e sem os pontos vizinhos (blocos de uns 27 km). O método simples só usa um "
            "limite de verde na imagem da seca, escolhido do mesmo jeito.</li>"
            "<li><b>Plantação que chama de mata</b>: dos pontos que você marcou como plantação, quantos o mapa chama de mata.</li></ul>"
            f"{sens}<h2>Por grupo de pontos</h2>"
            '<div class="tabela"><table><thead><tr><th scope="col">Grupo (pelo MapBiomas)</th><th scope="col">Área</th>'
            f'<th scope="col">Pontos</th><th scope="col">Eram mata</th></tr></thead><tbody>{grupos}</tbody></table></div>'
            "<p><small>Pontos sorteados ao acaso dentro de cada grupo e pesados pela área do grupo. "
            "\"Não dá para saber\" fica fora; plantação conta como não mata; mata em recuperação conta como mata. "
            "Contas: Olofsson e outros (2014) e, para os mapas que não fizeram os grupos, Stehman (2014). "
            'As mesmas contas em SQL estão em <a href="/perguntas?p=acerto_por_mapa">Perguntas</a>.</small></p>')


LINKS = ('<div class="links"><a href="/">Achar um imóvel</a><a href="/carteira">Minha carteira</a>'
         '<a href="/lote">Vários imóveis de uma vez</a><a href="/escritorio">Dados do escritório</a></div>')

def _escritorio_html(msg: str = "") -> str:
    c = config.ler()
    campos = "".join(f'<label for="e-{k}">{html.escape(rot)}</label>'
                     f'<input type="text" id="e-{k}" name="{k}" maxlength="120" value="{html.escape(c[k])}">'
                     for k, rot in config.CAMPOS.items())
    opc = "".join(f'<option value="{v}"{" selected" if c["relevo"] == v else ""}>{html.escape(t)}</option>'
                  for v, t in config.RELEVO.items())
    relevo = f'<label for="e-relevo">Córregos pequenos tirados do relevo</label><select id="e-relevo" name="relevo">{opc}</select>'
    return (f"<h1>Dados do escritório</h1>{msg}"
            "<p>Entram no cabeçalho e na assinatura do rascunho do PRADA em Word. Valem para as próximas fichas.</p>"
            f'<form method="post" action="/escritorio">{campos}{relevo}'
            f'<button type="submit" class="principal">Salvar</button></form>{LINKS}')


def _inicio(msg: str = "") -> str:
    return (f"<h1>Achar um imóvel</h1>{msg}<p>Clique na propriedade no mapa, ou busque no alto pelo código do CAR, "
            "pelo município ou por uma coordenada do Google Maps.</p>"
            '<label for="mun">Ir para o município</label><select id="mun"><option value="">Escolher...</option></select>'
            '<div class="acoes"><button type="button" id="gps">Ir para onde estou</button></div>'
            "<p><small>As divisas dos imóveis aparecem quando o mapa está bem de perto. A ficha leva de meio minuto "
            f"a alguns minutos, conforme os servidores públicos (CAR, INPE, Ibama) respondem.</small></p>{LINKS}")


ESTATICO = tela.ESTATICO
TIPOS = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".png": "image/png",
         ".woff2": "font/woff2"}


def _caixa(texto: str):
    try:
        b = [float(x) for x in texto.split(",")]
    except ValueError:
        return None
    if len(b) != 4 or not (-75 < b[0] < b[2] < -30 and -35 < b[1] < b[3] < 6) or (b[2] - b[0]) * (b[3] - b[1]) > 0.05:
        return None
    return b


MAX_LOTE = 30
SUFIXOS = (".pdf", "-PRADA.docx", "-PRADA-areas.kml", ".json")


def ler_lote(texto: str) -> tuple[list[str], list[str]]:
    """Separa os códigos (linhas, vírgulas ou ponto e vírgula). Devolve (válidos sem repetir, inválidos)."""
    bons, ruins = [], []
    for parte in re.split(r"[\n\r,;]+", texto or ""):
        if not parte.strip():
            continue
        cod = normalizar(parte)
        if cod is None:
            ruins.append(parte.strip()[:60])
        elif cod not in bons:
            bons.append(cod)
    return bons, ruins


def _lote_form(valor: str = "", msg: str = "") -> str:
    return (f"{msg}"
            '<form method="get" action="/lote"><label for="cars">Códigos do CAR (um por linha, até 30)</label>'
            f'<textarea id="cars" name="cars" rows="8">'
            f'{html.escape(valor)}</textarea><button type="submit" class="principal">Gerar todas</button></form>'
            "<p><small>As fichas são feitas duas por vez. No fim dá para baixar tudo num arquivo só, "
            "com uma planilha de resumo.</small></p>")


def _lote_html(cods: list[str], ruins: list[str]) -> tuple[str, bool]:
    linhas, falta = [], False
    for cod in cods:
        with _trava:
            t = dict(_trabalhos.get(cod) or {"estado": "gerando", "inicio": time.time()})
        c = html.escape(cod)
        if t["estado"] == "gerando":
            falta = True
            sit = f"gerando... {int(time.time() - t['inicio'])} s"
        elif t["estado"] == "erro":
            sit = f'<span class="erro">não deu certo: {html.escape(t["erro"][:120])}</span>'
        else:
            al = t.get("alertas") or []
            sit = (f'<span class="alerta">{len(al)} alerta(s)</span>' if al else '<span class="ok">sem alerta</span>')
            sit += f' · <a href="/ficha?car={c}">abrir</a>'
        linhas.append(f'<div class="linha"><div>{c}</div><div>{sit}</div></div>')
    aviso = (f'<p class="erro">Códigos ignorados (formato errado): {html.escape(", ".join(ruins))}</p>' if ruins else "")
    cab = "\n".join(cods)
    lista = quote(",".join(cods))
    algum = any((_trabalhos.get(c) or {}).get("estado") == "pronto" for c in cods)
    falhou = any((_trabalhos.get(c) or {}).get("estado") == "erro" for c in cods)
    botoes = ""
    if not falta:
        if algum:
            botoes += f'<a class="botao principal" href="/lote/baixar?cars={lista}">Baixar tudo (arquivo .zip)</a>'
        if falhou:
            botoes += f'<a class="botao" href="/lote?cars={lista}&amp;de_novo=1">Tentar de novo os que falharam</a>'
        botoes += ('<form method="post" action="/carteira/incluir_lote">'
                   f'<input type="hidden" name="cars" value="{html.escape(",".join(cods))}">'
                   '<button type="submit">Pôr todos na carteira</button></form>')
    rodape = '<p role="status"><small>Esta página se atualiza sozinha.</small></p>' if falta else ""
    return (f'<h1>Vários imóveis ({len(cods)})</h1>{aviso}{"".join(linhas)}<div class="acoes">{botoes}</div>{rodape}'
            f"<details><summary>Fazer outra lista</summary>{_lote_form(cab)}</details>{LINKS}"), falta


def _num(v):
    return f"{v:.2f}".replace(".", ",") if isinstance(v, (int, float)) else ""


def zip_lote(cods: list[str], pasta: str) -> bytes:
    """Junta os arquivos já gerados e uma planilha de resumo (CSV que abre no Excel)."""
    buf = io.BytesIO()
    tab = io.StringIO()
    w = csv.writer(tab, delimiter=";")
    w.writerow(["Código do CAR", "Município", "Área (ha)", "Alertas", "APP total (ha)", "APP a recompor (ha)",
                "Reserva Legal que falta (ha)", "Nascentes", "Mata estimada (ha)", "Mata: de (ha)", "Mata: até (ha)",
                "Situação"])
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for cod in cods:
            base = os.path.join(pasta, cod)
            achou = False
            for suf in SUFIXOS:
                if os.path.exists(base + suf):
                    z.write(base + suf, f"{cod}/{cod}{suf}")
                    achou = True
            try:
                with open(base + ".json", encoding="utf-8") as f:
                    r = json.load(f)
            except (OSError, ValueError):
                r = {}
            p = r.get("prada") or {}
            al = [c.get("nome", "") for c in r.get("checagens") or [] if c.get("encontrados")]
            e = (r.get("mata_margem") or {}).get("estimativa") or {}
            w.writerow([cod, r.get("municipio", ""), _num(r.get("area_calculada_ha")), " | ".join(al),
                        _num(p.get("app_ha")), _num(p.get("app_recompor_ha")), _num(p.get("rl_deficit_ha")),
                        p.get("nascentes", ""), _num(e.get("mata_ha")), _num(e.get("de_ha")), _num(e.get("ate_ha")),
                        "ok" if achou else "não gerada"])
        z.writestr("resumo.csv", "\ufeff" + tab.getvalue())
    return buf.getvalue()


def _sem_endereco(aviso: str) -> str:
    """Tira endereços técnicos (https://...) do aviso mostrado na página."""
    return re.sub(r"\s*\(https?://[^)]*\)?|\s*https?://\S+", "", aviso).strip()


def _ha(v) -> str:
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " ha"


def _resumo(arquivo_json: str) -> tuple[str, str]:
    """(município, linhas do resumo) a partir dos dados da ficha. O que não foi calculado não aparece."""
    try:
        with open(arquivo_json, encoding="utf-8") as f:
            r = json.load(f)
    except (OSError, ValueError):
        return "", ""
    linhas = []
    uso, prada = r.get("uso_solo") or {}, r.get("prada") or {}
    nativa = (uso.get("conversao") or {}).get("nativa_depois_ha")
    for nome, v in ((f"Mata em {uso.get('ano_depois', '')} (MapBiomas)", nativa),
                    ("Beira de rio e nascente a recompor", prada.get("app_recompor_ha")),
                    ("Reserva legal que falta", prada.get("rl_deficit_ha"))):
        if isinstance(v, (int, float)):
            linhas.append(f'<div class="dado"><span>{nome}</span><span>{_ha(v)}</span></div>')
        if nome.startswith("Mata em") and (r.get("mata_margem") or {}).get("estimativa"):
            e = r["mata_margem"]["estimativa"]
            linhas.append(f'<div class="dado"><span>Mata corrigida pelo estudo (95%)</span>'
                          f'<span>entre {_ha(e["de_ha"])} e {_ha(e["ate_ha"])}</span></div>')
    for c in r.get("checagens") or []:
        # "leve" é o que a ficha mostra em laranja, como sobreposição pequena de divisa
        cor = "" if not c.get("consultado", True) else ' class="alerta"' if c.get("encontrados") else ' class="ok"'
        sit = c.get("situacao") or ("Encontrado" if c.get("encontrados") else "Nada encontrado")
        linhas.append(f'<div class="dado"><span>{html.escape(c.get("nome", ""))}</span>'
                      f"<span{cor}>{html.escape(sit)}</span></div>")
    return r.get("municipio") or "", "".join(linhas)


def _estado_html(cod: str, t: dict, pasta: str) -> tuple[str, bool]:
    c = html.escape(cod)
    codigo = f'<div class="cod">{c}</div>'
    if t["estado"] == "gerando":
        seg = int(time.time() - t["inicio"])
        return (f'<h1>Gerando a ficha</h1>{codigo}<p role="status">Já se passaram {seg} s. Costuma levar de meio minuto '
                f"a alguns minutos.</p><p><small>Esta página se atualiza sozinha. Pode olhar outras áreas: "
                f"a ficha continua sendo feita.</small></p>{LINKS}"), True
    if t["estado"] == "erro":
        return (f'<h1>A ficha não saiu</h1>{codigo}<p class="erro">{html.escape(_sem_endereco(t["erro"]))}</p>'
                f'<div class="acoes"><a class="botao principal" href="/ficha?car={c}&amp;de_novo=1">Tentar de novo</a></div>{LINKS}'), False
    municipio, linhas = _resumo(os.path.join(pasta, cod + ".json"))
    if not linhas:
        alertas = t.get("alertas") or []
        linhas = ("<ul>" + "".join(f'<li class="alerta">{html.escape(a)}</li>' for a in alertas) + "</ul>"
                  if alertas else '<p class="ok">Nenhum alerta</p>')
    avisos = "".join(f"<li><small>{html.escape(_sem_endereco(a))}</small></li>" for a in t.get("avisos") or [])
    titulo = f"Imóvel em {html.escape(municipio)}" if municipio else "Ficha pronta"
    return (f"<h1>{titulo}</h1>{codigo}"
            f'<div class="acoes"><a class="botao principal" href="/baixar/{c}.pdf">Baixar a ficha (PDF)</a>'
            + (f'<a class="botao" href="/baixar/{c}-PRADA.docx">Rascunho do PRADA (Word)</a>' if t.get("prada") else "")
            + (f'<a class="botao" href="/baixar/{c}-PRADA-areas.kml">Áreas do PRADA (Google Earth)</a>' if t.get("kml") else "")
            + '<form method="post" action="/carteira/incluir">'
            f'<input type="hidden" name="car" value="{c}"><button type="submit">Pôr na carteira</button></form></div>'
            f'<div class="dado"><span>Área</span><span>{_ha(t["area"])}</span></div>{linhas}'
            + (f"<h2>Avisos</h2><ul>{avisos}</ul>" if avisos else "")
            + f'<div class="links"><a href="/baixar/{c}.json">Dados (JSON)</a><a href="/ficha?car={c}&amp;de_novo=1">Fazer de novo</a></div>'
            + LINKS), False


def _aviso(texto: str) -> bytes:
    return tela.montar(f'<h1>{html.escape(texto)}</h1>{LINKS}')


def _carteira(msg: str = "") -> bytes:
    corpo, rodando = _carteira_html(msg)
    return tela.montar(corpo, titulo="Carteira", atualizar=rodando, endereco="/carteira")


def _escritorio(msg: str = "") -> bytes:
    return tela.montar(_escritorio_html(msg), titulo="Dados do escritório", endereco="/escritorio")


def _lote(corpo: str) -> bytes:
    return tela.montar(f"<h1>Vários imóveis de uma vez</h1>{corpo}{LINKS}", titulo="Vários imóveis")


def criar_servidor(porta: int, pasta: str, gerar=None, host: str = "127.0.0.1", checar=None) -> ThreadingHTTPServer:
    os.makedirs(pasta, exist_ok=True)

    class Pagina(BaseHTTPRequestHandler):
        def _enviar(self, corpo: bytes, tipo="text/html; charset=utf-8", status=200, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(corpo)

        def _camada(self, chave, z, x, y, contra):
            validas = {b.chave for b in bases.DISPONIVEIS}
            if chave not in validas or (contra and contra not in validas) or z > 18 or max(x, y) >= 2 ** z:
                return self._enviar(b"", "text/plain", status=404)
            try:
                png = bases.ladrilho_guardado(chave, z, x, y, contra)
            except Exception as e:  # noqa: BLE001 — um quadro com defeito não derruba o mapa
                return self._enviar(str(e)[:200].encode(), "text/plain; charset=utf-8", status=500)
            if png is None:
                return self._enviar(b"", "text/plain", status=404)
            return self._enviar(png, "image/png", extra={"Cache-Control": "max-age=3600"})

        def _mapa_json(self, rota, q):
            def js(obj, status=200):
                return self._enviar(json.dumps(obj, ensure_ascii=False).encode(), "application/json", status=status)
            sem = {"erro": "A cópia dos CARs da região não está neste computador. Rode: python -m geoagro.copias --so car"}
            try:
                if rota == "/mapa/municipios":
                    return js(mapa.municipios())
                if rota == "/mapa/ponto":
                    lon, lat = float((q.get("lon") or [""])[0]), float((q.get("lat") or [""])[0])
                    if not (-180 <= lon <= 180 and -90 <= lat <= 90):   # também recusa nan e inf
                        raise ValueError
                    r = mapa.no_ponto(lon, lat)
                    return js(sem, 503) if r is None else js({"imoveis": r})
                if rota == "/mapa/imovel":
                    cod = normalizar((q.get("car") or [""])[0])
                    if not cod:
                        return js({"erro": "Código do CAR inválido."}, 400)
                    r = mapa.pelo_codigo(cod)
                    return js(sem, 503) if r is None else js({"imoveis": r})
                b = _caixa((q.get("bbox") or [""])[0])
                if b is None:
                    return js({"type": "FeatureCollection", "features": [], "muitos": True})
                r = mapa.na_caixa(b)
                return js(sem, 503) if r is None else js(r)
            except ValueError:
                return js({"erro": "Ponto inválido."}, 400)

        def _host_ok(self):
            """Só atende pelo endereço do próprio PC: um site de fora que aponte o nome dele para cá
            (DNS rebinding) não consegue ler as páginas. Com --host 0.0.0.0 (rede), qualquer nome vale."""
            if host not in ("127.0.0.1", "localhost", "::1"):
                return True
            nome = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return nome in ("127.0.0.1", "localhost", "::1", "")

        def _seguro(self, fazer):
            if not self._host_ok():
                return self._enviar(_aviso("Pedido recusado."), status=403)
            try:
                return fazer()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:  # noqa: BLE001 — uma página com defeito mostra aviso em vez de cortar a conexão
                import sys
                import traceback
                print(time.strftime("%d/%m/%Y %H:%M:%S"), self.command, self.path[:200], file=sys.stderr)
                traceback.print_exc()
                sys.stderr.flush()
                try:
                    self._enviar(_aviso("Algo deu errado nesta página. Tente de novo; se continuar, avise."), status=500)
                except OSError:
                    pass

        def do_POST(self):  # noqa: N802
            return self._seguro(self._post)

        def do_GET(self):  # noqa: N802
            return self._seguro(self._get)

        def _post(self):
            u = urlparse(self.path)
            origem = self.headers.get("Origin") or self.headers.get("Referer") or ""
            host = self.headers.get("Host") or ""
            if origem and urlparse(origem).netloc != host:   # só aceita formulário da própria página
                return self._enviar(_aviso('Pedido recusado.'), status=403)
            try:
                n = max(0, min(int(self.headers.get("Content-Length") or 0), 10_000))
            except ValueError:
                return self._enviar(_aviso("Pedido inválido."), status=400)
            q = parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
            car = (q.get("car") or [""])[0]
            msg = ""
            if u.path in ("/estudo/rotular", "/estudo/desfazer"):
                con = estudo.conectar()
                try:
                    if u.path == "/estudo/desfazer":
                        estudo.desfazer(con)
                    else:
                        try:
                            estudo.rotular(con, int((q.get("posicao") or ["-1"])[0]), (q.get("rotulo") or [""])[0],
                                          (q.get("nota") or [""])[0])
                        except ValueError as e:
                            return self._enviar(json.dumps({"erro": str(e)}).encode(), "application/json", status=400)
                finally:
                    con.close()
                return self._enviar(b'{"ok": true}', "application/json")
            if u.path == "/carteira/incluir_lote":
                cods, _ = ler_lote((q.get("cars") or [""])[0])
                with _trava:
                    c = monitor.ler()
                    n = sum(monitor.incluir(c, cod) for cod in cods[:MAX_LOTE])
                    monitor.gravar(c)
                msg = f'<p class="ok">{n} imóvel(is) incluído(s) na carteira.</p>' + (
                    f"<p>{len(cods) - n} já estava(m) lá.</p>" if len(cods) > n else "")
            elif u.path == "/carteira/incluir":
                cod = normalizar(car)
                if not cod:
                    msg = '<p class="erro">Código do CAR inválido.</p>'
                else:
                    with _trava:
                        c = monitor.ler()
                        novo = monitor.incluir(c, cod, (q.get("nome") or [""])[0])
                        monitor.gravar(c)
                    msg = '<p class="ok">Incluído.</p>' if novo else "<p>Esse imóvel já estava na carteira.</p>"
            elif u.path == "/carteira/remover":
                with _trava:
                    c = monitor.ler()
                    monitor.remover(c, normalizar(car) or "")
                    monitor.gravar(c)
            elif u.path == "/escritorio":
                config.gravar({k: (q.get(k) or [""])[0] for k in list(config.CAMPOS) + ["relevo"]})
                return self._enviar(_escritorio('<p class="ok">Salvo.</p>'))
            elif u.path == "/carteira/checar":
                if not _checagem["rodando"]:
                    _checagem["rodando"] = True
                    threading.Thread(target=_checar_fundo, args=(checar,), daemon=True).start()
            else:
                return self._enviar(_aviso('Página não encontrada.'), status=404)
            if msg:
                return self._enviar(_carteira(msg), status=200 if "ok" in msg or "já" in msg else 400)
            return self._enviar(b"", status=303, extra={"Location": "/carteira"})

        def _get(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path in ("/", "/mapa"):
                return self._enviar(tela.montar(_inicio()))
            if u.path == "/mapas":
                return self._enviar(tela.montar(tela.mapas_html(), area="mapas", titulo="Mapas"))
            if u.path == "/perguntas":
                corpo = perguntas.pagina((q.get("p") or [""])[0], (q.get("sql") or [""])[0])
                return self._enviar(tela.montar(corpo, area="perguntas", titulo="Perguntas", largo=True))
            if u.path == "/perguntas.csv":
                try:
                    dados = perguntas.csv_bytes((q.get("sql") or [""])[0])
                except ValueError as e:
                    return self._enviar(str(e).encode(), "text/plain; charset=utf-8", status=400)
                return self._enviar(dados, "text/csv; charset=utf-8",
                                    extra={"Content-Disposition": 'attachment; filename="resposta.csv"'})
            if u.path == "/escritorio":
                return self._enviar(_escritorio())
            if u.path == "/carteira":
                return self._enviar(_carteira())
            if u.path.startswith("/estatico/"):
                nome = u.path[len("/estatico/"):]
                if re.fullmatch(r"(images/)?[a-z0-9-]+\.(js|css|png|woff2)", nome):
                    arq = os.path.join(ESTATICO, nome)
                    if os.path.exists(arq):
                        with open(arq, "rb") as f:
                            return self._enviar(f.read(), TIPOS[os.path.splitext(nome)[1]],
                                                extra={"Cache-Control": "max-age=86400"})
            m = re.fullmatch(r"/camada/([a-z0-9_]+)/(\d{1,2})/(\d{1,7})/(\d{1,7})\.png", u.path)
            if m:
                return self._camada(m.group(1), *map(int, m.groups()[1:]), (q.get("contra") or [""])[0] or None)
            if u.path == "/estudo":
                return self._enviar(tela.estudo_html())
            if u.path == "/estudo/proximo":
                con = estudo.conectar()
                try:
                    p = estudo.proximo(con)
                    d = estudo.progresso(con) | {"ponto": {"posicao": p["posicao"], "lon": p["lon"], "lat": p["lat"]} if p else None}
                finally:
                    con.close()
                return self._enviar(json.dumps(d).encode(), "application/json")
            if u.path == "/estudo/resultado":
                con = estudo.conectar()
                try:
                    corpo = _estudo_html(estudo.resultado(con), estudo.progresso(con), estudo.notas(con),
                                         estudo.notas(con, so_mata_madura=True), estudo.consistencia(con))
                finally:
                    con.close()
                return self._enviar(tela.montar(corpo, area="notas", titulo="Notas", largo=True))
            if u.path in ("/mapa/ponto", "/mapa/imovel", "/mapa/limites", "/mapa/municipios"):
                return self._mapa_json(u.path, q)
            if u.path == "/lote":
                texto = (q.get("cars") or [""])[0]
                if not texto.strip():
                    return self._enviar(_lote(_lote_form()))
                cods, ruins = ler_lote(texto)
                if not cods:
                    return self._enviar(_lote(_lote_form(texto, '<p class="erro">Nenhum código válido.</p>')), status=400)
                if len(cods) > MAX_LOTE:
                    msg = f'<p class="erro">São {len(cods)} códigos; o máximo é {MAX_LOTE} por vez.</p>'
                    return self._enviar(_lote(_lote_form(texto, msg)), status=400)
                de_novo = bool(q.get("de_novo"))
                for cod in cods:
                    with _trava:
                        t = _trabalhos.get(cod)
                        if not t and (f := ja_feita(cod, pasta)):
                            t = _trabalhos[cod] = f
                    if not t or (de_novo and t["estado"] == "erro"):
                        iniciar(cod, pasta, gerar)
                if de_novo:   # endereço limpo: senão a página, ao se atualizar, tentaria os que falham para sempre
                    return self._enviar(b"", status=303, extra={"Location": "/lote?cars=" + quote("\n".join(cods + ruins))})
                corpo, atualizar = _lote_html(cods, ruins)
                return self._enviar(tela.montar(corpo, titulo="Vários imóveis", largo=True, atualizar=atualizar))
            if u.path == "/lote/baixar":
                cods, _ = ler_lote((q.get("cars") or [""])[0])
                if not cods or len(cods) > MAX_LOTE:
                    return self._enviar(_aviso('Lista inválida.'), status=400)
                return self._enviar(zip_lote(cods, pasta), "application/zip",
                                    extra={"Content-Disposition": 'attachment; filename="fichas-GeoAgro.zip"'})
            if u.path == "/ficha":
                texto = (q.get("car") or [""])[0]
                cod = normalizar(texto)
                if not cod:
                    msg = '<p class="erro">Código inválido. Formato: UF-código do município-identificador, ex. SP-3541406-89F9...</p>'
                    return self._enviar(tela.montar(_inicio(msg), busca=texto), status=400)
                with _trava:
                    t = _trabalhos.get(cod)
                    if not t and not q.get("de_novo"):
                        t = ja_feita(cod, pasta)
                        if t:
                            _trabalhos[cod] = t
                if not t or (q.get("de_novo") and t["estado"] != "gerando"):
                    t = iniciar(cod, pasta, gerar)
                if q.get("de_novo"):  # endereço limpo: recarregar não começa outra vez
                    return self._enviar(b"", status=303, extra={"Location": f"/ficha?car={cod}"})
                corpo, atualizar = _estado_html(cod, t, pasta)
                return self._enviar(tela.montar(corpo, titulo="Ficha do imóvel", atualizar=atualizar, car=cod))
            m = re.fullmatch(r"/baixar/([A-Z0-9-]+?)(-PRADA\.docx|-PRADA-areas\.kml|\.pdf|\.json)", u.path)
            if m and normalizar(m.group(1)) == m.group(1):
                arq = os.path.join(pasta, f"{m.group(1)}{m.group(2)}")
                if os.path.exists(arq):
                    with open(arq, "rb") as f:
                        dados = f.read()
                    tipo = {".pdf": "application/pdf", ".json": "application/json",
                            "-PRADA-areas.kml": "application/vnd.google-earth.kml+xml"}.get(
                        m.group(2), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
                    nome = {"-PRADA.docx": f"PRADA-{m.group(1)}.docx",
                            "-PRADA-areas.kml": f"PRADA-areas-{m.group(1)}.kml"}.get(m.group(2),
                                                                                     f"ficha-{m.group(1)}{m.group(2)}")
                    return self._enviar(dados, tipo, extra={"Content-Disposition": f'attachment; filename="{nome}"'})
            return self._enviar(_aviso('Página não encontrada.'), status=404)

        def log_message(self, fmt, *args):
            pass

    return _Servidor((host, porta), Pagina)


class _Servidor(ThreadingHTTPServer):
    daemon_threads = True
    # No Windows, "reusar endereço" deixa dois programas ouvirem a mesma porta ao mesmo tempo (abrir o GeoAgro duas
    # vezes): as páginas iam ora para um, ora para o outro. Lá fica desligado; a 2ª cópia avisa e sai.
    allow_reuse_address = os.name != "nt"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="geoagro.web", description="Página para gerar a ficha pelo navegador")
    ap.add_argument("--porta", type=int, default=int(os.environ.get("PORT", 8000)))
    ap.add_argument("--pasta", default="fichas_web")
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 para abrir na rede")
    a = ap.parse_args(argv)
    import faulthandler
    import sys
    try:
        faulthandler.enable()      # se o Python cair por dentro, o motivo vai para a saída de erros
    except (OSError, ValueError, AttributeError):   # saída sem arquivo por trás (ex.: dentro dos testes)
        pass
    try:
        srv = criar_servidor(a.porta, a.pasta, host=a.host)
    except OSError:
        print(f"O GeoAgro já está aberto em http://localhost:{a.porta} (ou outro programa usa a porta {a.porta}).")
        return 0
    print(f"Abra http://localhost:{a.porta} no navegador (Ctrl+C para sair)")
    print(time.strftime("%d/%m/%Y %H:%M:%S"), "programa ligado", file=sys.stderr, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
