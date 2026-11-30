import argparse
import asyncio
import csv
import math
import time
import aiohttp
import numpy as np


def generar_muestras(rng: np.random.Generator, n: int, media: float, dist: str, c2: float = 4.0) -> np.ndarray:
    if media <= 0.0 or dist == "det":
        return np.full(n, media, dtype=np.float64)
    if dist == "exp":
        return rng.exponential(scale=media, size=n)
    if dist == "h2":
        # Hiperexponencial balanceada de 2 ramas con media m y coeficiente c^2
        p1 = 0.5 * (1.0 + math.sqrt((c2 - 1.0) / (c2 + 1.0)))
        m1 = media / (2.0 * p1)
        m2 = media / (2.0 * (1.0 - p1))
        rama = rng.random(n) < p1
        out = np.empty(n, dtype=np.float64)
        out[rama] = rng.exponential(scale=m1, size=int(rama.sum()))
        out[~rama] = rng.exponential(scale=m2, size=int((~rama).sum()))
        return out
    raise ValueError(f"Distribución desconocida: {dist}")


async def esperar_hasta(objetivo: float):
    """Espera híbrida: sleep grueso hasta ~1 ms antes y yield fino al final."""
    ahora = time.perf_counter()
    restante = objetivo - ahora
    if restante > 0.0015:
        await asyncio.sleep(restante - 0.001)
    while time.perf_counter() < objetivo:
        await asyncio.sleep(0)


async def enviar_pedido(session: aiohttp.ClientSession, url: str, idx: int, t0: float,
                        t_prog: float, d_req: float, r_req: int, resultados: list):
    if t_prog > 0.0:
        await esperar_hasta(t0 + t_prog)
    t_envio = time.perf_counter() - t0
    params = {"d": f"{d_req:.6f}", "r": str(r_req)}
    try:
        async with session.get(url, params=params) as resp:
            body = await resp.read()
            t_resp = time.perf_counter() - t0
            hdr = resp.headers
            resultados.append({
                "id": idx,
                "t_prog": t_prog,
                "t_envio": t_envio,
                "t_resp": t_resp,
                "atraso_envio": t_envio - t_prog,
                "latencia_total": t_resp - t_envio,
                "d_req": d_req,
                "r_req": r_req,
                "bytes_recibidos": len(body),
                "status": resp.status,
                "srv_in": float(hdr.get("X-Arrival-Ts", 0.0)) - t0,
                "srv_start": float(hdr.get("X-Start-Ts", 0.0)) - t0,
                "srv_end": float(hdr.get("X-End-Ts", 0.0)) - t0,
                "cpu_sec": float(hdr.get("X-Cpu-Sec", 0.0)),
                "servidor": hdr.get("X-Server", "api1"),
            })
    except Exception as e:
        t_resp = time.perf_counter() - t0
        resultados.append({
            "id": idx, "t_prog": t_prog, "t_envio": t_envio, "t_resp": t_resp,
            "atraso_envio": t_envio - t_prog, "latencia_total": t_resp - t_envio,
            "d_req": d_req, "r_req": r_req, "bytes_recibidos": 0, "status": -1,
            "srv_in": 0.0, "srv_start": 0.0, "srv_end": 0.0, "cpu_sec": 0.0,
            "servidor": str(e),
        })


async def ejecutar(args):
    rng = np.random.default_rng(args.seed)
    connector = aiohttp.TCPConnector(limit=0, keepalive_timeout=300)
    timeout = aiohttp.ClientTimeout(total=120)

    async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
        # Precalienta conexiones keep-alive antes de iniciar el reloj
        for _ in range(8):
            async with session.get(args.url, params={"d": "0", "r": "64"}) as resp:
                await resp.read()

        resultados = []
        t0 = time.perf_counter()

        if args.modo == "cerrado":
            d_vals = generar_muestras(rng, args.n_pedidos, args.d_media, args.d_dist, args.c2)
            r_vals = np.maximum(1, np.round(generar_muestras(rng, args.n_pedidos, args.r_media, args.r_dist))).astype(int)
            for i in range(args.n_pedidos):
                t_actual = time.perf_counter() - t0
                await enviar_pedido(session, args.url, i, t0, t_actual, float(d_vals[i]), int(r_vals[i]), resultados)
        else:
            # Lazo abierto: sortea llegadas de Poisson de antemano
            est_n = int(args.lam * args.duracion * 1.3) + 100
            inter_arr = rng.exponential(scale=1.0 / args.lam, size=est_n)
            tiempos = np.cumsum(inter_arr)
            tiempos = tiempos[tiempos <= args.duracion]
            n = len(tiempos)

            d_vals = generar_muestras(rng, n, args.d_media, args.d_dist, args.c2)
            r_vals = np.maximum(1, np.round(generar_muestras(rng, n, args.r_media, args.r_dist))).astype(int)

            tareas = [
                asyncio.create_task(
                    enviar_pedido(session, args.url, i, t0, float(tiempos[i]), float(d_vals[i]), int(r_vals[i]), resultados)
                )
                for i in range(n)
            ]
            await asyncio.gather(*tareas)

    resultados.sort(key=lambda x: x["id"])
    campos = [
        "id", "es_warmup", "t_prog", "t_envio", "t_resp", "atraso_envio",
        "latencia_total", "d_req", "r_req", "bytes_recibidos", "status",
        "srv_in", "srv_start", "srv_end", "cpu_sec", "servidor"
    ]
    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        for idx, row in enumerate(resultados):
            if args.modo == "cerrado":
                row["es_warmup"] = 1 if idx < 20 else 0
            else:
                row["es_warmup"] = 1 if row["t_prog"] < args.warmup else 0
            w.writerow(row)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://198.18.3.11:8000/t")
    p.add_argument("--modo", choices=["abierto", "cerrado"], default="abierto")
    p.add_argument("--lam", type=float, default=50.0)
    p.add_argument("--duracion", type=float, default=130.0)
    p.add_argument("--warmup", type=float, default=10.0)
    p.add_argument("--d-media", type=float, default=0.010)
    p.add_argument("--d-dist", choices=["det", "exp", "h2"], default="exp")
    p.add_argument("--c2", type=float, default=4.0)
    p.add_argument("--r-media", type=float, default=1024.0)
    p.add_argument("--r-dist", choices=["det", "exp"], default="det")
    p.add_argument("--n-pedidos", type=int, default=300)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", required=True)
    ejecutar_args = p.parse_args()
    asyncio.run(ejecutar(ejecutar_args))
