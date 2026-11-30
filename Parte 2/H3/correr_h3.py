#!/usr/bin/env python3
"""Runner del experimento H3: Cola M/G/1-PS (Processor Sharing en FastAPI)."""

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
DEFAULT_OUT = BASE_DIR / "results" / "h3"
DEFAULT_OUT_RAPIDO = BASE_DIR / "results" / "h3_rapido"

IP_API1 = "198.18.3.11"
URL_API1 = f"http://{IP_API1}:8000/t"
CONTENEDORES_REQ = ("r_wan", "r_bn", "gen", "api1")
CONTENEDORES_CPU = ("api1", "gen", "r_wan", "r_bn")
CFS_PERIOD_US = 10000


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
    candidatos = [
        Path(f"/sys/fs/cgroup/system.slice/docker-{cid}.scope"),
        Path(f"/sys/fs/cgroup/docker/{cid}"),
    ]
    for p in candidatos:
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
    delta: dict[str, dict[str, int]] = {}
    for c in antes:
        delta[c] = {k: despues[c].get(k, 0) - antes[c].get(k, 0) for k in despues[c]}
    return delta


def fijar_cupo_100_api1() -> None:
    run_cmd([
        "docker", "update",
        f"--cpu-period={CFS_PERIOD_US}",
        "--cpu-quota=-1",
        "api1",
    ])


def iniciar_uvicorn_ps() -> None:
    """Reinicia uvicorn en api1 con MODO_SERVICIO=ps y verifica respuesta desde gen."""
    fijar_cupo_100_api1()
    run_cmd(["docker", "exec", "api1", "pkill", "-f", "uvicorn --app-dir /app"], check=False)
    time.sleep(0.35)

    run_cmd([
        "docker", "exec", "-d",
        "-e", "MODO_SERVICIO=ps",
        "api1",
        "uvicorn", "--app-dir", "/app", "servicio:app",
        "--host", "0.0.0.0", "--port", "8000", "--no-access-log",
    ])

    probe = (
        "import urllib.request, sys; "
        f"r = urllib.request.urlopen('{URL_API1}?d=0&r=1', timeout=2); "
        "r.read(); "
        "sys.exit(0 if (r.status == 200 and r.headers.get('X-Modo') == 'ps') else 1)"
    )
    for _ in range(30):
        r = run_cmd(["docker", "exec", "gen", "python3", "-c", probe], check=False, timeout=5)
        if r.returncode == 0:
            return
        time.sleep(0.25)
    raise RuntimeError("uvicorn en api1 (modo=ps) no respondió a tiempo desde gen.")


def construir_tareas(reps: int, duracion_s: float, warmup_s: float) -> list[dict[str, Any]]:
    tareas: list[dict[str, Any]] = []
    d_media = 0.010  # 10 ms

    for rho in (0.5, 0.7, 0.9):
        lam = rho / d_media
        for dist in ("det", "exp", "h2"):
            for rep in range(1, reps + 1):
                rho_tag = f"{int(round(rho * 100)):02d}"
                tareas.append({
                    "serie": "ps",
                    "corrida": f"ps_{dist}_rho{rho_tag}_r{rep}",
                    "params": {
                        "modo": "ps",
                        "rho_nom": float(rho),
                        "lam": float(lam),
                        "d_ms": 10.0,
                        "d_s": d_media,
                        "d_dist": dist,
                        "c2": 4.0 if dist == "h2" else (1.0 if dist == "exp" else 0.0),
                        "r_bytes": 64,
                        "duracion_s": float(duracion_s),
                        "warmup_s": float(warmup_s),
                        "rep": rep,
                    },
                })
    return tareas


def chequeo_rapido_csv(csv_path: Path) -> dict[str, Any]:
    total = 0
    validos = 0
    errores_http = 0
    sum_cpu = 0.0
    t_min = float("inf")
    t_max = 0.0

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            total += 1
            st = int(row["status"])
            if st != 200:
                errores_http += 1
            elif int(row["es_warmup"]) == 0:
                validos += 1
                sum_cpu += float(row["cpu_sec"])
                te = float(row["t_envio"])
                tr = float(row["t_resp"])
                if te < t_min:
                    t_min = te
                if tr > t_max:
                    t_max = tr

    dur_util = max(1e-6, t_max - t_min) if validos > 0 else 0.0
    return {
        "total_filas": total,
        "validos_sin_warmup": validos,
        "errores_http": errores_http,
        "duracion_util_s": round(dur_util, 3),
        "rho_quema_pura": round(sum_cpu / dur_util, 4) if dur_util > 0 else 0.0,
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
    semilla = semilla_reproducible(f"h3/{serie}/{corrida}")
    inicio_utc = dt.datetime.now(dt.timezone.utc).isoformat()

    print(
        f"[{idx:02d}/{total_tareas:02d}] RUN  {serie}/{corrida} "
        f"(dist={p['d_dist']}, rho={p['rho_nom']:.1f}, lam={p['lam']:.0f} req/s, dur={p['duracion_s']:.0f}s) ...",
        flush=True,
    )

    iniciar_uvicorn_ps()
    time.sleep(0.2)

    cpu_antes = snapshot_cpu(cg_cache)
    t0 = time.monotonic()

    remoto_csv = "/tmp/h3_pedidos.csv"
    timeout_s = int(p["duracion_s"] + 120)
    run_cmd(
        [
            "docker", "exec", "gen",
            "python3", "/app/generador.py",
            "--url", URL_API1,
            "--modo", "abierto",
            "--lam", f"{p['lam']:.6f}",
            "--duracion", f"{p['duracion_s']:.3f}",
            "--warmup", f"{p['warmup_s']:.3f}",
            "--d-media", f"{p['d_s']:.6f}",
            "--d-dist", p["d_dist"],
            "--c2", "4.0",
            "--r-media", str(p["r_bytes"]),
            "--r-dist", "det",
            "--seed", str(semilla),
            "--out", remoto_csv,
        ],
        timeout=timeout_s,
    )

    cpu_despues = snapshot_cpu(cg_cache)
    duracion_real_s = time.monotonic() - t0

    local_csv = run_dir / "pedidos.csv"
    run_cmd(["docker", "cp", f"gen:{remoto_csv}", str(local_csv)])
    run_cmd(["docker", "exec", "gen", "rm", "-f", remoto_csv], check=False)

    chequeo = chequeo_rapido_csv(local_csv)
    delta_cpu = diff_cpu(cpu_antes, cpu_despues)
    rho_cgroup = delta_cpu["api1"].get("usage_usec", 0) / (duracion_real_s * 1e6)

    meta = {
        "experimento": "h3",
        "serie": serie,
        "corrida": corrida,
        "semilla": semilla,
        "inicio_utc": inicio_utc,
        "fin_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "duracion_real_s": round(duracion_real_s, 3),
        "cfs_period_us": CFS_PERIOD_US,
        "prewarm_generador": 8,
        "params": p,
        "chequeo_csv": chequeo,
        "rho_cgroup_api1": round(rho_cgroup, 5),
        "cpu_delta": delta_cpu,
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    thr = delta_cpu["api1"].get("nr_throttled", 0)
    print(
        f"[{idx:02d}/{total_tareas:02d}] OK   {serie}/{corrida} "
        f"({duracion_real_s:.1f}s | validos={chequeo['validos_sin_warmup']} | "
        f"err={chequeo['errores_http']} | rho_cg={rho_cgroup:.3f} | thr={thr})",
        flush=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Runner H3: Cola M/G/1-PS")
    parser.add_argument("--reps", type=int, default=2, help="Repeticiones por combinación (default: 2)")
    parser.add_argument("--duracion", type=float, default=130.0, help="Duración total en s (default: 130s)")
    parser.add_argument("--warmup", type=float, default=10.0, help="Calentamiento descartado en s (default: 10s)")
    parser.add_argument("--out", type=Path, default=None, help="Directorio de salida")
    parser.add_argument(
        "--rapido", action="store_true",
        help="Prueba corta de verificación: 1 rep, 25s (5s warmup), guarda en results/h3_rapido",
    )
    args = parser.parse_args()

    if args.rapido:
        args.reps = 1
        args.duracion = 25.0
        args.warmup = 5.0
        out_root = args.out if args.out is not None else DEFAULT_OUT_RAPIDO
    else:
        out_root = args.out if args.out is not None else DEFAULT_OUT

    verificar_contenedores()
    limpiar_tc_routers()

    tareas = construir_tareas(args.reps, args.duracion, args.warmup)
    rng_orden = random.Random(semilla_reproducible(f"h3-orden-{len(tareas)}-{args.reps}"))
    rng_orden.shuffle(tareas)

    print(
        f"=== H3: Cola M/G/1-PS (Processor Sharing) ===\n"
        f"Corridas: {len(tareas)} | Reps: {args.reps} | "
        f"Duración: {args.duracion:.0f}s (warmup {args.warmup:.0f}s -> {args.duracion - args.warmup:.0f}s útiles)\n"
        f"Salida:   {out_root}\n",
        flush=True,
    )

    cg_cache: dict[str, Path | None] = {}
    fallos = 0
    try:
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
    finally:
        try:
            fijar_cupo_100_api1()
            limpiar_tc_routers()
        except Exception:
            pass

    print(f"\n=== H3 finalizado | Fallos: {fallos}/{len(tareas)} ===")
    return 0 if fallos == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
