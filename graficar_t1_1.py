import csv
import os
import statistics
import matplotlib.pyplot as plt

# Configuración
ARCHIVO = "resultados_t1_nuevo.csv"
CARPETA = "graficas_t1_1"
ETA = 0.9564

CAPACIDADES = [10, 25, 50, 100]
ALGORITMOS = ["reno", "cubic", "bbr"]

os.makedirs(CARPETA, exist_ok=True)

# Estructura para almacenar las mediciones
datos = {}

with open(ARCHIVO, newline="") as archivo:
    lector = csv.DictReader(archivo)

    for fila in lector:
        c = int(fila["Capacidad_Mbps"])
        alg = fila["Algoritmo"].lower()

        clave = (c, alg)

        if clave not in datos:
            datos[clave] = {
                "goodput": [],
                "retransmisiones": []
            }

        datos[clave]["goodput"].append(
            float(fila["Goodput_Mbps"])
        )

        datos[clave]["retransmisiones"].append(
            float(fila["Retransmisiones"])
        )

# Calcular promedios
goodput_medio = {}
retransmisiones_medias = {}
sesgo_medio = {}
sesgo_ic = {}

for c in CAPACIDADES:
    for alg in ALGORITMOS:
        mediciones = datos[(c, alg)]["goodput"]
        retrans = datos[(c, alg)]["retransmisiones"]

        teorico = ETA * c

        goodput_medio[(c, alg)] = statistics.mean(mediciones)
        retransmisiones_medias[(c, alg)] = statistics.mean(retrans)

        sesgos = [
            (g - teorico) / teorico * 100
            for g in mediciones
        ]

        sesgo_medio[(c, alg)] = statistics.mean(sesgos)

        # Intervalo de confianza del 95 %, t de Student, n=3
        desviacion = statistics.stdev(sesgos)
        sesgo_ic[(c, alg)] = (
            4.303 * desviacion / (3 ** 0.5)
        )

# Colores y nombres
colores = {
    "reno": "tab:blue",
    "cubic": "tab:orange",
    "bbr": "tab:green"
}

nombres = {
    "reno": "Reno",
    "cubic": "Cubic",
    "bbr": "BBR"
}

# --------------------------------------------------
# GRÁFICA 1: SESGO RELATIVO VS CAPACIDAD
# --------------------------------------------------

fig, ax = plt.subplots(figsize=(9, 5.5))

for alg in ALGORITMOS:
    valores = [sesgo_medio[(c, alg)] for c in CAPACIDADES]
    errores = [sesgo_ic[(c, alg)] for c in CAPACIDADES]

    ax.errorbar(
        CAPACIDADES,
        valores,
        yerr=errores,
        marker="o",
        capsize=4,
        linewidth=1.8,
        label=nombres[alg],
        color=colores[alg]
    )

ax.axhline(0, linestyle="--", linewidth=1, color="gray")
ax.set_xscale("log")
ax.set_xticks(CAPACIDADES)
ax.set_xticklabels(CAPACIDADES)
ax.set_xlabel("Capacidad configurada C [Mbps]")
ax.set_ylabel("Sesgo relativo [%]")
ax.set_title("T1.1 - Sesgo relativo vs capacidad")
ax.grid(True, alpha=0.3)
ax.legend(title="Algoritmo TCP")

plt.tight_layout()
plt.savefig(
    f"{CARPETA}/t1_1_sesgo_relativo.png",
    dpi=300
)
plt.close()

# --------------------------------------------------
# GRÁFICA 2: GOODPUT MEDIO VS CAPACIDAD
# --------------------------------------------------

fig, ax = plt.subplots(figsize=(9, 5.5))

for alg in ALGORITMOS:
    valores = [goodput_medio[(c, alg)] for c in CAPACIDADES]

    ax.plot(
        CAPACIDADES,
        valores,
        marker="o",
        linewidth=1.8,
        label=nombres[alg],
        color=colores[alg]
    )

# Modelo teórico
teoricos = [ETA * c for c in CAPACIDADES]

ax.plot(
    CAPACIDADES,
    teoricos,
    linestyle="--",
    marker="s",
    color="black",
    label="Modelo teórico"
)

ax.set_xscale("log")
ax.set_xticks(CAPACIDADES)
ax.set_xticklabels(CAPACIDADES)
ax.set_xlabel("Capacidad configurada C [Mbps]")
ax.set_ylabel("Goodput medio [Mbps]")
ax.set_title("T1.1 - Goodput medio vs capacidad")
ax.grid(True, alpha=0.3)
ax.legend()

plt.tight_layout()
plt.savefig(
    f"{CARPETA}/t1_1_goodput.png",
    dpi=300
)
plt.close()

# --------------------------------------------------
# GRÁFICA 3: RETRANSMISIONES MEDIAS VS CAPACIDAD
# --------------------------------------------------

fig, ax = plt.subplots(figsize=(9, 5.5))

for alg in ALGORITMOS:
    valores = [
        retransmisiones_medias[(c, alg)]
        for c in CAPACIDADES
    ]

    ax.plot(
        CAPACIDADES,
        valores,
        marker="o",
        linewidth=1.8,
        label=nombres[alg],
        color=colores[alg]
    )

ax.set_xscale("log")
ax.set_xticks(CAPACIDADES)
ax.set_xticklabels(CAPACIDADES)
ax.set_xlabel("Capacidad configurada C [Mbps]")
ax.set_ylabel("Retransmisiones medias")
ax.set_title("T1.1 - Retransmisiones medias vs capacidad")
ax.grid(True, alpha=0.3)
ax.legend(title="Algoritmo TCP")

plt.tight_layout()
plt.savefig(
    f"{CARPETA}/t1_1_retransmisiones.png",
    dpi=300
)
plt.close()

print("Las tres gráficas se generaron correctamente.")
print(f"Ubicación: {CARPETA}/")


