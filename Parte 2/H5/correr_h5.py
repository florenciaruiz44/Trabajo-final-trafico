#!/usr/bin/env python3
import argparse
import json
import os
import random
import re
import subprocess
import time
from pathlib import Path

POLITICAS = ["central", "leastconn", "random2", "roundrobin", "random"]
CARGAS_NOM = [0.50, 0.70, 0.80]
K_SERVIDORES = 4
ED_SEC = 0.010  # 10 ms de CPU media por pedido
TAM_R_BYTES = 256
BACKENDS = [
    ("api1", "198.18.3.11", 8000),
    ("api2", "198.18.3.12", 8000),
    ("api3", "198.18.3.13", 8000),
    ("api4", "198.18.3.14", 8000),
]


def sh(cmd, check=True):
    res = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"Fallo comando:\n{cmd}\nSTDERR:\n{res.stderr}")
    return res.stdout.strip()


def detectar_ruta_app(contenedor):
    for ruta in ("/app", "/root/labFinal_trafico/app", "/labFinal_trafico/app"):
        out = sh(f"docker exec {contenedor} test -d {ruta} && echo OK || true", check=False)
        if out == "OK":
            return ruta
    raise RuntimeError(f"No se encontró el directorio app/ dentro de {contenedor}")


def leer_cpu_stat(contenedor):
    txt = sh(f"docker exec {contenedor} cat /sys/fs/cgroup/cpu.stat", check=False)
    datos = {}
    for linea in txt.splitlines():
        partes = linea.split()
        if len(partes) == 2:
            datos[partes[0]] = int(partes[1])
    return datos


def preparar_red_y_backends():
    # Limpiar reglas previas de netem / tbf en routers
    for r, ifaces in [("r_wan", ["eth0", "eth1"]), ("r_bn", ["eth0", "eth1"])]:
        for iface in ifaces:
            sh(f"docker exec {r} tc qdisc del dev {iface} root 2>/dev/null || true", check=False)

    # Asegurar Uvicorn en modo FIFO en api1..api4
    for nombre, ip, puerto in BACKENDS:
        ruta_app = detectar_ruta_app(nombre)
        sh(f"docker exec {nombre} pkill -f uvicorn 2>/dev/null || true", check=False)
        time.sleep(0.2)
        sh(
            f"docker exec -d -e MODO_SERVICIO=fifo {nombre} "
            f"bash -c 'cd {ruta_app} && uvicorn servicio:app --host 0.0.0.0 --port {puerto} --workers 1 > /tmp/uvicorn.log 2>&1'"
        )

    # Verificar salud de los 4 backends desde gen
    time.sleep(1.2)
    for nombre, ip, puerto in BACKENDS:
        code = sh(
            f"docker exec gen python3 -c \"import urllib.request; print(urllib.request.urlopen('http://{ip}:{puerto}/t?d=0.001&r=64', timeout=5).status)\"",
            check=False,
        )
        if code != "200":
            raise RuntimeError(f"Backend {nombre} ({ip}:{puerto}) no respondió HTTP 200 (code={code})")


def configurar_haproxy(politica):
    if politica == "random":
        balance_line = "    balance random(1)"
        extra_srv = ""
    elif politica == "random2":
        balance_line = "    balance random(2)"
        extra_srv = ""
    elif politica == "roundrobin":
        balance_line = "    balance roundrobin"
        extra_srv = ""
    elif politica == "leastconn":
        balance_line = "    balance leastconn"
        extra_srv = ""
    elif politica == "central":
        balance_line = "    balance leastconn"
        extra_srv = " maxconn 1"
    else:
        raise ValueError(f"Política desconocida: {politica}")

    srv_lines = "\n".join(
        f"    server {nombre} {ip}:{puerto}{extra_srv}" for nombre, ip, puerto in BACKENDS
    )

    cfg = f"""global
    maxconn 8192
    nbthread 1

defaults
    mode http
    option http-server-close
    http-reuse always
    timeout connect 5s
    timeout client  60s
    timeout server  60s
    timeout queue   60s

frontend http_in
    bind *:80
    default_backend apis

backend apis
{balance_line}
{srv_lines}
"""
    sh(f"docker exec -i lb bash -c 'cat > /etc/haproxy/haproxy.cfg' << 'EOF'\n{cfg}\nEOF")
    sh("docker exec lb haproxy -c -f /etc/haproxy/haproxy.cfg")
    sh("docker exec lb pkill -x haproxy 2>/dev/null || true", check=False)
    time.sleep(0.2)
    sh("docker exec -d lb haproxy -f /etc/haproxy/haproxy.cfg")
    time.sleep(0.4)

    # Verificar que lb enruta correctamente
    code = sh(
        "docker exec gen python3 -c \"import urllib.request; print(urllib.request.urlopen('http://198.18.3.10:80/t?d=0.001&r=64', timeout=5).status)\"",
        check=False,
    )
    if code != "200":
        raise RuntimeError(f"HAProxy no respondió HTTP 200 en política {politica} (code={code})")


def detectar_flags_generador(ruta_app_gen):
    help_txt = sh(f"docker exec gen python3 {ruta_app_gen}/generador.py --help", check=False)
    flags = set(re.findall(r"--[a-zA-Z0-9_-]+", help_txt))

    def elegir(candidatos):
        for c in candidatos:
            if c in flags:
                return c
        return candidatos[0]

    return {
        "url": elegir(["--url"]),
        "lam": elegir(["--lam", "--tasa", "--lambda"]),
        "dur": elegir(["--dur", "--duracion"]),
        "dist": elegir(["--dist", "--distribucion"]),
        "d": elegir(["--media-d", "--d", "--servicio"]),
        "r": elegir(["--tam-r", "--r", "--bytes"]),
        "seed": elegir(["--seed", "--semilla"]),
        "out": elegir(["--out", "--salida", "--csv"]),
    }


def main():
    ap = argparse.ArgumentParser(description="H5: Balanceo de carga con HAProxy (K=4)")
    ap.add_argument("--rapido", action="store_true", help="Tanda corta de verificación (1 rep, 25s)")
    ap.add_argument("--dir", default=None, help="Directorio de salida")
    args = ap.parse_args()

    if args.rapido:
        reps = 1
        dur_total = 25.0
        warmup = 5.0
        out_root = Path(args.dir or "results/h5_rapido")
    else:
        reps = 2
        dur_total = 70.0
        warmup = 10.0
        out_root = Path(args.dir or "results/h5")

    out_root.mkdir(parents=True, exist_ok=True)
    util = dur_total - warmup

    # Construir plan aleatorizado
    plan = []
    for pol in POLITICAS:
        for rho in CARGAS_NOM:
            for r in range(1, reps + 1):
                plan.append((pol, rho, r))

    rng = random.Random(202605)
    rng.shuffle(plan)

    print(f"=== H5: Balanceo de carga HAProxy (K={K_SERVIDORES} servidores FIFO) ===")
    print(f"Corridas: {len(plan)} | Reps: {reps} | Duración: {dur_total:.0f}s (warmup {warmup:.0f}s -> {util:.0f}s útiles)")
    print(f"Salida:   {out_root.resolve()}\n")

    preparar_red_y_backends()
    ruta_app_gen = detectar_ruta_app("gen")
    fmap = detectar_flags_generador(ruta_app_gen)

    fallos = 0
    for idx, (pol, rho, rep) in enumerate(plan, start=1):
        lam = (K_SERVIDORES * rho) / ED_SEC
        rho_tag = int(round(rho * 100))
        run_id = f"{pol}_rho{rho_tag}_r{rep}"
        run_dir = out_root / pol / run_id
        meta_path = run_dir / "meta.json"
        csv_path = run_dir / "pedidos.csv"

        if meta_path.exists() and csv_path.exists():
            print(f"[{idx:02d}/{len(plan):02d}] SKIP {pol}/{run_id} (ya existe)")
            continue

        run_dir.mkdir(parents=True, exist_ok=True)
        seed = 50000 + idx * 137 + rep

        print(
            f"[{idx:02d}/{len(plan):02d}] RUN  {pol}/{run_id} "
            f"(rho_nom={rho:.2f}, lam={lam:.0f} req/s, dur={dur_total:.0f}s) ...",
            flush=True,
        )

        try:
            configurar_haproxy(pol)
            cpu_antes = {b[0]: leer_cpu_stat(b[0]) for b in BACKENDS}
            t0 = time.monotonic()

            tmp_csv_gen = f"/tmp/h5_{run_id}.csv"
            cmd_gen = (
                f"docker exec gen python3 {ruta_app_gen}/generador.py "
                f"--url 'http://198.18.3.10:80/t' "
                f"--modo abierto "
                f"--lam {lam} "
                f"--duracion {dur_total} "
                f"--warmup 0 "
                f"--d-media {ED_SEC} "
                f"--d-dist exp "
                f"--r-media {TAM_R_BYTES} "
                f"--r-dist det "
                f"--seed {seed} "
                f"--out {tmp_csv_gen}"
            )
            sh(cmd_gen)
            dt_wall = time.monotonic() - t0
            cpu_despues = {b[0]: leer_cpu_stat(b[0]) for b in BACKENDS}

            sh(f"docker cp gen:{tmp_csv_gen} '{csv_path}'")
            sh(f"docker exec gen rm -f {tmp_csv_gen}", check=False)

            # Calcular utilización cgroup por backend
            rho_backends = {}
            for nombre, _, _ in BACKENDS:
                u0 = cpu_antes[nombre].get("usage_usec", 0)
                u1 = cpu_despues[nombre].get("usage_usec", 0)
                rho_backends[nombre] = max(0.0, (u1 - u0) / 1e6) / max(dt_wall, 1e-6)

            meta = {
                "experimento": "H5",
                "politica": pol,
                "rho_nom": rho,
                "lam_nom": lam,
                "k_servidores": K_SERVIDORES,
                "ed_sec": ED_SEC,
                "tam_r_bytes": TAM_R_BYTES,
                "rep": rep,
                "seed": seed,
                "dur_total": dur_total,
                "warmup": warmup,
                "dt_wall": dt_wall,
                "rho_backends_cgroup": rho_backends,
                "rho_media_cgroup": sum(rho_backends.values()) / K_SERVIDORES,
            }
            meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

            print(
                f"[{idx:02d}/{len(plan):02d}] OK   {pol}/{run_id} "
                f"({dt_wall:.1f}s | rho_cg_media={meta['rho_media_cgroup']:.3f} | "
                f"backends={[round(rho_backends[b[0]], 3) for b in BACKENDS]})",
                flush=True,
            )
        except Exception as exc:
            fallos += 1
            print(f"[{idx:02d}/{len(plan):02d}] FAIL {pol}/{run_id}: {exc}", flush=True)

    print(f"\n=== H5 finalizado | Fallos: {fallos}/{len(plan)} ===")


if __name__ == "__main__":
    main()
