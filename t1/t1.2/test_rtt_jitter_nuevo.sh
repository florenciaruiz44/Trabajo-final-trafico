#!/usr/bin/env bash
set -euo pipefail

CSV_OUT="resultados_t1_rtt_nuevo.csv"

# Tres repeticiones independientes de 200 pings
REPETICIONES=3
PING_COUNT=200
PING_INTERVAL=0.05
DESTINO="198.18.3.10"

# Crear CSV desde cero
echo "Escenario,RTT_Config_ms,Jitter_Config_ms,Repeticion,RTT_Medido_ms" > "$CSV_OUT"

# Función para eliminar configuraciones previas
limpiar() {
    for router in r_bn r_wan; do
        for dev in eth0 eth1; do
            sudo docker exec "$router" tc qdisc del dev "$dev" root \
                2>/dev/null || true
        done
    done
}

# Función para configurar el retardo y jitter en r_wan
configurar_netem() {
    local delay="$1"
    local jitter="$2"

    if [ "$jitter" -eq 0 ]; then
        sudo docker exec r_wan tc qdisc add dev eth0 root \
            netem delay "${delay}ms"

        sudo docker exec r_wan tc qdisc add dev eth1 root \
            netem delay "${delay}ms"
    else
        sudo docker exec r_wan tc qdisc add dev eth0 root \
            netem delay "${delay}ms" "${jitter}ms" distribution normal

        sudo docker exec r_wan tc qdisc add dev eth1 root \
            netem delay "${delay}ms" "${jitter}ms" distribution normal
    fi
}

# Función para realizar una repetición
medir_pings() {
    local nombre="$1"
    local rtt_cfg="$2"
    local jit_cfg="$3"
    local repeticion="$4"

    echo "  Repetición ${repeticion}/${REPETICIONES}: ${nombre}"

    sudo docker exec cli ping -n -c "$PING_COUNT" \
        -i "$PING_INTERVAL" "$DESTINO" |
        sed -nE \
        "s/.*time=([0-9.]+).*/${nombre},${rtt_cfg},${jit_cfg},${repeticion},\\1/p" \
        >> "$CSV_OUT"
}

# Función para ejecutar un escenario completo
ejecutar_escenario() {
    local nombre="$1"
    local rtt_cfg="$2"
    local jit_cfg="$3"
    local delay="$4"

    echo ""
    echo "=========================================="
    echo "Escenario: $nombre"
    echo "RTT configurado: ${rtt_cfg} ms"
    echo "Jitter configurado: ${jit_cfg} ms"
    echo "=========================================="

    for rep in $(seq 1 "$REPETICIONES"); do
        limpiar

        if [ "$rtt_cfg" -ne 0 ]; then
            configurar_netem "$delay" "$jit_cfg"
        fi

        medir_pings "$nombre" "$rtt_cfg" "$jit_cfg" "$rep"

        limpiar
        sleep 1
    done
}

# Limpiar configuraciones previas
limpiar

# 1. RTT base
ejecutar_escenario "base_0ms" 0 0 0

# 2. Barrido de RTT sin jitter
for rtt in 10 50 100 200; do
    mitad=$((rtt / 2))
    ejecutar_escenario "rtt_${rtt}ms" "$rtt" 0 "$mitad"
done

# 3. Jitter normal sobre RTT de 50 ms
for jit in 2 10; do
    ejecutar_escenario "rtt50_jit${jit}ms" 50 "$jit" 25
done

# Comprobar cantidad de mediciones por escenario y repetición
echo ""
echo "=========================================="
echo "Verificación de resultados"
echo "=========================================="

for escenario in base_0ms rtt_10ms rtt_50ms rtt_100ms rtt_200ms \
                 rtt50_jit2ms rtt50_jit10ms; do

    for rep in 1 2 3; do
        cantidad=$(awk -F',' -v e="$escenario" -v r="$rep" \
            'NR>1 && $1==e && $4==r {n++} END {print n+0}' "$CSV_OUT")

        echo "$escenario - repetición $rep: $cantidad mediciones"

        if [ "$cantidad" -ne "$PING_COUNT" ]; then
            echo "ADVERTENCIA: se esperaban $PING_COUNT mediciones."
        fi
    done
done

echo ""
echo "Experimento finalizado."
echo "Archivo generado: $CSV_OUT"
echo "Total de mediciones registradas: $(($(wc -l < "$CSV_OUT") - 1))"
