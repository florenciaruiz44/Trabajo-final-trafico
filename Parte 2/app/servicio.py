import os
import sys
import time
from contextlib import asynccontextmanager
import anyio
from fastapi import FastAPI, Response

MODO = os.getenv("MODO_SERVICIO", "fifo").lower()

# Buffer prealocado de 2 MB para responder R bytes sin latencia de memoria
PAYLOAD_BASE = memoryview(b"A" * (2 * 1024 * 1024))


def quemar_cpu(d_seg: float) -> float:
    """Consume exactamente d_seg segundos de CPU real usando time.thread_time()."""
    if d_seg <= 0.0:
        return 0.0
    inicio = time.thread_time()
    x = 1.000001
    while True:
        # ~100 operaciones (~5-10 us) para no saturar llamadas al reloj del hilo
        for _ in range(100):
            x = (x * 1.000003) % 1000.0 + 0.000001
        transcurrido = time.thread_time() - inicio
        if transcurrido >= d_seg:
            return transcurrido


def armar_respuesta(r_bytes: int, t_in: float, t_start: float, t_end: float, cpu_sec: float) -> Response:
    r = max(0, min(r_bytes, len(PAYLOAD_BASE)))
    headers = {
        "X-Arrival-Ts": f"{t_in:.9f}",
        "X-Start-Ts": f"{t_start:.9f}",
        "X-End-Ts": f"{t_end:.9f}",
        "X-Cpu-Sec": f"{cpu_sec:.9f}",
        "X-Modo": MODO,
    }
    return Response(content=bytes(PAYLOAD_BASE[:r]), media_type="application/octet-stream", headers=headers)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if MODO == "ps":
        # Quantum de cambio de hilos de 1 ms + ampliación del threadpool (defecto=40)
        sys.setswitchinterval(0.001)
        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = 256
    yield


app = FastAPI(lifespan=lifespan)

if MODO == "ps":
    @app.get("/t")
    def atender_ps(d: float = 0.01, r: int = 1024):
        t_in = time.perf_counter()
        t_start = time.perf_counter()
        cpu_sec = quemar_cpu(d)
        t_end = time.perf_counter()
        return armar_respuesta(r, t_in, t_start, t_end, cpu_sec)
else:
    @app.get("/t")
    async def atender_fifo(d: float = 0.01, r: int = 1024):
        t_in = time.perf_counter()
        t_start = time.perf_counter()
        cpu_sec = quemar_cpu(d)
        t_end = time.perf_counter()
        return armar_respuesta(r, t_in, t_start, t_end, cpu_sec)
