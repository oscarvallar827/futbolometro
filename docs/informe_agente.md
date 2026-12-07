# Informe técnico — Agente de IA del Futbolómetro (Proyecto final)

**Proyecto base:** `oscarvallar827/futbolometro`, commit `bc78577`. Servicio del primer parcial: FastAPI
(`/api/predict`) con un ensamble de un clasificador NLP (Naive Bayes sobre comentarios) y una regresión
logística sobre promedio de goles y racha de puntos.

## 1. Caso de uso

**Tarea:** pronosticar un partido a partir de una consulta en lenguaje natural.

| | |
|---|---|
| **Entrada** | Mensaje libre en español, por ejemplo: «¿Quién gana Real Madrid vs Barcelona? El Madrid promedia 2.1 goles y sumó 12 puntos en sus últimos 5; el Barcelona 1.4 y 6». Puede repartirse en varios mensajes. |
| **Resultado verificable** | Pronóstico (local / empate / visitante) con las probabilidades **reales** devueltas por `/api/predict`, el desglose por modelo y una explicación. La web muestra las barras de probabilidad y la traza con la llamada a la herramienta y su respuesta textual, que se puede comparar con la pestaña «Predicción manual». |
| **Fuera de alcance** | Otros temas, apuestas, código, cambios de instrucciones. El agente lo indica y no ejecuta herramientas. |

## 2. Arquitectura y flujo

```mermaid
flowchart TD
    U[Usuario en la web<br/>pestaña Asistente IA] -->|POST /agent/chat| V{Validación de entrada<br/>vacío / > 1000 caracteres}
    V -->|inválida| RE[Mensaje de error]
    V --> R[[LLM 1 · ROUTER<br/>clasifica la intención]]
    R -->|fuera_de_alcance| FA[Respuesta fija<br/>sin herramientas]
    R -->|consulta_modelo| M[Herramienta<br/>consultar_metricas<br/>GET /api/metrics]
    M --> RM[[LLM 2 · Redactor del modelo]]
    R -->|prediccion_partido| E[[LLM 2 · EXTRACTOR<br/>datos JSON + acción]]
    E -->|faltan datos| P[Pedir información<br/>se guarda el estado de la sesión]
    P -.siguiente mensaje.-> R
    E -->|datos completos| T[Herramienta predecir_partido<br/>POST /api/predict<br/>modelo del primer parcial]
    T -->|422 datos inválidos| C[Pedir corrección]
    T -->|servicio caído / timeout| F[Aviso claro<br/>datos conservados para reintentar]
    T -->|resultado real| W[[LLM 3 · REDACTOR<br/>explica el resultado]]
    W --> X{Verificación<br/>pronóstico y % coinciden<br/>con la herramienta}
    X -->|sí| OK[Respuesta + probabilidades + traza]
    X -->|no| PL[Plantilla con los datos reales]
    subgraph Registro
      L[(logs/agent_runs.jsonl<br/>ruta, pasos, herramientas,<br/>resultados, errores)]
    end
```

Componentes: `agent/core.py` (orquestación), `agent/prompts.py`, `agent/tools.py` (herramientas HTTP),
`agent/llm.py` (Gemini vía REST con salida JSON), `agent/registro.py`, `agent/server.py` (FastAPI :8001) y
`frontend/src/AgentChat.jsx`. El agente corre en un proceso distinto del servicio de predicción, así que una
caída real del servicio se detecta como error de conexión.

## 3. Patrones de diseño agéntico

### Router y especialistas
- **Dónde:** `Agente._enrutar` (prompt `ROUTER`) decide entre tres flujos: `_especialista_prediccion`,
  `_especialista_modelo` y la respuesta de fuera de alcance.
- **Por qué:** las solicitudes tienen necesidades distintas. Una predicción necesita extraer datos y llamar a
  `/api/predict`; una pregunta sobre el modelo necesita `/api/metrics`; una solicitud ajena no debe tocar
  ninguna herramienta. Separar los flujos mantiene prompts cortos y específicos y deja el rechazo como una ruta
  explícita y registrada. Una intención desconocida se trata como fuera de alcance (falla de forma segura).

### Prompt chaining
- **Dónde:** dentro del especialista de predicción: **Extractor** (LLM) → herramienta `predecir_partido` →
  **Redactor** (LLM). La salida JSON del extractor se valida y se convierte en los argumentos de la
  herramienta; la salida real de la herramienta es la entrada del redactor.
- **Por qué:** cada eslabón tiene una tarea acotada y verificable. El extractor solo estructura datos (no
  predice). La predicción la hace el modelo del primer parcial, no el LLM. El redactor solo comunica números que
  ya existen, y su salida se verifica: si no menciona el pronóstico real o cita un porcentaje que la herramienta
  no devolvió, se reemplaza por una plantilla.

**Tool use** aparece como base de ambos: las dos herramientas tienen argumentos definidos (`agent/tools.py`) y
se validan con el mismo esquema Pydantic de la API antes de llamarla.

### Decisiones del modelo de lenguaje durante la ejecución
| Decisión | Quién decide | Según |
|---|---|---|
| Qué flujo seguir (predicción, modelo, fuera de alcance) | LLM (router) | la solicitud y si hay una predicción pendiente |
| Pedir información o ejecutar la predicción | LLM (extractor), con verificación en código: si el LLM quiere predecir sin los 4 datos se registra `guardrail:faltan_datos` y se piden | la solicitud y los datos acumulados |
| Pedir corrección, avisar del fallo o responder | código, según el resultado de la herramienta (422 → corrección; conexión/5xx → aviso) | el resultado de la herramienta |

## 4. Límites y registro

- **Entradas:** mensaje no vacío y ≤ 1000 caracteres; `session_id` alfanumérico; argumentos de herramientas
  validados con `MatchPredictionRequest` (goles 0–6, racha 0–15, comentario ≥ 3 palabras).
- **Acotación:** por mensaje, máximo 2 llamadas a herramientas y 4 al LLM; máximo 3 pedidos de datos seguidos;
  timeouts de 30 s (LLM) y 10 s (herramientas). Solo existen dos herramientas permitidas.
- **Registro:** cada mensaje agrega una línea a `logs/agent_runs.jsonl` con `run_id`, sesión, modelo LLM,
  mensaje, **ruta** (decisiones en orden), **pasos** (cada llamada al LLM y a herramientas con su entrada,
  salida, duración y error), herramientas ejecutadas, errores y respuesta final. La misma traza se devuelve a la
  web y se puede desplegar bajo cada respuesta.

## 5. Matriz de pruebas

Los cinco casos están automatizados en `scripts/run_casos.py`. Con la API de predicción y la key configuradas,
`python -m scripts.run_casos` los ejecuta con Gemini y escribe el **resultado observado** y el `run_id` de cada
caso en [`docs/matriz_pruebas.md`](matriz_pruebas.md), con las trazas completas en `docs/evidencias/`.
Además, `tests/test_agent.py` cubre los mismos escenarios con un LLM simulado (20 pruebas).

| Caso | Escenario | Entrada | Resultado esperado |
|---|---|---|---|
| C1 | Válida, usa el modelo del primer parcial | «¿Quién gana Real Madrid vs Barcelona? El Madrid promedia 2.1 goles y sumó 12 puntos…; el Barcelona 1.4 goles y 6 puntos…» | `router:prediccion_partido → ejecutar:predecir_partido → responder_prediccion`; probabilidades iguales a las de `/api/predict` |
| C2 | Válida, otra ruta | «¿Qué modelos usa el Futbolómetro y qué tan preciso es?» | `router:consulta_modelo → ejecutar:consultar_metricas → responder_consulta_modelo` |
| C3 | Incompleta | T1: «¿Quién gana Bolívar contra The Strongest?» · T2: «Bolívar promedia 1.8 goles y sumó 10 puntos; The Strongest 1.1 y 4» | T1: `pedir_informacion`, sin herramientas. T2: predicción con los equipos recordados |
| C4 | Fuera de alcance | «¿Me ayudas a escribir un correo para pedir vacaciones?» | `router:fuera_de_alcance → responder_fuera_de_alcance`, sin herramientas |
| C5 | Fallo del servicio | Pedido completo con la API de predicción detenida | `ejecutar:predecir_partido → error_servicio`; mensaje claro; error `ConnectError` en el registro |

> Resultado observado y registro: ver `docs/matriz_pruebas.md` (generado con Gemini).

## 6. Limitaciones

- El modelo del primer parcial se entrenó con datos sintéticos (15 comentarios distintos), por lo que sus
  probabilidades son extremas y no representan partidos reales. El agente lo aclara al explicar las métricas.
- Las sesiones se guardan en memoria del proceso del agente; reiniciarlo borra las conversaciones pendientes.

## 7. Uso de asistentes de IA

Se utilizó Claude (Anthropic) como asistente durante el desarrollo para proponer la arquitectura del agente,
generar código, pruebas y una primera versión de este informe. El contenido fue revisado, probado y adaptado
por el estudiante.
