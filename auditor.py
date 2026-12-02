#!/usr/bin/env python3
"""
retail-ops-kit — auditor.py
================================
Audita una tienda pequeña en un solo flujo: une ventas, stock y envíos,
detecta quiebres, stock bajo, stock muerto y envíos atrasados, y genera
un reporte HTML claro en español + un resumen en consola.

Solo librería estándar de Python 3. Sin dependencias. Corre hasta en Termux.

Uso:
    python3 auditor.py
    python3 auditor.py --ventas ventas.csv --stock stock.csv --envios envios.csv
    python3 auditor.py --salida reporte.html
    python3 auditor.py --seguridad https://mitienda.com

Los CSV de ejemplo (ventas.csv, stock.csv, envios.csv) son datos de
demostración de una tienda ficticia ("Comercial Andina", Pichanaki, Perú).

La opción --seguridad es un chequeo 100% PASIVO: hace UNA sola lectura
de los encabezados públicos del sitio (como lo haría un navegador) y
revisa la vigencia del certificado TLS. No escanea, no prueba intrusiones,
no envía nada más que esa lectura.
"""

import argparse
import csv
import html as htmlmod
import os
import ssl
import socket
import sys
import urllib.request
import urllib.error
from collections import defaultdict
from datetime import date, datetime
from urllib.parse import urlparse

VERSION = "1.0.0"
DIAS_PERIODO = 30  # días de ventas que se analizan


# ------------------------------------------------------------------ utilidades
def parse_fecha(texto):
    """YYYY-MM-DD -> date. Devuelve None si viene vacío o es inválido."""
    texto = (texto or "").strip()
    if not texto:
        return None
    try:
        return datetime.strptime(texto, "%Y-%m-%d").date()
    except ValueError:
        return None


def dias_txt(n):
    """1 día / N días."""
    return "1 día" if n == 1 else f"{n} días"


def uds_txt(n):
    """1 unidad / N unidades."""
    return "1 unidad" if n == 1 else f"{n} unidades"


def prod_txt(n):
    """1 producto / N productos."""
    return "1 producto" if n == 1 else f"{n} productos"


def pedido_txt(n):
    """1 pedido / N pedidos."""
    return "1 pedido" if n == 1 else f"{n} pedidos"


def soles(valor):
    """Formatea un número como soles peruanos: S/ 1,234.56"""
    return "S/ {:,.2f}".format(valor)


def leer_csv(ruta, requeridas):
    """Lee un CSV y valida que tenga las columnas requeridas."""
    try:
        with open(ruta, newline="", encoding="utf-8") as f:
            lector = csv.DictReader(f)
            if lector.fieldnames is None:
                sys.exit(f"Error: {ruta} está vacío o no tiene encabezados.")
            faltan = [c for c in requeridas if c not in lector.fieldnames]
            if faltan:
                sys.exit(f"Error: {ruta} no tiene estas columnas: {', '.join(faltan)}")
            return list(lector)
    except FileNotFoundError:
        sys.exit(f"Error: no se encontró el archivo {ruta}")


# ------------------------------------------------------------------ análisis
def analizar(ventas, stock, envios):
    """Une los tres archivos por SKU y calcula todos los hallazgos."""
    # Fecha de corte: la fecha más reciente entre ventas y pedidos.
    # Así el ejemplo da siempre los mismos resultados, se ejecute cuando se ejecute.
    fechas = [parse_fecha(v.get("fecha")) for v in ventas]
    fechas += [parse_fecha(e.get("fecha_pedido")) for e in envios]
    fechas = [f for f in fechas if f]
    hoy = max(fechas) if fechas else date.today()
    inicio = hoy.fromordinal(hoy.toordinal() - DIAS_PERIODO + 1)

    # --- ventas de los últimos 30 días, por SKU y por canal
    vendido = defaultdict(int)        # sku -> unidades vendidas
    ingresos_sku = defaultdict(float)
    nombre = {}
    canal_unidades = defaultdict(int)
    canal_ingresos = defaultdict(float)
    canal_pedidos = defaultdict(set)
    total_unidades = 0
    total_ingresos = 0.0

    for v in ventas:
        f = parse_fecha(v.get("fecha"))
        if f is None or f < inicio or f > hoy:
            continue
        sku = (v.get("sku") or "").strip()
        try:
            cant = int(v.get("cantidad") or 0)
            precio = float(v.get("precio_unitario") or 0)
        except ValueError:
            continue
        canal = (v.get("canal") or "sin canal").strip().lower()
        nombre[sku] = (v.get("producto") or sku).strip()
        vendido[sku] += cant
        ingresos_sku[sku] += cant * precio
        canal_unidades[canal] += cant
        canal_ingresos[canal] += cant * precio
        canal_pedidos[canal].add((v.get("fecha") or "") + "|" + sku)
        total_unidades += cant
        total_ingresos += cant * precio

    # --- stock por SKU
    productos = {}
    for s in stock:
        sku = (s.get("sku") or "").strip()
        try:
            st = int(s.get("stock_actual") or 0)
        except ValueError:
            st = 0
        productos[sku] = {
            "nombre": (s.get("producto") or nombre.get(sku, sku)).strip(),
            "stock": st,
            "vendido": vendido.get(sku, 0),
            "ingresos": ingresos_sku.get(sku, 0.0),
        }
    for sku, cant in vendido.items():
        if sku not in productos:
            productos[sku] = {
                "nombre": nombre.get(sku, sku),
                "stock": 0,
                "vendido": cant,
                "ingresos": ingresos_sku.get(sku, 0.0),
            }

    # --- hallazgos de stock
    quiebres, bajos, muertos = [], [], []
    for sku, p in productos.items():
        ritmo_semanal = p["vendido"] / (DIAS_PERIODO / 7.0)
        semanas = (p["stock"] / ritmo_semanal) if ritmo_semanal > 0 else float("inf")
        p["ritmo_semanal"] = ritmo_semanal
        p["semanas"] = semanas
        if p["stock"] <= 0 and p["vendido"] > 0:
            quiebres.append((sku, p))
        elif 0 < p["stock"] and ritmo_semanal > 0 and semanas < 1:
            bajos.append((sku, p))
        elif p["vendido"] == 0 and p["stock"] > 0:
            muertos.append((sku, p))

    # --- envíos
    atrasados, entregados_tarde, a_tiempo = [], [], []
    canal_atrasos = defaultdict(int)
    for e in envios:
        prom = parse_fecha(e.get("fecha_prometida"))
        entr = parse_fecha(e.get("fecha_entrega"))
        estado = (e.get("estado") or "").strip().lower()
        canal = (e.get("canal") or "sin canal").strip().lower()
        registro = {
            "pedido": (e.get("pedido_id") or "").strip(),
            "canal": canal,
            "prometida": prom,
            "entrega": entr,
            "dias_atraso": (hoy - prom).days if prom and prom < hoy and estado != "entregado" else 0,
        }
        if estado == "entregado":
            if entr and prom and entr > prom:
                registro["dias_atraso"] = (entr - prom).days
                entregados_tarde.append(registro)
            else:
                a_tiempo.append(registro)
        else:
            if prom and prom < hoy:
                registro["dias_atraso"] = (hoy - prom).days
                atrasados.append(registro)
                canal_atrasos[canal] += 1
            else:
                a_tiempo.append(registro)

    # --- ventas por canal (ordenadas por ingresos)
    canales = []
    for canal in sorted(canal_ingresos, key=lambda c: canal_ingresos[c], reverse=True):
        canales.append({
            "canal": canal,
            "unidades": canal_unidades[canal],
            "ingresos": canal_ingresos[canal],
            "atrasos": canal_atrasos.get(canal, 0),
        })

    return {
        "hoy": hoy,
        "inicio": inicio,
        "productos": productos,
        "quiebres": sorted(quiebres, key=lambda x: -x[1]["vendido"]),
        "bajos": sorted(bajos, key=lambda x: x[1]["semanas"]),
        "muertos": sorted(muertos, key=lambda x: -x[1]["stock"]),
        "atrasados": sorted(atrasados, key=lambda x: -x["dias_atraso"]),
        "entregados_tarde": sorted(entregados_tarde, key=lambda x: -x["dias_atraso"]),
        "a_tiempo": a_tiempo,
        "canales": canales,
        "total_unidades": total_unidades,
        "total_ingresos": total_ingresos,
        "total_envios": len(envios),
    }


def recomendaciones(res):
    """Recomendaciones en lenguaje claro, una por hallazgo."""
    recs = []
    for sku, p in res["quiebres"]:
        recs.append(
            f"Reponer {p['nombre']} YA: stock en 0 y vendió {uds_txt(p['vendido'])} "
            f"en 30 días. Cada día sin stock es venta perdida."
        )
    for sku, p in res["bajos"]:
        recs.append(
            f"Reponer {p['nombre']}: quedan {uds_txt(p['stock'])} y vende "
            f"{p['ritmo_semanal']:.1f} por semana (menos de 1 semana de stock)."
        )
    for sku, p in res["muertos"]:
        recs.append(
            f"Revisar {p['nombre']}: {uds_txt(p['stock'])} paradas y 0 ventas "
            f"en 30 días. Valorar oferta, cambio de canal o dejar de reponerlo."
        )
    for a in res["atrasados"]:
        recs.append(
            f"Atender el pedido {a['pedido']} ({a['canal']}): prometido hace "
            f"{dias_txt(a['dias_atraso'])} y aún no se entrega. Avisar al cliente."
        )
    if res["canales"]:
        top = res["canales"][0]
        recs.append(
            f"El canal que más vende es {top['canal']} ({soles(top['ingresos'])} "
            f"en 30 días). Si tiene atrasos, ahí está el mayor riesgo."
        )
    if not recs:
        recs.append("Sin problemas detectados: stock y envíos están al día.")
    return recs


# ------------------------------------------------------- chequeo pasivo de web
def _conectar_tls(host, puerto=443):
    """Abre un socket TLS con el host. Si hay un proxy HTTPS en el entorno
    (HTTPS_PROXY), lo usa con un túnel CONNECT, como hace un navegador.
    Devuelve el socket ya envuelto en TLS."""
    ctx = ssl.create_default_context()
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:
        p = urlparse(proxy)
        sock = socket.create_connection((p.hostname, p.port or 3128), timeout=10)
        auth = ""
        if p.username and p.password:
            import base64
            cred = base64.b64encode(f"{p.username}:{p.password}".encode()).decode()
            auth = f"Proxy-Authorization: Basic {cred}\r\n"
        sock.sendall(
            f"CONNECT {host}:{puerto} HTTP/1.1\r\nHost: {host}:{puerto}\r\n{auth}\r\n".encode()
        )
        respuesta = b""
        while b"\r\n\r\n" not in respuesta:
            trozo = sock.recv(4096)
            if not trozo:
                break
            respuesta += trozo
        if b" 200 " not in respuesta.split(b"\r\n", 1)[0]:
            sock.close()
            raise OSError("El proxy no abrió el túnel: " + respuesta.split(b"\r\n", 1)[0].decode("utf-8", "replace"))
        return ctx.wrap_socket(sock, server_hostname=host)
    sock = socket.create_connection((host, puerto), timeout=10)
    return ctx.wrap_socket(sock, server_hostname=host)


def chequeo_seguridad(url):
    """UNA sola lectura pasiva de encabezados públicos + vigencia del TLS.

    No escanea, no prueba intrusiones, no envía formularios ni credenciales.
    Devuelve un dict con lo encontrado (o el error, si no se pudo conectar).
    """
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    info = {"url": url, "ok": False, "error": None,
            "headers": {}, "tls": None}
    try:
        # Una sola petición HEAD (como un navegador). urllib respeta el proxy
        # del sistema si lo hay. Si el servidor no acepta HEAD, un solo GET.
        req = urllib.request.Request(url, method="HEAD",
                                     headers={"User-Agent": "retail-ops-kit/1.0 (chequeo pasivo)"})
        try:
            resp = urllib.request.urlopen(req, timeout=10)
            info["status"] = resp.status
            info["headers"] = {k.lower(): v for k, v in resp.headers.items()}
            info["ok"] = True
            resp.close()
        except urllib.error.HTTPError as e:
            if e.code in (405, 501):
                req = urllib.request.Request(url, method="GET",
                                             headers={"User-Agent": "retail-ops-kit/1.0 (chequeo pasivo)"})
                resp = urllib.request.urlopen(req, timeout=10)
                info["status"] = resp.status
                info["headers"] = {k.lower(): v for k, v in resp.headers.items()}
                info["ok"] = True
                resp.read(1)
                resp.close()
            else:
                raise

        partes = urlparse(url)
        if partes.scheme == "https":
            with _conectar_tls(partes.hostname, 443) as ssock:
                cert = ssock.getpeercert()
            vence = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").date()
            emisor = dict(x[0] for x in cert.get("issuer", []))
            # Detectar si el certificado es de un intermediario (proxy): los
            # certificados públicos duran como máximo ~398 días; uno con años
            # de vigencia (o emitido por una CA local) no es el del sitio.
            dias_rest = (vence - date.today()).days
            emisor_txt = " ".join(str(v) for par in cert.get("issuer", [])
                                 for _, v in par)
            senales_local = ("proxy", "egress", "sandbox", "internal",
                             "local", "mitm", "corporate")
            propio = dias_rest <= 400 and not any(
                s in emisor_txt.lower() for s in senales_local
            )
            info["tls"] = {
                "emisor": emisor.get("organizationName", "desconocido"),
                "vence": vence.isoformat(),
                "dias_restantes": dias_rest,
                "intermediario": not propio,
            }
    except Exception as exc:  # noqa: BLE001 - el reporte debe mostrar el error, no romper
        info["error"] = str(exc)
    return info


def evaluar_seguridad(info):
    """Convierte el chequeo en hallazgos legibles."""
    hallazgos = []
    if not info["ok"]:
        hallazgos.append(("error", "No se pudo conectar al sitio: " + (info["error"] or "desconocido")))
        return hallazgos
    h = info["headers"]
    if info["url"].startswith("https://"):
        if "strict-transport-security" in h:
            hallazgos.append(("ok", "HSTS activo: el sitio obliga a usar HTTPS."))
        else:
            hallazgos.append(("aviso", "Sin HSTS: el sitio no obliga a usar HTTPS en futuras visitas."))
        if info["tls"]:
            if info["tls"].get("intermediario"):
                hallazgos.append(("aviso", "La red usa un intermediario (proxy) y el certificado "
                                 "visible es el suyo, no el del sitio: la vigencia real no se "
                                 "pudo verificar desde esta red."))
            else:
                dias = info["tls"]["dias_restantes"]
                if dias < 0:
                    hallazgos.append(("critico", f"Certificado TLS VENCIDO el {info['tls']['vence']}."))
                elif dias < 30:
                    hallazgos.append(("aviso", f"Certificado TLS vence en {dias} días ({info['tls']['vence']}). Renovar pronto."))
                else:
                    hallazgos.append(("ok", f"Certificado TLS válido por {dias} días más (vence {info['tls']['vence']})."))
    else:
        hallazgos.append(("critico", "El sitio usa HTTP sin cifrar: las contraseñas y datos viajan en claro."))
    if "content-security-policy" in h:
        hallazgos.append(("ok", "CSP presente: limita de dónde se cargan scripts y recursos."))
    else:
        hallazgos.append(("aviso", "Sin CSP: sin política de seguridad de contenido."))
    if "x-frame-options" in h:
        hallazgos.append(("ok", f"X-Frame-Options: {h['x-frame-options']} (protege contra clickjacking)."))
    else:
        hallazgos.append(("aviso", "Sin X-Frame-Options: el sitio podría incrustarse en páginas ajenas."))
    if "x-content-type-options" in h:
        hallazgos.append(("ok", "X-Content-Type-Options presente."))
    else:
        hallazgos.append(("aviso", "Sin X-Content-Type-Options."))
    return hallazgos


# ------------------------------------------------------------------ salida
def resumen_consola(res, seg=None):
    """Resumen en consola, claro y corto."""
    print(f"\n=== AUDITORÍA DE TIENDA — {res['hoy'].isoformat()} ===")
    print(f"Periodo analizado: {res['inicio'].isoformat()} a {res['hoy'].isoformat()} (30 días)")
    print(f"Ventas: {res['total_unidades']} unidades, {soles(res['total_ingresos'])}")
    print(f"Envíos en el periodo: {res['total_envios']}")
    print(f"\n[!] Quiebres de stock: {len(res['quiebres'])}")
    for _, p in res["quiebres"]:
        print(f"    - {p['nombre']}: stock 0, vendió {p['vendido']} uds. en 30 días")
    print(f"[!] Stock bajo (menos de 1 semana): {len(res['bajos'])}")
    for _, p in res["bajos"]:
        print(f"    - {p['nombre']}: quedan {uds_txt(p['stock'])}, vende {p['ritmo_semanal']:.1f}/semana")
    print(f"[!] Stock muerto (0 ventas en 30 días): {len(res['muertos'])}")
    for _, p in res["muertos"]:
        print(f"    - {p['nombre']}: {p['stock']} uds. paradas")
    print(f"[!] Envíos atrasados: {len(res['atrasados'])}")
    for a in res["atrasados"]:
        print(f"    - {a['pedido']} ({a['canal']}): {dias_txt(a['dias_atraso'])} de atraso")
    print("\nVentas por canal:")
    for c in res["canales"]:
        print(f"    - {c['canal']}: {c['unidades']} uds., {soles(c['ingresos'])}, "
              f"{c['atrasos']} envío(s) atrasado(s)")
    print("\nRecomendaciones:")
    for r in recomendaciones(res):
        print(f"    - {r}")
    if seg is not None:
        print("\n--- Chequeo pasivo del sitio ---")
        for nivel, texto in evaluar_seguridad(seg):
            marca = {"ok": "[OK]", "aviso": "[!]", "critico": "[!!]", "error": "[X]"}.get(nivel, "[?]")
            print(f"    {marca} {texto}")
    print()


def esc(texto):
    return htmlmod.escape(str(texto))


def fila_tabla(celdas):
    return "<tr>" + "".join(f"<td>{esc(c)}</td>" for c in celdas) + "</tr>"


def generar_html(res, seg=None):
    """Reporte HTML autocontenido (sin recursos externos)."""
    css = """
    *{box-sizing:border-box} body{font-family:system-ui,Arial,sans-serif;margin:0;
    background:#f2f4f7;color:#1a2733} .wrap{max-width:920px;margin:0 auto;padding:24px}
    header{background:#0e2a3f;color:#fff;border-radius:14px;padding:24px 28px}
    header h1{margin:0 0 6px;font-size:26px} header p{margin:0;opacity:.85}
    .kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:16px 0}
    .kpi{background:#fff;border-radius:12px;padding:14px 18px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
    .kpi b{font-size:24px;display:block} .kpi span{color:#5a6b7a;font-size:13px}
    .kpi.rojo b{color:#c0392b} .kpi.ambar b{color:#b7791f} .kpi.verde b{color:#1e7d46}
    section{background:#fff;border-radius:12px;padding:18px 22px;margin:14px 0;
    box-shadow:0 1px 3px rgba(0,0,0,.08)}
    h2{margin:0 0 10px;font-size:18px} table{width:100%;border-collapse:collapse;font-size:14px}
    th{text-align:left;color:#5a6b7a;border-bottom:2px solid #e3e8ee;padding:6px 8px}
    td{padding:7px 8px;border-bottom:1px solid #eef1f4}
    .tag{display:inline-block;padding:2px 9px;border-radius:20px;font-size:12px;font-weight:700}
    .tag.rojo{background:#fdecea;color:#c0392b} .tag.ambar{background:#fdf3d7;color:#8a6100}
    .tag.verde{background:#e6f4ea;color:#1e7d46} .tag.gris{background:#eceff1;color:#5a6b7a}
    ul.rec{margin:6px 0;padding-left:20px} ul.rec li{margin:6px 0}
    footer{color:#5a6b7a;font-size:12px;text-align:center;margin:18px 0}
    .ok{color:#1e7d46}.aviso{color:#8a6100}.critico{color:#c0392b;font-weight:700}
    """
    kpis = f"""
    <div class="kpis">
      <div class="kpi"><b>{soles(res['total_ingresos'])}</b><span>Ingresos en 30 días</span></div>
      <div class="kpi"><b>{res['total_unidades']}</b><span>Unidades vendidas</span></div>
      <div class="kpi"><b>{res['total_envios']}</b><span>Envíos en el periodo</span></div>
      <div class="kpi rojo"><b>{len(res['quiebres'])}</b><span>Quiebres de stock</span></div>
      <div class="kpi ambar"><b>{len(res['bajos'])}</b><span>Productos con stock bajo</span></div>
      <div class="kpi ambar"><b>{len(res['atrasados'])}</b><span>Envíos atrasados</span></div>
    </div>"""

    def tabla_stock(titulo, lista, tag, tag_txt, columnas):
        if not lista:
            return f"<section><h2>{titulo}</h2><p>Ninguno. ✅</p></section>"
        filas = "".join(
            fila_tabla([p["nombre"], p["stock"], p["vendido"],
                        f"{p['ritmo_semanal']:.1f}/sem",
                        "∞" if p["semanas"] == float("inf") else f"{p['semanas']:.1f}"])
            for _, p in lista
        )
        return (f"<section><h2>{titulo} <span class='tag {tag}'>{tag_txt}</span></h2>"
                f"<table><tr><th>Producto</th><th>Stock</th><th>Vendido 30d</th>"
                f"<th>Ritmo</th><th>Semanas de stock</th></tr>{filas}</table></section>")

    sec_quiebres = tabla_stock("Quiebre de stock — se acabó y se sigue vendiendo",
                               res["quiebres"], "rojo", prod_txt(len(res['quiebres'])), None)
    sec_bajos = tabla_stock("Stock bajo — queda menos de 1 semana",
                            res["bajos"], "ambar", prod_txt(len(res['bajos'])), None)
    sec_muertos = tabla_stock("Stock muerto — sin ventas en 30 días",
                              res["muertos"], "gris", prod_txt(len(res['muertos'])), None)

    if res["atrasados"]:
        filas = "".join(
            fila_tabla([a["pedido"], a["canal"], a["prometida"].isoformat(),
                        f"{dias_txt(a['dias_atraso'])}"])
            for a in res["atrasados"]
        )
        sec_envios = (f"<section><h2>Envíos atrasados "
                      f"<span class='tag rojo'>{pedido_txt(len(res['atrasados']))}</span></h2>"
                      f"<table><tr><th>Pedido</th><th>Canal</th><th>Fecha prometida</th>"
                      f"<th>Atraso</th></tr>{filas}</table></section>")
    else:
        sec_envios = "<section><h2>Envíos atrasados</h2><p>Ninguno. ✅</p></section>"

    if res["entregados_tarde"]:
        filas = "".join(
            fila_tabla([a["pedido"], a["canal"], a["prometida"].isoformat(),
                        f"{dias_txt(a['dias_atraso'])} tarde"])
            for a in res["entregados_tarde"]
        )
        sec_tarde = (f"<section><h2>Entregados con retraso</h2><table>"
                     f"<tr><th>Pedido</th><th>Canal</th><th>Fecha prometida</th>"
                     f"<th>Retraso</th></tr>{filas}</table></section>")
    else:
        sec_tarde = ""

    filas_canal = "".join(
        fila_tabla([c["canal"], c["unidades"], soles(c["ingresos"]), c["atrasos"]])
        for c in res["canales"]
    )
    sec_canal = (f"<section><h2>Ventas por canal</h2><table>"
                 f"<tr><th>Canal</th><th>Unidades</th><th>Ingresos</th>"
                 f"<th>Envíos atrasados</th></tr>{filas_canal}</table></section>")

    recs = "".join(f"<li>{esc(r)}</li>" for r in recomendaciones(res))
    sec_recs = f"<section><h2>Recomendaciones</h2><ul class='rec'>{recs}</ul></section>"

    sec_seg = ""
    if seg is not None:
        items = "".join(
            f"<li class='{nivel}'>{esc(texto)}</li>"
            for nivel, texto in evaluar_seguridad(seg)
        )
        sec_seg = (f"<section><h2>Chequeo pasivo del sitio — {esc(seg['url'])}</h2>"
                   f"<p>Una sola lectura de encabezados públicos, como un navegador. "
                   f"No es un escaneo ni una prueba de intrusión.</p>"
                   f"<ul class='rec'>{items}</ul></section>")

    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<title>Auditoría de tienda — Comercial Andina</title>
<style>{css}</style></head>
<body><div class="wrap">
<header><h1>📦 Auditoría de tienda — Comercial Andina</h1>
<p>Periodo: {res['inicio'].isoformat()} a {res['hoy'].isoformat()} (30 días) · Generado con retail-ops-kit</p></header>
{kpis}
{sec_quiebres}
{sec_bajos}
{sec_muertos}
{sec_envios}
{sec_tarde}
{sec_canal}
{sec_recs}
{sec_seg}
<footer>Datos de demostración de una tienda ficticia. retail-ops-kit v{VERSION} — solo Python estándar.</footer>
</div></body></html>"""


# ------------------------------------------------------------------ principal
def main():
    parser = argparse.ArgumentParser(
        description="Audita una tienda: une ventas, stock y envíos y genera un reporte en español."
    )
    parser.add_argument("--ventas", default="ventas.csv", help="CSV de ventas (def: ventas.csv)")
    parser.add_argument("--stock", default="stock.csv", help="CSV de stock (def: stock.csv)")
    parser.add_argument("--envios", default="envios.csv", help="CSV de envíos (def: envios.csv)")
    parser.add_argument("--salida", default="reporte.html", help="Reporte HTML (def: reporte.html)")
    parser.add_argument("--seguridad", metavar="URL",
                        help="Chequeo PASIVO del sitio: una lectura de encabezados públicos + TLS. Ej: https://mitienda.com")
    args = parser.parse_args()

    ventas = leer_csv(args.ventas, ["fecha", "sku", "producto", "canal", "cantidad", "precio_unitario"])
    stock = leer_csv(args.stock, ["sku", "producto", "stock_actual"])
    envios = leer_csv(args.envios, ["pedido_id", "fecha_pedido", "fecha_prometida", "fecha_entrega", "canal", "estado"])

    res = analizar(ventas, stock, envios)

    seg = None
    if args.seguridad:
        print(f"Chequeo pasivo de {args.seguridad} (una sola lectura)...")
        seg = chequeo_seguridad(args.seguridad)

    resumen_consola(res, seg)
    with open(args.salida, "w", encoding="utf-8") as f:
        f.write(generar_html(res, seg))
    print(f"Reporte HTML generado: {args.salida}")


if __name__ == "__main__":
    main()
