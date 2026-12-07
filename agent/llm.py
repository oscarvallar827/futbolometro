"""Clientes de modelo de lenguaje.

Todas las llamadas piden una respuesta JSON para que el agente pueda validarla
antes de usarla (nunca se ejecuta texto libre del modelo).
"""
import json
import re
import time
from typing import Callable, Protocol, Union

import httpx


class LLMError(Exception):
    """El modelo de lenguaje no respondió o respondió algo no utilizable."""


class LLMClient(Protocol):
    nombre: str

    def generar_json(self, paso: str, sistema: str, usuario: str) -> dict:
        ...


def extraer_json(texto: str) -> dict:
    """Convierte la respuesta del modelo en un dict, tolerando bloques ```json."""
    limpio = texto.strip()
    bloque = re.search(r"```(?:json)?\s*(.*?)```", limpio, re.DOTALL)
    if bloque:
        limpio = bloque.group(1).strip()
    if not limpio.startswith("{"):
        inicio, fin = limpio.find("{"), limpio.rfind("}")
        if inicio == -1 or fin == -1:
            raise LLMError(f"La respuesta del modelo no contiene JSON: {texto[:200]!r}")
        limpio = limpio[inicio:fin + 1]
    try:
        datos = json.loads(limpio)
    except json.JSONDecodeError as e:
        raise LLMError(f"JSON inválido del modelo: {e}") from e
    if not isinstance(datos, dict):
        raise LLMError("El modelo debía devolver un objeto JSON.")
    return datos


class GeminiClient:
    """Cliente mínimo de la API REST de Gemini (generateContent)."""

    URL = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"

    def __init__(self, api_key: str, modelo: str, timeout: int = 30, http_client: httpx.Client = None,
                 reintentos: int = 3, espera_base: float = 5):
        self.api_key = api_key
        self.modelo = modelo
        self.timeout = timeout
        self.reintentos = reintentos
        self.espera_base = espera_base
        self.http = http_client or httpx.Client(timeout=timeout)
        self.nombre = f"gemini:{modelo}"

    def generar_json(self, paso: str, sistema: str, usuario: str) -> dict:
        if not self.api_key:
            raise LLMError("Falta configurar GEMINI_API_KEY.")
        cuerpo = {
            "systemInstruction": {"parts": [{"text": sistema}]},
            "contents": [{"role": "user", "parts": [{"text": usuario}]}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
        }
        # Reintentos con espera creciente si Gemini responde 429 (límite de la capa gratuita) o 500/503.
        for intento in range(self.reintentos + 1):
            try:
                r = self.http.post(
                    self.URL.format(modelo=self.modelo),
                    headers={"x-goog-api-key": self.api_key},
                    json=cuerpo,
                    timeout=self.timeout,
                )
            except httpx.HTTPError as e:
                raise LLMError(f"No se pudo contactar a Gemini: {e}") from e
            if r.status_code not in (429, 500, 503) or intento == self.reintentos:
                break
            try:
                espera = float(r.headers.get("retry-after", ""))
            except ValueError:
                espera = self.espera_base * (2 ** intento)
            time.sleep(min(espera, 30))
        if r.status_code != 200:
            raise LLMError(f"Gemini respondió HTTP {r.status_code}: {r.text[:300]}")
        try:
            partes = r.json()["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, ValueError) as e:
            raise LLMError(f"Respuesta de Gemini sin contenido: {r.text[:300]}") from e
        texto = "".join(p.get("text", "") for p in partes if not p.get("thought"))
        return extraer_json(texto)


Respuesta = Union[dict, Callable[[str], dict], Exception]


class LLMGuionado:
    """LLM simulado para pruebas automáticas reproducibles.

    Recibe, por cada paso (router, extractor, redactor...), una lista de respuestas
    que se entregan en orden. Una respuesta puede ser un dict, una función que recibe
    el texto del usuario o una excepción a lanzar.
    """

    def __init__(self, guion: dict):
        self.nombre = "simulado"
        self.guion = {paso: list(r) if isinstance(r, list) else [r] for paso, r in guion.items()}
        self.llamadas = []

    def generar_json(self, paso: str, sistema: str, usuario: str) -> dict:
        self.llamadas.append(paso)
        cola = self.guion.get(paso)
        if not cola:
            raise LLMError(f"El guion no tiene respuesta para el paso '{paso}'.")
        r = cola.pop(0) if len(cola) > 1 else cola[0]
        if isinstance(r, Exception):
            raise r
        return r(usuario) if callable(r) else dict(r)


def crear_llm(config) -> LLMClient:
    return GeminiClient(config.gemini_api_key, config.gemini_model, config.llm_timeout)