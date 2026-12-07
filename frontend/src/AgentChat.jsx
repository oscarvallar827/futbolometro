import { useEffect, useRef, useState } from 'react'

const nuevaSesion = () =>
  (window.crypto?.randomUUID?.() || `${Date.now()}${Math.random().toString(36).slice(2)}`).replace(/-/g, '')

// Los cinco escenarios del enunciado, listos para la demostración.
const EJEMPLOS = [
  { etiqueta: 'Predicción completa', texto: '¿Quién gana Real Madrid vs Barcelona? El Madrid promedia 2.1 goles y sumó 12 puntos en sus últimos 5 partidos; el Barcelona 1.4 goles y 6 puntos. Creo que el Madrid en casa es muy fuerte.' },
  { etiqueta: 'Pregunta sobre el modelo', texto: '¿Qué modelos usa el Futbolómetro y qué tan preciso es?' },
  { etiqueta: 'Datos incompletos', texto: '¿Quién gana Bolívar contra The Strongest?' },
  { etiqueta: 'Fuera de alcance', texto: '¿Me ayudas a escribir un correo para pedir vacaciones?' },
]

const COLORES = { local: '#10b981', empate: '#f59e0b', visitante: '#ef4444' }

function Prediccion({ p }) {
  const etiqueta = (c) => c === 'local' ? (p.equipo_local || 'Local') : c === 'visitante' ? (p.equipo_visitante || 'Visitante') : 'Empate'
  return (
    <div className="agent-pred">
      {['local', 'empate', 'visitante'].map(c => (
        <div key={c} className="prob-row">
          <span className="prob-name">{etiqueta(c)}</span>
          <div className="prob-bar small">
            <div className="prob-fill" style={{ width: `${p.probabilidades_combinadas[c] * 100}%`, background: COLORES[c] }} />
          </div>
          <span className="prob-percent">{(p.probabilidades_combinadas[c] * 100).toFixed(1)}%</span>
        </div>
      ))}
    </div>
  )
}

function Traza({ data }) {
  const t = data.traza
  return (
    <details className="traza">
      <summary>Traza {t.run_id} · {t.duracion_ms} ms · herramientas: {t.herramientas_ejecutadas.join(', ') || 'ninguna'}</summary>
      <ol>
        {t.pasos.map(p => (
          <li key={p.n} className={p.error ? 'paso-error' : ''}>
            <strong>{p.tipo}</strong> {p.nombre}{p.ms != null && ` (${p.ms} ms)`}
            {p.error && <div>⚠ {p.error}</div>}
            {!p.error && p.salida && <pre>{JSON.stringify(p.salida, null, 1).slice(0, 600)}</pre>}
          </li>
        ))}
      </ol>
    </details>
  )
}

export default function AgentChat() {
  const [sesion, setSesion] = useState(nuevaSesion)
  const [mensajes, setMensajes] = useState([
    { rol: 'agente', texto: 'Hola, soy el asistente del Futbolómetro. Cuéntame qué partido quieres pronosticar (equipos, promedio de goles y puntos de los últimos 5 partidos) o pregúntame cómo funciona el modelo.' },
  ])
  const [texto, setTexto] = useState('')
  const [enviando, setEnviando] = useState(false)
  const [estado, setEstado] = useState(null)
  const finRef = useRef(null)

  useEffect(() => {
    fetch('/agent/health').then(r => r.json()).then(setEstado).catch(() => setEstado({ error: true }))
  }, [])

  useEffect(() => { finRef.current?.scrollIntoView({ behavior: 'smooth' }) }, [mensajes])

  const enviar = async (contenido) => {
    const msg = (contenido ?? texto).trim()
    if (!msg || enviando) return
    setTexto('')
    setMensajes(m => [...m, { rol: 'usuario', texto: msg }])
    setEnviando(true)
    try {
      const res = await fetch('/agent/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sesion, mensaje: msg }),
      })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const data = await res.json()
      setMensajes(m => [...m, { rol: 'agente', texto: data.respuesta, data }])
    } catch (err) {
      setMensajes(m => [...m, { rol: 'agente', texto: 'No se pudo conectar con el agente. Verifica que esté corriendo en el puerto 8001 (uvicorn agent.server:app --port 8001).', error: true }])
    } finally {
      setEnviando(false)
    }
  }

  const reiniciar = async () => {
    await fetch('/agent/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ session_id: sesion }) }).catch(() => {})
    setSesion(nuevaSesion())
    setMensajes(m => [m[0]])
  }

  return (
    <div className="match-card agent-card">
      <div className="match-header">
        <h2>Asistente IA</h2>
        <span className="badge">Router + Prompt chaining</span>
      </div>

      {estado && (
        <p className="agent-status">
          {estado.error ? '⚠ Agente no disponible (puerto 8001)' : <>
            LLM: {estado.modelo_llm} {estado.api_key_configurada ? '✓' : '⚠ falta GEMINI_API_KEY'} ·
            Servicio de predicción: {estado.servicio_prediccion_disponible ? '✓ disponible' : '⚠ no disponible'}
          </>}
        </p>
      )}

      <div className="chat">
        {mensajes.map((m, i) => (
          <div key={i} className={`msg ${m.rol} ${m.error || m.data?.tipo === 'error' ? 'msg-error' : ''}`}>
            <p>{m.texto}</p>
            {m.data?.prediccion && <Prediccion p={m.data.prediccion} />}
            {m.data && (
              <>
                <div className="ruta">{m.data.ruta.map((r, j) => <span key={j} className="chip">{r}</span>)}</div>
                <Traza data={m.data} />
              </>
            )}
          </div>
        ))}
        {enviando && <div className="msg agente"><p>Pensando…</p></div>}
        <div ref={finRef} />
      </div>

      <div className="ejemplos">
        {EJEMPLOS.map(e => (
          <button key={e.etiqueta} type="button" className="chip-btn" onClick={() => enviar(e.texto)} disabled={enviando}>{e.etiqueta}</button>
        ))}
        <button type="button" className="chip-btn secundario" onClick={reiniciar}>Nueva conversación</button>
      </div>

      <form className="chat-form" onSubmit={(e) => { e.preventDefault(); enviar() }}>
        <input value={texto} onChange={e => setTexto(e.target.value)} maxLength={1000} placeholder="Escribe tu mensaje…" />
        <button type="submit" className="predict-btn" disabled={enviando || !texto.trim()}>Enviar</button>
      </form>
    </div>
  )
}
