#!/bin/bash
# Configura alineación de interfaces (eth0/eth1), rutas estáticas, desactiva offloads (GRO/GSO/TSO)
# y elimina ruta default. Detecta automáticamente Parte 1 (cli, srv) o Parte 2 (gen, lb, api1..api4).
set -euo pipefail

is_running() {
  [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null || echo false)" = "true" ]
}

# Alinea eth0/eth1 en routers ANTES de cargar rutas estáticas (bajar una interfaz borra sus rutas)
alinear_interfaces() {
  local cont="$1"
  local ip_eth0="$2"
  local actual

  actual=$(docker exec "$cont" ip -o -4 addr show | awk -v ip="$ip_eth0" '$4 ~ "^"ip"/" {sub(/@.*/, "", $2); print $2}')
  if [ "$actual" = "eth1" ]; then
    echo " -> Intercambiando eth0 <-> eth1 en $cont para que $ip_eth0 quede en eth0..."
    docker exec "$cont" ip link set eth0 down
    docker exec "$cont" ip link set eth1 down
    docker exec "$cont" ip link set eth0 name eth_tmp
    docker exec "$cont" ip link set eth1 name eth0
    docker exec "$cont" ip link set eth_tmp name eth1
    docker exec "$cont" ip link set eth0 up
    docker exec "$cont" ip link set eth1 up
  fi
}

ACTIVE_NODES=()

echo "==> Verificando routers (r_wan, r_bn) y alineando interfaces..."
for r in r_wan r_bn; do
  if ! is_running "$r"; then
    echo "ERROR: El router '$r' no está corriendo." >&2
    exit 1
  fi
  ACTIVE_NODES+=("$r")
done

alinear_interfaces r_wan 198.18.1.1   # eth0 -> net_acc | eth1 -> net_core
alinear_interfaces r_bn  198.18.2.2   # eth0 -> net_core | eth1 -> net_srv

echo "==> Configurando rutas estáticas en routers..."
docker exec r_wan ip route replace 198.18.3.0/24 via 198.18.2.2
docker exec r_bn  ip route replace 198.18.1.0/24 via 198.18.2.1

# Nodos en net_acc (198.18.1.x -> via r_wan 198.18.1.1)
for n in cli gen; do
  if is_running "$n"; then
    docker exec "$n" ip route replace 198.18.2.0/24 via 198.18.1.1
    docker exec "$n" ip route replace 198.18.3.0/24 via 198.18.1.1
    ACTIVE_NODES+=("$n")
  fi
done

# Nodos en net_srv (198.18.3.x -> via r_bn 198.18.3.1)
for n in srv lb api1 api2 api3 api4; do
  if is_running "$n"; then
    docker exec "$n" ip route replace 198.18.2.0/24 via 198.18.3.1
    docker exec "$n" ip route replace 198.18.1.0/24 via 198.18.3.1
    ACTIVE_NODES+=("$n")
  fi
done

echo "==> Nodos activos detectados: ${ACTIVE_NODES[*]}"

echo "==> Desactivando offloads de red (GRO, GSO, TSO) en todas las interfaces..."
for node in "${ACTIVE_NODES[@]}"; do
  ifaces=$(docker exec "$node" sh -c "ip -o link show | awk -F': ' '{print \$2}' | cut -d'@' -f1 | grep -v '^lo\$'")
  for iface in $ifaces; do
    docker exec "$node" ethtool -K "$iface" gro off gso off tso off 2>/dev/null || true
  done
done

echo "==> Quitando ruta por defecto (red aislada sin salida a Internet)..."
for node in "${ACTIVE_NODES[@]}"; do
  docker exec "$node" ip route del default 2>/dev/null || true
done

echo "==> Interfaces alineadas en routers:"
docker exec r_wan ip -br -4 addr
docker exec r_bn  ip -br -4 addr

echo "==> Verificando conectividad extremo a extremo..."
if is_running cli && is_running srv; then
  docker exec cli ping -c 3 198.18.3.10
  docker exec cli traceroute -n 198.18.3.10
elif is_running gen && is_running api1; then
  docker exec gen ping -c 3 198.18.3.11
  docker exec gen traceroute -n 198.18.3.11
fi

echo "==> Setup de red completado con éxito."
