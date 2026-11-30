#!/usr/bin/env python3
import argparse
import csv
import heapq
import json
import math
import random
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy import stats

POLITICAS = ["central", "leastconn", "random2", "roundrobin", "random"]
ETIQUETAS = {
    "central": "Cola central (M/M/4)",
    "leastconn": "Least Connections",
    "random2": "Random(2)",
    "roundrobin": "Round Robin",
    "random": "Random",
}
K = 4


def erlang_c_mmk(k, lam, es):
    A = lam * es
    rho = A / k
    if rho >= 1.0 or es <= 0:
        return float("nan"), float("nan"), rho
    suma = sum((A ** i) / math.factorial(i) for i in range(k))
    termino_k = ((A ** k) / math.factorial(k)) * (1.0 / (1.0 - rho))
    c_ka = termino_k / (suma + termino_k)
    et = es + (c_ka * es) / (k * (1.0 - rho))
    return c_ka, et, rho


def mm1_independiente(k, lam, es):
    rho = (lam * es) / k
    if rho >= 1.0 or es <= 0:
        return float("nan")
    return es / (1.0 - rho)


def indice_jain(valores):
    vals = np.asarray(valores, dtype=float)
    if len(vals) == 0 or np.sum(vals ** 2) == 0:
        return float("nan")
    return float((np.sum(vals) ** 2) / (len(vals) * np.sum(vals ** 2)))


def batch_means_ci(serie, n_lotes=20):
    arr = np.asarray(serie, dtype=float)
    if len(arr) < n_lotes * 2:
        return float(np.mean(arr)), float("nan"), arr
    lotes = np.array_split(arr, n_lotes)
    medias = np.array([np.mean(l) for l in lotes], dtype=float)
    media = float(np.mean(medias))
    se = float(np.std(medias, ddof=1) / math.sqrt(len(medias)))
    t_crit = float(stats.t.ppf(0.975, df=len(medias) - 1))
    return media, t_crit * se, medias


def simular_traza_balanceo(arrivals, services, politica, k=4, seed=42):
    """Simulador discreto de K servidores FIFO alimentado con trazas reales."""
    rng = random.Random(seed)
    n = len(arrivals)
    tiempos = np.zeros(n, dtype=float)
    # Fin de servicio de cada pedido activo por servidor (min-heaps)
    colas = [[] for _ in range(k)]
    rr_idx = 0

    for idx in range(n):
        a = arrivals[idx]
        s = services[idx]

        # Limpiar pedidos ya finalizados en cada servidor antes de a
        for j in range(k):
            while colas[j] and colas[j][0] <= a:
                heapq.heappop(colas[j])

        if politica == "central":
            # El primer servidor que se libere toma el pedido
            elegido = min(range(k), key=lambda j: colas[j][-1] if colas[j] else 0.0)
            inicio = max(a, colas[elegido][-1]) if colas[elegido] else a
        elif politica == "leastconn":
            elegido = min(range(k), key=lambda j: (len(colas[j]), colas[j][-1] if colas[j] else 0.0))
            inicio = max(a, colas[elegido][-1]) if colas[elegido] else a
        elif politica == "random2":
            i1, i2 = rng.sample(range(k), 2)
            elegido = i1 if len(colas[i1]) <= len(colas[i2]) else i2
            inicio = max(a, colas[elegido][-1]) if colas[elegido] else a
        elif politica == "roundrobin":
            elegido = rr_idx % k
            rr_idx += 1
            inicio = max(a, colas[elegido][-1]) if colas[elegido] else a
        else:  # random
            elegido = rng.randrange(k)
            inicio = max(a, colas[elegido][-1]) if colas[elegido] else a

        fin = inicio + s
        # Mantener lista ordenada de tiempos de finalización en ese servidor
        colas[elegido].append(fin)
        colas[elegido].sort()
        tiempos[idx] = fin - a

    return float(np.mean(tiempos))


def cargar_pedidos(csv_path, warmup):
    rows = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append(r)
    if not rows:
        return None

    # Detectar nombres de columnas compatibles con generador.py
    cols = set(rows[0].keys())
    col_t_env = "t_envio" if "t_envio" in cols else ("t_prog" if "t_prog" in cols else None)
    col_t_resp = "t_resp" if "t_resp" in cols else None
    col_srv_s = "srv_start" if "srv_start" in cols else None
    col_srv_e = "srv_end" if "srv_end" in cols else None
    col_cpu = "cpu_sec" if "cpu_sec" in cols else ("d_sec" if "d_sec" in cols else None)
    col_status = "status" if "status" in cols else ("http_status" if "http_status" in cols else None)

    t0 = min(float(r[col_t_env]) for r in rows)
    validos = []
    errores = 0

    for r in rows:
        t_env = float(r[col_t_env])
        if (t_env - t0) < warmup:
            continue
        if col_status and int(float(r[col_status])) != 200:
            errores += 1
            continue
        t_resp = float(r[col_t_resp])
        rt = t_resp - t_env
        if rt <= 0:
            errores += 1
            continue
        if col_srv_s and col_srv_e and r.get(col_srv_s) and r.get(col_srv_e):
            s_eff = float(r[col_srv_e]) - float(r[col_srv_s])
        elif col_cpu and r.get(col_cpu):
            s_eff = float(r[col_cpu]) + 0.0011
        else:
            s_eff = 0.011
        validos.append((t_env, s_eff, rt))

    validos.sort(key=lambda x: x[0])
    arrivals = np.array([x[0] for x in validos], dtype=float)
    services = np.array([x[1] for x in validos], dtype=float)
    rts = np.array([x[2] for x in validos], dtype=float)
    return {
        "arrivals": arrivals,
        "services": services,
        "rts": rts,
        "errores": errores,
    }


def main():
    ap = argparse.ArgumentParser(description="Análisis H5: Balanceo de carga HAProxy")
    ap.add_argument("--dir", default="results/h5", help="Directorio de resultados H5")
    args = ap.parse_args()

    root = Path(args.dir).resolve()
    corridas = []

    for meta_file in sorted(root.glob("*/*/meta.json")):
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        csv_file = meta_file.parent / "pedidos.csv"
        if not csv_file.exists():
            continue
        datos = cargar_pedidos(csv_file, meta["warmup"])
        if datos is None or len(datos["rts"]) < 50:
            continue

        arrivals = datos["arrivals"]
        services = datos["services"]
        rts = datos["rts"]
        dur_obs = max(float(arrivals[-1] - arrivals[0]), 1e-6)
        lam_obs = len(arrivals) / dur_obs
        es_mean = float(np.mean(services))

        c_ka, et_mmk_s, rho_ped = erlang_c_mmk(K, lam_obs, es_mean)
        et_mm1_s = mm1_independiente(K, lam_obs, es_mean)
        sim_s = simular_traza_balanceo(arrivals, services, meta["politica"], k=K, seed=meta["seed"])

        rt_ms = rts * 1000.0
        med_ms, ci_ms, lotes_ms = batch_means_ci(rt_ms, n_lotes=20)
        p50_ms = float(np.percentile(rt_ms, 50))
        p95_ms = float(np.percentile(rt_ms, 95))
        p99_ms = float(np.percentile(rt_ms, 99))

        rhos_b = [meta["rho_backends_cgroup"].get(f"api{i}", 0.0) for i in range(1, K + 1)]
        jain = indice_jain(rhos_b)

        corridas.append({
            "politica": meta["politica"],
            "rho_nom": float(meta["rho_nom"]),
            "rep": int(meta["rep"]),
            "n_validos": len(rts),
            "errores": datos["errores"],
            "lam_obs": lam_obs,
            "es_ms": es_mean * 1000.0,
            "rho_ped": rho_ped,
            "rho_cg": float(meta["rho_media_cgroup"]),
            "jain_cpu": jain,
            "erlang_c": c_ka,
            "teor_mmk_ms": et_mmk_s * 1000.0,
            "teor_mm1_ms": et_mm1_s * 1000.0,
            "sim_ms": sim_s * 1000.0,
            "med_ms": med_ms,
            "ci_ms": ci_ms,
            "p50_ms": p50_ms,
            "p95_ms": p95_ms,
            "p99_ms": p99_ms,
            "lotes_ms": lotes_ms,
            "rhos_b": rhos_b,
        })

    if not corridas:
        raise RuntimeError(f"No se encontraron corridas válidas en {root}")

    # Guardar CSV por corrida
    csv_out = root / "h5_corridas.csv"
    campos = [
        "politica", "rho_nom", "rep", "n_validos", "errores", "lam_obs",
        "es_ms", "rho_ped", "rho_cg", "jain_cpu", "erlang_c",
        "teor_mmk_ms", "teor_mm1_ms", "sim_ms", "med_ms", "ci_ms",
        "p50_ms", "p95_ms", "p99_ms",
    ]
    with open(csv_out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        for c in sorted(corridas, key=lambda x: (x["rho_nom"], POLITICAS.index(x["politica"]), x["rep"])):
            w.writerow({k: c[k] for k in campos})

    cargas = sorted(set(c["rho_nom"] for c in corridas))

    # Consolidar por (rho_nom, politica)
    resumen = []
    for rho in cargas:
        for pol in POLITICAS:
            sub = [c for c in corridas if abs(c["rho_nom"] - rho) < 1e-6 and c["politica"] == pol]
            if not sub:
                continue
            lotes_all = np.concatenate([c["lotes_ms"] for c in sub])
            med_ms = float(np.mean(lotes_all))
            se_ms = float(np.std(lotes_all, ddof=1) / math.sqrt(len(lotes_all)))
            ci_ms = float(stats.t.ppf(0.975, df=len(lotes_all) - 1)) * se_ms
            resumen.append({
                "rho_nom": rho,
                "politica": pol,
                "rho_ped": float(np.mean([c["rho_ped"] for c in sub])),
                "rho_cg": float(np.mean([c["rho_cg"] for c in sub])),
                "jain_cpu": float(np.mean([c["jain_cpu"] for c in sub])),
                "erlang_c": float(np.mean([c["erlang_c"] for c in sub])),
                "teor_mmk_ms": float(np.mean([c["teor_mmk_ms"] for c in sub])),
                "teor_mm1_ms": float(np.mean([c["teor_mm1_ms"] for c in sub])),
                "sim_ms": float(np.mean([c["sim_ms"] for c in sub])),
                "med_ms": med_ms,
                "ci_ms": ci_ms,
                "p50_ms": float(np.mean([c["p50_ms"] for c in sub])),
                "p95_ms": float(np.mean([c["p95_ms"] for c in sub])),
                "p99_ms": float(np.mean([c["p99_ms"] for c in sub])),
                "lotes_all": lotes_all,
                "rhos_b": np.mean([c["rhos_b"] for c in sub], axis=0),
            })

    # Generar resumen.md
    md = [
        "# Resultados — H5: Balanceo de carga con HAProxy ($K = 4$ servidores FIFO)",
        "",
        f"Directorio analizado: `{root}`",
        "",
        "## 1. Comparación de políticas frente a M/M/4 (Erlang C) y M/M/1 independiente",
        "",
        "| $\\rho$ nom. | Política | $\\rho_{\\text{ped}}$ | $\\rho_{\\text{cgroup}}$ | Índice Jain CPU | M/M/4 teór. (ms) | Sim. traza (ms) | Medido (ms) | IC 95% (ms) | M/M/1 teór. (ms) | p95 (ms) | p99 (ms) |",
        "| ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in resumen:
        md.append(
            f"| {r['rho_nom']:.2f} | `{r['politica']}` | {r['rho_ped']:.3f} | {r['rho_cg']:.3f} | "
            f"{r['jain_cpu']:.4f} | {r['teor_mmk_ms']:.2f} | {r['sim_ms']:.2f} | "
            f"**{r['med_ms']:.2f}** | {r['ci_ms']:.2f} | {r['teor_mm1_ms']:.2f} | "
            f"{r['p95_ms']:.2f} | {r['p99_ms']:.2f} |"
        )

    md.extend([
        "",
        "## 2. Verificación del ordenamiento teórico y significancia estadística",
        "",
    ])

    for rho in cargas:
        sub = [r for r in resumen if abs(r["rho_nom"] - rho) < 1e-6]
        orden_obs = " < ".join(f"{r['politica']} ({r['med_ms']:.2f} ms)" for r in sorted(sub, key=lambda x: x["med_ms"]))
        grupos = [r["lotes_all"] for r in sub if len(r["lotes_all"]) > 1]
        if len(grupos) >= 2:
            h_stat, p_val = stats.kruskal(*grupos)
            md.append(f"- **$\\rho = {rho:.2f}$:** orden observado: {orden_obs} (Kruskal-Wallis $H = {h_stat:.2f}$, $p = {p_val:.4f}$).")

    md.extend([
        "",
        "## 3. Lectura física de las políticas de balanceo",
        "",
        "- **Cola central (`central`, `maxconn 1`) vs. colas independientes:** Al limitar cada servidor a 1 pedido activo en HAProxy, ningún servidor queda ocioso mientras haya pedidos esperando en otro backend, aproximando la cota inferior **M/M/4 (Erlang C)**.",
        "- **`leastconn` y `random(2)` (*Power of Two Choices*):** Aprovechan el estado instantáneo de ocupación de los servidores para evitar enviar pedidos a backends congestionados, reduciendo drásticamente la cola respecto de `random` (especial impacto en `p95` y `p99`).",
        "- **`roundrobin` vs. `random`:** `roundrobin` regulariza el proceso de llegadas a cada servidor (aproximando arribos Erlang-$E_4$ de menor varianza que Poisson), ubicándose por debajo de `random`, que reparte sin memoria y equivale a $K = 4$ colas M/M/1 independientes.",
    ])

    md_path = root / "resumen.md"
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")

    # Gráfico 1: Comparación de políticas por carga
    fig, axes = plt.subplots(1, len(cargas), figsize=(5.2 * len(cargas), 4.6), sharey=False)
    if len(cargas) == 1:
        axes = [axes]

    for ax, rho in zip(axes, cargas):
        sub = [r for r in resumen if abs(r["rho_nom"] - rho) < 1e-6]
        x = np.arange(len(sub))
        meds = [r["med_ms"] for r in sub]
        cis = [r["ci_ms"] for r in sub]
        sims = [r["sim_ms"] for r in sub]
        mmk_val = float(np.nanmean([r["teor_mmk_ms"] for r in sub]))
        mm1_val = float(np.nanmean([r["teor_mm1_ms"] for r in sub]))

        ax.bar(x - 0.16, meds, width=0.32, yerr=cis, capsize=4, label="Medido (IC 95%)", color="#2E75B6", edgecolor="black", linewidth=0.6)
        ax.bar(x + 0.16, sims, width=0.32, label="Sim. traza (K=4)", color="#70AD47", edgecolor="black", linewidth=0.6)
        if not math.isnan(mmk_val):
            ax.axhline(mmk_val, color="#1F4E79", linestyle="--", linewidth=1.4, label=f"M/M/4 teór. ({mmk_val:.1f} ms)")
        if not math.isnan(mm1_val):
            ax.axhline(mm1_val, color="#C00000", linestyle=":", linewidth=1.4, label=f"M/M/1 teór. ({mm1_val:.1f} ms)")

        ax.set_title(f"Carga nominal $\\rho = {rho:.2f}$ ($\\lambda = {int(round(K * rho / 0.010))}$ req/s)")
        ax.set_xticks(x)
        ax.set_xticklabels([r["politica"] for r in sub], rotation=20)
        ax.grid(axis="y", alpha=0.3)
        ax.legend(fontsize=8)

    axes[0].set_ylabel("Tiempo medio de respuesta [ms]")
    fig.suptitle("H5 — Desempeño de políticas de balanceo frente a cotas M/M/4 y M/M/1", fontsize=12, fontweight="bold")
    fig.tight_layout()
    fig.savefig(root / "h5_politicas_balanceo.png", dpi=160)
    plt.close(fig)

    # Gráfico 2: Percentiles (cola pesada) y reparto de CPU en carga máxima
    rho_max = cargas[-1]
    sub_max = [r for r in resumen if abs(r["rho_nom"] - rho_max) < 1e-6]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.5))

    x = np.arange(len(sub_max))
    ax1.plot(x, [r["p50_ms"] for r in sub_max], "o-", label="p50 (mediana)", linewidth=1.8)
    ax1.plot(x, [r["med_ms"] for r in sub_max], "s-", label="Media", linewidth=1.8)
    ax1.plot(x, [r["p95_ms"] for r in sub_max], "^-", label="p95", linewidth=1.8)
    ax1.plot(x, [r["p99_ms"] for r in sub_max], "d-", label="p99", linewidth=1.8)
    ax1.set_xticks(x)
    ax1.set_xticklabels([r["politica"] for r in sub_max], rotation=15)
    ax1.set_ylabel("Tiempo de respuesta [ms]")
    ax1.set_title(f"Percentiles de latencia ($\\rho_{{\\text{{nom}}}} = {rho_max:.2f}$)")
    ax1.grid(True, alpha=0.3)
    ax1.legend(fontsize=8.5)

    ancho = 0.18
    for i in range(K):
        vals_srv = [r["rhos_b"][i] for r in sub_max]
        ax2.bar(x + (i - 1.5) * ancho, vals_srv, width=ancho, label=f"api{i+1}")
    ax2.set_xticks(x)
    ax2.set_xticklabels([f"{r['politica']}\n(J={r['jain_cpu']:.3f})" for r in sub_max], rotation=10)
    ax2.set_ylabel("Utilización CPU observada ($\\rho_{\\text{cgroup}}$)")
    ax2.set_title(f"Reparto de carga entre servidores ($\\rho_{{\\text{{nom}}}} = {rho_max:.2f}$)")
    ax2.set_ylim(0, 1.08)
    ax2.grid(axis="y", alpha=0.3)
    ax2.legend(ncol=2, fontsize=8.5)

    fig.tight_layout()
    fig.savefig(root / "h5_distribucion_carga.png", dpi=160)
    plt.close(fig)

    print(f"Resumen H5 generado en: {md_path}")


if __name__ == "__main__":
    main()
