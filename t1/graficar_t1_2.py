import csv
import math
import os
import statistics
import matplotlib.pyplot as plt

ARCHIVO = "resultados_t1_rtt_nuevo.csv"
CARPETA = "graficas_t1_2"

os.makedirs(CARPETA, exist_ok=True)

# Orden de los escenarios
orden = [
    "base_0ms",
    "rtt_10ms",
    "rtt_50ms",
    "rtt_100ms",
    "rtt_200ms",
    "rtt50_jit2ms",
    "rtt50_jit10ms"
]

# Cargar las mediciones originales
datos = {escenario: [] for escenario in orden}

with open(ARCHIVO, newline="") as archivo:
    lector = csv.DictReader(archivo)

    for fila in lector:
        escenario = fila["Escenario"]
        rtt = float(fila["RTT_Medido_ms"])

        if escenario in datos:
            datos[escenario].append(rtt)

# Estadísticas por escenario
medias = {}
desviaciones = {}

for escenario in orden:
    medias[escenario] = statistics.mean(datos[escenario])
    desviaciones[escenario] = statistics.stdev(datos[escenario])

# ==================================================
# GRAFICA 1: RTT MEDIDO VS RTT CONFIGURADO
# ==================================================

escenarios_sin_jitter = [
    "base_0ms",
    "rtt_10ms",
    "rtt_50ms",
    "rtt_100ms",
    "rtt_200ms"
]

rtt_configurado = [0, 10, 50, 100, 200]

rtt_medido = [
    medias[e] for e in escenarios_sin_jitter
]

desviacion = [
    desviaciones[e] for e in escenarios_sin_jitter
]

plt.figure(figsize=(8, 5))

plt.errorbar(
    rtt_configurado,
    rtt_medido,
    yerr=desviacion,
    fmt="o",
    capsize=5,
    label="RTT medido (media ± desviación estándar)"
)

plt.plot(
    [0, 200],
    [0, 200],
    "--",
    label="Referencia ideal"
)

plt.xlabel("RTT configurado (ms)")
plt.ylabel("RTT medido (ms)")
plt.title("RTT medido vs. RTT configurado")
plt.grid(True)
plt.legend()
plt.tight_layout()
plt.savefig(f"{CARPETA}/t1_2_rtt_configurado_vs_medido.png", dpi=300)
plt.close()

# ==================================================
# GRAFICA 2: DISTRIBUCION DEL RTT CON JITTER
# ==================================================

escenarios_jitter = [
    ("rtt50_jit2ms", "Jitter configurado: 2 ms"),
    ("rtt50_jit10ms", "Jitter configurado: 10 ms")
]

plt.figure(figsize=(9, 5))

for escenario, etiqueta in escenarios_jitter:
    valores = datos[escenario]
    media = statistics.mean(valores)
    desv = statistics.stdev(valores)

    plt.hist(
        valores,
        bins=35,
        density=True,
        alpha=0.45,
        label=etiqueta
    )

    # Curva normal ajustada a la media y desviación observadas
    minimo = min(valores)
    maximo = max(valores)
    paso = (maximo - minimo) / 200

    x = []
    y = []

    for i in range(201):
        valor = minimo + i * paso
        densidad = (
            1 / (desv * math.sqrt(2 * math.pi))
            * math.exp(-0.5 * ((valor - media) / desv) ** 2)
        )
        x.append(valor)
        y.append(densidad)

    plt.plot(x, y, linewidth=2)

plt.xlabel("RTT medido (ms)")
plt.ylabel("Densidad de probabilidad")
plt.title("Distribución del RTT con jitter")
plt.grid(True)
plt.legend()
plt.tight_layout()
plt.savefig(f"{CARPETA}/t1_2_distribucion_jitter.png", dpi=300)
plt.close()

# ==================================================
# GRAFICA 3: CALIBRACION LINEAL
# ==================================================

x = rtt_configurado
y = rtt_medido

n = len(x)

media_x = statistics.mean(x)
media_y = statistics.mean(y)

pendiente = sum(
    (x[i] - media_x) * (y[i] - media_y)
    for i in range(n)
) / sum((valor - media_x) ** 2 for valor in x)

ordenada = media_y - pendiente * media_x

predicciones = [
    pendiente * valor + ordenada for valor in x
]

ss_res = sum(
    (y[i] - predicciones[i]) ** 2
    for i in range(n)
)

ss_tot = sum(
    (valor - media_y) ** 2 for valor in y
)

r2 = 1 - ss_res / ss_tot

recta_x = [0, 200]
recta_y = [
    pendiente * valor + ordenada
    for valor in recta_x
]

plt.figure(figsize=(8, 5))

plt.scatter(
    x,
    y,
    label="Mediciones promedio"
)

plt.plot(
    recta_x,
    recta_y,
    "--",
    label="Ajuste lineal"
)

plt.xlabel("RTT configurado (ms)")
plt.ylabel("RTT medido (ms)")
plt.title("Calibración lineal del RTT")
plt.grid(True)
plt.legend()

plt.text(
    0.05,
    0.90,
    f"RTT medido = {pendiente:.5f} · RTT configurado + {ordenada:.5f}\nR² = {r2:.6f}",
    transform=plt.gca().transAxes,
    verticalalignment="top"
)

plt.tight_layout()
plt.savefig(f"{CARPETA}/t1_2_calibracion_lineal.png", dpi=300)
plt.close()

# ==================================================
# GRAFICA 4: DESVIACION ESTANDAR
# ==================================================

etiquetas = [
    "Base",
    "10 ms",
    "50 ms",
    "100 ms",
    "200 ms",
    "50 ms + J2",
    "50 ms + J10"
]

valores_desviacion = [
    desviaciones[e] for e in orden
]

plt.figure(figsize=(9, 5))

plt.bar(etiquetas, valores_desviacion)

plt.xlabel("Escenario")
plt.ylabel("Desviación estándar del RTT (ms)")
plt.title("Variabilidad del RTT en cada escenario")
plt.grid(axis="y")
plt.xticks(rotation=25)
plt.tight_layout()
plt.savefig(f"{CARPETA}/t1_2_desviacion_estandar.png", dpi=300)
plt.close()

# ==================================================
# RESUMEN
# ==================================================

print("\nEstadísticas por escenario:")
print("-----------------------------------------------")

for escenario in orden:
    print(
        f"{escenario:18s} "
        f"Media: {medias[escenario]:8.4f} ms | "
        f"Desv. estándar: {desviaciones[escenario]:8.4f} ms | "
        f"Muestras: {len(datos[escenario])}"
    )

print("\nCalibración lineal:")
print(f"Pendiente: {pendiente:.6f}")
print(f"Ordenada al origen: {ordenada:.6f}")
print(f"R²: {r2:.6f}")

print(f"\nGráficas guardadas en: {CARPETA}/")

