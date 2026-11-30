
#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$HOME/tp-trafico/t3_desde_cero"
cd "$ROOT"

RATE=100
BDP=250000
RTT=20
DURATION=60
OMIT=3
REPS=3
BURST="64kb"
CLI="cli"
SERVER="198.18.3.10"

mkdir -p resultados/un-flujo resultados/n-flujos graficos

echo "=============================================="
echo " EXPERIMENTO T3 - TAMAÑO DEL BUFFER"
echo "=============================================="

# Comprobaciones iniciales.
for node in cli srv r_wan r_bn; do
    if ! docker inspect -f '{{.State.Running}}' "$node" | grep -qx true; then
        echo "ERROR: el contenedor $node no está iniciado."
        exit 1
    fi
done

for node in cli srv; do
    if ! docker exec "$node" sysctl -n net.ipv4.tcp_available_congestion_control | grep -qw bbr; then
        echo "ERROR: BBR no está disponible en $node."
        exit 1
    fi
done

if ! command -v python3 >/dev/null 2>&1; then
    echo "ERROR: Python 3 no está disponible en el host."
    exit 1
fi

echo "Contenedores activos. Python y BBR disponibles."

# Configuración de RTT y cuello de botella.
configure_network() {
    local buffer="$1"

    docker exec r_wan tc qdisc replace dev eth0 root netem delay 10ms
    docker exec r_wan tc qdisc replace dev eth1 root netem delay 10ms

    docker exec r_bn tc qdisc replace dev eth0 root tbf \
        rate 100mbit burst "$BURST" limit "$buffer"

    echo "Configuración aplicada: B=$buffer bytes"
}

# Muestrea la cola desde Python en el HOST.
# El comando tc se ejecuta dentro de r_bn mediante docker exec.
sample_queue() {
    local output="$1"
    local duration="$2"

    python3 - "$duration" "$output" <<'PY'
import json
import re
import subprocess
import sys
import time

duration = float(sys.argv[1])
output = sys.argv[2]

def backlog_bytes(value):
    if isinstance(value, int):
        return value

    if isinstance(value, dict):
        if "bytes" in value:
            return int(value["bytes"])
        return None

    if isinstance(value, str):
        match = re.search(r"(\d+)\s*b", value)
        if match:
            return int(match.group(1))

    return None

start = time.monotonic()
end = start + duration

with open(output, "w") as file:
    while time.monotonic() < end:
        elapsed = time.monotonic() - start

        result = subprocess.run(
            [
                "docker", "exec", "r_bn",
                "tc", "-s", "-j", "qdisc", "show", "dev", "eth0"
            ],
            capture_output=True,
            text=True,
            timeout=5
        )

        qdiscs = []
        queue_bytes = None
        error = None

        if result.returncode == 0:
            try:
                qdiscs = json.loads(result.stdout)

                for qdisc in qdiscs:
                    if qdisc.get("kind") != "tbf":
                        continue

                    queue_bytes = backlog_bytes(qdisc.get("backlog"))

                    if queue_bytes is None:
                        stats = qdisc.get("stats", {})
                        queue_bytes = backlog_bytes(stats.get("backlog"))

                    if queue_bytes is not None:
                        break

            except Exception as exc:
                error = str(exc)
        else:
            error = result.stderr.strip()

        record = {
            "t": elapsed,
            "queue_bytes": queue_bytes,
            "qdiscs": qdiscs,
            "error": error
        }

        file.write(json.dumps(record) + "\n")
        file.flush()

        remaining = end - time.monotonic()
        if remaining > 0:
            time.sleep(min(0.1, remaining))
PY
}

run_one() {
    local category="$1"
    local name="$2"
    local algorithm="$3"
    local buffer="$4"
    local parallel="$5"

    local directory="resultados/$category/$name"

    if [ -f "$directory/meta.json" ]; then
        echo "Ya existe: $name. Se omite."
        return
    fi

    mkdir -p "$directory"

    echo
    echo "----------------------------------------------"
    echo "Corrida: $name"
    echo "Algoritmo: $algorithm | B=$buffer | P=$parallel"
    echo "----------------------------------------------"

    configure_network "$buffer"

    sample_queue "$directory/cola.jsonl" "$((DURATION + 5))" &
    local sampler_pid=$!

    sleep 1

    if ! docker exec "$CLI" iperf3 \
        -c "$SERVER" \
        -R \
        -C "$algorithm" \
        -P "$parallel" \
        -O "$OMIT" \
        -t "$DURATION" \
        -J \
        --get-server-output > "$directory/iperf.json"; then

        kill "$sampler_pid" 2>/dev/null || true
        wait "$sampler_pid" 2>/dev/null || true

        echo "ERROR en iperf3: $name"
        exit 1
    fi

    if ! wait "$sampler_pid"; then
        echo "ERROR: falló el muestreo de cola en $name."
        exit 1
    fi

    # Validar JSON de iperf3 y muestras de cola.
    python3 - "$directory/iperf.json" "$directory/cola.jsonl" <<'PY'
import json
import sys

iperf_path, queue_path = sys.argv[1:3]

with open(iperf_path) as f:
    data = json.load(f)

if data.get("error"):
    raise SystemExit("ERROR iperf3: " + str(data["error"]))

intervals = data.get("intervals", [])
if not intervals:
    raise SystemExit("ERROR: iperf3 no produjo intervalos")

valid_queue = 0
total_queue = 0

with open(queue_path) as f:
    for line in f:
        if not line.strip():
            continue

        total_queue += 1
        sample = json.loads(line)

        if sample.get("queue_bytes") is not None:
            valid_queue += 1

print("Intervalos iperf3:", len(intervals))
print("Muestras de cola:", total_queue)
print("Muestras válidas de cola:", valid_queue)

if total_queue == 0 or valid_queue == 0:
    raise SystemExit(
        "ERROR: no se pudieron obtener muestras válidas de la cola TBF."
    )
PY

    cat > "$directory/meta.json" <<EOF
{
  "name": "$name",
  "category": "$category",
  "algorithm": "$algorithm",
  "buffer_bytes": $buffer,
  "buffer_bdp": $(python3 -c "print($buffer / $BDP)"),
  "parallel_flows": $parallel,
  "rate_mbps": $RATE,
  "rtt_ms": $RTT,
  "bdp_bytes": $BDP,
  "duration_seconds": $DURATION,
  "omit_seconds": $OMIT
}
EOF

    echo "Finalizada: $name"
}

# Una sola conexión: Reno, CUBIC y BBR.
for algorithm in reno cubic bbr; do
    for b in 0.05 0.1 0.25 0.5 1 2; do
        buffer=$(python3 -c "print(int($BDP * $b))")
        bname="${b/./p}"

        for rep in $(seq 1 "$REPS"); do
            run_one "un-flujo" "single_${algorithm}_b${bname}_rep${rep}" \
                "$algorithm" "$buffer" 1
        done
    done
done

# Múltiples flujos Reno.
for n in 4 16; do
    for b in 0.1 0.25 0.5 1; do
        buffer=$(python3 -c "print(int($BDP * $b))")
        bname="${b/./p}"

        for rep in $(seq 1 "$REPS"); do
            run_one "n-flujos" "multi_reno_n${n}_b${bname}_rep${rep}" \
                reno "$buffer" "$n"
        done
    done
done

echo
echo "=============================================="
echo " TODAS LAS CORRIDAS FINALIZARON"
echo "=============================================="
