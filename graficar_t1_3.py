
import csv
import os
from collections import defaultdict

import numpy as np
import matplotlib.pyplot as plt


# --------------------------------------------------
# CONFIGURACION
# --------------------------------------------------

ARCHIVO_RESULTADOS = "resultados_t1_loss_nuevo.csv"
ARCHIVO_INTERVALOS = "resultados_t1_loss_intervalos_nuevo.csv"

CARPETA_SALIDA = "graficas_t1_3"

PERDIDAS = [0.1, 1.0, 5.0]
DURACION = 20

T_CRITICO = 4.30265273  # IC 95%, t de Student, 2 grados de libertad

os.makedirs(CARPETA_SALIDA, exist_ok=True)


# --------------------------------------------------
# LECTURA DE RESULTADOS GENERALES
# --------------------------------------------------

resultados = defaultdict(list)

with open(ARCHIVO_RESULTADOS, newline="") as archivo:
    lector = csv.DictReader(archivo)

    for fila in lector:
        perdida = float(fila["P_Config_Pct"])
        medida = float(fila["P_Medido_Pct"])
        resultados[perdida].append(medida)


# --------------------------------------------------
# ESTADISTICAS DE PERDIDA
# --------------------------------------------------

medias = []
limites_inferiores = []
limites_superiores = []

print("\nESTADISTICAS DE PERDIDA")
print("-" * 75)

for p in PERDIDAS:
    valores = np.array(resultados[p], dtype=float)

    if len(valores) != 3:
        raise ValueError(
            f"Se esperaban 3 repeticiones para {p}%; "
            f"se encontraron {len(valores)}."
        )

    media = np.mean(valores)
    desvio = np.std(valores, ddof=1)
    margen = T_CRITICO * desvio / np.sqrt(len(valores))

    medias.append(media)
    limites_inferiores.append(media - margen)
    limites_superiores.append(media + margen)

    print(
        f"{p:4.1f}% | Media: {media:.4f}% | "
        f"Desvio: {desvio:.4f}% | "
        f"IC 95%: [{media - margen:.4f}%, "
        f"{media + margen:.4f}%]"
    )


# --------------------------------------------------
# GRAFICA 1: CALIBRACION DE PERDIDA DE PAQUETES
# --------------------------------------------------

plt.figure(figsize=(8, 5))

plt.errorbar(
    PERDIDAS,
    medias,
    yerr=[
        np.array(medias) - np.array(limites_inferiores),
        np.array(limites_superiores) - np.array(medias)
    ],
    fmt="o-",
    capsize=6,
    linewidth=2,
    markersize=7,
    label="Pérdida medida (media e IC 95%)"
)

plt.plot(
    PERDIDAS,
    PERDIDAS,
    "--",
    label="Valor ideal"
)

plt.xlabel("Pérdida configurada (%)")
plt.ylabel("Pérdida medida (%)")
plt.title("Calibración de pérdida de paquetes")
plt.xticks(PERDIDAS)
plt.grid(True, alpha=0.3)
plt.legend()
plt.tight_layout()

plt.savefig(
    os.path.join(
        CARPETA_SALIDA,
        "t1_3_perdida_configurada_vs_medida.png"
    ),
    dpi=300
)
plt.close()


# --------------------------------------------------
# LECTURA DE PERDIDAS POR INTERVALO
# --------------------------------------------------

intervalos = defaultdict(list)

with open(ARCHIVO_INTERVALOS, newline="") as archivo:
    lector = csv.DictReader(archivo)

    for fila in lector:
        perdida = float(fila["P_Config_Pct"])
        repeticion = int(fila["Repeticion"])
        segundo = int(fila["Intervalo_s"])
        descartes = int(fila["Paquetes_Perdidos"])

        intervalos[(perdida, repeticion)].append(
            (segundo, descartes)
        )


# --------------------------------------------------
# PREPARACION DE SERIES
# Se utilizan los primeros 20 intervalos de cada repeticion.
# --------------------------------------------------

series_activas = {}

for clave, datos in intervalos.items():
    datos.sort(key=lambda x: x[0])

    valores = [descartes for segundo, descartes in datos]
    valores = valores[:DURACION]

    if len(valores) == DURACION:
        series_activas[clave] = np.array(valores, dtype=float)
    else:
        print(
            f"ADVERTENCIA: {clave} tiene {len(valores)} intervalos; "
            f"se esperaban {DURACION}."
        )

for p in PERDIDAS:
    for repeticion in [1, 2, 3]:
        if (p, repeticion) not in series_activas:
            raise ValueError(
                f"Faltan datos para {p}%, repetición {repeticion}."
            )


# --------------------------------------------------
# CALCULO DEL INDICE DE DISPERSION DE FANO
# Fano = varianza / media de perdidas por intervalo
# --------------------------------------------------

fano_por_perdida = defaultdict(list)

print("\nINDICE DE DISPERSION POR REPETICION")
print("-" * 75)

for (p, repeticion), valores in sorted(series_activas.items()):
    media = np.mean(valores)
    varianza = np.var(valores, ddof=1)

    if media > 0:
        fano = varianza / media
        fano_por_perdida[p].append(fano)

        print(
            f"{p:4.1f}% | Repetición {repeticion} | "
            f"Media: {media:.2f} | "
            f"Varianza: {varianza:.2f} | "
            f"Fano: {fano:.4f}"
        )

medias_fano = []
desvios_fano = []

for p in PERDIDAS:
    valores_fano = fano_por_perdida[p]

    if len(valores_fano) != 3:
        raise ValueError(
            f"Se esperaban 3 índices de Fano para {p}%."
        )

    medias_fano.append(np.mean(valores_fano))
    desvios_fano.append(np.std(valores_fano, ddof=1))


# --------------------------------------------------
# GRAFICA 2: DISPERSION TEMPORAL DE PERDIDAS
# Referencia: Fano = 1
# --------------------------------------------------

plt.figure(figsize=(8, 5))

plt.errorbar(
    PERDIDAS,
    medias_fano,
    yerr=desvios_fano,
    fmt="o-",
    capsize=6,
    linewidth=2,
    markersize=7,
    label="Índice de dispersión empírico"
)

plt.axhline(
    1,
    linestyle="--",
    color="red",
    label="Referencia: Fano = 1"
)

plt.xlabel("Pérdida configurada (%)")
plt.ylabel("Índice de dispersión (varianza / media)")
plt.title("Dispersión temporal de las pérdidas")
plt.xticks(PERDIDAS)
plt.grid(True, alpha=0.3)
plt.legend()
plt.tight_layout()

plt.savefig(
    os.path.join(
        CARPETA_SALIDA,
        "t1_3_indice_dispersion.png"
    ),
    dpi=300
)
plt.close()


# --------------------------------------------------
# GRAFICA 3: INDICE DE DISPERSION EMPIRICO VS TEORICO
# Referencia teorica: 1 - p
# --------------------------------------------------

posiciones = np.arange(len(PERDIDAS))

valores_teoricos = [
    1 - p / 100
    for p in PERDIDAS
]

plt.figure(figsize=(8, 5))

plt.bar(
    posiciones,
    medias_fano,
    width=0.55,
    label="Índice de dispersión empírico"
)

plt.errorbar(
    posiciones,
    medias_fano,
    yerr=desvios_fano,
    fmt="none",
    ecolor="black",
    capsize=5
)

plt.plot(
    posiciones,
    valores_teoricos,
    "r--o",
    linewidth=2,
    markersize=6,
    label="Referencia teórica: 1 − p"
)

plt.xticks(
    posiciones,
    [f"{p:g}%" for p in PERDIDAS]
)

plt.xlabel("Pérdida configurada")
plt.ylabel("Índice de dispersión (varianza / media)")
plt.title("Índice de dispersión empírico y teórico")
plt.grid(axis="y", alpha=0.3)
plt.legend()
plt.tight_layout()

plt.savefig(
    os.path.join(
        CARPETA_SALIDA,
        "t1_3_indice_dispersion_teorico.png"
    ),
    dpi=300
)
plt.close()


# --------------------------------------------------
# FINAL
# --------------------------------------------------

print("\nGraficas generadas correctamente:")
print(f"Carpeta: {CARPETA_SALIDA}")

print("\nArchivos:")
print("1. t1_3_perdida_configurada_vs_medida.png")
print("2. t1_3_indice_dispersion.png")
print("3. t1_3_indice_dispersion_teorico.png")
