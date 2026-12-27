"""Página simples: digita o código do CAR e baixa a ficha.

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
from urllib.parse import parse_qs, urlparse

from . import config, estudo, ficha, mapa, monitor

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


ESTILO = """<style>
body{font-family:system-ui,sans-serif;max-width:640px;margin:40px auto;padding:0 16px;color:#222}
h1{font-size:1.5em;margin-bottom:.2em} .sub{color:#666;margin-top:0}
input[type=text],select{width:100%;font-size:1.05em;padding:10px;box-sizing:border-box;border:1px solid #aaa;border-radius:6px}
button,.botao{background:#2e7d32;color:#fff;border:0;border-radius:6px;padding:10px 18px;font-size:1em;
 margin-top:10px;cursor:pointer;text-decoration:none;display:inline-block}
.erro{color:#c62828} .ok{color:#2e7d32} .alerta{color:#c62828} .caixa{background:#f5f5f5;padding:12px 16px;border-radius:8px}
small{color:#666} table{width:100%;border-collapse:collapse;margin:12px 0}
td{border-bottom:1px solid #ddd;padding:8px 4px;vertical-align:top} label{display:block;margin-top:8px}
button.link{background:none;color:#c62828;padding:0 0 0 8px;margin:0;font-size:.9em;text-decoration:underline}
</style>"""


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
            f"<tr><td><b>{nome}</b><br><small>{cod}</small></td><td>{sit}</td>"
            f'<td><a href="/ficha?car={cod}">ficha</a><form method="post" action="/carteira/remover" '
            f'style="display:inline"><input type="hidden" name="car" value="{cod}">'
            f'<button class="link" type="submit">tirar</button></form></td></tr>')
    tabela = ('<table>' + "".join(linhas) + "</table>") if linhas else "<p>Nenhum imóvel na carteira ainda.</p>"
    rodando = _checagem["rodando"]
    topo = (f'<p>Última checagem: <b>{html.escape(c.get("ultima") or "nunca")}</b></p>'
            + ('<p>Checando os imóveis... <small>a página se atualiza sozinha</small></p>' if rodando else
               '<form method="post" action="/carteira/checar"><button type="submit">Checar agora</button></form>')
            + (f'<p class="erro">{html.escape(_checagem["erro"])}</p>' if _checagem["erro"] else ""))
    form = ('<h3>Incluir imóvel</h3><form method="post" action="/carteira/incluir">'
            '<label>Código do CAR</label><input type="text" name="car" placeholder="SP-3541406-...">'
            '<label>Nome (opcional)</label><input type="text" name="nome" placeholder="Fazenda Boa Vista">'
            '<button type="submit">Incluir</button></form>')
    expl = ("<p><small>A checagem procura desmatamento novo (PRODES e alertas DETER do INPE) e embargos novos "
            "(Ibama e ICMBio) dentro de cada imóvel. Na primeira vez, o que já existe fica registrado e não vira "
            "aviso; depois, só aparece o que for novo.</small></p>")
    return (f'<p><a href="/">← Ficha de um imóvel</a></p><h2>Carteira de imóveis</h2>{msg}{topo}{tabela}{form}{expl}',
            rodando)


def _pct(v):
    return "–" if v is None else f"{100 * v:.0f}%"


def _estudo_html(r: dict, prog: dict) -> str:
    """Resultado do estudo de acerto da mata (contas em estudo.resultado, com SQL)."""
    ha = lambda v: f"{v:,.0f}".replace(",", ".")  # noqa: E731
    linhas = "".join(
        f"<tr><td>{html.escape(e['descricao'])}</td><td>{ha(e['area_ha'])} ha</td><td>{e['pontos']}</td>"
        f"<td>{_pct(e['prop_mata'])}</td></tr>" for e in r["estratos"])
    topo = (f"<p>{prog['feitos']} de {prog['total']} pontos classificados. "
            '<a href="/estudo">Continuar classificando →</a></p>')
    if not r["pronto"]:
        return f'<p><a href="/">← GeoAgro</a></p><h2>Estudo: acerto do mapa de mata</h2>{topo}<p>Ainda sem respostas.</p>'
    poucos = [e["estrato"] for e in r["estratos"] if (e["pontos"] or 0) < 2]
    faltam = (f'<p class="erro">Ainda com menos de 2 respostas em: {", ".join(poucos)}. '
              "Os totais aparecem quando todos os grupos tiverem respostas.</p>" if poucos else "")
    resumo = "" if poucos else (f"<div class=\"caixa\"><p><b>Mata que o MapBiomas mostra nos imóveis:</b> {ha(r['mapa_mata_ha'])} ha<br>"
              f"<b>Mata estimada pelos pontos:</b> {ha(r['mata_estimada_ha'])} ha "
              f"(margem de ± {ha(1.96 * r['erro_padrao_ha'])} ha)<br>"
              f"<b>Quando o mapa diz mata, é mata:</b> {_pct(r['acerto_usuario'])}<br>"
              f"<b>Da mata que existe, o mapa mostra:</b> {_pct(r['acerto_produtor'])}<br>"
              f"<b>Pontos vistos 2 vezes com a mesma resposta:</b> {r['repetidos_iguais']} de {r['repetidos']}</p></div>")
    return (f'<p><a href="/">← GeoAgro</a></p><h2>Estudo: acerto do mapa de mata</h2>{topo}{faltam}{resumo}'
            "<table><tr><td><b>Grupo (pelo MapBiomas)</b></td><td><b>Área</b></td><td><b>Pontos</b></td>"
            f"<td><b>Eram mata</b></td></tr>{linhas}</table>"
            "<p><small>Pontos sorteados ao acaso dentro de cada grupo e pesados pela área do grupo. "
            "Respostas \"não dá para saber\" ficam fora da conta.</small></p>")


def _escritorio_html(msg: str = "") -> str:
    c = config.ler()
    campos = "".join(f'<label>{html.escape(rot)}</label><input type="text" name="{k}" value="{html.escape(c[k])}">'
                     for k, rot in config.CAMPOS.items())
    opc = "".join(f'<option value="{v}"{" selected" if c["relevo"] == v else ""}>{html.escape(t)}</option>'
                  for v, t in config.RELEVO.items())
    relevo = f'<label>Córregos pequenos tirados do relevo</label><select name="relevo">{opc}</select>'
    return (f'<p><a href="/">← Ficha de um imóvel</a></p><h2>Dados do escritório</h2>{msg}'
            f'<form method="post" action="/escritorio">{campos}{relevo}<button type="submit">Salvar</button></form>'
            "<p><small>Esses dados entram no cabeçalho e na assinatura do rascunho do PRADA em Word. "
            "Valem para as próximas fichas.</small></p>")


def _pagina(corpo: str, atualizar: bool = False) -> bytes:
    meta = '<meta http-equiv="refresh" content="5">' if atualizar else ""
    return (f'<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">{meta}'
            f"<title>GeoAgro – Ficha do imóvel</title>{ESTILO}</head><body>"
            f'<h1>GeoAgro</h1><p class="sub">Ficha do imóvel rural a partir do código do CAR</p>{corpo}'
            "</body></html>").encode("utf-8")


def _form(valor: str = "", msg: str = "") -> str:
    return ('<p><a class="botao" href="/mapa">🗺️ Não sabe o código? Ache a propriedade no mapa</a></p>'
            f'<form method="get" action="/ficha"><label>Código do CAR</label><br>'
            f'<input type="text" name="car" value="{html.escape(valor)}" '
            f'placeholder="SP-3541406-89F96C1155B2471A9A1EF8AD591E9B8A" autofocus>'
            f'<button type="submit">Gerar ficha</button></form>{msg}'
            "<p><small>A ficha leva de meio minuto a alguns minutos, conforme os servidores públicos "
            "(CAR, INPE, Ibama) respondem.</small></p>"
            '<p><a href="/carteira">Carteira de imóveis (aviso de desmate ou embargo novo) →</a><br>'
            '<a href="/lote">Vários imóveis de uma vez →</a><br>'
            '<a href="/estudo">Estudo: o mapa de satélite acerta a mata? →</a><br>'
            '<a href="/escritorio">Dados do escritório (vão no rascunho do PRADA) →</a></p>')


ESTATICO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "estatico")
TIPOS = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".png": "image/png",
         ".html": "text/html; charset=utf-8"}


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
    return (f'<p><a href="/">← Ficha de um imóvel</a></p><h2>Vários imóveis de uma vez</h2>{msg}'
            '<form method="get" action="/lote"><label>Códigos do CAR (um por linha, até 30)</label>'
            f'<textarea name="cars" rows="8" style="width:100%;font-size:1em;box-sizing:border-box">'
            f'{html.escape(valor)}</textarea><button type="submit">Gerar todas</button></form>'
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
        linhas.append(f"<tr><td><small>{c}</small></td><td>{sit}</td></tr>")
    aviso = (f'<p class="erro">Códigos ignorados (formato errado): {html.escape(", ".join(ruins))}</p>' if ruins else "")
    cab = "\n".join(cods)
    from urllib.parse import quote
    botao = ("" if falta else
             f'<a class="botao" href="/lote/baixar?cars={quote(",".join(cods))}">Baixar tudo (arquivo .zip)</a>')
    rodape = ("<small>Esta página se atualiza sozinha.</small>" if falta else "")
    if not falta:
        botao += ('<form method="post" action="/carteira/incluir_lote" style="display:inline">'
                  f'<input type="hidden" name="cars" value="{html.escape(",".join(cods))}">'
                  '<button type="submit" style="background:#555">Pôr todos na carteira</button></form>')
    return (f'<p><a href="/">← Ficha de um imóvel</a></p><h2>Vários imóveis ({len(cods)})</h2>{aviso}'
            f"<table>{''.join(linhas)}</table>{botao}<p>{rodape}</p>"
            f'<details><summary>Outra lista</summary>{_lote_form(cab)}</details>'), falta


def _num(v):
    return f"{v:.2f}".replace(".", ",") if isinstance(v, (int, float)) else ""


def zip_lote(cods: list[str], pasta: str) -> bytes:
    """Junta os arquivos já gerados e uma planilha de resumo (CSV que abre no Excel)."""
    buf = io.BytesIO()
    tab = io.StringIO()
    w = csv.writer(tab, delimiter=";")
    w.writerow(["Código do CAR", "Município", "Área (ha)", "Alertas", "APP total (ha)", "APP a recompor (ha)",
                "Reserva Legal que falta (ha)", "Nascentes", "Situação"])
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
            w.writerow([cod, r.get("municipio", ""), _num(r.get("area_calculada_ha")), " | ".join(al),
                        _num(p.get("app_ha")), _num(p.get("app_recompor_ha")), _num(p.get("rl_deficit_ha")),
                        p.get("nascentes", ""), "ok" if achou else "não gerada"])
        z.writestr("resumo.csv", "\ufeff" + tab.getvalue())
    return buf.getvalue()


def _sem_endereco(aviso: str) -> str:
    """Tira endereços técnicos (https://...) do aviso mostrado na página."""
    return re.sub(r"\s*\(https?://[^)]*\)?|\s*https?://\S+", "", aviso).strip()


def _estado_html(cod: str, t: dict) -> tuple[str, bool]:
    c = html.escape(cod)
    if t["estado"] == "gerando":
        seg = int(time.time() - t["inicio"])
        return (f'<div class="caixa"><b>{c}</b><p>Gerando a ficha... {seg} s.</p>'
                "<small>Esta página se atualiza sozinha.</small></div>"), True
    if t["estado"] == "erro":
        return (f'<div class="caixa"><b>{c}</b><p class="erro">Não deu certo: {html.escape(t["erro"])}</p>'
                f'<a class="botao" href="/ficha?car={c}&de_novo=1">Tentar de novo</a></div>{_form()}'), False
    alertas = t.get("alertas") or []
    lista = ("".join(f'<li class="alerta">{html.escape(a)}</li>' for a in alertas)
             if alertas else '<li class="ok">Nenhum alerta</li>')
    avisos = "".join(f"<li><small>{html.escape(_sem_endereco(a))}</small></li>" for a in t.get("avisos") or [])
    area = f"{t['area']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return (f'<div class="caixa"><b>{c}</b> · {area} ha<ul>{lista}{avisos}</ul>'
            f'<a class="botao" href="/baixar/{c}.pdf">Baixar a ficha (PDF)</a> '
            + (f'<a class="botao" href="/baixar/{c}-PRADA.docx">Rascunho do PRADA (Word)</a> ' if t.get("prada") else "")
            + (f'<a class="botao" href="/baixar/{c}-PRADA-areas.kml">Áreas do PRADA (Google Earth)</a> '
               if t.get("kml") else "")
            + f'<a href="/baixar/{c}.json">dados (JSON)</a></div><h3>Outro imóvel</h3>{_form()}'), False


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

        def _mapa_json(self, rota, q):
            def js(obj, status=200):
                return self._enviar(json.dumps(obj, ensure_ascii=False).encode(), "application/json", status=status)
            sem = {"erro": "A cópia dos CARs da região não está neste computador. Rode: python -m geoagro.copias --so car"}
            try:
                if rota == "/mapa/municipios":
                    return js(mapa.municipios())
                if rota == "/mapa/ponto":
                    lon, lat = float((q.get("lon") or [""])[0]), float((q.get("lat") or [""])[0])
                    r = mapa.no_ponto(lon, lat)
                    return js(sem, 503) if r is None else js({"imoveis": r})
                b = _caixa((q.get("bbox") or [""])[0])
                if b is None:
                    return js({"type": "FeatureCollection", "features": [], "muitos": True})
                r = mapa.na_caixa(b)
                return js(sem, 503) if r is None else js(r)
            except ValueError:
                return js({"erro": "Ponto inválido."}, 400)

        def do_POST(self):  # noqa: N802
            u = urlparse(self.path)
            origem = self.headers.get("Origin") or self.headers.get("Referer") or ""
            host = self.headers.get("Host") or ""
            if origem and urlparse(origem).netloc != host:   # só aceita formulário da própria página
                return self._enviar(_pagina('<p class="erro">Pedido recusado.</p>'), status=403)
            n = min(int(self.headers.get("Content-Length") or 0), 10_000)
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
                return self._enviar(_pagina(_escritorio_html('<p class="ok">Salvo.</p>')))
            elif u.path == "/carteira/checar":
                if not _checagem["rodando"]:
                    _checagem["rodando"] = True
                    threading.Thread(target=_checar_fundo, args=(checar,), daemon=True).start()
            else:
                return self._enviar(_pagina('<p class="erro">Página não encontrada.</p>'), status=404)
            if msg:
                corpo, atualizar = _carteira_html(msg)
                return self._enviar(_pagina(corpo, atualizar), status=200 if "ok" in msg or "já" in msg else 400)
            return self._enviar(b"", status=303, extra={"Location": "/carteira"})

        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/":
                return self._enviar(_pagina(_form()))
            if u.path == "/escritorio":
                return self._enviar(_pagina(_escritorio_html()))
            if u.path == "/carteira":
                corpo, atualizar = _carteira_html()
                return self._enviar(_pagina(corpo, atualizar))
            if u.path == "/mapa":
                with open(os.path.join(ESTATICO, "mapa.html"), "rb") as f:
                    return self._enviar(f.read())
            if u.path.startswith("/estatico/"):
                nome = u.path[len("/estatico/"):]
                if re.fullmatch(r"(images/)?[a-z0-9-]+\.(js|css|png)", nome):
                    arq = os.path.join(ESTATICO, nome)
                    if os.path.exists(arq):
                        with open(arq, "rb") as f:
                            return self._enviar(f.read(), TIPOS[os.path.splitext(nome)[1]],
                                                extra={"Cache-Control": "max-age=86400"})
            if u.path == "/estudo":
                with open(os.path.join(ESTATICO, "estudo.html"), "rb") as f:
                    return self._enviar(f.read())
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
                    corpo = _estudo_html(estudo.resultado(con), estudo.progresso(con))
                finally:
                    con.close()
                return self._enviar(_pagina(corpo))
            if u.path in ("/mapa/ponto", "/mapa/limites", "/mapa/municipios"):
                return self._mapa_json(u.path, q)
            if u.path == "/lote":
                texto = (q.get("cars") or [""])[0]
                if not texto.strip():
                    return self._enviar(_pagina(_lote_form()))
                cods, ruins = ler_lote(texto)
                if not cods:
                    return self._enviar(_pagina(_lote_form(texto, '<p class="erro">Nenhum código válido.</p>')), status=400)
                if len(cods) > MAX_LOTE:
                    msg = f'<p class="erro">São {len(cods)} códigos; o máximo é {MAX_LOTE} por vez.</p>'
                    return self._enviar(_pagina(_lote_form(texto, msg)), status=400)
                for cod in cods:
                    with _trava:
                        t = _trabalhos.get(cod)
                    if not t or t["estado"] == "erro":
                        iniciar(cod, pasta, gerar)
                corpo, atualizar = _lote_html(cods, ruins)
                return self._enviar(_pagina(corpo, atualizar))
            if u.path == "/lote/baixar":
                cods, _ = ler_lote((q.get("cars") or [""])[0])
                if not cods or len(cods) > MAX_LOTE:
                    return self._enviar(_pagina('<p class="erro">Lista inválida.</p>'), status=400)
                return self._enviar(zip_lote(cods, pasta), "application/zip",
                                    extra={"Content-Disposition": 'attachment; filename="fichas-GeoAgro.zip"'})
            if u.path == "/ficha":
                texto = (q.get("car") or [""])[0]
                cod = normalizar(texto)
                if not cod:
                    msg = '<p class="erro">Código inválido. Formato: UF-código do município-identificador, ex. SP-3541406-89F9...</p>'
                    return self._enviar(_pagina(_form(texto, msg)), status=400)
                with _trava:
                    t = _trabalhos.get(cod)
                if not t or (q.get("de_novo") and t["estado"] != "gerando"):
                    t = iniciar(cod, pasta, gerar)
                if t["estado"] == "gerando":  # redireciona para endereço limpo (sem de_novo)
                    if q.get("de_novo"):
                        return self._enviar(b"", status=303, extra={"Location": f"/ficha?car={cod}"})
                corpo, atualizar = _estado_html(cod, t)
                return self._enviar(_pagina(corpo, atualizar))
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
            return self._enviar(_pagina('<p class="erro">Página não encontrada.</p><a href="/">Voltar</a>'), status=404)

        def log_message(self, fmt, *args):
            pass

    return ThreadingHTTPServer((host, porta), Pagina)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="geoagro.web", description="Página para gerar a ficha pelo navegador")
    ap.add_argument("--porta", type=int, default=int(os.environ.get("PORT", 8000)))
    ap.add_argument("--pasta", default="fichas_web")
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 para abrir na rede")
    a = ap.parse_args(argv)
    srv = criar_servidor(a.porta, a.pasta, host=a.host)
    print(f"Abra http://localhost:{a.porta} no navegador (Ctrl+C para sair)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
