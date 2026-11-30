#!/usr/bin/env python3
"""Análisis estadístico, simulador de traza PS y gráficos de H3 (M/G/1-PS)."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DIR = BASE_DIR / "results" / "h3"


def t_ci_95(valores: np.ndarray) -> tuple[float, float]:
    arr = np.asarray(valores, dtype=float)
    arr = arr[~np.isnan(arr)]
    n = len(arr)
    if n == 0:
        return float("nan"), float("nan")
    media = float(np.mean(arr))
    if n < 2:
        return media, float("nan")
    se = float(np.std(arr, ddof=1)) / math.sqrt(n)
    t_crit = float(stats.t.ppf(0.975, df=n - 1))
    return media, t_crit * se


def batch_means_ci_95(serie: np.ndarray, n_lotes: int = 20) -> tuple[float, float]:
    arr = np.asarray(serie, dtype=float)
    if len(arr) < n_lotes * 5:
        return t_ci_95(arr)
    lotes = np.array_split(arr, n_lotes)
    medias = np.array([float(np.mean(b)) for b in lotes])
    return t_ci_95(medias)


def fmt_ci(half: float, dec: int = 2) -> str:
    return f"{half:.{dec}f}" if not math.isnan(half) else "—"


def simular_traza_ps(arrivals_s: np.ndarray, services_s: np.ndarray) -> np.ndarray:
    n = len(arrivals_s)
    if n == 0:
        return np.array([], dtype=float)

    orden = np.argsort(arrivals_s)
    arr = arrivals_s[orden]
    srv = services_s[orden]

    activos_idx: list[int] = []
    rem: list[float] = []
    t_resp = np.empty(n, dtype=float)

    t = float(arr[0])
    next_i = 0

    while next_i < n or activos_idx:
        if not activos_idx:
            t = float(arr[next_i])
            activos_idx.append(next_i)
            rem.append(float(srv[next_i]))
            next_i += 1
            continue

        k = len(activos_idx)
        min_rem = min(rem)
        dt_comp = k * min_rem
        dt_arr = (float(arr[next_i]) - t) if next_i < n else float("inf")

        if dt_arr < dt_comp:
            trabajo = dt_arr / k
            for j in range(k):
                rem[j] -= trabajo
            t = float(arr[next_i])
            activos_idx.append(next_i)
            rem.append(float(srv[next_i]))
            next_i += 1
        else:
            trabajo = min_rem
            t += dt_comp
            nuevos_idx = []
            nuevos_rem = []
            for j in range(k):
                r_nuevo = rem[j] - trabajo
                if r_nuevo <= 1e-12:
                    idx_job = activos_idx[j]
                    t_resp[idx_job] = t - float(arr[idx_job])
                else:
                    nuevos_idx.append(activos_idx[j])
                    nuevos_rem.append(r_nuevo)
            activos_idx = nuevos_idx
            rem = nuevos_rem

    inv = np.empty(n, dtype=float)
    inv[orden] = t_resp
    return inv


def cargar_corridas(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    sdir = root / "ps"
    if not sdir.is_dir():
        return []
    out = []
    for meta_path in sorted(sdir.glob("*/meta.json")):
        out.append((meta_path.parent, json.loads(meta_path.read_text(encoding="utf-8"))))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Análisis H3: Cola M/G/1-PS")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR, help="Directorio de resultados H3")
    args = parser.parse_args()

    root = args.dir.resolve()
    corridas = cargar_corridas(root)
    if not corridas:
        raise FileNotFoundError(f"No se encontraron corridas en {root / 'ps'}")

    filas = []
    pedidos_por_grupo: dict[tuple[float, str], list[pd.DataFrame]] = {}

    for run_dir, meta in corridas:
        df_raw = pd.read_csv(run_dir / "pedidos.csv")
        errores = int((df_raw["status"] != 200).sum())
        df_ok = df_raw[df_raw["status"] == 200].copy()

        p = meta["params"]
        rho_nom = float(p["rho_nom"])
        dist = str(p["d_dist"])
        rep = int(p["rep"])
        n_total = len(df_ok)
        n_prewarm = int(meta.get("prewarm_generador", 8))

        api1_usec = float(((meta.get("cpu_delta") or {}).get("api1") or {}).get("usage_usec", float("nan")))
        sum_d_total_s = float(df_ok["d_req"].sum())
        if not math.isnan(api1_usec) and (n_total + n_prewarm) > 0:
            s0_s = max(0.0, (api1_usec / 1e6 - sum_d_total_s) / (n_total + n_prewarm))
        else:
            s0_s = 0.0

        df_ok = df_ok.sort_values("t_envio").reset_index(drop=True)
        df_ok["s_real_s"] = df_ok["d_req"] + s0_s
        df_ok["sim_ps_ms"] = simular_traza_ps(
            df_ok["t_envio"].to_numpy(),
            df_ok["s_real_s"].to_numpy(),
        ) * 1000.0

        df = df_ok[df_ok["es_warmup"] == 0].copy()
        df["s_real_ms"] = df["s_real_s"] * 1000.0
        df["handler_ms"] = (df["srv_end"] - df["srv_start"]) * 1000.0
        df["total_ms"] = df["latencia_total"] * 1000.0
        df["fuera_handler_ms"] = df["total_ms"] - df["handler_ms"]
        df["atraso_ms"] = df["atraso_envio"] * 1000.0

        inter = np.diff(df["t_envio"].to_numpy())
        dur_ventana = float(df["t_envio"].iloc[-1] - df["t_envio"].iloc[0])
        lam_obs = (len(df) - 1) / dur_ventana if dur_ventana > 0 else float(p["lam"])
        ks_res = stats.kstest(inter, "expon", args=(0.0, 1.0 / lam_obs))

        es_ms = float(df["s_real_ms"].mean())
        c2_emp = float(np.var(df["s_real_ms"], ddof=1) / (es_ms ** 2))
        rho_ped = lam_obs * (es_ms / 1000.0)
        rho_cg = float(meta.get("rho_cgroup_api1", float("nan")))
        teor_ps_ms = es_ms / (1.0 - rho_ped) if rho_ped < 1.0 else float("nan")

        hdl_m, hdl_bm_ci = batch_means_ci_95(df["handler_ms"].to_numpy(), n_lotes=20)
        tot_m, tot_bm_ci = batch_means_ci_95(df["total_ms"].to_numpy(), n_lotes=20)
        fuera_m = float(df["fuera_handler_ms"].mean())
        sim_m = float(df["sim_ps_ms"].mean())

        filas.append({
            "rho_nom": rho_nom,
            "dist": dist,
            "rep": rep,
            "n_validos": len(df),
            "errores_http": errores,
            "lam_obs": lam_obs,
            "atraso_p95_ms": float(np.percentile(df["atraso_ms"], 95)),
            "ks_pval_poisson": float(ks_res.pvalue),
            "s0_ms": s0_s * 1000.0,
            "es_ms": es_ms,
            "c2_emp": c2_emp,
            "rho_ped": rho_ped,
            "rho_cg": rho_cg,
            "teor_ps_ms": teor_ps_ms,
            "sim_ps_ms": sim_m,
            "handler_ms": hdl_m,
            "handler_bm_ci": hdl_bm_ci,
            "fuera_handler_ms": fuera_m,
            "total_ms": tot_m,
            "total_bm_ci": tot_bm_ci,
        })
        pedidos_por_grupo.setdefault((rho_nom, dist), []).append(df)

    df_all = pd.DataFrame(filas).sort_values(["rho_nom", "dist", "rep"])
    df_all.to_csv(root / "h3_corridas.csv", index=False)

    lines = [
        "# Resultados — H3: Cola M/G/1-PS (Processor Sharing)",
        "",
        f"Directorio analizado: `{root}`",
        "",
        "## 1. Insensibilidad a la distribución y comparación con M/G/1-PS",
        "",
        "| $\\rho$ nom. | Dist. | $c^2$ emp. | $\\rho_{\\text{ped}} = \\lambda E[S]$ | $\\rho_{\\text{cgroup}}$ | Teórico PS $\\frac{E[S]}{1-\\rho}$ (ms) | Sim. traza PS (ms) | Handler medido (ms) | IC 95% (ms) | Fuera handler (ms) | Resp. total (ms) |",
        "| ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    orden_dist = ["det", "exp", "h2"]
    resumen_grp = []

    for rho_nom in sorted(df_all["rho_nom"].unique()):
        for dist in orden_dist:
            grp = df_all[(df_all["rho_nom"] == rho_nom) & (df_all["dist"] == dist)]
            if grp.empty:
                continue
            hdl_m, hdl_ci = t_ci_95(grp["handler_ms"].to_numpy())
            if math.isnan(hdl_ci):
                hdl_ci = float(grp["handler_bm_ci"].iloc[0])
            tot_m, _ = t_ci_95(grp["total_ms"].to_numpy())
            fuera_m = float(grp["fuera_handler_ms"].mean())
            teor_m = float(grp["teor_ps_ms"].mean())
            sim_m = float(grp["sim_ps_ms"].mean())
            c2_m = float(grp["c2_emp"].mean())
            r_ped = float(grp["rho_ped"].mean())
            r_cg = float(grp["rho_cg"].mean())

            lines.append(
                f"| {rho_nom:.1f} | {dist} | {c2_m:.2f} | {r_ped:.3f} | {r_cg:.3f} | "
                f"{teor_m:.2f} | {sim_m:.2f} | {hdl_m:.2f} | {fmt_ci(hdl_ci)} | "
                f"{fuera_m:.2f} | {tot_m:.2f} |"
            )
            resumen_grp.append({
                "rho_nom": rho_nom, "dist": dist, "c2": c2_m, "rho_ped": r_ped,
                "teor_ps_ms": teor_m, "sim_ps_ms": sim_m,
                "handler_ms": hdl_m, "handler_ci": hdl_ci,
                "fuera_handler_ms": fuera_m, "total_ms": tot_m,
            })

    lines.extend([
        "",
        "### Verificación estadística de insensibilidad (Kruskal-Wallis sobre medias de lotes)",
        "",
    ])
    for rho_nom in sorted(df_all["rho_nom"].unique()):
        muestras_kw = []
        medias_txt = []
        for dist in orden_dist:
            dfs = pedidos_por_grupo.get((rho_nom, dist), [])
            if not dfs:
                continue
            df_cat = pd.concat(dfs, ignore_index=True)
            lotes = np.array_split(df_cat["handler_ms"].to_numpy(), 20)
            mb = np.array([float(np.mean(b)) for b in lotes])
            muestras_kw.append(mb)
            medias_txt.append(f"{dist}={np.mean(mb):.2f} ms")
        if len(muestras_kw) == 3:
            stat_kw, p_kw = stats.kruskal(*muestras_kw)
            lines.append(
                f"- **$\\rho = {rho_nom:.1f}$**: {', '.join(medias_txt)} "
                f"($H = {stat_kw:.2f}$, $p = {p_kw:.4f}$)."
            )

    lines.extend([
        "",
        "## 2. Linealidad condicional $E[T \\mid S]$ vs pendiente teórica $1/(1-\\rho)$",
        "",
        "| $\\rho$ nom. | Dist. | Pendiente teórica $\\frac{1}{1-\\rho_{\\text{ped}}}$ | Pendiente medida (handler) | Error pendiente (%) | $R^2$ |",
        "| ---: | :--- | ---: | ---: | ---: | ---: |",
    ])

    regresiones_plot = {}
    for rho_nom in sorted(df_all["rho_nom"].unique()):
        for dist in ("exp", "h2"):
            dfs = pedidos_por_grupo.get((rho_nom, dist), [])
            if not dfs:
                continue
            df_cat = pd.concat(dfs, ignore_index=True)
            r_ped = float(df_all[(df_all["rho_nom"] == rho_nom) & (df_all["dist"] == dist)]["rho_ped"].mean())
            pend_teor = 1.0 / (1.0 - r_ped)

            df_cat["bin"] = pd.qcut(df_cat["s_real_ms"], q=12, duplicates="drop")
            binned = df_cat.groupby("bin", observed=True).agg(
                s_bin=("s_real_ms", "mean"),
                t_hdl=("handler_ms", "mean"),
                t_tot=("total_ms", "mean"),
            ).reset_index()

            lr = stats.linregress(binned["s_bin"].to_numpy(), binned["t_hdl"].to_numpy())
            err_pct = 100.0 * (lr.slope - pend_teor) / pend_teor
            lines.append(
                f"| {rho_nom:.1f} | {dist} | {pend_teor:.2f} | {lr.slope:.2f} | {err_pct:+.1f}% | {lr.rvalue**2:.4f} |"
            )
            regresiones_plot[(rho_nom, dist)] = (binned, lr, pend_teor)

    atraso_max_p95 = float(df_all["atraso_p95_ms"].max())
    ks_pass = int((df_all["ks_pval_poisson"] > 0.05).sum())
    lines.extend([
        "",
        "## 3. Verificación del generador Poisson y diagnóstico de desvíos",
        "",
        f"- **Calidad de llegadas abiertas:** el percentil 95 del atraso de disparo (`t_envio - t_prog`) fue $\\le {atraso_max_p95:.2f}\\,\\text{{ms}}$; {ks_pass}/{len(df_all)} corridas pasan el test KS de exponencialidad ($p > 0.05$).",
        "- **Dónde se va el tiempo si hay desvío a $\\rho = 0.9$:**",
        "  1. *Dentro del handler (`srv_end - srv_start`):* cada cambio de contexto del GIL (`sys.setswitchinterval(0.001)`) y cada llamada a `time.thread_time()` agregan overhead de planificación que crece con el número de hilos activos $N$.",
        "  2. *Fuera del handler (`total - handler`):* en FastAPI, un endpoint síncrono `def` es despachado al *threadpool* de AnyIO/Uvicorn; a carga alta ($\\rho = 0.9$), sube la latencia fuera del handler por la cola de despacho entre el *event loop* de Uvicorn y los hilos trabajadores.",
    ])

    out_md = root / "resumen.md"
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")

    sdf = pd.DataFrame(resumen_grp)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.5, 4.8))

    rhos = sorted(sdf["rho_nom"].unique())
    x = np.arange(len(rhos))
    w = 0.24
    colores_d = {"det": "#1f77b4", "exp": "#2ca02c", "h2": "#d62728"}

    for idx_d, dist in enumerate(orden_dist):
        sub = sdf[sdf["dist"] == dist].sort_values("rho_nom")
        ax1.bar(
            x + (idx_d - 1) * w,
            sub["handler_ms"],
            yerr=sub["handler_ci"],
            width=w,
            capsize=3,
            color=colores_d[dist],
            alpha=0.85,
            label=f"Medido {dist} (c²≈{sub['c2'].mean():.1f})",
        )

    teor_por_rho = [sdf[sdf["rho_nom"] == r]["teor_ps_ms"].mean() for r in rhos]
    sim_por_rho = [sdf[sdf["rho_nom"] == r]["sim_ps_ms"].mean() for r in rhos]
    ax1.plot(x, teor_por_rho, "ko--", linewidth=1.5, label="Teórico M/G/1-PS: E[S]/(1−ρ)")
    ax1.plot(x, sim_por_rho, "s:", color="#555555", linewidth=1.3, label="Simulador traza PS")
    ax1.set_xticks(x)
    ax1.set_xticklabels([f"ρ = {r:.1f}" for r in rhos])
    ax1.set_ylabel("Tiempo medio en handler E[T] (ms)")
    ax1.set_title("H3: Insensibilidad de M/G/1-PS frente a c²")
    ax1.grid(True, axis="y", alpha=0.3)
    ax1.legend(fontsize=8)

    hdl_rho = [sdf[sdf["rho_nom"] == r]["handler_ms"].mean() for r in rhos]
    fuera_rho = [sdf[sdf["rho_nom"] == r]["fuera_handler_ms"].mean() for r in rhos]
    ax2.bar(x, hdl_rho, width=0.45, color="#1f77b4", label="Dentro del handler (servicio PS + GIL)")
    ax2.bar(x, fuera_rho, width=0.45, bottom=hdl_rho, color="#ff7f0e", label="Fuera del handler (red + dispatch threadpool)")
    ax2.set_xticks(x)
    ax2.set_xticklabels([f"ρ = {r:.1f}" for r in rhos])
    ax2.set_ylabel("Tiempo medio de respuesta total (ms)")
    ax2.set_title("H3: Descomposición del tiempo total por carga")
    ax2.grid(True, axis="y", alpha=0.3)
    ax2.legend(fontsize=8)

    fig.tight_layout()
    fig.savefig(root / "h3_insensibilidad.png", dpi=150)
    plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.8))
    for ax, dist in zip(axes, ("exp", "h2")):
        for rho_nom, col in zip(rhos, ("#2ca02c", "#1f77b4", "#d62728")):
            if (rho_nom, dist) not in regresiones_plot:
                continue
            binned, lr, pend_teor = regresiones_plot[(rho_nom, dist)]
            s_vals = binned["s_bin"].to_numpy()
            ax.plot(s_vals, binned["t_hdl"], "o", color=col, markersize=5,
                    label=f"ρ={rho_nom:.1f} medido (pend={lr.slope:.1f})")
            s_line = np.linspace(s_vals.min(), s_vals.max(), 50)
            ax.plot(s_line, s_line * pend_teor, "--", color=col, alpha=0.75,
                    label=f"ρ={rho_nom:.1f} teórico s/(1−ρ) (pend={pend_teor:.1f})")
        ax.set_xlabel("Tamaño de servicio del pedido S (ms)")
        ax.set_ylabel("E[T | S] en handler (ms)")
        ax.set_title(f"Linealidad condicional E[T | S] — Distribución {dist.upper()}")
        ax.grid(True, alpha=0.3)
        ax.legend(fontsize=7.5)

    fig.tight_layout()
    fig.savefig(root / "h3_linealidad_descomposicion.png", dpi=150)
    plt.close(fig)

    print(f"Resumen H3 generado en: {out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
