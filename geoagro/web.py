"""Página simples: digita o código do CAR e baixa a ficha.

Uso: python -m geoagro.web [--porta 8000] [--pasta fichas_web]
Depois abra http://localhost:8000 no navegador.
Usa só a biblioteca padrão do Python (sem dependências novas).
"""
import argparse
import html
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import ficha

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
                    "prada": os.path.exists(base + "-PRADA.docx")}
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
input[type=text]{width:100%;font-size:1.05em;padding:10px;box-sizing:border-box;border:1px solid #aaa;border-radius:6px}
button,.botao{background:#2e7d32;color:#fff;border:0;border-radius:6px;padding:10px 18px;font-size:1em;
 margin-top:10px;cursor:pointer;text-decoration:none;display:inline-block}
.erro{color:#c62828} .ok{color:#2e7d32} .alerta{color:#c62828} .caixa{background:#f5f5f5;padding:12px 16px;border-radius:8px}
small{color:#666}
</style>"""


def _pagina(corpo: str, atualizar: bool = False) -> bytes:
    meta = '<meta http-equiv="refresh" content="5">' if atualizar else ""
    return (f'<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">{meta}'
            f"<title>GeoAgro – Ficha do imóvel</title>{ESTILO}</head><body>"
            f'<h1>GeoAgro</h1><p class="sub">Ficha do imóvel rural a partir do código do CAR</p>{corpo}'
            "</body></html>").encode("utf-8")


def _form(valor: str = "", msg: str = "") -> str:
    return (f'<form method="get" action="/ficha"><label>Código do CAR</label><br>'
            f'<input type="text" name="car" value="{html.escape(valor)}" '
            f'placeholder="SP-3541406-89F96C1155B2471A9A1EF8AD591E9B8A" autofocus>'
            f'<button type="submit">Gerar ficha</button></form>{msg}'
            "<p><small>A ficha leva de meio minuto a alguns minutos, conforme os servidores públicos "
            "(CAR, INPE, Ibama) respondem.</small></p>")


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
            + f'<a href="/baixar/{c}.json">dados (JSON)</a></div><h3>Outro imóvel</h3>{_form()}'), False


def criar_servidor(porta: int, pasta: str, gerar=None, host: str = "127.0.0.1") -> ThreadingHTTPServer:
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

        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/":
                return self._enviar(_pagina(_form()))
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
            m = re.fullmatch(r"/baixar/([A-Z0-9-]+?)(-PRADA\.docx|\.pdf|\.json)", u.path)
            if m and normalizar(m.group(1)) == m.group(1):
                arq = os.path.join(pasta, f"{m.group(1)}{m.group(2)}")
                if os.path.exists(arq):
                    with open(arq, "rb") as f:
                        dados = f.read()
                    tipo = {".pdf": "application/pdf", ".json": "application/json"}.get(
                        m.group(2), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
                    nome = f"PRADA-{m.group(1)}.docx" if m.group(2).endswith("docx") else f"ficha-{m.group(1)}{m.group(2)}"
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
