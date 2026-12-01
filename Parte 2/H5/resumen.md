# Resultados — H5: Balanceo de carga con HAProxy ($K = 4$ servidores FIFO)

Directorio analizado: `/home/unrc/labFinal_trafico/results/h5`

## 1. Comparación de políticas frente a M/M/4 (Erlang C) y M/M/1 independiente

| $\rho$ nom. | Política | $\rho_{\text{ped}}$ | $\rho_{\text{cgroup}}$ | Índice Jain CPU | M/M/4 teór. (ms) | Sim. traza (ms) | Medido (ms) | IC 95% (ms) | M/M/1 teór. (ms) | p95 (ms) | p99 (ms) |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.50 | `central` | 0.499 | 0.577 | 1.0000 | 10.79 | 10.83 | **14.12** | 0.38 | 19.83 | 35.92 | 53.80 |
| 0.50 | `leastconn` | 0.508 | 0.587 | 0.9999 | 11.15 | 11.21 | **15.27** | 0.30 | 20.74 | 40.00 | 57.84 |
| 0.50 | `random2` | 0.502 | 0.574 | 0.9905 | 10.88 | 13.15 | **18.36** | 0.42 | 20.09 | 48.84 | 72.31 |
| 0.50 | `roundrobin` | 0.499 | 0.573 | 0.9997 | 10.92 | 14.04 | **17.96** | 0.56 | 20.05 | 48.32 | 73.88 |
| 0.50 | `random` | 0.507 | 0.578 | 0.9777 | 10.96 | 19.09 | **27.67** | 1.33 | 20.37 | 79.88 | 120.92 |
| 0.70 | `central` | 0.699 | 0.807 | 1.0000 | 13.56 | 12.96 | **21.75** | 1.90 | 33.27 | 55.99 | 83.20 |
| 0.70 | `leastconn` | 0.702 | 0.801 | 1.0000 | 13.69 | 13.72 | **21.83** | 1.00 | 33.72 | 56.55 | 79.78 |
| 0.70 | `random2` | 0.707 | 0.810 | 0.9970 | 13.85 | 18.02 | **30.00** | 1.80 | 34.38 | 77.41 | 108.25 |
| 0.70 | `roundrobin` | 0.701 | 0.799 | 0.9998 | 13.72 | 20.48 | **33.26** | 2.20 | 33.78 | 93.58 | 155.73 |
| 0.70 | `random` | 0.712 | 0.796 | 0.9753 | 14.00 | 28.42 | **76.70** | 7.15 | 35.03 | 239.07 | 331.60 |
| 0.80 | `central` | 0.806 | 0.920 | 1.0000 | 17.99 | 14.97 | **57.64** | 12.04 | 52.06 | 169.61 | 205.80 |
| 0.80 | `leastconn` | 0.791 | 0.898 | 1.0000 | 16.85 | 16.01 | **32.51** | 2.57 | 47.57 | 85.65 | 122.61 |
| 0.80 | `random2` | 0.809 | 0.906 | 0.9988 | 18.20 | 21.93 | **50.74** | 4.80 | 52.94 | 126.10 | 176.07 |
| 0.80 | `roundrobin` | 0.806 | 0.906 | 0.9999 | 17.99 | 25.46 | **70.37** | 8.36 | 52.07 | 199.42 | 295.51 |
| 0.80 | `random` | 0.800 | 0.861 | 0.9774 | 17.51 | 33.76 | **765.61** | 114.62 | 50.16 | 2723.76 | 2956.59 |

## 2. Verificación del ordenamiento teórico y significancia estadística

- **$\rho = 0.50$:** orden observado: central (14.12 ms) < leastconn (15.27 ms) < roundrobin (17.96 ms) < random2 (18.36 ms) < random (27.67 ms) (Kruskal-Wallis $H = 166.42$, $p = 0.0000$).
- **$\rho = 0.70$:** orden observado: central (21.75 ms) < leastconn (21.83 ms) < random2 (30.00 ms) < roundrobin (33.26 ms) < random (76.70 ms) (Kruskal-Wallis $H = 152.39$, $p = 0.0000$).
- **$\rho = 0.80$:** orden observado: leastconn (32.51 ms) < random2 (50.74 ms) < central (57.64 ms) < roundrobin (70.37 ms) < random (765.61 ms) (Kruskal-Wallis $H = 135.53$, $p = 0.0000$).

## 3. Lectura física de las políticas de balanceo

- **Cola central (`central`, `maxconn 1`) vs. colas independientes:** Al limitar cada servidor a 1 pedido activo en HAProxy, ningún servidor queda ocioso mientras haya pedidos esperando en otro backend, aproximando la cota inferior **M/M/4 (Erlang C)**.
- **`leastconn` y `random(2)` (*Power of Two Choices*):** Aprovechan el estado instantáneo de ocupación de los servidores para evitar enviar pedidos a backends congestionados, reduciendo drásticamente la cola respecto de `random` (especial impacto en `p95` y `p99`).
- **`roundrobin` vs. `random`:** `roundrobin` regulariza el proceso de llegadas a cada servidor (aproximando arribos Erlang-$E_4$ de menor varianza que Poisson), ubicándose por debajo de `random`, que reparte sin memoria y equivale a $K = 4$ colas M/M/1 independientes.
