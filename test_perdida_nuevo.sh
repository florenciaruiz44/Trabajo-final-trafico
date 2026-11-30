
#!/usr/bin/env bash
set -Eeuo pipefail

# ==========================================
# T1.3 - CALIBRACION DE PERDIDA
# 3 niveles x 3 repeticiones
# Solo afecta UDP destino puerto 5201
# ==========================================

CARPETA_OUT="./resultados_t1_loss_nuevo"
CSV_RESUMEN="resultados_t1_loss_nuevo.csv"
CSV_INTERVALOS="resultados_t1_loss_intervalos_nuevo.csv"

PERDIDAS=("0.1" "1" "5")
REPETICIONES=3
DURACION=20
INTERVALOS=22
INTENTOS_MAX=3

mkdir -p "$CARPETA_OUT"

if ! command -v jq >/dev/null 2>&1; then
    echo "ERROR: falta jq. Instalar con sudo apt install jq"
    exit 1
fi

# Crear CSV solamente si no existen
if [[ ! -f "$CSV_RESUMEN" ]]; then
    echo "P_Config_Pct,Repeticion,Paquetes_Enviados,Paquetes_Perdidos,P_Medido_Pct" > "$CSV_RESUMEN"
fi

if [[ ! -f "$CSV_INTERVALOS" ]]; then
    echo "P_Config_Pct,Repeticion,Intervalo_s,Paquetes_Perdidos,Descartes_Acumulados" > "$CSV_INTERVALOS"
fi

limpiar_qdisc() {
    sudo docker exec r_wan tc qdisc del dev eth1 root 2>/dev/null || true
}

trap limpiar_qdisc EXIT

# Obtener descartes del qdisc netem
obtener_descartes() {
    local salida
    salida=$(sudo docker exec r_wan tc -s qdisc show dev eth1 2>/dev/null || true)

    printf '%s\n' "$salida" |
        sed -nE 's/.*dropped ([0-9]+).*/\1/p' |
        head -n 1 |
        grep -E '^[0-9]+$' || echo 0
}

# Verificar si una repeticion ya tiene resultado valido
corrida_completa() {
    awk -F',' -v p="$1" -v r="$2" '
        NR>1 && $1==p && $2==r { encontrado=1 }
        END { exit !encontrado }
    ' "$CSV_RESUMEN"
}

echo "================================================="
echo " T1.3 - CALIBRACION DE PERDIDA"
echo "================================================="

# Comprobar servidor iperf3
if ! sudo docker exec srv pgrep -x iperf3 >/dev/null 2>&1; then
    echo "Iniciando servidor iperf3..."
    sudo docker exec -d srv iperf3 -s
    sleep 2
fi

limpiar_qdisc

for p in "${PERDIDAS[@]}"; do

    for rep in $(seq 1 "$REPETICIONES"); do

        if corrida_completa "$p" "$rep"; then
            echo
            echo "Ya existe resultado para ${p}% repeticion ${rep}. Se conserva."
            continue
        fi

        echo
        echo "================================================="
        echo "Perdida: ${p}% | Repeticion: ${rep}/${REPETICIONES}"
        echo "================================================="

        exito=0

        for intento in $(seq 1 "$INTENTOS_MAX"); do

            echo "Intento ${intento}/${INTENTOS_MAX}"

            limpiar_qdisc

            # Crear qdisc de prioridad
            sudo docker exec r_wan tc qdisc add dev eth1 root handle 1: prio

            # Aplicar netem solamente a la clase 1:3
            sudo docker exec r_wan tc qdisc add dev eth1 parent 1:3 handle 30: netem loss "${p}%"

            # Filtrar exclusivamente UDP destino puerto 5201
            sudo docker exec r_wan tc filter add dev eth1 protocol ip parent 1: prio 1 u32 \
                match ip protocol 17 0xff \
                match ip dport 5201 0xffff \
                flowid 1:3

            anterior=$(obtener_descartes)

            ARCHIVO_JSON="${CARPETA_OUT}/loss_${p}_rep${rep}_iperf.json"
            ARCHIVO_ERR="${CARPETA_OUT}/loss_${p}_rep${rep}_error.txt"
            TEMP_INTERVALOS="${CARPETA_OUT}/intervalos_temporales.csv"

            : > "$TEMP_INTERVALOS"

            echo "Enviando UDP a 10 Mbps durante ${DURACION} segundos..."

            sudo docker exec cli iperf3 \
                -c 198.18.3.10 \
                -u -b 10M -t "$DURACION" -J \
                > "$ARCHIVO_JSON" 2> "$ARCHIVO_ERR" &

            PID_IPERF=$!

            echo "Registrando descartes por intervalo..."

            for intervalo in $(seq 1 "$INTERVALOS"); do
                sleep 1

                actual=$(obtener_descartes)
                perdidos_intervalo=$((actual - anterior))

                if (( perdidos_intervalo < 0 )); then
                    perdidos_intervalo=0
                fi

                echo "${p},${rep},${intervalo},${perdidos_intervalo},${actual}" \
                    >> "$TEMP_INTERVALOS"

                anterior=$actual
            done

            # Comprobar que iperf3 termino correctamente
            if wait "$PID_IPERF" &&
               jq -e '.start.connected | length > 0' "$ARCHIVO_JSON" >/dev/null 2>&1 &&
               jq -e '.end.sum.packets != null' "$ARCHIVO_JSON" >/dev/null 2>&1; then

                enviados=$(jq -er '.end.sum.packets' "$ARCHIVO_JSON")
                perdidos=$(jq -er '.end.sum.lost_packets' "$ARCHIVO_JSON")
                p_medido=$(jq -er '.end.sum.lost_percent' "$ARCHIVO_JSON")

                # Guardar solamente los intervalos de una corrida valida
                cat "$TEMP_INTERVALOS" >> "$CSV_INTERVALOS"

                echo "${p},${rep},${enviados},${perdidos},${p_medido}" \
                    >> "$CSV_RESUMEN"

                echo
                echo "CORRIDA EXITOSA"
                echo "  Enviados: ${enviados}"
                echo "  Perdidos: ${perdidos}"
                echo "  Perdida medida: ${p_medido}%"
                echo "  Descartes en netem: ${anterior}"

                exito=1
                rm -f "$TEMP_INTERVALOS"
                break

            else
                echo "ERROR: iperf3 no pudo completar la prueba."

                if [[ -s "$ARCHIVO_ERR" ]]; then
                    cat "$ARCHIVO_ERR"
                fi

                echo "Se descartara este intento y se reintentara."

                rm -f "$TEMP_INTERVALOS"
                limpiar_qdisc
                sleep 2
            fi

        done

        if (( exito == 0 )); then
            echo "ERROR: no se pudo completar ${p}% repeticion ${rep}."
            echo "Se conservan todos los resultados anteriores."
            exit 1
        fi

        limpiar_qdisc
        sleep 2

    done
done

echo
echo "================================================="
echo " EXPERIMENTO FINALIZADO"
echo "================================================="
echo "Resultados generales: $CSV_RESUMEN"
echo "Resultados por intervalo: $CSV_INTERVALOS"
echo "Archivos JSON: $CARPETA_OUT/"
