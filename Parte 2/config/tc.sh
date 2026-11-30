#!/bin/bash
# Utilidad para configurar y limpiar disciplinas de cola tc en r_wan y r_bn.
# Resuelve dinámicamente el nombre de interfaz según su IP asignada (sin asumir eth0/eth1).
set -euo pipefail
export LC_ALL=C

get_iface_by_ip() {
  local node="$1"
  local ip="$2"
  docker exec "$node" sh -c "ip -o -4 addr show | awk '\$4 ~ /^${ip}\// {print \$2; exit}'"
}

cmd="${1:-help}"
shift || true

case "$cmd" in
  clear)
    for node in r_wan r_bn; do
      ifaces=$(docker exec "$node" sh -c "ip -o link show | awk -F': ' '{print \$2}' | cut -d'@' -f1 | grep -v '^lo$'")
      for iface in $ifaces; do
        docker exec "$node" tc qdisc del dev "$iface" root 2>/dev/null || true
      done
    done
    ;;

  tbf)
    # Uso: tc.sh tbf <rate_mbit> <limit_bytes> [burst_bytes]
    # Aplica TBF en la salida de r_bn hacia r_wan/cli (interfaz 198.18.2.2)
    rate_mbit="$1"
    limit_bytes="$2"
    burst_bytes="${3:-65536}"
    if_out=$(get_iface_by_ip r_bn 198.18.2.2)
    docker exec r_bn tc qdisc replace dev "$if_out" root tbf \
      rate "${rate_mbit}mbit" burst "$burst_bytes" limit "$limit_bytes"
    ;;

  netem)
    # Uso: tc.sh netem <rtt_ms> <jitter_ms> <loss_pct> [limit_pkts]
    # Aplica RTT/2 y jitter normal en ambos sentidos de r_wan;
    # pérdida aleatoria SOLO en sentido de datos (srv -> cli, salida 198.18.1.1).
    rtt_ms="$1"
    jitter_ms="$2"
    loss_pct="$3"
    limit_pkts="${4:-10000}"

    if_to_cli=$(get_iface_by_ip r_wan 198.18.1.1)
    if_to_bn=$(get_iface_by_ip r_wan 198.18.2.1)

    docker exec r_wan tc qdisc del dev "$if_to_cli" root 2>/dev/null || true
    docker exec r_wan tc qdisc del dev "$if_to_bn" root 2>/dev/null || true

    half_rtt=$(awk "BEGIN {printf \"%.3f\", $rtt_ms / 2.0}")
    has_delay=$(awk "BEGIN {print ($rtt_ms > 0) ? 1 : 0}")
    has_jitter=$(awk "BEGIN {print ($jitter_ms > 0) ? 1 : 0}")
    has_loss=$(awk "BEGIN {print ($loss_pct > 0) ? 1 : 0}")

    # Sentido de datos: r_wan -> cli (if_to_cli)
    args_data="limit ${limit_pkts}"
    if [ "$has_delay" -eq 1 ]; then
      if [ "$has_jitter" -eq 1 ]; then
        args_data="${args_data} delay ${half_rtt}ms ${jitter_ms}ms distribution normal"
      else
        args_data="${args_data} delay ${half_rtt}ms"
      fi
    fi
    if [ "$has_loss" -eq 1 ]; then
      args_data="${args_data} loss ${loss_pct}%"
    fi
    if [ "$has_delay" -eq 1 ] || [ "$has_loss" -eq 1 ]; then
      docker exec r_wan tc qdisc replace dev "$if_to_cli" root netem $args_data
    fi

    # Sentido inverso (ACKs / ping ida): r_wan -> r_bn (if_to_bn), SIN pérdida
    if [ "$has_delay" -eq 1 ]; then
      if [ "$has_jitter" -eq 1 ]; then
        docker exec r_wan tc qdisc replace dev "$if_to_bn" root netem \
          limit "${limit_pkts}" delay "${half_rtt}ms" "${jitter_ms}ms" distribution normal
      else
        docker exec r_wan tc qdisc replace dev "$if_to_bn" root netem \
          limit "${limit_pkts}" delay "${half_rtt}ms"
      fi
    fi
    ;;

  show)
    echo "=== r_wan ==="
    docker exec r_wan tc -s -d qdisc show
    echo "=== r_bn ==="
    docker exec r_bn tc -s -d qdisc show
    ;;

  *)
    echo "Uso: $0 {clear|tbf <rate_mbit> <limit_bytes> [burst_bytes]|netem <rtt_ms> <jitter_ms> <loss_pct> [limit_pkts]|show}"
    exit 1
    ;;
esac
