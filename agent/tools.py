"""Herramientas del agente: el servicio de predicción del primer parcial expuesto vía HTTP.

El agente NO carga los modelos directamente: llama a la API real (/api/predict y
/api/metrics), así que usa exactamente el mismo resultado de clasificación que la web.
"""
import httpx
from pydantic import ValidationError

from api.schemas import MatchPredictionRequest

CAMPOS_ESTADISTICOS = [
    "promedio_goles_local",
    "promedio_goles_visitante",
    "racha_puntos_local",
    "racha_puntos_visitante",
]

# Descripción de las herramientas permitidas (se incluye en los prompts y en el informe).
HERRAMIENTAS = {
    "predecir_partido": {
        "descripcion": "Clasifica un partido en local / empate / visitante con el modelo híbrido (NLP + estadísticas).",
        "endpoint": "POST /api/predict",
        "argumentos": ["comentario"] + CAMPOS_ESTADISTICOS,
    },
    "consultar_metricas": {
        "descripcion": "Devuelve las métricas de entrenamiento y la comparación de modelos.",
        "endpoint": "GET /api/metrics",
        "argumentos": [],
    },
}


class HerramientaError(Exception):
    """Error al ejecutar una herramienta.

    tipo = "validacion" -> los argumentos no son válidos (el agente pide corrección).
    tipo = "servicio"   -> la API de predicción no responde o falló (el agente avisa al usuario).
    """

    def __init__(self, tipo: str, detalle: str):
        super().__init__(detalle)
        self.tipo = tipo
        self.detalle = detalle


def _mensajes_validacion(errores) -> str:
    partes = []
    for err in errores:
        campo = ".".join(str(x) for x in err.get("loc", []) if x != "body")
        msg = err.get("msg", "valor inválido").replace("Value error, ", "")
        partes.append(f"{campo}: {msg}" if campo else msg)
    return "; ".join(partes)


class ClientePrediccion:
    def __init__(self, base_url: str, timeout: int = 10, http_client: httpx.Client = None):
        self.base_url = base_url.rstrip("/")
        self.http = http_client or httpx.Client(timeout=timeout)
        self.timeout = timeout

    def _request(self, metodo: str, ruta: str, **kwargs) -> dict:
        try:
            r = self.http.request(metodo, f"{self.base_url}{ruta}", **kwargs)
        except httpx.TimeoutException as e:
            raise HerramientaError("servicio", f"El servicio de predicción no respondió a tiempo ({e.__class__.__name__}).") from e
        except httpx.HTTPError as e:
            raise HerramientaError("servicio", f"No se pudo conectar con el servicio de predicción en {self.base_url} ({e.__class__.__name__}).") from e
        if r.status_code == 422:
            try:
                detalle = _mensajes_validacion(r.json().get("detail", []))
            except ValueError:
                detalle = r.text[:200]
            raise HerramientaError("validacion", detalle or "Datos inválidos.")
        if r.status_code >= 400:
            raise HerramientaError("servicio", f"El servicio de predicción respondió HTTP {r.status_code}.")
        try:
            return r.json()
        except ValueError as e:
            raise HerramientaError("servicio", "El servicio de predicción devolvió una respuesta no válida.") from e

    def predecir_partido(self, argumentos: dict) -> dict:
        # Validación local con el MISMO esquema que usa la API, antes de gastar la llamada.
        try:
            req = MatchPredictionRequest(**{k: argumentos.get(k) for k in HERRAMIENTAS["predecir_partido"]["argumentos"]})
        except ValidationError as e:
            raise HerramientaError("validacion", _mensajes_validacion(e.errors())) from e
        return self._request("POST", "/api/predict", json=req.model_dump())

    def consultar_metricas(self, argumentos: dict = None) -> dict:
        return self._request("GET", "/api/metrics")

    def ejecutar(self, nombre: str, argumentos: dict) -> dict:
        if nombre not in HERRAMIENTAS:
            raise HerramientaError("validacion", f"Herramienta no permitida: {nombre}")
        return getattr(self, nombre)(argumentos or {})
