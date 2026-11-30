#!/usr/bin/env python3
"""Runner del experimento H1: Caracterización del servicio HTTP (FastAPI).

Usa exactamente la base de contenedores y scripts de Parte 2:
  - app/servicio.py  (en api1, 198.18.3.11:8000, modos fifo / ps)
  - app/generador.py (en gen, modo cerrado)

Series que ejecuta:
  1. demanda: D in {0, 1, 2, 5, 10, 20} ms x {fifo, ps} (cupo 100%, 3 reps)
  2. cupo:    cupo CFS in {100, 50, 25}% con D = 10 ms en modo fifo (3 reps)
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
DEFAULT_OUT = BASE_DIR / "results" / "h1"
DEFAULT_OUT_RAPIDO = BASE_DIR / "results" / "h1_rapido"

IP_API1 = "198.18.3.11"
URL_API1 = f"http://{IP_API1}:8000/t"
CONTENEDORES_REQ = ("r_wan", "r_bn", "gen", "api1")
CONTENEDORES_CPU = ("api1", "gen", "r_wan", "r_bn")
CFS_PERIOD_US = 10000  # 10 ms (igual que compose.yaml)


def run_cmd(cmd: list[str], check: bool = True, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, text=True, capture_output=True, check=check, timeout=timeout)


def semilla_reproducible(nombre: str) -> int:
    """Semilla determinista a partir del nombre de la corrida (evita hash() de Python)."""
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
    """Elimina cualquier regla netem/tbf residual en r_wan y r_bn para medir sin cuello de red."""
    for router in ("r_wan", "r_bn"):
        r = run_cmd(
            ["docker", "exec", router, "sh", "-c",
             "ip -o link show | awk -F': ' '{print $2}' | cut -d'@' -f1 | grep -v '^lo$'"],
            check=False,
        )
        for iface in r.stdout.split():
            run_cmd(["docker", "exec", router, "tc", "qdisc", "del", "dev", iface, "root"], check=False)


def cgroup_dir_host(contenedor: str) -> Path | None:
    """Devuelve el directorio cgroup v2 en el host para leer cpu.stat sin ruido de docker exec."""
    r = run_cmd(["docker", "inspect", "-f", "{{.Id}}", contenedor], check=False)
    if r.returncode != 0:
        return None
    cid = r.stdout.strip()
    candidatos = [
        Path(f"/sys/fs/cgroup/system.slice/docker-{cid}.scope"),
        Path(f"/sys/fs/cgroup/docker/{cid}"),
    ]
    for p in candidatos:
        if (p / "cpu.stat").is_file():
            return p
    return None


def leer_cpu_stat(contenedor: str, cg_cache: dict[str, Path | None]) -> dict[str, int]:
    """Lee /sys/fs/cgroup/cpu.stat del contenedor (preferentemente desde el host)."""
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


def leer_cpu_max(contenedor: str, cg_cache: dict[str, Path | None]) -> str:
    if contenedor not in cg_cache:
        cg_cache[contenedor] = cgroup_dir_host(contenedor)
    cg = cg_cache[contenedor]
    if cg is not None and (cg / "cpu.max").is_file():
        return (cg / "cpu.max").read_text(encoding="utf-8").strip()
    r = run_cmd(["docker", "exec", contenedor, "cat", "/sys/fs/cgroup/cpu.max"], check=False)
    return r.stdout.strip()


def snapshot_cpu(cg_cache: dict[str, Path | None]) -> dict[str, dict[str, int]]:
    return {c: leer_cpu_stat(c, cg_cache) for c in CONTENEDORES_CPU}


def diff_cpu(antes: dict[str, dict[str, int]], despues: dict[str, dict[str, int]]) -> dict[str, dict[str, int]]:
    delta: dict[str, dict[str, int]] = {}
    for c in antes:
        delta[c] = {k: despues[c].get(k, 0) - antes[c].get(k, 0) for k in despues[c]}
    return delta


def fijar_cupo_api1(cupo_pct: int) -> None:
    """Aplica el cupo CFS en api1 manteniendo período fijo de 10 ms."""
    if cupo_pct >= 100:
        quota = -1  # sin tope -> 'max 10000' en cgroups v2
    else:
        quota = int(round(CFS_PERIOD_US * (cupo_pct / 100.0)))
    run_cmd([
        "docker", "update",
        f"--cpu-period={CFS_PERIOD_US}",
        f"--cpu-quota={quota}",
        "api1",
    ])


def iniciar_uvicorn_api1(modo: str) -> None:
    """Reinicia uvicorn en api1 con MODO_SERVICIO={fifo,ps} y espera a que responda desde gen."""
    # Levantamos siempre con cupo 100% para que el arranque de Python/FastAPI sea rápido
    fijar_cupo_api1(100)
    run_cmd(["docker", "exec", "api1", "pkill", "-f", "uvicorn --app-dir /app"], check=False)
    time.sleep(0.35)

    run_cmd([
        "docker", "exec", "-d",
        "-e", f"MODO_SERVICIO={modo}",
        "api1",
        "uvicorn", "--app-dir", "/app", "servicio:app",
        "--host", "0.0.0.0", "--port", "8000", "--no-access-log",
    ])

    # Esperar hasta que gen reciba HTTP 200 y X-Modo == modo
    probe = (
        "import urllib.request, sys; "
        f"r = urllib.request.urlopen('{URL_API1}?d=0&r=1', timeout=2); "
        "r.read(); "
        f"sys.exit(0 if (r.status == 200 and r.headers.get('X-Modo') == '{modo}') else 1)"
    )
    for _ in range(30):
        r = run_cmd(["docker", "exec", "gen", "python3", "-c", probe], check=False, timeout=5)
        if r.returncode == 0:
            return
        time.sleep(0.25)
    raise RuntimeError(f"uvicorn en api1 (modo={modo}) no respondió a tiempo desde gen.")


def construir_tareas(series: list[str], reps: int, n_pedidos: int) -> list[dict[str, Any]]:
    tareas: list[dict[str, Any]] = []

    if "demanda" in series:
        for modo in ("fifo", "ps"):
            for d_ms in (0, 1, 2, 5, 10, 20):
                for rep in range(1, reps + 1):
                    tareas.append({
                        "serie": "demanda",
                        "corrida": f"{modo}_d{d_ms}ms_r{rep}",
                        "params": {
                            "modo": modo,
                            "d_ms": float(d_ms),
                            "d_s": float(d_ms) / 1000.0,
                            "r_bytes": 64,
                            "cupo_pct": 100,
                            "n_pedidos": n_pedidos,
                            "rep": rep,
                        },
                    })

    if "cupo" in series:
        for cupo_pct in (100, 50, 25):
            for rep in range(1, reps + 1):
                tareas.append({
                    "serie": "cupo",
                    "corrida": f"fifo_d10ms_q{cupo_pct}_r{rep}",
                    "params": {
                        "modo": "fifo",
                        "d_ms": 10.0,
                        "d_s": 0.010,
                        "r_bytes": 64,
                        "cupo_pct": int(cupo_pct),
                        "n_pedidos": n_pedidos,
                        "rep": rep,
                    },
                })

    return tareas


def chequeo_rapido_csv(csv_path: Path) -> dict[str, int]:
    total = 0
    validos = 0
    errores_http = 0
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            total += 1
            if int(row["status"]) != 200:
                errores_http += 1
            elif int(row["es_warmup"]) == 0:
                validos += 1
    return {"total_filas": total, "validos_sin_warmup": validos, "errores_http": errores_http}


def ejecutar_tarea(
    tarea: dict[str, Any],
    out_root: Path,
    estado: dict[str, Any],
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
    semilla = semilla_reproducible(f"h1/{serie}/{corrida}")
    inicio_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    t0 = time.monotonic()

    print(
        f"[{idx:02d}/{total_tareas:02d}] RUN  {serie}/{corrida} "
        f"(modo={p['modo']}, D={p['d_ms']:.0f}ms, cupo={p['cupo_pct']}%, n={p['n_pedidos']}) ...",
        flush=True,
    )

    # 1. Asegurar modo de uvicorn en api1 (si cambia, reinicia con cupo 100%)
    if estado.get("modo") != p["modo"]:
        iniciar_uvicorn_api1(p["modo"])
        estado["modo"] = p["modo"]
        estado["cupo_pct"] = 100

    # 2. Aplicar cupo CFS en api1 si cambió
    if estado.get("cupo_pct") != p["cupo_pct"]:
        fijar_cupo_api1(p["cupo_pct"])
        estado["cupo_pct"] = p["cupo_pct"]
        time.sleep(0.15)

    cpu_max_api1 = leer_cpu_max("api1", cg_cache)

    # 3. Snapshot de CPU antes de lanzar el generador
    cpu_antes = snapshot_cpu(cg_cache)

    # 4. Ejecutar app/generador.py en gen (modo cerrado)
    remoto_csv = "/tmp/h1_pedidos.csv"
    timeout_s = max(45, int(p["n_pedidos"] * max(0.006, p["d_s"]) * (100.0 / p["cupo_pct"]) * 4 + 30))
    run_cmd(
        [
            "docker", "exec", "gen",
            "python3", "/app/generador.py",
            "--url", URL_API1,
            "--modo", "cerrado",
            "--n-pedidos", str(p["n_pedidos"]),
            "--d-media", f"{p['d_s']:.6f}",
            "--d-dist", "det",
            "--r-media", str(p["r_bytes"]),
            "--r-dist", "det",
            "--seed", str(semilla),
            "--out", remoto_csv,
        ],
        timeout=timeout_s,
    )

    # 5. Snapshot de CPU inmediatamente después del generador
    cpu_despues = snapshot_cpu(cg_cache)
    duracion_s = time.monotonic() - t0

    # 6. Copiar CSV al host y limpiar temporal en gen
    local_csv = run_dir / "pedidos.csv"
    run_cmd(["docker", "cp", f"gen:{remoto_csv}", str(local_csv)])
    run_cmd(["docker", "exec", "gen", "rm", "-f", remoto_csv], check=False)

    chequeo = chequeo_rapido_csv(local_csv)
    delta_cpu = diff_cpu(cpu_antes, cpu_despues)

    meta = {
        "experimento": "h1",
        "serie": serie,
        "corrida": corrida,
        "semilla": semilla,
        "inicio_utc": inicio_utc,
        "fin_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "duracion_real_s": round(duracion_s, 3),
        "cfs_period_us": CFS_PERIOD_US,
        "api1_cpu_max": cpu_max_api1,
        "prewarm_generador": 8,  # generador.py hace 8 GET d=0 antes del reloj
        "params": p,
        "chequeo_csv": chequeo,
        "cpu_delta": delta_cpu,
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    thr = delta_cpu["api1"].get("nr_throttled", 0)
    print(
        f"[{idx:02d}/{total_tareas:02d}] OK   {serie}/{corrida} "
        f"({duracion_s:.1f}s | validos={chequeo['validos_sin_warmup']} | "
        f"err={chequeo['errores_http']} | nr_throttled={thr})",
        flush=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Runner H1: Caracterización del servicio HTTP")
    parser.add_argument("--reps", type=int, default=3, help="Repeticiones por punto (default: 3)")
    parser.add_argument(
        "--n-pedidos", type=int, default=220,
        help="Pedidos totales por corrida (generador.py descarta 20 de warmup; 220 -> 200 válidos)",
    )
    parser.add_argument(
        "--series", nargs="+", choices=("demanda", "cupo"), default=["demanda", "cupo"],
        help="Series a ejecutar (default: demanda cupo)",
    )
    parser.add_argument("--out", type=Path, default=None, help="Directorio de salida")
    parser.add_argument(
        "--rapido", action="store_true",
        help="Prueba corta de verificación: 1 rep, 40 pedidos (20 warmup + 20 válidos), guarda en results/h1_rapido",
    )
    args = parser.parse_args()

    if args.rapido:
        args.reps = 1
        args.n_pedidos = 40
        out_root = args.out if args.out is not None else DEFAULT_OUT_RAPIDO
    else:
        out_root = args.out if args.out is not None else DEFAULT_OUT

    verificar_contenedores()
    limpiar_tc_routers()

    tareas = construir_tareas(args.series, args.reps, args.n_pedidos)
    # Orden aleatorio reproducible para evitar confundir deriva térmica/CPU con un factor
    rng_orden = random.Random(semilla_reproducible(f"h1-orden-{len(tareas)}-{args.reps}"))
    rng_orden.shuffle(tareas)

    print(
        f"=== H1: Caracterización del servicio ===\n"
        f"Corridas: {len(tareas)} | Series: {', '.join(args.series)} | "
        f"Reps: {args.reps} | n_pedidos: {args.n_pedidos} (20 warmup + {max(0, args.n_pedidos - 20)} válidos)\n"
        f"Salida:   {out_root}\n",
        flush=True,
    )

    estado: dict[str, Any] = {}
    cg_cache: dict[str, Path | None] = {}
    fallos = 0
    try:
        for idx, tarea in enumerate(tareas, 1):
            try:
                ejecutar_tarea(tarea, out_root, estado, cg_cache, idx, len(tareas))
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
    finally:
        # Siempre dejar api1 con cupo 100% y red limpia
        try:
            fijar_cupo_api1(100)
            limpiar_tc_routers()
        except Exception:
            pass

    print(f"\n=== H1 finalizado | Fallos: {fallos}/{len(tareas)} ===")
    return 0 if fallos == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
