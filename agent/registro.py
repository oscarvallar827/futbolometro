"""Registro (traza) de cada ejecución del agente, guardado en JSONL para reproducir la demo."""
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


def _serializable(valor):
    """Convierte tipos de numpy u otros objetos en tipos JSON."""
    return json.loads(json.dumps(valor, default=str, ensure_ascii=False))


class Traza:
    def __init__(self, session_id: str, mensaje: str, modelo_llm: str):
        self.run_id = uuid.uuid4().hex[:12]
        self.session_id = session_id
        self.inicio = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.mensaje = mensaje
        self.modelo_llm = modelo_llm
        self.ruta = []          # decisiones tomadas, en orden (p. ej. ["router:prediccion_partido", "pedir_informacion"])
        self.pasos = []         # llamadas al LLM y a herramientas con sus resultados
        self.errores = []
        self.respuesta = None
        self._t0 = time.perf_counter()

    def decidir(self, decision: str):
        self.ruta.append(decision)

    def paso(self, tipo: str, nombre: str, entrada=None, salida=None, error: str = None, ms: float = None):
        registro = {"n": len(self.pasos) + 1, "tipo": tipo, "nombre": nombre,
                    "entrada": _serializable(entrada), "salida": _serializable(salida)}
        if ms is not None:
            registro["ms"] = round(ms, 1)
        if error:
            registro["error"] = error
            self.errores.append(f"{tipo}:{nombre}: {error}")
        self.pasos.append(registro)
        return registro

    def a_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "session_id": self.session_id,
            "fecha_utc": self.inicio,
            "modelo_llm": self.modelo_llm,
            "mensaje": self.mensaje,
            "ruta": self.ruta,
            "herramientas_ejecutadas": [p["nombre"] for p in self.pasos if p["tipo"] == "herramienta"],
            "pasos": self.pasos,
            "errores": self.errores,
            "respuesta": self.respuesta,
            "duracion_ms": round((time.perf_counter() - self._t0) * 1000, 1),
        }

    def guardar(self, ruta_log: Path):
        ruta_log = Path(ruta_log)
        ruta_log.parent.mkdir(parents=True, exist_ok=True)
        with open(ruta_log, "a", encoding="utf-8") as f:
            f.write(json.dumps(self.a_dict(), ensure_ascii=False) + "\n")
