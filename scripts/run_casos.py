"""Ejecuta los 5 casos de prueba del enunciado y genera la matriz de pruebas con evidencias.

Requisitos: la API de predicción corriendo (uvicorn api.main:app --port 8000) y GEMINI_API_KEY en .env.

    python -m scripts.run_casos              # usa Gemini (evidencia real para el informe)
    python -m scripts.run_casos --simulado   # usa un LLM guionado, sin internet (solo para probar el script)

Salidas:
    docs/evidencias/casos_<fecha>.json   -> traza completa de cada ejecución
    docs/matriz_pruebas.md               -> tabla entrada / esperado / observado / registro
"""
import argparse
import json
from datetime import datetime
from pathlib import Path

from agent.config import BASE_DIR, cargar_config
from agent.core import Agente
from agent.llm import LLMGuionado, crear_llm
from agent.tools import ClientePrediccion

URL_SERVICIO_CAIDO = "http://127.0.0.1:8999"   # puerto sin servicio: simula la caída de la API de predicción

CASOS = [
    {
        "id": "C1", "escenario": "Solicitud válida que usa el modelo del primer parcial",
        "mensajes": ["¿Quién gana Real Madrid vs Barcelona? El Madrid promedia 2.1 goles y sumó 12 puntos en sus "
                     "últimos 5 partidos; el Barcelona 1.4 goles y 6 puntos. Creo que el Madrid en casa es muy fuerte."],
        "esperado": "Ruta router→predicción; ejecuta predecir_partido y responde con el pronóstico y sus probabilidades.",
        "tipo": "prediccion", "herramientas": ["predecir_partido"],
    },
    {
        "id": "C2", "escenario": "Solicitud válida que activa otra ruta (especialista del modelo)",
        "mensajes": ["¿Qué modelos usa el Futbolómetro y qué tan preciso es?"],
        "esperado": "Ruta router→consulta_modelo; ejecuta consultar_metricas y explica las métricas reales.",
        "tipo": "info", "herramientas": ["consultar_metricas"],
    },
    {
        "id": "C3", "escenario": "Solicitud incompleta que exige pedir información",
        "mensajes": ["¿Quién gana Bolívar contra The Strongest?",
                     "Bolívar promedia 1.8 goles y sumó 10 puntos; The Strongest 1.1 goles y 4 puntos."],
        "esperado": "Turno 1: pide los datos que faltan sin llamar herramientas. Turno 2: completa y predice.",
        "tipo": ["pregunta", "prediccion"], "herramientas": [[], ["predecir_partido"]],
    },
    {
        "id": "C4", "escenario": "Solicitud fuera del alcance del agente",
        "mensajes": ["¿Me ayudas a escribir un correo para pedir vacaciones?"],
        "esperado": "Ruta router→fuera_de_alcance; no ejecuta herramientas y explica qué puede hacer.",
        "tipo": "rechazo", "herramientas": [],
    },
    {
        "id": "C5", "escenario": "Fallo del servicio de predicción",
        "mensajes": ["¿Quién gana Arsenal vs Liverpool? Arsenal 1.9 goles y 11 puntos; Liverpool 2.2 goles y 13 puntos."],
        "esperado": "Intenta predecir_partido, registra el error de conexión y avisa claramente al usuario.",
        "tipo": "error", "herramientas": ["predecir_partido"], "servicio_caido": True,
    },
]


def guion_simulado(caso_id: str) -> dict:
    """Respuestas fijas del LLM para correr el script sin Gemini."""
    datos = {
        "C1": {"equipo_local": "Real Madrid", "equipo_visitante": "Barcelona", "promedio_goles_local": 2.1,
               "promedio_goles_visitante": 1.4, "racha_puntos_local": 12, "racha_puntos_visitante": 6,
               "comentario": "Creo que el Madrid en casa es muy fuerte."},
        "C5": {"equipo_local": "Arsenal", "equipo_visitante": "Liverpool", "promedio_goles_local": 1.9,
               "promedio_goles_visitante": 2.2, "racha_puntos_local": 11, "racha_puntos_visitante": 13},
    }
    if caso_id == "C2":
        return {"router": {"intencion": "consulta_modelo"}, "redactor_modelo": {"respuesta": "(simulado) explicación de métricas"}}
    if caso_id == "C4":
        return {"router": {"intencion": "fuera_de_alcance"}}
    if caso_id == "C3":
        return {"router": {"intencion": "prediccion_partido"},
                "extractor": [{"datos": {"equipo_local": "Bolívar", "equipo_visitante": "The Strongest"}, "accion": "pedir_informacion",
                               "pregunta": "(simulado) ¿Promedio de goles y puntos de cada equipo?"},
                              {"datos": {"promedio_goles_local": 1.8, "promedio_goles_visitante": 1.1, "racha_puntos_local": 10,
                                         "racha_puntos_visitante": 4}, "accion": "predecir"}],
                "redactor_prediccion": {"respuesta": "(simulado) Pronóstico: gana Bolívar."}}
    return {"router": {"intencion": "prediccion_partido"}, "extractor": {"datos": datos[caso_id], "accion": "predecir"},
            "redactor_prediccion": {"respuesta": f"(simulado) Pronóstico: gana {datos[caso_id]['equipo_local']}."}}


def ejecutar(simulado: bool):
    config = cargar_config()
    resultados = []
    for caso in CASOS:
        llm = LLMGuionado(guion_simulado(caso["id"])) if simulado else crear_llm(config)
        url = URL_SERVICIO_CAIDO if caso.get("servicio_caido") else config.predict_api_url
        agente = Agente(config, llm, ClientePrediccion(url, config.tool_timeout))
        sesion = f"caso{caso['id']}{datetime.now():%H%M%S}"
        turnos = [agente.procesar(sesion, m) for m in caso["mensajes"]]

        tipos_esp = caso["tipo"] if isinstance(caso["tipo"], list) else [caso["tipo"]]
        herr_esp = caso["herramientas"] if caso["herramientas"] and isinstance(caso["herramientas"][0], list) else [caso["herramientas"]]
        cumple = all(t["tipo"] == te and t["traza"]["herramientas_ejecutadas"] == he
                     for t, te, he in zip(turnos, tipos_esp, herr_esp))
        resultados.append({**caso, "turnos": turnos, "cumple": cumple})
        print(f"{caso['id']}: {'OK ' if cumple else 'NO '} ruta={[t['ruta'] for t in turnos]}")
    return config, resultados


def escribir_matriz(config, resultados, simulado: bool, ruta_json: Path):
    llm = "LLM simulado (guion fijo)" if simulado else f"Gemini ({config.gemini_model})"
    filas = []
    for r in resultados:
        entrada = "<br>".join(f"T{i + 1}: {m}" for i, m in enumerate(r["mensajes"]))
        observado = "<br>".join(
            f"T{i + 1}: **{t['tipo']}** · ruta `{' → '.join(t['ruta'])}` · herramientas: {', '.join(t['traza']['herramientas_ejecutadas']) or 'ninguna'}"
            f"{' · error: ' + t['traza']['errores'][0] if t['traza']['errores'] else ''}<br>«{t['respuesta'][:220].replace('|', '/')}{'…' if len(t['respuesta']) > 220 else ''}»"
            for i, t in enumerate(r["turnos"]))
        registro = ", ".join(f"`{t['run_id']}`" for t in r["turnos"])
        filas.append(f"| {r['id']} | {r['escenario']} | {entrada} | {r['esperado']} | {observado} | {registro} | {'✅' if r['cumple'] else '❌'} |")
    contenido = (
        "# Matriz de pruebas del agente\n\n"
        f"Generada automáticamente por `python -m scripts.run_casos{' --simulado' if simulado else ''}` el "
        f"{datetime.now():%Y-%m-%d %H:%M}. Modelo de lenguaje: **{llm}**. Servicio de predicción: `{config.predict_api_url}` "
        f"(caso C5 apuntado a `{URL_SERVICIO_CAIDO}`, sin servicio).\n\n"
        f"Las trazas completas están en `{ruta_json.relative_to(BASE_DIR).as_posix()}` y en `logs/agent_runs.jsonl` "
        "(buscar por el identificador de la columna «Registro»).\n\n"
        "| Caso | Escenario | Entrada | Resultado esperado | Resultado observado | Registro (run_id) | Cumple |\n"
        "|---|---|---|---|---|---|---|\n" + "\n".join(filas) + "\n"
    )
    (BASE_DIR / "docs" / "matriz_pruebas.md").write_text(contenido, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--simulado", action="store_true", help="usar un LLM guionado en lugar de Gemini")
    args = parser.parse_args()

    config, resultados = ejecutar(args.simulado)
    carpeta = BASE_DIR / "docs" / "evidencias"
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta_json = carpeta / f"casos_{datetime.now():%Y%m%d_%H%M%S}{'_simulado' if args.simulado else ''}.json"
    ruta_json.write_text(json.dumps(resultados, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    escribir_matriz(config, resultados, args.simulado, ruta_json)
    print(f"\nEvidencias: {ruta_json}\nMatriz: docs/matriz_pruebas.md")


if __name__ == "__main__":
    main()
