# Futbolómetro — Predicción híbrida de partidos + Agente de IA

Sistema web que predice el resultado de un partido de fútbol (`local`, `empate`, `visitante`) y, desde el
proyecto final, incluye un **agente de IA conversacional** que usa ese servicio de predicción como herramienta.

| Parte | Qué hace | Puerto |
|---|---|---|
| `src/` + `api/` (primer parcial) | Pipeline NLP (Naive Bayes / Regresión Logística sobre comentarios) + modelo estadístico (goles y racha) combinados en un ensamble. FastAPI con `/api/predict`, `/api/metrics`, `/api/health`. | 8000 |
| `agent/` (proyecto final) | Agente con **Router y especialistas** + **Prompt chaining** sobre Gemini. Llama a `/api/predict` y `/api/metrics` como herramientas, valida entradas, limita llamadas y registra cada ejecución. | 8001 |
| `frontend/` | React + Vite. Pestañas **Asistente IA** (chat con el agente y su traza) y **Predicción manual** (formulario original). | 5173 |

**Versión base del proyecto:** commit `bc78577` («docs: agregar informe técnico en PDF y archivos de audio») de
`oscarvallar827/futbolometro`. Detalle del agente en [`docs/informe_agente.md`](docs/informe_agente.md).

## Instalación

Requisitos: Python 3.10–3.13, Node.js 18+ y una API key gratuita de Gemini ([Google AI Studio](https://aistudio.google.com/apikey)).

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # Windows: copy .env.example .env
# editar .env y pegar GEMINI_API_KEY=...

cd frontend && npm install && cd ..
```

## Ejecución (3 terminales, con el entorno virtual activado)

```bash
# 1) Entrenar los modelos del primer parcial (solo la primera vez) y levantar el servicio de predicción
python -m src.pipeline
uvicorn api.main:app --port 8000

# 2) Levantar el agente
uvicorn agent.server:app --port 8001

# 3) Levantar la web
cd frontend && npm run dev          # abrir http://localhost:5173
```

En la pestaña **Asistente IA** hay botones con los casos de la demostración. Cada respuesta muestra la ruta
elegida (chips) y la traza completa (llamadas al LLM, herramientas, resultados y errores).

Para demostrar el **fallo del servicio de predicción**, detener la terminal 1 (Ctrl+C) y pedir un pronóstico:
el agente avisa que el servicio no está disponible y conserva los datos; al volver a levantarlo, escribir «reintentar».

## Pruebas y evidencias

```bash
python -m pytest -q                 # 20 pruebas (el LLM se simula; el servicio de predicción es el real)

# Con la API de predicción corriendo y la key en .env:
python -m scripts.run_casos         # ejecuta los 5 casos con Gemini y genera docs/matriz_pruebas.md
```

`scripts/run_casos.py` guarda las trazas en `docs/evidencias/` y la matriz (entrada, esperado, observado,
registro) en `docs/matriz_pruebas.md`. Todas las ejecuciones del agente quedan además en `logs/agent_runs.jsonl`.

## Configuración (`.env`)

| Variable | Por defecto | Uso |
|---|---|---|
| `GEMINI_API_KEY` | — | Obligatoria para el agente |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Cambiar si hay error 404 o de cuota |
| `PREDICT_API_URL` | `http://localhost:8000` | Servicio del primer parcial |
| `MAX_TOOL_CALLS` / `MAX_LLM_CALLS` | 2 / 4 | Límites por mensaje |
| `MAX_MESSAGE_LENGTH` | 1000 | Largo máximo del mensaje |
| `MAX_PENDING_TURNS` | 3 | Veces seguidas que el agente puede pedir datos |
| `AGENT_LOG_PATH` | `logs/agent_runs.jsonl` | Registro de ejecuciones |

## Estructura

```
agent/            # proyecto final
  core.py         # router, especialistas y cadena de prompts
  prompts.py      # prompts del router, extractor y redactores
  tools.py        # herramientas: predecir_partido y consultar_metricas (HTTP a la API)
  llm.py          # cliente de Gemini + LLM simulado para pruebas
  registro.py     # traza JSONL de cada ejecución
  server.py       # FastAPI del agente (:8001)
api/              # servicio de predicción del primer parcial (:8000)
src/              # pipeline de entrenamiento del primer parcial
scripts/run_casos.py
tests/
frontend/src/AgentChat.jsx
docs/informe_agente.md
```

## Nota

El conjunto de datos del primer parcial es sintético (`src/data/prepare.py`), por lo que sus métricas no
representan el rendimiento con partidos reales.
