#!/usr/bin/env python3
"""Runner del experimento H2: Cola M/G/1 FIFO.

Usa exactamente la base de contenedores y scripts de Parte 2:
  - app/servicio.py  (en api1, 198.18.3.11:8000, MODO_SERVICIO=fifo, cupo 100%)
  - app/generador.py (en gen, --modo abierto con llegadas de Poisson)

Grilla del enunciado:
  - Modo: fifo, E[D] = 10 ms, R = 64 B
  - Utilización objetivo rho in {0.5, 0.7, 0.8, 0.9}
  - Distribuciones de D: det (c^2=0), exp (c^2=1), h2 (c^2=4)
  - Duración efectiva >= 120 s (+ 10 s de warmup = 130 s totales), 2 repeticiones
  - Total: 4 x 3 x 2 = 24 corridas en orden aleatorio con semillas reproducibles.

Nota sobre s0 (calibrado en H1):
  En H1 medimos que cada pedido en api1 (FIFO) consume s0 ≈ 1.12 ms de CPU real
  adicionales a D (Uvicorn + FastAPI). Por eso calculamos lambda = rho / (E[D] + s0)
  para que a rho = 0.9 la utilización real del núcleo no exceda 1.0 (inestabilidad).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import random
import subprocess
import sys
import time
import zlib
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_OUT = BASE_DIR / "results" / "h2"
DEFAULT_OUT_RAPIDO = BASE_DIR / "results" / "h2_rapido"

IP_API1 = "198.18.3.11"
URL_API1 = f"http://{IP_API1}:8000/t"
CONTENEDORES_REQ = ("r_wan", "r_bn", "gen", "api1")
CONTENEDORES_CPU = ("api1", "gen", "r_wan", "r_bn")
CFS_PERIOD_US = 10000

# Costo fijo por pedido en FIFO medido en H1 (1.12 ms -> 0.00112 s)
S0_FIFO_H1_S = 0.00112


def run_cmd(cmd: list[str], check: bool = True, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, text=True, capture_output=True, check=check, timeout=timeout)


def semilla_reproducible(nombre: str) -> int:
    return zlib.crc32(nombre.encode("utf-8")) & 0xFFFFFFFF


def verificar_contenedores() -> None:
    faltan = []
    for c in CONTENEDORES_REQ:
        r = run_cmd(["docker", "inspect", "-f", "{{.State.Running}}", c], check=False)
        if r.returncode != 0 or r.stdout.strip() != "true":
            faltan.append(c)
    if faltan:
        raise RuntimeError(
            f"Faltan contenedores activos: {', '.join(faltan)}.\n"
            f"Ejecutá primero desde {BASE_DIR}:\n"
            "  docker compose --profile parte2 up -d && ./setup_network.sh"
        )


def limpiar_tc_routers() -> None:
    for router in ("r_wan", "r_bn"):
        r = run_cmd(
            ["docker", "exec", router, "sh", "-c",
             "ip -o link show | awk -F': ' '{print $2}' | cut -d'@' -f1 | grep -v '^lo$'"],
            check=False,
        )
        for iface in r.stdout.split():
            run_cmd(["docker", "exec", router, "tc", "qdisc", "del", "dev", iface, "root"], check=False)


def cgroup_dir_host(contenedor: str) -> Path | None:
    r = run_cmd(["docker", "inspect", "-f", "{{.Id}}", contenedor], check=False)
    if r.returncode != 0:
        return None
    cid = r.stdout.strip()
    for p in (
        Path(f"/sys/fs/cgroup/system.slice/docker-{cid}.scope"),
        Path(f"/sys/fs/cgroup/docker/{cid}"),
    ):
        if (p / "cpu.stat").is_file():
            return p
    return None


def leer_cpu_stat(contenedor: str, cg_cache: dict[str, Path | None]) -> dict[str, int]:
    if contenedor not in cg_cache:
        cg_cache[contenedor] = cgroup_dir_host(contenedor)
    cg = cg_cache[contenedor]
    if cg is not None:
        txt = (cg / "cpu.stat").read_text(encoding="utf-8")
    else:
        txt = run_cmd(["docker", "exec", contenedor, "cat", "/sys/fs/cgroup/cpu.stat"]).stdout
    out: dict[str, int] = {}
    for line in txt.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1])
    return out


def snapshot_cpu(cg_cache: dict[str, Path | None]) -> dict[str, dict[str, int]]:
    return {c: leer_cpu_stat(c, cg_cache) for c in CONTENEDORES_CPU}


def diff_cpu(antes: dict[str, dict[str, int]], despues: dict[str, dict[str, int]]) -> dict[str, dict[str, int]]:
    return {
        c: {k: despues[c].get(k, 0) - antes[c].get(k, 0) for k in despues[c]}
        for c in antes
    }


def preparar_api1_fifo() -> None:
    """Deja api1 al 100% de CPU (sin throttling) y reinicia uvicorn en modo FIFO."""
    run_cmd(["docker", "update", f"--cpu-period={CFS_PERIOD_US}", "--cpu-quota=-1", "api1"])
    run_cmd(["docker", "exec", "api1", "pkill", "-f", "uvicorn --app-dir /app"], check=False)
    time.sleep(0.35)

    run_cmd([
        "docker", "exec", "-d",
        "-e", "MODO_SERVICIO=fifo",
        "api1",
        "uvicorn", "--app-dir", "/app", "servicio:app",
        "--host", "0.0.0.0", "--port", "8000", "--no-access-log",
    ])

    probe = (
        "import urllib.request, sys; "
        f"r = urllib.request.urlopen('{URL_API1}?d=0&r=1', timeout=2); "
        "r.read(); "
        "sys.exit(0 if (r.status == 200 and r.headers.get('X-Modo') == 'fifo') else 1)"
    )
    for _ in range(30):
        r = run_cmd(["docker", "exec", "gen", "python3", "-c", probe], check=False, timeout=5)
        if r.returncode == 0:
            return
        time.sleep(0.25)
    raise RuntimeError("uvicorn en api1 (modo=fifo) no respondió a tiempo desde gen.")


def construir_tareas(
    reps: int,
    duracion_efectiva_s: float,
    warmup_s: float,
    d_media_ms: float,
    s0_cal_s: float,
) -> list[dict[str, Any]]:
    tareas: list[dict[str, Any]] = []
    d_media_s = d_media_ms / 1000.0
    s_efectivo_s = d_media_s + s0_cal_s
    duracion_total_s = duracion_efectiva_s + warmup_s

    for rho in (0.5, 0.7, 0.8, 0.9):
        rho_tag = str(rho).replace(".", "p")
        lam = rho / s_efectivo_s
        for dist in ("det", "exp", "h2"):
            for rep in range(1, reps + 1):
                tareas.append({
                    "serie": "fifo",
                    "corrida": f"{dist}_rho{rho_tag}_r{rep}",
                    "params": {
                        "modo": "fifo",
                        "dist": dist,
                        "c2_cfg": 0.0 if dist == "det" else (1.0 if dist == "exp" else 4.0),
                        "rho_cfg": rho,
                        "d_media_ms": d_media_ms,
                        "d_media_s": d_media_s,
                        "s0_cal_s": s0_cal_s,
                        "lam_rps": round(lam, 6),
                        "r_bytes": 64,
                        "warmup_s": warmup_s,
                        "duracion_efectiva_s": duracion_efectiva_s,
                        "duracion_total_s": duracion_total_s,
                        "rep": rep,
                    },
                })
    return tareas


def chequeo_rapido_csv(csv_path: Path) -> dict[str, Any]:
    total = 0
    validos = 0
    errores_http = 0
    lat_sum = 0.0
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            total += 1
            if int(row["status"]) != 200:
                errores_http += 1
            elif int(row["es_warmup"]) == 0:
                validos += 1
                lat_sum += float(row["latencia_total"])
    et_ms = (lat_sum / validos * 1000.0) if validos > 0 else float("nan")
    return {
        "total_filas": total,
        "validos_sin_warmup": validos,
        "errores_http": errores_http,
        "et_medio_ms": round(et_ms, 2) if validos > 0 else None,
    }


def ejecutar_tarea(
    tarea: dict[str, Any],
    out_root: Path,
    cg_cache: dict[str, Path | None],
    idx: int,
    total_tareas: int,
) -> None:
    serie = tarea["serie"]
    corrida = tarea["corrida"]
    p = tarea["params"]
    run_dir = out_root / serie / corrida
    meta_path = run_dir / "meta.json"

    if meta_path.is_file():
        print(f"[{idx:02d}/{total_tareas:02d}] SKIP {serie}/{corrida} (ya existe meta.json)")
        return

    run_dir.mkdir(parents=True, exist_ok=True)
    semilla = semilla_reproducible(f"h2/{serie}/{corrida}")
    inicio_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    t0 = time.monotonic()

    print(
        f"[{idx:02d}/{total_tareas:02d}] RUN  {serie}/{corrida} "
        f"(dist={p['dist']}, rho={p['rho_cfg']}, lam={p['lam_rps']:.2f} req/s, "
        f"dur={p['duracion_total_s']:.0f}s) ...",
        flush=True,
    )

    cpu_antes = snapshot_cpu(cg_cache)

    remoto_csv = "/tmp/h2_pedidos.csv"
    timeout_s = int(p["duracion_total_s"] + 150)
    run_cmd(
        [
            "docker", "exec", "gen",
            "python3", "/app/generador.py",
            "--url", URL_API1,
            "--modo", "abierto",
            "--lam", f"{p['lam_rps']:.6f}",
            "--duracion", f"{p['duracion_total_s']:.3f}",
            "--warmup", f"{p['warmup_s']:.3f}",
            "--d-media", f"{p['d_media_s']:.6f}",
            "--d-dist", p["dist"],
            "--c2", "4.0",
            "--r-media", str(p["r_bytes"]),
            "--r-dist", "det",
            "--seed", str(semilla),
            "--out", remoto_csv,
        ],
        timeout=timeout_s,
    )

    cpu_despues = snapshot_cpu(cg_cache)
    duracion_s = time.monotonic() - t0

    local_csv = run_dir / "pedidos.csv"
    run_cmd(["docker", "cp", f"gen:{remoto_csv}", str(local_csv)])
    run_cmd(["docker", "exec", "gen", "rm", "-f", remoto_csv], check=False)

    chequeo = chequeo_rapido_csv(local_csv)
    delta_cpu = diff_cpu(cpu_antes, cpu_despues)
    rho_cg = delta_cpu["api1"].get("usage_usec", 0) / (1e6 * duracion_s) if duracion_s > 0 else 0.0

    meta = {
        "experimento": "h2",
        "serie": serie,
        "corrida": corrida,
        "semilla": semilla,
        "inicio_utc": inicio_utc,
        "fin_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "duracion_real_s": round(duracion_s, 3),
        "prewarm_generador": 8,
        "params": p,
        "chequeo_csv": chequeo,
        "cpu_delta": delta_cpu,
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(
        f"[{idx:02d}/{total_tareas:02d}] OK   {serie}/{corrida} "
        f"({duracion_s:.1f}s | n={chequeo['validos_sin_warmup']} | "
        f"E[T]={chequeo['et_medio_ms']}ms | rho_cg={rho_cg:.3f} | err={chequeo['errores_http']})",
        flush=True,
    )
    # Breve pausa entre corridas para asegurar vaciado completo de buffers y sockets
    time.sleep(1.0)


def main() -> int:
    parser = argparse.ArgumentParser(description="Runner H2: Cola M/G/1 FIFO")
    parser.add_argument("--reps", type=int, default=2, help="Repeticiones por punto (default: 2)")
    parser.add_argument("--duracion", type=float, default=120.0, help="Duración efectiva en s (default: 120)")
    parser.add_argument("--warmup", type=float, default=10.0, help="Calentamiento a descartar en s (default: 10)")
    parser.add_argument("--d-media-ms", type=float, default=10.0, help="Demanda media E[D] en ms (default: 10)")
    parser.add_argument(
        "--s0-ms", type=float, default=S0_FIFO_H1_S * 1000.0,
        help="Overhead fijo s0 en ms calibrado en H1 (default: 1.12)",
    )
    parser.add_argument("--out", type=Path, default=None, help="Directorio de salida")
    parser.add_argument(
        "--rapido", action="store_true",
        help="Prueba corta de verificación: 1 rep, 15s efectivos + 3s warmup, guarda en results/h2_rapido",
    )
    args = parser.parse_args()

    if args.rapido:
        args.reps = 1
        args.duracion = 15.0
        args.warmup = 3.0
        out_root = args.out if args.out is not None else DEFAULT_OUT_RAPIDO
    else:
        out_root = args.out if args.out is not None else DEFAULT_OUT

    verificar_contenedores()
    limpiar_tc_routers()
    preparar_api1_fifo()

    tareas = construir_tareas(
        reps=args.reps,
        duracion_efectiva_s=args.duracion,
        warmup_s=args.warmup,
        d_media_ms=args.d_media_ms,
        s0_cal_s=args.s0_ms / 1000.0,
    )
    rng_orden = random.Random(semilla_reproducible(f"h2-orden-{len(tareas)}-{args.reps}"))
    rng_orden.shuffle(tareas)

    est_min = len(tareas) * (args.duracion + args.warmup + 2.5) / 60.0
    print(
        f"=== H2: Cola M/G/1 FIFO ===\n"
        f"Corridas: {len(tareas)} | Reps: {args.reps} | "
        f"Duración: {args.duracion:.0f}s efectivos + {args.warmup:.0f}s warmup\n"
        f"Servicio: E[D]={args.d_media_ms:.1f}ms + s0={args.s0_ms:.2f}ms (de H1) | "
        f"Tiempo estimado: ~{est_min:.1f} min\n"
        f"Salida:   {out_root}\n",
        flush=True,
    )

    cg_cache: dict[str, Path | None] = {}
    fallos = 0
    for idx, tarea in enumerate(tareas, 1):
        try:
            ejecutar_tarea(tarea, out_root, cg_cache, idx, len(tareas))
        except Exception as exc:
            fallos += 1
            err_dir = out_root / tarea["serie"] / tarea["corrida"]
            err_dir.mkdir(parents=True, exist_ok=True)
            (err_dir / "error.txt").write_text(f"{type(exc).__name__}: {exc}\n", encoding="utf-8")
            print(
                f"[{idx:02d}/{len(tareas):02d}] ERR  {tarea['serie']}/{tarea['corrida']}: {exc}",
                file=sys.stderr,
                flush=True,
            )

    print(f"\n=== H2 finalizado | Fallos: {fallos}/{len(tareas)} ===")
    return 0 if fallos == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
