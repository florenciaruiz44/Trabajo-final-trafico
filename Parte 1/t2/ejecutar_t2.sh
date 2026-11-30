#!/usr/bin/env bash
set -Eeuo pipefail
export LC_ALL=C

# ============================================================
# TP DE TRAFICO - T2
# Ejecuta T2.1, T2.2 y T2.3 con 3 repeticiones por punto.
# Genera JSON, CSV originales y CSV con goodput corregido.
#
# Requisitos: Docker Compose ya iniciado, jq, awk, sudo.
# Ejecutar desde la carpeta t2/t2.1:
#   chmod +x ejecutar_t2.sh
#   ./ejecutar_t2.sh
# ============================================================

CARPETA_JSON="resultados_t2_json_ejecucion"
CSV_VENTANA="resultados_t2_ventana_ejecucion.csv"
CSV_ALGORITMOS="resultados_t2_algoritmos_ejecucion.csv"
CSV_BDP="resultados_t2_bdp_ejecucion.csv"
CSV_VENTANA_CORREGIDO="resultados_t2_ventana_ejecucion_corregido.csv"
CSV_ALGORITMOS_CORREGIDO="resultados_t2_algoritmos_corregido.csv"

ALGORITMOS=("reno" "cubic" "bbr")
REPETICIONES=3

error() {
    echo "ERROR: $*" >&2
    exit 1
}

limpiar_tc() {
    for interfaz in eth0 eth1; do
        sudo docker exec r_bn tc qdisc del dev "$interfaz" root 2>/dev/null || true
        sudo docker exec r_wan tc qdisc del dev "$interfaz" root 2>/dev/null || true
    done
}

limpieza_salida() {
    echo
    echo "Limpiando reglas tc..."
    limpiar_tc
}

validar_entorno() {
    command -v jq >/dev/null 2>&1 || error "No está instalado jq."
    command -v awk >/dev/null 2>&1 || error "No está disponible awk."
    sudo -v

    for nodo in cli r_bn r_wan srv; do
        estado=$(sudo docker inspect -f '{{.State.Running}}' "$nodo" 2>/dev/null || true)
        [[ "$estado" == "true" ]] || error "El contenedor $nodo no está iniciado. Inicia primero Docker Compose y la red."
    done

    # Evita sobrescribir los resultados que ya existen.
    for salida in \
        "$CARPETA_JSON" "$CSV_VENTANA" "$CSV_ALGORITMOS" "$CSV_BDP" \
        "$CSV_VENTANA_CORREGIDO" "$CSV_ALGORITMOS_CORREGIDO"; do
        [[ ! -e "$salida" ]] || error "Ya existe '$salida'. No se sobrescribió ningún resultado. Ejecuta el script en una carpeta de trabajo limpia."
    done

    mkdir -p "$CARPETA_JSON"
}

mitad_rtt() {
    awk -v rtt="$1" 'BEGIN { printf "%.1f", rtt / 2 }'
}

leer_metricas() {
    local archivo="$1"

    jq -e '.end.sum_received and .end.sum_sent and .end.streams[0].sender' \
        "$archivo" >/dev/null || error "JSON incompleto o inválido: $archivo"

    BPS=$(jq -r '.end.sum_received.bits_per_second // 0' "$archivo")
    RETR=$(jq -r '.end.sum_sent.retransmits // 0' "$archivo")
    SRTT_US=$(jq -r '.end.streams[0].sender.mean_rtt // 0' "$archivo")
    CWND_BYTES=$(jq -r '
        [.intervals[2:][].streams[0].snd_cwnd // empty]
        | if length > 0 then add / length else 0 end
    ' "$archivo")

    GOODPUT=$(awk -v x="$BPS" 'BEGIN { printf "%.3f", x / 1000000 }')
    SRTT_MS=$(awk -v x="$SRTT_US" 'BEGIN { printf "%.3f", x / 1000 }')
    W_EF_KB=$(awk -v x="$CWND_BYTES" 'BEGIN { printf "%.2f", x / 1024 }')
}

configurar_rtt() {
    local rtt="$1"
    local mitad
    mitad=$(mitad_rtt "$rtt")
    sudo docker exec r_wan tc qdisc replace dev eth0 root netem delay "${mitad}ms"
    sudo docker exec r_wan tc qdisc replace dev eth1 root netem delay "${mitad}ms"
}

borrar_rtt() {
    sudo docker exec r_wan tc qdisc del dev eth0 root 2>/dev/null || true
    sudo docker exec r_wan tc qdisc del dev eth1 root 2>/dev/null || true
}

corregir_goodput() {
    local archivo="$1"
    jq -er '
        select(
            (.end.sum_received.bytes != null) and
            (.end.sum_sent.seconds != null) and
            (.end.sum_sent.seconds > 0)
        )
        |
        (.end.sum_received.bytes * 8 / .end.sum_sent.seconds / 1000000)
    ' "$archivo" || error "No se pudo recalcular el goodput de $archivo"
}

ejecutar_t21() {
    echo
    echo "================================================="
    echo "T2.1 - Barrido de ventana fija y RTT"
    echo "C = 100 Mbps | Cubic | 3 repeticiones"
    echo "================================================="

    echo "Repeticion,C_Mbps,W_Pedida_kB,W_Efectiva_kB,RTT_Config_ms,SRTT_Medido_ms,Goodput_Mbps,Teorico_Ventana_Cfg_Mbps,Teorico_Efectivo_Mbps,Retransmisiones" > "$CSV_VENTANA"

    sudo docker exec r_bn tc qdisc replace dev eth0 root tbf rate 100mbit burst 64kb limit 1m
    sudo docker exec r_bn tc qdisc replace dev eth1 root tbf rate 100mbit burst 64kb limit 1m

    local total=90 actual=0
    for rtt in 10 20 50 100 200; do
        configurar_rtt "$rtt"

        for w in 32 64 128 256 512 1024; do
            for rep in $(seq 1 "$REPETICIONES"); do
                actual=$((actual + 1))
                archivo="${CARPETA_JSON}/t2_1_rtt${rtt}_w${w}_rep${rep}.json"
                echo "[$actual/$total] T2.1 | RTT=${rtt} ms | W=${w} kB | repetición ${rep}"

                sudo docker exec cli iperf3 -c 198.18.3.10 -C cubic -w "${w}K" -t 8 -i 1 -J > "$archivo"
                leer_metricas "$archivo"

                teo_cfg=$(awk -v w="$w" -v r="$rtt" 'BEGIN { printf "%.3f", (w * 1024 * 8) / (r * 1000) }')
                teo_ef=$(awk -v cw="$CWND_BYTES" -v srtt="$SRTT_MS" 'BEGIN { if (srtt > 0) printf "%.3f", (cw * 8) / (srtt * 1000); else print "0.000" }')

                echo "${rep},100,${w},${W_EF_KB},${rtt},${SRTT_MS},${GOODPUT},${teo_cfg},${teo_ef},${RETR}" >> "$CSV_VENTANA"
            done
        done
        borrar_rtt
    done
}

ejecutar_t22() {
    echo
    echo "================================================="
    echo "T2.2 - Comparación de algoritmos con ventana fija"
    echo "================================================="

    echo "Repeticion,Escenario,W_Pedida_kB,W_Efectiva_kB,RTT_Config_ms,SRTT_Medido_ms,Algoritmo,Goodput_Mbps,Retransmisiones" > "$CSV_ALGORITMOS"

    # Se conserva el TBF de 100 Mbps y buffer holgado configurado en T2.1.
    local total=18 actual=0
    for escenario in "64 100" "128 50"; do
        read -r w rtt <<< "$escenario"
        configurar_rtt "$rtt"

        for alg in "${ALGORITMOS[@]}"; do
            for rep in $(seq 1 "$REPETICIONES"); do
                actual=$((actual + 1))
                archivo="${CARPETA_JSON}/t2_2_w${w}_rtt${rtt}_${alg}_rep${rep}.json"
                echo "[$actual/$total] T2.2 | W=${w} kB | RTT=${rtt} ms | ${alg^^} | repetición ${rep}"

                sudo docker exec cli iperf3 -c 198.18.3.10 -C "$alg" -w "${w}K" -t 8 -i 1 -J > "$archivo"
                leer_metricas "$archivo"

                echo "${rep},W${w}_RTT${rtt},${w},${W_EF_KB},${rtt},${SRTT_MS},${alg},${GOODPUT},${RETR}" >> "$CSV_ALGORITMOS"
            done
        done
        borrar_rtt
    done
}

leer_drops() {
    sudo docker exec r_bn tc -s qdisc show dev eth1 |
        awk '/dropped/ {
            for (i=1; i<=NF; i++) {
                if ($i=="dropped") {
                    gsub(/,/, "", $(i+1));
                    print $(i+1);
                    exit
                }
            }
        }'
}

ejecutar_t23() {
    echo
    echo "================================================="
    echo "T2.3 - Ventana libre con buffer igual al BDP"
    echo "================================================="

    echo "Repeticion,Escenario,C_Mbps,RTT_Config_ms,BDP_kB,Algoritmo,Goodput_Mbps,Teorico_Enlace_Mbps,SRTT_Medido_ms,Cola_Extra_ms,Retransmisiones,Drops_TC" > "$CSV_BDP"

    # Elimina las reglas de T2.1/T2.2 antes de configurar el BDP.
    limpiar_tc

    local total=18 actual=0
    for escenario in "50 40 250" "100 50 625"; do
        read -r capacidad rtt bdp <<< "$escenario"
        mitad=$(mitad_rtt "$rtt")
        teorico=$(awk -v c="$capacidad" 'BEGIN { printf "%.2f", c * 0.9564 }')

        configurar_rtt "$rtt"
        sudo docker exec r_bn tc qdisc replace dev eth0 root tbf rate "${capacidad}mbit" burst 15kb limit "${bdp}kb"
        sudo docker exec r_bn tc qdisc replace dev eth1 root tbf rate "${capacidad}mbit" burst 15kb limit "${bdp}kb"

        for alg in "${ALGORITMOS[@]}"; do
            for rep in $(seq 1 "$REPETICIONES"); do
                actual=$((actual + 1))
                archivo="${CARPETA_JSON}/t2_3_c${capacidad}_rtt${rtt}_${alg}_rep${rep}.json"
                echo "[$actual/$total] T2.3 | C=${capacidad} Mbps | RTT=${rtt} ms | BDP=${bdp} kB | ${alg^^} | repetición ${rep}"

                drops_antes=$(leer_drops)
                drops_antes=${drops_antes:-0}

                sudo docker exec cli iperf3 -c 198.18.3.10 -C "$alg" -t 15 -i 1 -J > "$archivo"

                drops_despues=$(leer_drops)
                drops_despues=${drops_despues:-0}
                drops_delta=$((drops_despues - drops_antes))

                leer_metricas "$archivo"
                cola_ms=$(awk -v srtt="$SRTT_MS" -v rtt="$rtt" 'BEGIN { printf "%.3f", srtt - rtt }')

                echo "${rep},C${capacidad}_RTT${rtt},${capacidad},${rtt},${bdp},${alg},${GOODPUT},${teorico},${SRTT_MS},${cola_ms},${RETR},${drops_delta}" >> "$CSV_BDP"
            done
        done

        limpiar_tc
    done
}

generar_csv_corregidos() {
    echo
    echo "================================================="
    echo "Recalculando goodput de T2.1 y T2.2"
    echo "================================================="

    {
        IFS= read -r encabezado
        echo "Repeticion,C_Mbps,W_Pedida_kB,W_Efectiva_kB,RTT_Config_ms,SRTT_Medido_ms,Goodput_Original_Mbps,Teorico_Ventana_Cfg_Mbps,Teorico_Efectivo_Mbps,Retransmisiones,Goodput_Mbps"
        while IFS=',' read -r rep c w we rtt srtt goodput teo_cfg teo_ef retrans; do
            [[ -n "${rep:-}" ]] || continue
            archivo="${CARPETA_JSON}/t2_1_rtt${rtt}_w${w}_rep${rep}.json"
            nuevo_goodput=$(corregir_goodput "$archivo")
            echo "${rep},${c},${w},${we},${rtt},${srtt},${goodput},${teo_cfg},${teo_ef},${retrans},${nuevo_goodput}"
        done
    } < "$CSV_VENTANA" > "$CSV_VENTANA_CORREGIDO"

    {
        IFS= read -r encabezado
        echo "Repeticion,Escenario,W_Pedida_kB,W_Efectiva_kB,RTT_Config_ms,SRTT_Medido_ms,Algoritmo,Goodput_Original_Mbps,Retransmisiones,Goodput_Mbps"
        while IFS=',' read -r rep escenario w we rtt srtt algoritmo goodput retrans; do
            [[ -n "${rep:-}" ]] || continue
            escenario_minuscula=$(printf '%s' "$escenario" | tr '[:upper:]' '[:lower:]')
            archivo="${CARPETA_JSON}/t2_2_${escenario_minuscula}_${algoritmo}_rep${rep}.json"
            nuevo_goodput=$(corregir_goodput "$archivo")
            echo "${rep},${escenario},${w},${we},${rtt},${srtt},${algoritmo},${goodput},${retrans},${nuevo_goodput}"
        done
    } < "$CSV_ALGORITMOS" > "$CSV_ALGORITMOS_CORREGIDO"
}

main() {
    echo "TP DE TRAFICO - EJECUCION COMPLETA DE T2"
    echo "Se realizarán 126 mediciones: 90 de T2.1, 18 de T2.2 y 18 de T2.3."
    validar_entorno
    trap limpieza_salida EXIT
    limpiar_tc

    ejecutar_t21
    ejecutar_t22
    ejecutar_t23
    generar_csv_corregidos

    echo
    echo "================================================="
    echo "T2 FINALIZADA"
    echo "================================================="
    echo "JSON: $CARPETA_JSON/"
    echo "CSV originales:"
    echo "  - $CSV_VENTANA"
    echo "  - $CSV_ALGORITMOS"
    echo "  - $CSV_BDP"
    echo "CSV corregidos:"
    echo "  - $CSV_VENTANA_CORREGIDO"
    echo "  - $CSV_ALGORITMOS_CORREGIDO"
    echo
    echo "Cantidad de JSON generados:"
    find "$CARPETA_JSON" -maxdepth 1 -type f -name '*.json' | wc -l
}

main "$@"
