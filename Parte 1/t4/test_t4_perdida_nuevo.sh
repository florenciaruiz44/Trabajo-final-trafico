#!/usr/bin/env bash
set -e
export LC_NUMERIC=C

CARPETA_OUT="./resultados_t4_json_nuevo"
mkdir -p "$CARPETA_OUT"
CSV_OUT="resultados_t4_perdida_nuevo.csv"

limpiar_tc() {
    sudo docker exec -i r_bn tc qdisc del dev eth0 root 2>/dev/null || true
    sudo docker exec -i r_bn tc qdisc del dev eth1 root 2>/dev/null || true
    sudo docker exec -i r_wan tc qdisc del dev eth0 root 2>/dev/null || true
    sudo docker exec -i r_wan tc qdisc del dev eth1 root 2>/dev/null || true
}

# Guardar los valores originales de los buffers en Ubuntu
Rmem_original=$(sysctl -n net.core.rmem_max)
Wmem_original=$(sysctl -n net.core.wmem_max)

# Restaurar buffers y limpiar reglas al finalizar
restaurar_buffers() {
    sudo sysctl -w net.core.rmem_max="$Rmem_original" >/dev/null
    sudo sysctl -w net.core.wmem_max="$Wmem_original" >/dev/null
    echo "==> Buffers TCP originales restaurados."
}

finalizar() {
    limpiar_tc
    restaurar_buffers
}

trap finalizar EXIT

echo "==> Configurando buffers TCP en Ubuntu (4 MiB)"
sudo sysctl -w net.core.rmem_max=4194304
sudo sysctl -w net.core.wmem_max=4194304

# Habilitar BBR
sudo modprobe tcp_bbr 2>/dev/null || true

# Detectar interfaces de r_wan
IFACE_SRV=$(sudo docker exec -i r_wan ip route get 198.18.3.10 | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}')

if [ "$IFACE_SRV" = "eth0" ]; then
    IFACE_CLI="eth1"
else
    IFACE_CLI="eth0"
fi

echo "==> Ruta de datos (cli -> srv) en r_wan: $IFACE_SRV | Ruta de ACKs: $IFACE_CLI"

# Limpiar reglas anteriores
limpiar_tc

# Parámetros experimentales
C_MBPS=100
PERDIDAS=(0.01 0.1 0.5 1 2 5)
ALGORITMOS=("reno" "cubic" "bbr")
REPS=3

echo "C_Mbps,RTT_Config_ms,BDP_kB,Perdida_pct,Algoritmo,Repeticion,Goodput_Mbps,SRTT_Medido_ms,Retransmisiones,Drops_Netem" > "$CSV_OUT"

total_corridas=$((2 * ${#PERDIDAS[@]} * ${#ALGORITMOS[@]} * REPS))
actual=0

for esc in "20 250" "100 1250"; do
    set -- $esc
    rtt=$1
    bdp_kb=$2
    half=$(echo "scale=1; $rtt / 2" | bc)

    for p in "${PERDIDAS[@]}"; do
        limpiar_tc

        # Configurar cuello de botella
        sudo docker exec -i r_bn tc qdisc add dev eth0 root tbf rate ${C_MBPS}mbit burst 15kb limit ${bdp_kb}kb
        sudo docker exec -i r_bn tc qdisc add dev eth1 root tbf rate ${C_MBPS}mbit burst 15kb limit ${bdp_kb}kb

        # Configurar RTT y pérdida
        sudo docker exec -i r_wan tc qdisc add dev "$IFACE_CLI" root netem delay ${half}ms
        sudo docker exec -i r_wan tc qdisc add dev "$IFACE_SRV" root netem delay ${half}ms loss ${p}%

        for alg in "${ALGORITMOS[@]}"; do
            for rep in $(seq 1 $REPS); do
                actual=$((actual + 1))

                JSON_FILE="${CARPETA_OUT}/t4_rtt${rtt}_p${p}_${alg}_r${rep}.json"

                drops_antes=$(sudo docker exec -i r_wan tc -s qdisc show dev "$IFACE_SRV" | awk '/dropped/ {for(i=1;i<=NF;i++) if($i=="dropped") {gsub(/,/, "", $(i+1)); print $(i+1); exit}}')
                drops_antes=${drops_antes:-0}

                sudo docker exec -i cli iperf3 -c 198.18.3.10 -C "$alg" -t 10 -i 1 -J > "$JSON_FILE"

                drops_despues=$(sudo docker exec -i r_wan tc -s qdisc show dev "$IFACE_SRV" | awk '/dropped/ {for(i=1;i<=NF;i++) if($i=="dropped") {gsub(/,/, "", $(i+1)); print $(i+1); exit}}')
                drops_despues=${drops_despues:-0}
                drops_delta=$((drops_despues - drops_antes))

                bps=$(jq '.end.sum_received.bits_per_second // 0' "$JSON_FILE")
                retr=$(jq '.end.sum_sent.retransmits // 0' "$JSON_FILE")
                srtt_us=$(jq '.end.streams[0].sender.mean_rtt // 0' "$JSON_FILE")

                goodput=$(echo "scale=3; $bps / 1000000" | bc)
                srtt_ms=$(echo "scale=3; $srtt_us / 1000" | bc)

                echo "${C_MBPS},${rtt},${bdp_kb},${p},${alg},${rep},${goodput},${srtt_ms},${retr},${drops_delta}" >> "$CSV_OUT"

                printf "[%3d/%3d] RTT=%3sms | p=%4s%% | %-5s | rep %d -> Goodput=%6.3f Mbps | SRTT=%7.3f ms | Retr=%4s | Drops=%s\n" \
                    "$actual" "$total_corridas" "$rtt" "$p" "${alg^^}" "$rep" "$goodput" "$srtt_ms" "$retr" "$drops_delta"
            done
        done
    done
done

echo "T4 finalizada. Archivo generado: $CSV_OUT"
