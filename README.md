# 📦 retail-ops-kit

**Audita una tienda en un solo flujo: une ventas, stock y envíos, detecta quiebres y atrasos, y revisa la seguridad básica del sitio. Todo en un reporte claro en español.**

Hecho para tiendas pequeñas que venden por varios canales a la vez —tienda física, WhatsApp y web— y necesitan saber, sin planillas eternas: **¿qué se está acabando?, ¿qué no se vende?, ¿qué pedido va tarde?**

Solo Python 3. Sin dependencias. Corre hasta en Termux.

## Qué detecta

| Hallazgo | Regla |
|---|---|
| 🔴 Quiebre de stock | Stock en 0 y el producto sí se vendió en 30 días |
| 🟡 Stock bajo | Queda menos de 1 semana de ventas según el ritmo actual |
| ⚪ Stock muerto | 0 ventas en 30 días y hay unidades paradas |
| 🔴 Envío atrasado | Fecha prometida pasada y el pedido no se entregó |
| 🟡 Entregado con retraso | Se entregó después de la fecha prometida |
| 📊 Ventas por canal | Qué canal vende más y cuál acumula más problemas |

Y cierra con **recomendaciones en lenguaje claro**, por ejemplo:

> Reponer Leche evaporada 400g: queda 1 unidad y vende 1.9 por semana (menos de 1 semana de stock).

## Requisitos

- Python 3.8 o más. Nada más: solo usa la librería estándar.

## Uso

```bash
# 1. Clona el repo
git clone https://github.com/ronnybuendiamachuca-create/retail-ops-kit.git
cd retail-ops-kit

# 2. Audita con los datos de ejemplo (tienda ficticia "Comercial Andina")
python3 auditor.py

# 3. Abre el reporte
#    reporte.html  (se genera en la misma carpeta)
```

Salida real con los datos de ejemplo:

```
=== AUDITORÍA DE TIENDA — 2026-11-30 ===
Periodo analizado: 2026-11-01 a 2026-11-30 (30 días)
Ventas: 105 unidades, S/ 1,313.70
Envíos en el periodo: 8

[!] Quiebres de stock: 1
    - Arroz extra 5kg: stock 0, vendió 22 uds. en 30 días
[!] Stock bajo (menos de 1 semana): 2
    - Leche evaporada 400g: queda 1 unidad, vende 1.9/semana
    - Azúcar rubia 1kg: quedan 3 unidades, vende 3.3/semana
[!] Stock muerto (0 ventas en 30 días): 1
    - Café instantáneo 170g: 15 uds. paradas
[!] Envíos atrasados: 2
    - PED-102 (whatsapp): 3 días de atraso
    - PED-103 (whatsapp): 1 día de atraso

Ventas por canal:
    - whatsapp: 47 uds., S/ 569.00, 2 envío(s) atrasado(s)
    - tienda: 33 uds., S/ 428.60, 0 envío(s) atrasado(s)
    - web: 25 uds., S/ 316.10, 0 envío(s) atrasado(s)
```

La lectura del ejemplo: **WhatsApp es el canal que más vende (S/ 569.00) pero también el que acumula los 2 envíos atrasados** — ahí está el mayor riesgo de la tienda.

### Reporte HTML de ejemplo

![Reporte de ejemplo](captura-reporte.jpg)

El archivo `reporte-ejemplo.html` es el reporte generado con los datos de ejemplo: ábrelo en cualquier navegador, sin servidor.

## Tus propios datos

Sustituye los CSV de ejemplo por los de tu tienda, con las mismas columnas:

**ventas.csv** — una fila por venta

| fecha | sku | producto | canal | cantidad | precio_unitario |
|---|---|---|---|---|---|
| 2026-11-03 | A001 | Arroz extra 5kg | whatsapp | 3 | 28.50 |

**stock.csv** — una fila por producto

| sku | producto | stock_actual | costo_unitario |
|---|---|---|---|
| A001 | Arroz extra 5kg | 0 | 19.95 |

**envios.csv** — una fila por pedido

| pedido_id | fecha_pedido | fecha_prometida | fecha_entrega | canal | estado |
|---|---|---|---|---|---|
| PED-102 | 2026-11-22 | 2026-11-27 | | whatsapp | pendiente |

Los canales son texto libre (`tienda`, `whatsapp`, `web`…). La fecha de corte es la fecha más reciente entre ventas y pedidos, así el reporte es reproducible.

```bash
python3 auditor.py --ventas mis-ventas.csv --stock mi-stock.csv --envios mis-envios.csv --salida mi-reporte.html
```

## Chequeo pasivo del sitio (opcional)

```bash
python3 auditor.py --seguridad https://mitienda.com
```

Revisa, con **una sola lectura de encabezados públicos** (como lo haría un navegador):

- HSTS, CSP, X-Frame-Options y X-Content-Type-Options
- Vigencia del certificado TLS

**Es 100% pasivo: no escanea, no prueba intrusiones, no envía formularios ni credenciales.** Solo lee lo que el sitio ya muestra en público. Si la red usa un intermediario (proxy), el certificado visible es el suyo y el reporte lo dice, en vez de mostrar una vigencia falsa.

> ⚠️ Úsalo solo con sitios tuyos o con permiso del dueño.

## Estructura

```
retail-ops-kit/
├── auditor.py            # La herramienta (CLI, solo librería estándar)
├── ventas.csv            # Ventas de ejemplo (30 días, tienda ficticia)
├── stock.csv             # Stock de ejemplo (10 productos)
├── envios.csv            # Envíos de ejemplo (8 pedidos)
├── reporte-ejemplo.html  # Reporte generado con los datos de ejemplo
├── captura-reporte.jpg   # Captura del reporte de ejemplo
└── README.md
```

## Datos de demostración

Los CSV incluidos son de **"Comercial Andina", una tienda ficticia de Pichanaki (Perú)**, creados para demostrar la herramienta. Precios en soles (S/).

---

Hecho con Python estándar por Ronny Antonio Buendía Machuca — para ordenar ventas, stock y envíos en un solo flujo.
