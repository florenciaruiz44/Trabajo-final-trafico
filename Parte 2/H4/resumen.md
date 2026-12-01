# Resultados — H4: Tándem CPU (FIFO) → Enlace (TBF 25 Mbit/s)

Directorio analizado: `/home/unrc/labFinal_trafico/results/h4`

## 1. Comparación por etapas frente a la Red de Jackson

| $\rho_{\text{cpu}}$ nom. | $\rho_{\text{red}}$ nom. | $\rho_{\text{cpu}}$ real | $\rho_{\text{red}}$ real | CPU med. / Jackson (ms) | Red med. / Jackson (ms) | Total medido (ms) | IC 95% (ms) | Total Jackson (ms) | Diferencia (%) | Corr($T_{\text{cpu}}, T_{\text{red}}$) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.50 | 0.50 | 0.540 | 0.490 | 21.48 / 23.78 | 11.22 / 19.41 | **32.70** | 2.66 | 43.20 | -24.3% | -0.001 |
| 0.50 | 0.70 | 0.568 | 0.715 | 24.72 / 25.96 | 40.05 / 49.55 | **64.77** | 9.16 | 75.52 | -14.2% | +0.057 |
| 0.50 | 0.85 | 0.542 | 0.828 | 22.23 / 24.09 | 85.41 / 97.98 | **107.63** | 4.78 | 122.06 | -11.8% | +0.006 |
| 0.70 | 0.50 | 0.771 | 0.499 | 43.54 / 48.36 | 6.79 / 14.30 | **50.33** | 22.06 | 62.67 | -19.7% | -0.016 |
| 0.70 | 0.70 | 0.822 | 0.709 | 943.24 / 74.58 | 73.87 / 34.58 | **1017.11** | 12068.25 | 109.16 | +831.7% | +0.220 |
| 0.70 | 0.85 | 0.766 | 0.835 | 41.74 / 47.06 | 72.11 / 72.86 | **113.85** | 175.81 | 119.92 | -5.1% | +0.163 |

## 2. Verificación de los supuestos de Jackson (Burke e independencia)

- **Pérdidas en `r_bn` (`tbf`):** 0 paquetes descartados en toda la serie (cola pura sin pérdidas).
- **Independencia entre etapas (Teorema de Burke):** la correlación lineal entre el tiempo en CPU ($T_{\text{cpu}}$) y el tiempo en red ($T_{\text{red}}$) de cada pedido es $|r| \le 0.398$ (prácticamente nula): sufrir demora en el servidor web no aumenta la demora en el enlace.
- **Lectura física de las diferencias:**
  1. *Etapa 1 (CPU):* el costo fijo $s_0$ por pedido suma una componente determinista ($c^2_{S_1} < 1$), lo que reduce ligeramente la espera respecto a una M/M/1 pura y suaviza el proceso de salida hacia `r_bn`.
  2. *Etapa 2 (Enlace):* el modelo M/M/1 trata cada respuesta como un cliente indivisible, mientras que en la red real cada respuesta de $R$ bytes viaja segmentada en tramas Ethernet de 1514 B reguladas por TCP.
