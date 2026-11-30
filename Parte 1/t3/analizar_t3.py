
import json
import math
import csv
from pathlib import Path
from itertools import combinations

import numpy as np
import matplotlib.pyplot as plt


# ============================================================
# CONFIGURACIÓN
# ============================================================

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "resultados"
GRAPHS = ROOT / "graficos"
GRAPHS.mkdir(exist_ok=True)

C = 100e6
C_MBPS = C / 1e6
RTT = 0.020
BDP = C * RTT / 8
ETA = 1448 / 1514


# ============================================================
# LECTURA DE DATOS
# ============================================================

def read_json(path):
    with path.open() as f:
        return json.load(f)


def extract_throughput(iperf):
    """Throughput agregado por intervalo, sin intervalos omitidos."""

    rates = []

    for interval in iperf.get("intervals", []):
        total = interval.get("sum", {})

        if total.get("omitted", False):
            continue

        rate = total.get("bits_per_second")

        if rate is not None and np.isfinite(rate):
            rates.append(float(rate) / 1e6)

    return rates


def extract_flow_matrix(iperf):
    """
    Matriz temporal de throughput individual.

    Filas: intervalos.
    Columnas: flujos identificados por socket.
    """

    records = []
    socket_ids = set()

    for interval in iperf.get("intervals", []):
        streams = interval.get("streams", [])
        total = interval.get("sum", {})

        if not streams or total.get("omitted", False):
            continue

        record = {}

        for index, stream in enumerate(streams):

            if stream.get("omitted", False):
                continue

            socket_id = str(stream.get("socket", index))
            rate = stream.get("bits_per_second")

            if rate is None or not np.isfinite(rate):
                continue

            record[socket_id] = float(rate) / 1e6
            socket_ids.add(socket_id)

        if record:
            records.append(record)

    socket_ids = sorted(socket_ids)

    if len(socket_ids) < 2 or len(records) < 3:
        return None, socket_ids

    matrix = np.full(
        (len(records), len(socket_ids)),
        np.nan
    )

    for row_index, record in enumerate(records):
        for col_index, socket_id in enumerate(socket_ids):

            if socket_id in record:
                matrix[row_index, col_index] = record[socket_id]

    return matrix, socket_ids


# ============================================================
# CORRELACIÓN ENTRE FLUJOS
# ============================================================

def calculate_correlation(iperf):
    """
    Calcula la correlación de Pearson entre cada par de flujos.

    Para cada par utiliza los intervalos en los que ambos
    tienen una medición válida.
    """

    matrix, socket_ids = extract_flow_matrix(iperf)

    if matrix is None:
        return {
            "correlation": np.nan,
            "pairs": 0,
            "intervals": 0,
            "flows": len(socket_ids)
        }

    correlations = []

    for i, j in combinations(range(matrix.shape[1]), 2):

        x = matrix[:, i]
        y = matrix[:, j]

        valid = np.isfinite(x) & np.isfinite(y)

        x = x[valid]
        y = y[valid]

        if len(x) < 10:
            continue

        if np.std(x) == 0 or np.std(y) == 0:
            continue

        corr = np.corrcoef(x, y)[0, 1]

        if np.isfinite(corr):
            correlations.append(float(corr))

    return {
        "correlation": (
            float(np.mean(correlations))
            if correlations else np.nan
        ),
        "pairs": len(correlations),
        "intervals": matrix.shape[0],
        "flows": matrix.shape[1]
    }


# ============================================================
# CARGA DE CORRIDAS
# ============================================================

def load_runs():

    runs = []

    for meta_path in RESULTS.glob("*/*/meta.json"):

        folder = meta_path.parent

        try:
            meta = read_json(meta_path)
            iperf = read_json(folder / "iperf.json")

            rates = extract_throughput(iperf)

            if not rates:
                print("Sin intervalos válidos:", folder.name)
                continue

            # Lectura de muestras de cola.
            queue = []
            queue_path = folder / "cola.jsonl"

            if queue_path.exists():

                for line in queue_path.read_text().splitlines():

                    try:
                        sample = json.loads(line)
                        value = sample.get("queue_bytes")

                        if value is not None:
                            queue.append(float(value))

                    except (ValueError, TypeError, json.JSONDecodeError):
                        pass

            meta["name"] = meta.get("name", folder.name)

            meta["throughput_mbps"] = float(np.mean(rates))

            meta["throughput_std"] = (
                float(np.std(rates, ddof=1))
                if len(rates) > 1 else 0
            )

            meta["queue_mean_bytes"] = (
                float(np.mean(queue))
                if queue else np.nan
            )

            meta["queue_samples"] = len(queue)

            # Correlación solamente para Reno con múltiples flujos.
            if (
                meta.get("category") == "n-flujos"
                and str(meta.get("algorithm", "")).lower() == "reno"
            ):

                corr = calculate_correlation(iperf)

                meta["correlation"] = corr["correlation"]
                meta["correlation_pairs"] = corr["pairs"]
                meta["correlation_intervals"] = corr["intervals"]
                meta["correlation_flows"] = corr["flows"]

            else:

                meta["correlation"] = np.nan
                meta["correlation_pairs"] = 0
                meta["correlation_intervals"] = 0
                meta["correlation_flows"] = 0

            runs.append(meta)

        except Exception as e:
            print(f"Error leyendo {folder}: {e}")

    return runs


# ============================================================
# EXPORTACIÓN CSV
# ============================================================

def save_csv(runs):

    fields = [
        "name",
        "category",
        "algorithm",
        "buffer_bytes",
        "buffer_bdp",
        "parallel_flows",
        "throughput_mbps",
        "throughput_std",
        "queue_mean_bytes",
        "queue_samples"
    ]

    path = RESULTS / "resumen_t3.csv"

    with path.open("w", newline="") as f:

        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()

        for run in runs:
            writer.writerow({
                k: run.get(k)
                for k in fields
            })

    print("Resumen general:", path)


def save_correlation_csv(runs):

    fields = [
        "name",
        "parallel_flows",
        "buffer_bdp",
        "correlation",
        "correlation_pairs",
        "correlation_intervals",
        "correlation_flows"
    ]

    path = RESULTS / "correlacion_t3.csv"

    selected = [
        r for r in runs
        if r.get("category") == "n-flujos"
        and str(r.get("algorithm", "")).lower() == "reno"
    ]

    with path.open("w", newline="") as f:

        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()

        for run in selected:
            writer.writerow({
                k: run.get(k)
                for k in fields
            })

    print("Correlaciones individuales:", path)


# ============================================================
# PROMEDIOS E INTERVALOS DE CONFIANZA
# ============================================================

def mean_ci(values):

    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]

    if len(values) == 0:
        return np.nan, np.nan

    mean = float(np.mean(values))

    if len(values) < 2:
        return mean, 0.0

    # Para tres repeticiones: t de Student, gl = 2.
    t_value = 4.303 if len(values) == 3 else 1.96

    ci = (
        t_value
        * np.std(values, ddof=1)
        / math.sqrt(len(values))
    )

    return mean, float(ci)


def aggregate(runs, category, algorithm=None, n=1):

    selected = [
        r for r in runs
        if r.get("category") == category
        and int(r.get("parallel_flows", 1)) == n
        and (
            algorithm is None
            or str(r.get("algorithm", "")).lower() == algorithm
        )
    ]

    grouped = {}

    for run in selected:

        b = float(run["buffer_bdp"])
        grouped.setdefault(b, []).append(run)

    result = []

    for b in sorted(grouped):

        group = grouped[b]

        throughput, ci = mean_ci([
            r["throughput_mbps"]
            for r in group
        ])

        queue, queue_ci = mean_ci([
            r["queue_mean_bytes"]
            for r in group
        ])

        result.append({
            "b": b,
            "throughput": throughput,
            "ci": ci,
            "queue": queue,
            "queue_ci": queue_ci
        })

    return result


# ============================================================
# FIGURA 1: UN FLUJO
# ============================================================

def plot_single(runs):

    fig, ax = plt.subplots(figsize=(9, 6))

    colors = {
        "reno": "tab:blue",
        "cubic": "tab:orange",
        "bbr": "tab:green"
    }

    for alg, color in colors.items():

        data = aggregate(runs, "un-flujo", alg)

        if not data:
            continue

        x = [d["b"] for d in data]
        y = [d["throughput"] for d in data]
        err = [d["ci"] for d in data]

        ax.errorbar(
            x,
            y,
            yerr=err,
            marker="o",
            capsize=4,
            label=alg.upper(),
            color=color
        )

    ax.axhline(
        ETA * C_MBPS,
        linestyle="--",
        color="black",
        label="η · C (referencia)"
    )

    ax.set_xscale("log")
    ax.set_xlabel("b = B / BDP")
    ax.set_ylabel("Throughput medio (Mbps)")
    ax.set_title("T3 - Utilización del enlace: un flujo")
    ax.grid(True, alpha=0.3)
    ax.legend()

    fig.tight_layout()
    fig.savefig(
        GRAPHS / "t3-figura1-un-flujo.png",
        dpi=180
    )
    plt.close(fig)


# ============================================================
# FIGURA 2: OCUPACIÓN DE COLA
# ============================================================

def plot_queue(runs):

    fig, ax = plt.subplots(figsize=(9, 6))

    for alg in ["reno", "cubic", "bbr"]:

        data = aggregate(runs, "un-flujo", alg)

        if not data:
            continue

        x = [d["b"] for d in data]
        y = [d["queue"] / 1000 for d in data]

        ax.plot(
            x,
            y,
            marker="o",
            label=alg.upper()
        )

    ax.set_xscale("log")
    ax.set_xlabel("b = B / BDP")
    ax.set_ylabel("Ocupación media de cola (kB)")
    ax.set_title("T3 - Ocupación media de la cola TBF")
    ax.grid(True, alpha=0.3)
    ax.legend()

    fig.tight_layout()
    fig.savefig(
        GRAPHS / "t3-figura2-cola.png",
        dpi=180
    )
    plt.close(fig)


# ============================================================
# FIGURA 3: UTILIZACIÓN CON N FLUJOS
# ============================================================

def plot_multi(runs):

    fig, ax = plt.subplots(figsize=(9, 6))

    styles = {
        4: {
            "color": "tab:blue",
            "marker": "s",
            "label": "N=4 Reno"
        },
        16: {
            "color": "tab:orange",
            "marker": "o",
            "label": "N=16 Reno"
        }
    }

    for n in [4, 16]:

        data = aggregate(runs, "n-flujos", "reno", n)

        if not data:
            continue

        x = [d["b"] for d in data]

        # Porcentaje de utilización respecto a C = 100 Mbps.
        y = [
            d["throughput"] / C_MBPS * 100
            for d in data
        ]

        err = [
            d["ci"] / C_MBPS * 100
            for d in data
        ]

        ax.errorbar(
            x,
            y,
            yerr=err,
            marker=styles[n]["marker"],
            color=styles[n]["color"],
            capsize=4,
            label=styles[n]["label"]
        )

        # Regla B = BDP / sqrt(N).
        referencia = 1.0 / math.sqrt(n)

        ax.axvline(
            referencia,
            color=styles[n]["color"],
            linestyle="--",
            alpha=0.65,
            label=f"1/√{n} = {referencia:.2f}"
        )

    ax.set_xscale("log")
    ax.set_xlabel("b = B / BDP")
    ax.set_ylabel("Utilización de C (%)")
    ax.set_title("T3 N flujos Reno: Utilización vs regla BDP/√N")
    ax.set_ylim(0, 105)
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8)

    fig.tight_layout()
    fig.savefig(
        GRAPHS / "t3-figura3-multi-flujo.png",
        dpi=180
    )
    plt.close(fig)


# ============================================================
# FIGURA 4: SINCRONIZACIÓN DE FLUJOS
# ============================================================

def plot_correlation(runs):

    fig, ax = plt.subplots(figsize=(9, 6))

    styles = {
        4: {
            "color": "tab:blue",
            "marker": "s",
            "label": "N=4 Reno"
        },
        16: {
            "color": "tab:orange",
            "marker": "o",
            "label": "N=16 Reno"
        }
    }

    all_values = []

    for n in [4, 16]:

        selected = [
            r for r in runs
            if r.get("category") == "n-flujos"
            and str(r.get("algorithm", "")).lower() == "reno"
            and int(r.get("parallel_flows", 1)) == n
        ]

        grouped = {}

        for run in selected:

            corr = run.get("correlation", np.nan)

            if np.isfinite(corr):

                b = float(run["buffer_bdp"])
                grouped.setdefault(b, []).append(corr)

        if not grouped:
            print(f"No hay correlaciones válidas para N={n}")
            continue

        xs = []
        ys = []
        errors = []

        for b in sorted(grouped):

            mean, ci = mean_ci(grouped[b])

            xs.append(b)
            ys.append(mean)
            errors.append(ci)

            all_values.extend(grouped[b])

            print(
                f"Correlación N={n}, b={b}: "
                f"{mean:.6f} ± {ci:.6f} "
                f"({len(grouped[b])} repeticiones)"
            )

        ax.errorbar(
            xs,
            ys,
            yerr=errors,
            color=styles[n]["color"],
            marker=styles[n]["marker"],
            capsize=4,
            label=styles[n]["label"]
        )

    ax.axhline(
        0,
        color="black",
        linestyle=":",
        linewidth=1
    )

    ax.set_xscale("log")
    ax.set_xlabel("b = B / BDP")
    ax.set_ylabel("Correlación media entre flujos")
    ax.set_title("Sincronización de flujos Reno")
    ax.grid(True, alpha=0.3)
    ax.legend()

    # Escala adaptada a los valores medidos.
    if all_values:

        ymin = min(all_values)
        ymax = max(all_values)

        margen = max(
            (ymax - ymin) * 0.20,
            0.03
        )

        ax.set_ylim(
            max(-1, ymin - margen),
            min(1, ymax + margen)
        )

    fig.tight_layout()
    fig.savefig(
        GRAPHS / "t3-figura4-sincronizacion.png",
        dpi=180
    )
    plt.close(fig)


# ============================================================
# PROGRAMA PRINCIPAL
# ============================================================

def main():

    runs = load_runs()

    print("\nCorridas válidas:", len(runs))

    if not runs:
        print("No hay resultados para analizar.")
        return

    save_csv(runs)
    save_correlation_csv(runs)

    plot_single(runs)
    plot_queue(runs)
    plot_multi(runs)
    plot_correlation(runs)

    print("\nGráficos guardados en:", GRAPHS)
    print("Análisis terminado.")


if __name__ == "__main__":
    main()
