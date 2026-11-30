
import csv
import json
import glob
import os
import statistics
from collections import defaultdict

import matplotlib.pyplot as plt


# ============================================================
# CONFIGURACION GENERAL
# ============================================================

CSV_T21 = "resultados_t2_ventana_corregido.csv"
CSV_T23 = "resultados_t2_bdp_nuevo.csv"
DIR_JSON = "resultados_t2_json_nuevo"

CARPETA = "graficas_t2"
os.makedirs(CARPETA, exist_ok=True)

VENTANAS = [32, 64, 128, 256, 512, 1024]
RTTS = [10, 20, 50, 100, 200]

ALGORITMOS = ["reno", "cubic", "bbr"]

NOMBRES_ALGORITMOS = {
    "reno": "Reno",
    "cubic": "Cubic",
    "bbr": "BBR"
}

CAPACIDAD_UTIL = 95.64


# ============================================================
# FUNCIONES AUXILIARES
# ============================================================

def leer_csv(nombre):
    with open(nombre, newline="", encoding="utf-8") as archivo:
        return list(csv.DictReader(archivo))


def promedio(valores):
    return statistics.mean(valores)


def desvio(valores):
    if len(valores) > 1:
        return statistics.stdev(valores)
    return 0.0


def guardar(nombre):
    plt.tight_layout()
    ruta = os.path.join(CARPETA, nombre)
    plt.savefig(ruta, dpi=300, bbox_inches="tight")
    plt.close()
    print(f"Generada: {ruta}")


def intervalo_confianza_95(valores):
    """
    IC del 95 % para la media, con distribución t de Student.
    Para tres repeticiones se utiliza t = 4.303.
    """
    if len(valores) < 2:
        return 0.0

    t_critico = 4.303 if len(valores) == 3 else 1.96

    return (
        t_critico
        * desvio(valores)
        / (len(valores) ** 0.5)
    )


# ============================================================
# T2.1 - GRAFICA 1
# VENTANA FIJA: USANDO RTT CONFIGURADO
# ============================================================

datos_t21 = leer_csv(CSV_T21)

grupos_goodput = defaultdict(list)

for fila in datos_t21:
    ventana = float(fila["W_Pedida_kB"])
    rtt = float(fila["RTT_Config_ms"])
    goodput = float(fila["Goodput_Mbps"])

    grupos_goodput[(rtt, ventana)].append(goodput)


plt.figure(figsize=(10, 6))

for rtt in RTTS:
    medias = []
    desvios = []

    for ventana in VENTANAS:
        valores = grupos_goodput[(rtt, ventana)]

        medias.append(promedio(valores))
        desvios.append(desvio(valores))

    plt.errorbar(
        VENTANAS,
        medias,
        yerr=desvios,
        marker="o",
        capsize=4,
        linewidth=1.8,
        label=f"RTT = {rtt} ms"
    )

plt.axhline(
    CAPACIDAD_UTIL,
    linestyle="--",
    color="black",
    linewidth=1.2,
    label="Capacidad útil (95,64 Mbit/s)"
)

plt.xscale("log", base=2)
plt.xticks(VENTANAS, [str(v) for v in VENTANAS])

plt.xlabel("Ventana solicitada [kB]")
plt.ylabel("Goodput [Mbit/s]")
plt.title("Ventana fija: usando RTT configurado")

plt.grid(True, alpha=0.3)
plt.legend()

guardar("t2_1_ventana_fija_rtt_configurado.png")


# ============================================================
# T2.1 - GRAFICA 2
# VENTANA FIJA: USANDO SRTT Y VENTANA EFECTIVA
# ============================================================

grupos_estimados = defaultdict(list)

for rtt in RTTS:
    for ventana in VENTANAS:

        patron = os.path.join(
            DIR_JSON,
            f"t2_1_rtt{rtt}_w{ventana}_rep*.json"
        )

        archivos = sorted(glob.glob(patron))

        if len(archivos) != 3:
            raise ValueError(
                f"Se esperaban 3 JSON para RTT={rtt} ms "
                f"y ventana={ventana} kB, pero se encontraron "
                f"{len(archivos)}."
            )

        for archivo in archivos:

            with open(archivo, encoding="utf-8") as f:
                datos = json.load(f)

            srtt_us = (
                datos["end"]["streams"][0]["sender"]["mean_rtt"]
            )

            muestras_cwnd = [
                intervalo["streams"][0]["snd_cwnd"]
                for intervalo in datos["intervals"][2:]
                if intervalo.get("streams")
                and intervalo["streams"][0].get("snd_cwnd") is not None
            ]

            if not muestras_cwnd or not srtt_us:
                raise ValueError(
                    f"Faltan datos de snd_cwnd o SRTT en {archivo}"
                )

            cwnd_medio_bytes = promedio(muestras_cwnd)

            # Goodput estimado = snd_cwnd medio x 8 / SRTT
            # snd_cwnd en bytes y SRTT en microsegundos.
            goodput_estimado = (
                cwnd_medio_bytes * 8 / srtt_us
            )

            grupos_estimados[(rtt, ventana)].append(
                goodput_estimado
            )


plt.figure(figsize=(12, 6))

ancho = 0.15
posiciones = list(range(len(VENTANAS)))

for i, rtt in enumerate(RTTS):

    medias = []
    desvios = []

    for ventana in VENTANAS:
        valores = grupos_estimados[(rtt, ventana)]

        medias.append(promedio(valores))
        desvios.append(desvio(valores))

    desplazamiento = (
        i - (len(RTTS) - 1) / 2
    ) * ancho

    posiciones_barras = [
        p + desplazamiento for p in posiciones
    ]

    plt.bar(
        posiciones_barras,
        medias,
        width=ancho,
        yerr=desvios,
        capsize=2,
        label=f"RTT = {rtt} ms"
    )

plt.axhline(
    CAPACIDAD_UTIL,
    linestyle="--",
    color="black",
    linewidth=1.2,
    label="Capacidad útil (95,64 Mbit/s)"
)

plt.xticks(posiciones, [str(v) for v in VENTANAS])

plt.xlabel("Ventana solicitada [kB]")
plt.ylabel("Goodput estimado [Mbit/s]")
plt.title("Ventana fija: usando SRTT y ventana efectiva")

plt.grid(axis="y", alpha=0.3)
plt.legend(ncol=2)

guardar("t2_1_ventana_fija_srtt_ventana_efectiva.png")


# ============================================================
# T2.3 - PREPARACION DE DATOS
# ============================================================

datos_t23 = leer_csv(CSV_T23)

grupos_utilizacion = defaultdict(list)
grupos_cola_bdp = defaultdict(list)

informacion_escenarios = {}

for fila in datos_t23:

    escenario = fila["Escenario"]
    algoritmo = fila["Algoritmo"].strip().lower()

    bdp = float(fila["BDP_kB"])
    capacidad = float(fila["C_Mbps"])
    rtt_config = float(fila["RTT_Config_ms"])

    goodput = float(fila["Goodput_Mbps"])
    teorico = float(fila["Teorico_Enlace_Mbps"])
    srtt = float(fila["SRTT_Medido_ms"])

    # Aprovechamiento del enlace
    utilizacion = goodput / teorico * 100

    # Retardo adicional
    retardo_extra = srtt - rtt_config

    # Estimacion de ocupacion:
    # Q_est [kB] = C [Mbit/s] x retardo_extra [ms] / 8
    cola_kb = capacidad * retardo_extra / 8

    # Normalizacion respecto del BDP
    cola_sobre_bdp = cola_kb / bdp

    clave = (escenario, algoritmo)

    grupos_utilizacion[clave].append(utilizacion)
    grupos_cola_bdp[clave].append(cola_sobre_bdp)

    informacion_escenarios[escenario] = {
        "bdp": bdp,
        "rtt": rtt_config,
        "capacidad": capacidad
    }


# Ordenar escenarios por BDP
escenarios = sorted(
    informacion_escenarios,
    key=lambda e: informacion_escenarios[e]["bdp"]
)

etiquetas_escenarios = [
    (
        f"RTT = {informacion_escenarios[e]['rtt']:g} ms\n"
        f"BDP = {informacion_escenarios[e]['bdp']:g} kB"
    )
    for e in escenarios
]


# ============================================================
# T2.3 - GRAFICA 3
# VENTANA LIBRE: UTILIZACION (B = BDP)
# ============================================================

plt.figure(figsize=(9, 6))

posiciones = list(range(len(ALGORITMOS)))
ancho = 0.35

for i, escenario in enumerate(escenarios):

    medias = []
    errores = []

    for algoritmo in ALGORITMOS:
        valores = grupos_utilizacion[(escenario, algoritmo)]

        medias.append(promedio(valores))
        errores.append(intervalo_confianza_95(valores))

    desplazamiento = (i - (len(escenarios) - 1) / 2) * ancho

    posiciones_barras = [
        p + desplazamiento for p in posiciones
    ]

    etiqueta = etiquetas_escenarios[i].replace("\n", ", ")

    plt.bar(
        posiciones_barras,
        medias,
        width=ancho,
        yerr=errores,
        capsize=4,
        label=etiqueta
    )

plt.axhline(
    100,
    linestyle="--",
    color="black",
    linewidth=1.2,
    label="100 % de utilización"
)

plt.xticks(
    posiciones,
    [NOMBRES_ALGORITMOS[a] for a in ALGORITMOS]
)

plt.xlabel("Algoritmo de control de congestión")
plt.ylabel("Utilización del enlace [%]")
plt.title("Ventana libre: utilización (B = BDP)")

plt.ylim(bottom=0)
plt.grid(axis="y", alpha=0.3)
plt.legend()

guardar("t2_3_ventana_libre_utilizacion_bdp.png")


# ============================================================
# T2.3 - GRAFICA 4
# VENTANA LIBRE: OCUPACION MEDIA DE COLA
# ============================================================

plt.figure(figsize=(9, 6))

for i, escenario in enumerate(escenarios):

    medias = []
    errores = []

    for algoritmo in ALGORITMOS:
        valores = grupos_cola_bdp[(escenario, algoritmo)]

        medias.append(promedio(valores))
        errores.append(intervalo_confianza_95(valores))

    desplazamiento = (i - (len(escenarios) - 1) / 2) * ancho

    posiciones_barras = [
        p + desplazamiento for p in posiciones
    ]

    etiqueta = etiquetas_escenarios[i].replace("\n", ", ")

    plt.bar(
        posiciones_barras,
        medias,
        width=ancho,
        yerr=errores,
        capsize=4,
        label=etiqueta
    )

plt.xticks(
    posiciones,
    [NOMBRES_ALGORITMOS[a] for a in ALGORITMOS]
)

plt.xlabel("Algoritmo de control de congestión")
plt.ylabel("Cola estimada media / BDP")
plt.title("Ventana libre: ocupación media de cola")

plt.ylim(bottom=0)
plt.grid(axis="y", alpha=0.3)
plt.legend()

guardar("t2_3_ventana_libre_ocupacion_media_cola.png")


# ============================================================
# RESUMEN FINAL
# ============================================================

print("\nProceso finalizado correctamente.")
print("Se generaron las cuatro graficas de T2.")
print(f"Carpeta de salida: {CARPETA}/")
