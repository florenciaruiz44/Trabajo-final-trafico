#!/usr/bin/env bash
set -e

# Punto decimal en bc, awk y jq sin importar el idioma del sistema
export LC_ALL=C

# Uso:  bash test_capacidad_nuevo.sh prueba   -> una sola corrida (valida los cambios)
#       bash test_capacidad_nuevo.sh          -> 4 capacidades x 3 algoritmos x 3 repeticiones = 36 corridas
MODO="${1:-completo}"
if [ "$MODO" = "prueba" ]; then
    CAPACIDADES=(50)
    ALGORITMOS=("reno")
    REPS=1
    CARPETA_OUT="./resultados_t1_nuevo_prueba_json"
    CSV_OUT="resultados_t1_nuevo_prueba.csv"
else
    CAPACIDADES=(10 25 50 100)
    ALGORITMOS=("reno" "cubic" "bbr")
    REPS=3          # el enunciado pide al menos 3 repeticiones por punto
    CARPETA_OUT="./resultados_t1_nuevo_json"
    CSV_OUT="resultados_t1_nuevo.csv"
fi
mkdir -p "$CARPETA_OUT"

# El encabezado conserva las columnas originales y agrega Rep al final
echo "Capacidad_Mbps,Algoritmo,Goodput_Mbps,Teorico_Mbps,Retransmisiones,Rep" > "$CSV_OUT"

echo "==> Limpiando reglas previas..."
sudo docker exec -i r_bn tc qdisc del dev eth0 root 2>/dev/null || true
sudo docker exec -i r_bn tc qdisc del dev eth1 root 2>/dev/null || true

# Borra las reglas de r_bn: se usa después de cada corrida y al terminar (aunque falle algo)
limpiar_tc() {
    sudo docker exec -i r_bn tc qdisc del dev eth0 root 2>/dev/null || true
    sudo docker exec -i r_bn tc qdisc del dev eth1 root 2>/dev/null || true
}
trap limpiar_tc EXIT

# Todas las combinaciones (capacidad, algoritmo, repetición), mezcladas en orden aleatorio
# para que un efecto del tiempo no se confunda con un efecto de C o del algoritmo
COMBOS=()
for rep in $(seq 1 "$REPS"); do
    for c in "${CAPACIDADES[@]}"; do
        for alg in "${ALGORITMOS[@]}"; do
            COMBOS+=("$c $alg $rep")
        done
    done
done
mapfile -t ORDEN < <(printf '%s\n' "${COMBOS[@]}" | shuf)
TOTAL=${#ORDEN[@]}
printf '%s\n' "${ORDEN[@]}" > "${CARPETA_OUT}/orden.txt"   # guarda el orden usado

n=0
for combo in "${ORDEN[@]}"; do
    n=$(( n + 1 ))
    read -r c alg rep <<< "$combo"
    teorico=$(echo "scale=2; $c * 0.9564" | bc)
    echo "================================================="
    echo "==> [$n/$TOTAL] Cuello de Botella: ${c} Mbps | ${alg^^} | rep ${rep}"
    
    # Aplicamos burst 64kb y limit 1m (buffer holgado) en ambas interfaces
    sudo docker exec -i r_bn tc qdisc add dev eth0 root tbf rate ${c}mbit burst 64kb limit 1m
    sudo docker exec -i r_bn tc qdisc add dev eth1 root tbf rate ${c}mbit burst 64kb limit 1m

    PREFIJO="cap${c}m_${alg}_rep${rep}"
    echo " -> Midiendo TCP ${alg^^} (15s + 3s de arranque descartado, muestreo 0.5s)..."

    # Olvida lo aprendido en la conexión anterior (ssthresh, etc.)
    sudo docker exec srv ip tcp_metrics flush all 2>/dev/null || true
    sudo docker exec cli ip tcp_metrics flush all 2>/dev/null || true

    # Guardar estado de la cola ANTES de la prueba
    # (con -R los datos salen de r_bn por eth0)
    sudo docker exec -i r_bn tc -s -d qdisc show dev eth0 > "${CARPETA_OUT}/${PREFIJO}_tc.txt"

    # Ejecutar iperf3 y guardar todo el registro JSON
    # -R: datos de srv a cli, -O 3: descarta los 3 s de arranque de TCP
    sudo docker exec -i cli iperf3 -c 198.18.3.10 -R -C "$alg" -t 15 -O 3 -i 0.5 -J > "${CARPETA_OUT}/${PREFIJO}_iperf.json"

    # Guardar estado de la cola DESPUES de la prueba (para ver descartes)
    sudo docker exec -i r_bn tc -s -d qdisc show dev eth0 >> "${CARPETA_OUT}/${PREFIJO}_tc.txt"

    # Comprueba que iperf3 usó el algoritmo pedido
    alg_rep=$(jq -r '.end.sender_tcp_congestion' "${CARPETA_OUT}/${PREFIJO}_iperf.json")
    if [ "$alg_rep" != "$alg" ]; then
        echo "ERROR: iperf3 reporta '$alg_rep' y se pidió '$alg'. Corrida inválida."
        exit 1
    fi

    # Extraer datos clave para el CSV
    bps=$(jq '.end.sum_received.bits_per_second' "${CARPETA_OUT}/${PREFIJO}_iperf.json")
    retr=$(jq '.end.sum_sent.retransmits' "${CARPETA_OUT}/${PREFIJO}_iperf.json")
    # 4 decimales (con 2 se truncaba y el error llegaba a 0,1 % a 10 Mbit/s)
    goodput=$(echo "scale=4; $bps / 1000000" | bc)

    echo "${c},${alg},${goodput},${teorico},${retr},${rep}" >> "$CSV_OUT"
    echo "    Goodput: ${goodput} Mbps | Teórico: ${teorico} Mbps | Retr: ${retr}"
    
    sleep 2

    # Limpiar reglas para la siguiente capacidad
    # (ahora se limpia en cada corrida, porque la capacidad cambia de una a otra)
    limpiar_tc
done

echo "================================================="
echo "Pruebas finalizadas. Archivos guardados en la carpeta $CARPETA_OUT"
