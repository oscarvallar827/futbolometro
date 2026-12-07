"""Configuración del agente leída desde variables de entorno (o un archivo .env)."""
import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # python-dotenv es opcional
    pass

BASE_DIR = Path(__file__).resolve().parent.parent


def _int(nombre: str, defecto: int) -> int:
    try:
        return int(os.getenv(nombre, defecto))
    except ValueError:
        return defecto


@dataclass(frozen=True)
class AgentConfig:
    gemini_api_key: str
    gemini_model: str
    llm_timeout: int
    predict_api_url: str
    tool_timeout: int
    max_llamadas_herramientas: int
    max_llamadas_llm: int
    max_largo_mensaje: int
    max_turnos_pendientes: int
    log_path: Path


def cargar_config(**overrides) -> AgentConfig:
    valores = dict(
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        llm_timeout=_int("LLM_TIMEOUT", 30),
        predict_api_url=os.getenv("PREDICT_API_URL", "http://localhost:8000").rstrip("/"),
        tool_timeout=_int("TOOL_TIMEOUT", 10),
        # Límites de ejecución por cada mensaje del usuario
        max_llamadas_herramientas=_int("MAX_TOOL_CALLS", 2),
        max_llamadas_llm=_int("MAX_LLM_CALLS", 4),
        max_largo_mensaje=_int("MAX_MESSAGE_LENGTH", 1000),
        # Cuántas veces seguidas el agente puede pedir datos antes de reiniciar la conversación
        max_turnos_pendientes=_int("MAX_PENDING_TURNS", 3),
        log_path=Path(os.getenv("AGENT_LOG_PATH", BASE_DIR / "logs" / "agent_runs.jsonl")),
    )
    valores.update(overrides)
    return AgentConfig(**valores)
