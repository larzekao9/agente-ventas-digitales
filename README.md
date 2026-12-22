# Agente de ventas por WhatsApp

Agente conversacional en Python (FastAPI + Claude + PostgreSQL/pgvector) para vender productos digitales por WhatsApp a través de Kapso.

El agente atiende consultas, muestra material del producto (fotos, video y demo), arma el carrito, crea pedidos en `plataforma-accesos` (`gestion`), envía el QR de pago, registra comprobantes y entrega los accesos (enlace y PIN) únicamente después de que una persona aprueba el pago en el panel.

## Reglas de diseño

- **Las ventas viven en la plataforma.** El catálogo, los precios, los pedidos, los comprobantes y los ingresos pertenecen a `plataforma-accesos`. El agente solo guarda mensajes, memoria de la conversación y trazas.
- **El agente nunca aprueba pagos ni devuelve dinero.** Solo registra comprobantes y solicitudes; la aprobación o reembolso la realiza una persona en el panel.
- **Sin secretos en reposo en el agente.** Ningún enlace ni PIN se guarda en `inbox_messages`, `outbox_messages`, memoria ni checkpoints del agente. Se reclaman al momento de enviar y se descartan de memoria.
- **Nada se crea sin confirmación explícita.** El pedido solo se crea después de mostrar el resumen y recibir un sí claro del cliente.
- **Un turno a la vez por conversación.** El webhook guarda y responde rápido; el procesamiento corre con bloqueo por conversación e idempotencia.

## Arquitectura

```mermaid
flowchart LR
    C([Cliente en WhatsApp]) <--> K[Kapso]
    K <--> A["<b>agente-ventas</b><br/>FastAPI · puerto 8100"]
    A <--> DBA[("Postgres + pgvector<br/>bandejas, memoria, trazas")]
    A -- "POST /api/agente/v1/*" --> G["<b>plataforma-accesos (gestion)</b><br/>panel y ventas · puerto 3100"]
    G -- "avisos firmados /arm/events" --> A
    G -- "bandeja humana /arm/bandeja/*" --> A
    P([Administrador]) --> G
```

## Estructura principal

| Carpeta (`src/nova`) | Responsabilidad |
|---|---|
| `agente/` | Cerebro con herramientas de Claude, reglas, vistas y catálogo |
| `arm/` | Cliente HTTP hacia la API de ventas de la plataforma, caché y esquemas |
| `channel/` | Webhook de Kapso, avisos firmados, bandeja humana, bandejas y envío |
| `execution/` | Flujos de apoyo, extracción de comprobantes y verificador de salida |
| `memory/` y `context/` | Historial, memoria de conversación y contexto del turno |
| `orchestration/` | Servicio de turnos, bloqueo por conversación y trazas |
| `security/` | Verificación de firmas, guardia de entrada, límites, PII y ventana de 24 h |
| `infra/` | Acceso a PostgreSQL, gateway de modelos y almacenamiento local |
| `sim/` | Simulador local de WhatsApp (`/sim`, solo desarrollo) |

## Requisitos

- Python 3.13 y [uv](https://docs.astral.sh/uv/)
- PostgreSQL 16 con la extensión `pgvector`
- `plataforma-accesos` en ejecución para pruebas integradas

## Puesta en marcha local

Para levantar el entorno local completo y aislado (PostgreSQL en puerto `54340`, validador, panel, tarjetas y agente), usa el lanzador de `tarjetas-navidenas`:

```bash
node ../tarjetas-navidenas/herramientas/prueba-local.mjs
```

Para ejecutar solo el agente contra una base desechable local con `pgvector`:

```bash
uv sync --frozen
uv run alembic upgrade head
uv run uvicorn nova.main:app --host 127.0.0.1 --port 8100
```

| Ruta local | Uso |
|---|---|
| `http://127.0.0.1:8100/health` | Estado del servicio |
| `http://127.0.0.1:8100/sim` | Simulador de chat (solo en desarrollo, no usa Kapso) |

## Verificación

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src
uv run pytest
```
