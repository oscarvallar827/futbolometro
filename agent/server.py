"""API del agente (puerto 8001). Se ejecuta aparte del servicio de predicción (puerto 8000),
de modo que si este último se detiene el agente lo detecta y responde con un mensaje claro.

    uvicorn agent.server:app --port 8001
"""
import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from agent.core import Agente
from agent.tools import HERRAMIENTAS

app = FastAPI(title="Futbolómetro - Agente IA", version="2.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

agente = Agente()


class ChatRequest(BaseModel):
    session_id: str = Field(..., min_length=4, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    # El largo máximo se valida también dentro del agente para responder con un mensaje amable.
    mensaje: str = Field(..., max_length=5000)


class ResetRequest(BaseModel):
    session_id: str = Field(..., min_length=4, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


@app.get("/agent/health")
def health():
    cfg = agente.config
    try:
        servicio_ok = httpx.get(f"{cfg.predict_api_url}/api/health", timeout=3).status_code == 200
    except httpx.HTTPError:
        servicio_ok = False
    return {
        "status": "ok",
        "modelo_llm": getattr(agente.llm, "nombre", "llm"),
        "api_key_configurada": bool(cfg.gemini_api_key),
        "servicio_prediccion": cfg.predict_api_url,
        "servicio_prediccion_disponible": servicio_ok,
        "herramientas": HERRAMIENTAS,
        "limites": {
            "max_llamadas_herramientas": cfg.max_llamadas_herramientas,
            "max_llamadas_llm": cfg.max_llamadas_llm,
            "max_largo_mensaje": cfg.max_largo_mensaje,
        },
    }


@app.post("/agent/chat")
def chat(req: ChatRequest):
    return agente.procesar(req.session_id, req.mensaje)


@app.post("/agent/reset")
def reset(req: ResetRequest):
    agente.reiniciar(req.session_id)
    return {"status": "ok"}
