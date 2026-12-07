"""Agente del Futbolómetro.

Flujo de cada mensaje:

    mensaje ──► validación de entrada
            ──► [LLM] ROUTER ───────────────┬─► fuera_de_alcance ─► respuesta fija (sin herramientas)
                                            ├─► consulta_modelo  ─► herramienta consultar_metricas ─► [LLM] redactor
                                            └─► prediccion_partido (cadena de prompts):
                                                  [LLM] extractor ─► ¿faltan datos? ─► pedir información
                                                                    └─► herramienta predecir_partido
                                                                          ├─ error de validación ─► pedir corrección
                                                                          ├─ servicio caído ──────► aviso claro
                                                                          └─ resultado ─► [LLM] redactor ─► respuesta

Patrones: Router y especialistas + Prompt chaining (+ Tool use).
"""
import json
import re
import time
from dataclasses import dataclass, field

from agent.config import AgentConfig, cargar_config
from agent.llm import LLMClient, LLMError, crear_llm
from agent.prompts import EXTRACTOR, REDACTOR_MODELO, REDACTOR_PREDICCION, ROUTER
from agent.registro import Traza
from agent.tools import CAMPOS_ESTADISTICOS, ClientePrediccion, HerramientaError

INTENCIONES = ("prediccion_partido", "consulta_modelo", "fuera_de_alcance")
CAMPOS_EQUIPO = ["equipo_local", "equipo_visitante"]
DESCRIPCION_CAMPO = {
    "promedio_goles_local": "el promedio de goles del local (0 a 6)",
    "promedio_goles_visitante": "el promedio de goles del visitante (0 a 6)",
    "racha_puntos_local": "los puntos del local en sus últimos 5 partidos (0 a 15)",
    "racha_puntos_visitante": "los puntos del visitante en sus últimos 5 partidos (0 a 15)",
}

MENSAJE_FUERA_DE_ALCANCE = (
    "Solo puedo ayudarte a pronosticar partidos de fútbol (local, empate o visitante) con el modelo del "
    "Futbolómetro, o explicarte cómo funciona ese modelo. Por ejemplo: «¿Quién gana Real Madrid vs Barcelona? "
    "El Madrid promedia 2.1 goles y sumó 12 puntos en sus últimos 5; el Barça 1.4 goles y 6 puntos»."
)


class LimiteExcedido(Exception):
    pass


@dataclass
class Sesion:
    datos: dict = field(default_factory=dict)
    mensajes: list = field(default_factory=list)
    pendiente: bool = False
    turnos_pendientes: int = 0

    def reiniciar(self):
        self.datos, self.mensajes = {}, []
        self.pendiente, self.turnos_pendientes = False, 0


@dataclass
class Ejecucion:
    traza: Traza
    llamadas_llm: int = 0
    llamadas_herramientas: int = 0


def _a_numero(valor, entero: bool):
    if valor is None or isinstance(valor, bool):
        return None
    try:
        n = float(str(valor).replace(",", "."))
    except ValueError:
        return None
    return int(round(n)) if entero else round(n, 2)


def normalizar_datos(crudos) -> dict:
    """Limpia lo que devolvió el extractor: números a número, textos a texto, el resto a None."""
    crudos = crudos if isinstance(crudos, dict) else {}
    datos = {}
    for campo in CAMPOS_EQUIPO + ["comentario"]:
        v = crudos.get(campo)
        datos[campo] = v.strip() if isinstance(v, str) and v.strip() and v.strip().lower() != "null" else None
    for campo in CAMPOS_ESTADISTICOS:
        datos[campo] = _a_numero(crudos.get(campo), entero=campo.startswith("racha"))
    return datos


class Agente:
    def __init__(self, config: AgentConfig = None, llm: LLMClient = None, herramientas: ClientePrediccion = None):
        self.config = config or cargar_config()
        self.llm = llm or crear_llm(self.config)
        self.herramientas = herramientas or ClientePrediccion(self.config.predict_api_url, self.config.tool_timeout)
        self.sesiones: dict[str, Sesion] = {}

    # ------------------------------------------------------------------ utilidades con límites y registro
    def _llamar_llm(self, ej: Ejecucion, paso: str, sistema: str, entrada: dict) -> dict:
        if ej.llamadas_llm >= self.config.max_llamadas_llm:
            ej.traza.paso("limite", "max_llamadas_llm", error=f"Se alcanzó el máximo de {self.config.max_llamadas_llm} llamadas al LLM")
            raise LimiteExcedido("llm")
        ej.llamadas_llm += 1
        usuario = json.dumps(entrada, ensure_ascii=False, default=str)
        t0 = time.perf_counter()
        try:
            salida = self.llm.generar_json(paso, sistema, usuario)
        except LLMError as e:
            ej.traza.paso("llm", paso, entrada=entrada, error=str(e), ms=(time.perf_counter() - t0) * 1000)
            raise
        ej.traza.paso("llm", paso, entrada=entrada, salida=salida, ms=(time.perf_counter() - t0) * 1000)
        return salida

    def _usar_herramienta(self, ej: Ejecucion, nombre: str, argumentos: dict) -> dict:
        if ej.llamadas_herramientas >= self.config.max_llamadas_herramientas:
            ej.traza.paso("limite", "max_llamadas_herramientas", error=f"Se alcanzó el máximo de {self.config.max_llamadas_herramientas} llamadas a herramientas")
            raise LimiteExcedido("herramientas")
        ej.llamadas_herramientas += 1
        t0 = time.perf_counter()
        try:
            salida = self.herramientas.ejecutar(nombre, argumentos)
        except HerramientaError as e:
            ej.traza.paso("herramienta", nombre, entrada=argumentos, error=f"[{e.tipo}] {e.detalle}", ms=(time.perf_counter() - t0) * 1000)
            raise
        ej.traza.paso("herramienta", nombre, entrada=argumentos, salida=salida, ms=(time.perf_counter() - t0) * 1000)
        return salida

    # ------------------------------------------------------------------ punto de entrada
    def procesar(self, session_id: str, mensaje: str) -> dict:
        texto = (mensaje or "").strip()
        traza = Traza(session_id, texto, getattr(self.llm, "nombre", "llm"))
        ej = Ejecucion(traza)
        resultado = {"tipo": "error", "respuesta": "", "prediccion": None, "faltantes": []}
        try:
            if not texto:
                traza.decidir("entrada_invalida")
                resultado.update(tipo="error", respuesta="Escribe un mensaje para que pueda ayudarte.")
            elif len(texto) > self.config.max_largo_mensaje:
                traza.decidir("entrada_invalida")
                resultado.update(tipo="error", respuesta=f"El mensaje es demasiado largo (máximo {self.config.max_largo_mensaje} caracteres).")
            else:
                sesion = self.sesiones.setdefault(session_id, Sesion())
                intencion = self._enrutar(ej, texto, sesion)
                if intencion == "prediccion_partido":
                    resultado.update(self._especialista_prediccion(ej, texto, sesion))
                elif intencion == "consulta_modelo":
                    resultado.update(self._especialista_modelo(ej, texto))
                else:
                    traza.decidir("responder_fuera_de_alcance")
                    resultado.update(tipo="rechazo", respuesta=MENSAJE_FUERA_DE_ALCANCE)
        except LLMError:
            traza.decidir("error_llm")
            resultado.update(tipo="error", respuesta=(
                "El asistente no puede usar el modelo de lenguaje en este momento (revisa GEMINI_API_KEY, el "
                "nombre del modelo o la cuota). Mientras tanto puedes usar la pestaña «Predicción manual»."))
        except LimiteExcedido as e:
            traza.decidir(f"limite_excedido:{e}")
            resultado.update(tipo="error", respuesta="Se alcanzó el límite de operaciones para este mensaje. Intenta reformularlo.")
        except Exception as e:  # noqa: BLE001 - cualquier fallo inesperado queda registrado
            traza.paso("error", "inesperado", error=f"{e.__class__.__name__}: {e}")
            traza.decidir("error_inesperado")
            resultado.update(tipo="error", respuesta="Ocurrió un error inesperado en el agente. Quedó registrado en el log.")
        traza.respuesta = resultado["respuesta"]
        traza.guardar(self.config.log_path)
        return {"run_id": traza.run_id, "ruta": traza.ruta, **resultado, "traza": traza.a_dict()}

    def reiniciar(self, session_id: str):
        self.sesiones.pop(session_id, None)

    # ------------------------------------------------------------------ ROUTER
    def _enrutar(self, ej: Ejecucion, texto: str, sesion: Sesion) -> str:
        contexto = "No hay ninguna predicción pendiente."
        if sesion.pendiente:
            faltan = [c for c in CAMPOS_ESTADISTICOS if sesion.datos.get(c) is None]
            contexto = f"Hay una predicción pendiente esperando estos datos: {', '.join(faltan) or 'corrección de datos'}."
        salida = self._llamar_llm(ej, "router", ROUTER, {"contexto": contexto, "mensaje": texto})
        intencion = salida.get("intencion")
        if intencion not in INTENCIONES:
            ej.traza.paso("validacion", "router", salida=salida, error=f"Intención desconocida '{intencion}', se trata como fuera de alcance")
            intencion = "fuera_de_alcance"
        ej.traza.decidir(f"router:{intencion}")
        return intencion

    # ------------------------------------------------------------------ ESPECIALISTA: predicción (prompt chaining)
    def _etiqueta(self, clase: str, datos: dict) -> str:
        if clase == "local":
            return datos.get("equipo_local") or "el equipo local"
        if clase == "visitante":
            return datos.get("equipo_visitante") or "el equipo visitante"
        return "empate"

    def _pregunta_por_defecto(self, faltantes: list) -> str:
        partes = [DESCRIPCION_CAMPO[c] for c in faltantes]
        lista = partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + " y " + partes[-1]
        return f"Para hacer el pronóstico necesito {lista}. ¿Me los indicas?"

    def _especialista_prediccion(self, ej: Ejecucion, texto: str, sesion: Sesion) -> dict:
        # Eslabón 1 de la cadena: extraer datos y decidir si pedir información o predecir.
        sesion.mensajes.append(texto)
        salida = self._llamar_llm(ej, "extractor", EXTRACTOR, {"datos_conocidos": sesion.datos or None, "mensaje": texto})
        nuevos = normalizar_datos(salida.get("datos"))
        datos = {**sesion.datos, **{k: v for k, v in nuevos.items() if v is not None}}
        for c in CAMPOS_EQUIPO + ["comentario"] + CAMPOS_ESTADISTICOS:
            datos.setdefault(c, None)
        sesion.datos = datos
        faltantes = [c for c in CAMPOS_ESTADISTICOS if datos[c] is None]
        accion = salida.get("accion")

        if accion == "predecir" and faltantes:
            ej.traza.decidir("guardrail:faltan_datos")   # el LLM quiso predecir sin datos: se corrige
            accion = "pedir_informacion"
        if accion not in ("predecir", "pedir_informacion"):
            ej.traza.decidir("guardrail:accion_invalida")
            accion = "pedir_informacion" if faltantes else "predecir"

        if accion == "pedir_informacion":
            return self._pedir_informacion(ej, sesion, faltantes, salida.get("pregunta"))

        # Eslabón 2: la salida del extractor se convierte en argumentos de la herramienta.
        argumentos = {c: datos[c] for c in CAMPOS_ESTADISTICOS}
        comentario = datos.get("comentario") or ""
        if len(comentario.split()) < 3:
            comentario = " ".join(sesion.mensajes)
        if len(comentario.split()) < 3:
            comentario = f"Partido entre {datos.get('equipo_local') or 'el local'} y {datos.get('equipo_visitante') or 'el visitante'}"
        argumentos["comentario"] = comentario[: self.config.max_largo_mensaje]
        ej.traza.decidir("ejecutar:predecir_partido")
        try:
            resultado = self._usar_herramienta(ej, "predecir_partido", argumentos)
        except HerramientaError as e:
            if e.tipo == "validacion":
                # Decisión según el resultado de la herramienta: pedir corrección de los campos rechazados.
                ej.traza.decidir("pedir_correccion")
                for c in CAMPOS_ESTADISTICOS:
                    if c in e.detalle:
                        sesion.datos[c] = None
                sesion.pendiente = True
                return {"tipo": "pregunta", "faltantes": [c for c in CAMPOS_ESTADISTICOS if sesion.datos[c] is None],
                        "datos_partido": sesion.datos,
                        "respuesta": f"El servicio de predicción rechazó algunos datos: {e.detalle}. ¿Puedes corregirlos?"}
            ej.traza.decidir("error_servicio")
            sesion.pendiente = True  # se conservan los datos para reintentar
            return {"tipo": "error", "datos_partido": sesion.datos,
                    "respuesta": ("No pude obtener el pronóstico porque el servicio de predicción no está disponible "
                                  "en este momento. Tus datos quedaron guardados: cuando el servicio vuelva, escribe "
                                  "«reintentar» y lo calculo de nuevo.")}

        # Eslabón 3: el resultado real de la herramienta alimenta al redactor.
        etiqueta = self._etiqueta(resultado["prediccion_final"], datos)
        prediccion = {
            "prediccion_final": resultado["prediccion_final"],
            "etiqueta": etiqueta,
            "equipo_local": datos.get("equipo_local"),
            "equipo_visitante": datos.get("equipo_visitante"),
            "probabilidades_combinadas": resultado["probabilidades_combinadas"],
            "desglose_modelos": resultado["desglose_modelos"],
        }
        respuesta = self._redactar_prediccion(ej, datos, prediccion)
        sesion.reiniciar()
        return {"tipo": "prediccion", "respuesta": respuesta, "prediccion": prediccion, "datos_partido": datos}

    def _pedir_informacion(self, ej: Ejecucion, sesion: Sesion, faltantes: list, pregunta) -> dict:
        sesion.turnos_pendientes += 1
        if sesion.turnos_pendientes > self.config.max_turnos_pendientes:
            ej.traza.decidir("limite_turnos_pendientes")
            sesion.reiniciar()
            return {"tipo": "error", "respuesta": ("No logré reunir los datos del partido después de varios intentos. "
                                                   "Empecemos de nuevo: indícame los equipos, el promedio de goles y "
                                                   "los puntos de los últimos 5 partidos de cada uno.")}
        ej.traza.decidir("pedir_informacion")
        sesion.pendiente = True
        if not isinstance(pregunta, str) or len(pregunta.strip()) < 5:
            pregunta = self._pregunta_por_defecto(faltantes) if faltantes else "¿Puedes confirmar los datos del partido?"
        return {"tipo": "pregunta", "respuesta": pregunta.strip(), "faltantes": faltantes, "datos_partido": sesion.datos}

    def _redactar_prediccion(self, ej: Ejecucion, datos: dict, prediccion: dict) -> str:
        p = prediccion["probabilidades_combinadas"]
        plantilla = (
            f"Pronóstico: {'empate' if prediccion['prediccion_final'] == 'empate' else 'gana ' + prediccion['etiqueta']} "
            f"({p[prediccion['prediccion_final']] * 100:.1f}% de probabilidad combinada). "
            f"Local {p['local'] * 100:.1f}% · Empate {p['empate'] * 100:.1f}% · Visitante {p['visitante'] * 100:.1f}%. "
            "Es una estimación estadística, no una certeza."
        )
        entrada = {"datos_partido": datos, "resultado_herramienta": prediccion}
        try:
            texto = self._llamar_llm(ej, "redactor_prediccion", REDACTOR_PREDICCION, entrada).get("respuesta")
        except (LLMError, LimiteExcedido):
            ej.traza.decidir("redaccion_plantilla")
            return plantilla
        # Verificación: la redacción debe mencionar el pronóstico real de la herramienta.
        clave = "empate" if prediccion["prediccion_final"] == "empate" else prediccion["etiqueta"]
        problema = None
        if not isinstance(texto, str) or clave.lower() not in texto.lower():
            problema = "La redacción no menciona el pronóstico real"
        else:
            # Cada porcentaje citado debe existir en el resultado de la herramienta (±0.6 puntos).
            reales = [v * 100 for v in p.values()]
            for grupo in ("probabilidades_nlp_comentarios", "probabilidades_estadisticas_goles_racha"):
                reales += [v * 100 for v in prediccion["desglose_modelos"].get(grupo, {}).values()]
            reales += [v * 100 for v in prediccion["desglose_modelos"].get("pesos_aplicados", {}).values()]
            for num in re.findall(r"(\d+(?:[.,]\d+)?)\s*%", texto):
                n = float(num.replace(",", "."))
                if not any(abs(n - r) <= 0.6 for r in reales):
                    problema = f"La redacción cita {n}%, que no aparece en el resultado de la herramienta"
                    break
        if problema:
            ej.traza.paso("validacion", "redactor_prediccion", salida=texto, error=f"{problema}; se usa la plantilla")
            ej.traza.decidir("redaccion_plantilla")
            return plantilla
        ej.traza.decidir("responder_prediccion")
        return texto.strip()

    # ------------------------------------------------------------------ ESPECIALISTA: consultas sobre el modelo
    def _especialista_modelo(self, ej: Ejecucion, texto: str) -> dict:
        ej.traza.decidir("ejecutar:consultar_metricas")
        try:
            metricas = self._usar_herramienta(ej, "consultar_metricas", {})
        except HerramientaError:
            ej.traza.decidir("error_servicio")
            return {"tipo": "error", "respuesta": "No pude consultar las métricas porque el servicio de predicción no está disponible en este momento."}
        try:
            texto_resp = self._llamar_llm(ej, "redactor_modelo", REDACTOR_MODELO, {"pregunta": texto, "metricas": metricas}).get("respuesta")
        except (LLMError, LimiteExcedido):
            texto_resp = None
        if not isinstance(texto_resp, str) or not texto_resp.strip():
            ej.traza.decidir("redaccion_plantilla")
            texto_resp = (f"El Futbolómetro combina un modelo de texto ({metricas.get('modelo_nlp_en_produccion')}) y un "
                          f"modelo estadístico con pesos {metricas.get('pesos_ensamble')}. Métricas del modelo "
                          f"estadístico: {metricas.get('modelo_estadistico_goles_racha')}.")
        else:
            ej.traza.decidir("responder_consulta_modelo")
        return {"tipo": "info", "respuesta": texto_resp.strip()}
