#!/usr/bin/env python3
"""Runner del experimento H4: Tándem CPU (FIFO) -> Enlace cuello de botella (TBF 25 Mbit/s).

Usa exactamente la base de contenedores y scripts de Parte 2:
  - app/servicio.py  (en api1, 198.18.3.11:8000, modo fifo)
  - config/tc.sh     (en r_bn, salida 198.18.2.2 limitada a 25 Mbit/s sin pérdidas)
  - app/generador.py (en gen, modo abierto con D ~ Exp(10 ms) y R ~ Exp(E[R]))

Matriz:
  - C = 25 Mbit/s (limit = 2 MB, burst = 32 KB)
  - rho_cpu in {0.5, 0.7} -> lambda in {50, 70} req/s
  - rho_red in {0.5, 0.7, 0.85}
  - 2 repeticiones x 130 s (10 s warmup -> 120 s útiles) = 12 corridas (~26 min)
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import random
import re
import subprocess
import sys
import time
import zlib
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
TC_SCRIPT = BASE_DIR / "config" / "tc.sh"
DEFAULT_OUT = BASE_DIR / "results" / "h4"
DEFAULT_OUT_RAPIDO = BASE_DIR / "results" / "h4_rapido"

IP_API1 = "198.18.3.11"
URL_API1 = f"http://{IP_API1}:8000/t"
CONTENEDORES_REQ = ("r_wan", "r_bn", "gen", "api1")
CONTENEDORES_CPU = ("api1", "gen", "r_wan", "r_bn")
CFS_PERIOD_US = 10000

C_MBIT = 25.0
TBF_LIMIT_BYTES = 2_000_000   # 2 MB (~640 ms de buffer a 25 Mbit/s -> 0 descartes)
TBF_BURST_BYTES = 32_768      # 32 KB
ETA_TRAMA = 1448.0 / 1514.0   # eficiencia payload TCP sobre Ethernet
HTTP_HDR_BYTES = 230.0        # cabeceras HTTP + TCP/IP por respuesta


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


def limpiar_tc() -> None:
    if TC_SCRIPT.is_file():
        run_cmd(["bash", str(TC_SCRIPT), "clear"], check=False)


def configurar_tbf_rbn(rate_mbit: float) -> None:
    limpiar_tc()
    run_cmd(["bash", str(TC_SCRIPT), "tbf", f"{rate_mbit}", str(TBF_LIMIT_BYTES), str(TBF_BURST_BYTES)])


def leer_tbf_stats_rbn() -> dict[str, int]:
    """Lee bytes, paquetes y descartes del qdisc tbf activo en r_bn."""
    txt = run_cmd(["docker", "exec", "r_bn", "tc", "-s", "qdisc", "show"]).stdout
    en_tbf = False
    for line in txt.splitlines():
        if "qdisc tbf" in line:
            en_tbf = True
            continue
        if en_tbf and "Sent " in line:
            m = re.search(r"Sent (\d+) bytes (\d+) pkt \(dropped (\d+), overlimits (\d+)", line)
            if m:
                return {
                    "bytes": int(m.group(1)),
                    "pkts": int(m.group(2)),
                    "dropped": int(m.group(3)),
                    "overlimits": int(m.group(4)),
                }
            en_tbf = False
    return {"bytes": 0, "pkts": 0, "dropped": 0, "overlimits": 0}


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
    return {
        c: {k: despues[c].get(k, 0) - antes[c].get(k, 0) for k in despues[c]}
        for c in antes
    }


def fijar_cupo_100_api1() -> None:
    run_cmd(["docker", "update", f"--cpu-period={CFS_PERIOD_US}", "--cpu-quota=-1", "api1"])


def iniciar_uvicorn_fifo() -> None:
    fijar_cupo_100_api1()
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


def construir_tareas(reps: int, duracion_s: float, warmup_s: float) -> list[dict[str, Any]]:
    tareas: list[dict[str, Any]] = []
    d_media = 0.010  # 10 ms
    c_eff_bps = C_MBIT * 1e6 * ETA_TRAMA

    for rho_cpu in (0.5, 0.7):
        lam = rho_cpu / d_media
        for rho_red in (0.5, 0.7, 0.85):
            r_media = max(256.0, (rho_red * c_eff_bps) / (8.0 * lam) - HTTP_HDR_BYTES)
            for rep in range(1, reps + 1):
                rc_tag = f"{int(round(rho_cpu * 100)):02d}"
                rr_tag = f"{int(round(rho_red * 100)):02d}"
                tareas.append({
                    "serie": "tandem",
                    "corrida": f"tandem_cpu{rc_tag}_red{rr_tag}_r{rep}",
                    "params": {
                        "modo": "fifo",
                        "c_mbit": C_MBIT,
                        "rho_cpu_nom": float(rho_cpu),
                        "rho_red_nom": float(rho_red),
                        "lam": float(lam),
                        "d_ms": 10.0,
                        "d_s": d_media,
                        "d_dist": "exp",
                        "r_media_bytes": round(r_media, 2),
                        "r_dist": "exp",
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
    semilla = semilla_reproducible(f"h4/{serie}/{corrida}")
    inicio_utc = dt.datetime.now(dt.timezone.utc).isoformat()

    print(
        f"[{idx:02d}/{total_tareas:02d}] RUN  {serie}/{corrida} "
        f"(rho_cpu={p['rho_cpu_nom']:.2f}, rho_red={p['rho_red_nom']:.2f}, "
        f"E[R]={p['r_media_bytes']:.0f}B, dur={p['duracion_s']:.0f}s) ...",
        flush=True,
    )

    iniciar_uvicorn_fifo()
    configurar_tbf_rbn(p["c_mbit"])
    time.sleep(0.2)

    cpu_antes = snapshot_cpu(cg_cache)
    tbf_antes = leer_tbf_stats_rbn()
    t0 = time.monotonic()

    remoto_csv = "/tmp/h4_pedidos.csv"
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
            "--d-dist", "exp",
            "--r-media", f"{p['r_media_bytes']:.4f}",
            "--r-dist", "exp",
            "--seed", str(semilla),
            "--out", remoto_csv,
        ],
        timeout=timeout_s,
    )

    cpu_despues = snapshot_cpu(cg_cache)
    tbf_despues = leer_tbf_stats_rbn()
    duracion_real_s = time.monotonic() - t0

    local_csv = run_dir / "pedidos.csv"
    run_cmd(["docker", "cp", f"gen:{remoto_csv}", str(local_csv)])
    run_cmd(["docker", "exec", "gen", "rm", "-f", remoto_csv], check=False)

    chequeo = chequeo_rapido_csv(local_csv)
    delta_cpu = diff_cpu(cpu_antes, cpu_despues)
    delta_tbf = {k: tbf_despues[k] - tbf_antes[k] for k in tbf_despues}

    rho_cg_api1 = delta_cpu["api1"].get("usage_usec", 0) / (duracion_real_s * 1e6)
    rho_tbf_rbn = (delta_tbf["bytes"] * 8.0) / (duracion_real_s * p["c_mbit"] * 1e6)

    meta = {
        "experimento": "h4",
        "serie": serie,
        "corrida": corrida,
        "semilla": semilla,
        "inicio_utc": inicio_utc,
        "fin_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "duracion_real_s": round(duracion_real_s, 3),
        "cfs_period_us": CFS_PERIOD_US,
        "tbf_limit_bytes": TBF_LIMIT_BYTES,
        "tbf_burst_bytes": TBF_BURST_BYTES,
        "prewarm_generador": 8,
        "params": p,
        "chequeo_csv": chequeo,
        "rho_cgroup_api1": round(rho_cg_api1, 5),
        "rho_tbf_rbn": round(rho_tbf_rbn, 5),
        "cpu_delta": delta_cpu,
        "tbf_delta": delta_tbf,
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(
        f"[{idx:02d}/{total_tareas:02d}] OK   {serie}/{corrida} "
        f"({duracion_real_s:.1f}s | validos={chequeo['validos_sin_warmup']} | "
        f"err={chequeo['errores_http']} | drop={delta_tbf['dropped']} | "
        f"rho_cpu={rho_cg_api1:.3f} | rho_red={rho_tbf_rbn:.3f})",
        flush=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Runner H4: Tándem CPU -> Red (Jackson)")
    parser.add_argument("--reps", type=int, default=2, help="Repeticiones por punto (default: 2)")
    parser.add_argument("--duracion", type=float, default=130.0, help="Duración total en s (default: 130s)")
    parser.add_argument("--warmup", type=float, default=10.0, help="Calentamiento en s (default: 10s)")
    parser.add_argument("--out", type=Path, default=None, help="Directorio de salida")
    parser.add_argument(
        "--rapido", action="store_true",
        help="Prueba corta de verificación: 1 rep, 25s (5s warmup), guarda en results/h4_rapido",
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
    limpiar_tc()

    tareas = construir_tareas(args.reps, args.duracion, args.warmup)
    rng_orden = random.Random(semilla_reproducible(f"h4-orden-{len(tareas)}-{args.reps}"))
    rng_orden.shuffle(tareas)

    print(
        f"=== H4: Tándem CPU (FIFO) -> Enlace (25 Mbit/s) ===\n"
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
            limpiar_tc()
            fijar_cupo_100_api1()
        except Exception:
            pass

    print(f"\n=== H4 finalizado | Fallos: {fallos}/{len(tareas)} ===")
    return 0 if fallos == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
