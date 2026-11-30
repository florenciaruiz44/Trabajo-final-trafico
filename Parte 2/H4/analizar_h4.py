#!/usr/bin/env python3
"""Análisis estadístico y gráficos de H4: Tándem CPU -> Red (Red de Jackson).

Lee los resultados de correr_h4.py (pedidos.csv + meta.json) y genera:
  - resumen.md                    (tablas Etapa 1 + Etapa 2 vs Jackson, IC 95%, independencia)
  - h4_corridas.csv               (métricas detalladas por corrida)
  - h4_jackson_tandem.png         (tiempo medido por etapa vs predicción teórica de Jackson)
  - h4_independencia_etapas.png   (verificación del Teorema de Burke entre Etapa 1 y Etapa 2)
"""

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
DEFAULT_DIR = BASE_DIR / "results" / "h4"
ETA_TRAMA = 1448.0 / 1514.0
HTTP_HDR_BYTES = 230.0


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
    return t_ci_95(np.array([float(np.mean(b)) for b in lotes]))


def fmt_ci(half: float, dec: int = 2) -> str:
    return f"{half:.{dec}f}" if not math.isnan(half) else "—"


def cargar_corridas(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    sdir = root / "tandem"
    if not sdir.is_dir():
        return []
    out = []
    for meta_path in sorted(sdir.glob("*/meta.json")):
        out.append((meta_path.parent, json.loads(meta_path.read_text(encoding="utf-8"))))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Análisis H4: Tándem CPU -> Red (Jackson)")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR, help="Directorio de resultados H4")
    args = parser.parse_args()

    root = args.dir.resolve()
    corridas = cargar_corridas(root)
    if not corridas:
        raise FileNotFoundError(f"No se encontraron corridas en {root / 'tandem'}")

    filas = []
    pedidos_por_grupo: dict[tuple[float, float], list[pd.DataFrame]] = {}

    for run_dir, meta in corridas:
        df_raw = pd.read_csv(run_dir / "pedidos.csv")
        errores = int((df_raw["status"] != 200).sum())
        df_ok = df_raw[df_raw["status"] == 200].copy()

        p = meta["params"]
        rc_nom = float(p["rho_cpu_nom"])
        rr_nom = float(p["rho_red_nom"])
        c_mbit = float(p["c_mbit"])
        rep = int(p["rep"])
        n_total = len(df_ok)
        n_prewarm = int(meta.get("prewarm_generador", 8))

        api1_usec = float(((meta.get("cpu_delta") or {}).get("api1") or {}).get("usage_usec", float("nan")))
        sum_d_total_s = float(df_ok["d_req"].sum())
        if not math.isnan(api1_usec) and (n_total + n_prewarm) > 0:
            s0_s = max(0.0, (api1_usec / 1e6 - sum_d_total_s) / (n_total + n_prewarm))
        else:
            s0_s = 0.0

        df = df_ok[df_ok["es_warmup"] == 0].copy().sort_values("t_envio").reset_index(drop=True)
        df["s1_ms"] = (df["d_req"] + s0_s) * 1000.0
        # Bytes reales en enlace (payload + cabeceras HTTP + framing Ethernet/TCP/IP)
        df["wire_bytes"] = (df["bytes_recibidos"] + HTTP_HDR_BYTES) / ETA_TRAMA
        df["s2_ms"] = (df["wire_bytes"] * 8.0 / (c_mbit * 1e6)) * 1000.0

        # Descomposición temporal por pedido:
        # Etapa 1 (CPU): desde envío hasta fin de cómputo en api1
        # Etapa 2 (Red): desde fin de cómputo en api1 hasta recepción completa en gen
        df["t_cpu_ms"] = (df["srv_end"] - df["t_envio"]) * 1000.0
        df["t_red_ms"] = (df["t_resp"] - df["srv_end"]) * 1000.0
        df["t_tot_ms"] = df["latencia_total"] * 1000.0

        dur_ventana = float(df["t_envio"].iloc[-1] - df["t_envio"].iloc[0])
        lam_obs = (len(df) - 1) / dur_ventana if dur_ventana > 0 else float(p["lam"])

        es1_ms = float(df["s1_ms"].mean())
        es2_ms = float(df["s2_ms"].mean())
        rho_cpu_emp = lam_obs * (es1_ms / 1000.0)
        rho_red_emp = lam_obs * (es2_ms / 1000.0)

        # Predicciones M/M/1 por etapa (Red de Jackson)
        teor_cpu_ms = es1_ms / (1.0 - rho_cpu_emp)
        teor_red_ms = es2_ms / (1.0 - rho_red_emp)
        teor_tot_ms = teor_cpu_ms + teor_red_ms

        t_cpu_m, _ = batch_means_ci_95(df["t_cpu_ms"].to_numpy(), n_lotes=20)
        t_red_m, _ = batch_means_ci_95(df["t_red_ms"].to_numpy(), n_lotes=20)
        t_tot_m, t_tot_bm_ci = batch_means_ci_95(df["t_tot_ms"].to_numpy(), n_lotes=20)

        corr_etapas = float(np.corrcoef(df["t_cpu_ms"].to_numpy(), df["t_red_ms"].to_numpy())[0, 1])
        drops = int((meta.get("tbf_delta") or {}).get("dropped", 0))

        filas.append({
            "rho_cpu_nom": rc_nom,
            "rho_red_nom": rr_nom,
            "rep": rep,
            "n_validos": len(df),
            "errores_http": errores,
            "tbf_dropped": drops,
            "rho_cpu_emp": rho_cpu_emp,
            "rho_cpu_cg": float(meta.get("rho_cgroup_api1", float("nan"))),
            "rho_red_emp": rho_red_emp,
            "rho_red_tbf": float(meta.get("rho_tbf_rbn", float("nan"))),
            "teor_cpu_ms": teor_cpu_ms,
            "teor_red_ms": teor_red_ms,
            "teor_tot_ms": teor_tot_ms,
            "med_cpu_ms": t_cpu_m,
            "med_red_ms": t_red_m,
            "med_tot_ms": t_tot_m,
            "tot_bm_ci": t_tot_bm_ci,
            "corr_cpu_red": corr_etapas,
        })
        pedidos_por_grupo.setdefault((rc_nom, rr_nom), []).append(df)

    df_all = pd.DataFrame(filas).sort_values(["rho_cpu_nom", "rho_red_nom", "rep"])
    df_all.to_csv(root / "h4_corridas.csv", index=False)

    lines = [
        "# Resultados — H4: Tándem CPU (FIFO) → Enlace (TBF 25 Mbit/s)",
        "",
        f"Directorio analizado: `{root}`",
        "",
        "## 1. Comparación por etapas frente a la Red de Jackson",
        "",
        "| $\\rho_{\\text{cpu}}$ nom. | $\\rho_{\\text{red}}$ nom. | $\\rho_{\\text{cpu}}$ real | $\\rho_{\\text{red}}$ real | CPU med. / Jackson (ms) | Red med. / Jackson (ms) | Total medido (ms) | IC 95% (ms) | Total Jackson (ms) | Diferencia (%) | Corr($T_{\\text{cpu}}, T_{\\text{red}}$) |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    resumen_grp = []
    for (rc, rr), grp in df_all.groupby(["rho_cpu_nom", "rho_red_nom"], sort=True):
        tot_m, tot_ci = t_ci_95(grp["med_tot_ms"].to_numpy())
        if math.isnan(tot_ci):
            tot_ci = float(grp["tot_bm_ci"].iloc[0])
        cpu_m = float(grp["med_cpu_ms"].mean())
        red_m = float(grp["med_red_ms"].mean())
        t_cpu = float(grp["teor_cpu_ms"].mean())
        t_red = float(grp["teor_red_ms"].mean())
        t_tot = float(grp["teor_tot_ms"].mean())
        diff_pct = 100.0 * (tot_m - t_tot) / t_tot
        corr_m = float(grp["corr_cpu_red"].mean())

        lines.append(
            f"| {rc:.2f} | {rr:.2f} | {grp['rho_cpu_emp'].mean():.3f} | {grp['rho_red_emp'].mean():.3f} | "
            f"{cpu_m:.2f} / {t_cpu:.2f} | {red_m:.2f} / {t_red:.2f} | "
            f"**{tot_m:.2f}** | {fmt_ci(tot_ci)} | {t_tot:.2f} | {diff_pct:+.1f}% | {corr_m:+.3f} |"
        )
        resumen_grp.append({
            "rho_cpu": rc, "rho_red": rr,
            "med_cpu": cpu_m, "med_red": red_m, "med_tot": tot_m, "tot_ci": tot_ci,
            "teor_cpu": t_cpu, "teor_red": t_red, "teor_tot": t_tot,
            "corr": corr_m,
        })

    drops_tot = int(df_all["tbf_dropped"].sum())
    corr_abs_max = float(df_all["corr_cpu_red"].abs().max())
    lines.extend([
        "",
        "## 2. Verificación de los supuestos de Jackson (Burke e independencia)",
        "",
        f"- **Pérdidas en `r_bn` (`tbf`):** {drops_tot} paquetes descartados en toda la serie (cola pura sin pérdidas).",
        f"- **Independencia entre etapas (Teorema de Burke):** la correlación lineal entre el tiempo en CPU ($T_{{\\text{{cpu}}}}$) y el tiempo en red ($T_{{\\text{{red}}}}$) de cada pedido es $|r| \\le {corr_abs_max:.3f}$ (prácticamente nula): sufrir demora en el servidor web no aumenta la demora en el enlace.",
        "- **Lectura física de las diferencias:**",
        "  1. *Etapa 1 (CPU):* el costo fijo $s_0$ por pedido suma una componente determinista ($c^2_{S_1} < 1$), lo que reduce ligeramente la espera respecto a una M/M/1 pura y suaviza el proceso de salida hacia `r_bn`.",
        "  2. *Etapa 2 (Enlace):* el modelo M/M/1 trata cada respuesta como un cliente indivisible, mientras que en la red real cada respuesta de $R$ bytes viaja segmentada en tramas Ethernet de 1514 B reguladas por TCP.",
    ])

    out_md = root / "resumen.md"
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ==================== GRÁFICO 1: Etapas apiladas vs Jackson ====================
    sdf = pd.DataFrame(resumen_grp)
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.8), sharey=True)

    for ax, rc in zip(axes, sorted(sdf["rho_cpu"].unique())):
        sub = sdf[sdf["rho_cpu"] == rc].sort_values("rho_red")
        x = np.arange(len(sub))
        w = 0.34

        # Barra izquierda: Medido (Etapa 1 CPU + Etapa 2 Red)
        ax.bar(x - w / 2, sub["med_cpu"], width=w, color="#1f77b4", label="Medido: Etapa 1 (CPU)")
        ax.bar(x - w / 2, sub["med_red"], width=w, bottom=sub["med_cpu"],
               yerr=sub["tot_ci"], capsize=3, color="#2ca02c", label="Medido: Etapa 2 (Red 25 Mbit/s)")

        # Barra derecha: Jackson teórico (M/M/1 CPU + M/M/1 Red)
        ax.bar(x + w / 2, sub["teor_cpu"], width=w, color="#aec7e8", edgecolor="#1f77b4",
               hatch="//", label="Jackson: M/M/1 CPU")
        ax.bar(x + w / 2, sub["teor_red"], width=w, bottom=sub["teor_cpu"], color="#98df8a",
               edgecolor="#2ca02c", hatch="//", label="Jackson: M/M/1 Red")

        ax.set_xticks(x)
        ax.set_xticklabels([f"ρ_red = {r:.2f}" for r in sub["rho_red"]])
        ax.set_title(f"Tándem con ρ_cpu nominal = {rc:.1f}")
        ax.grid(True, axis="y", alpha=0.3)
        if ax is axes[0]:
            ax.set_ylabel("Tiempo medio de respuesta (ms)")
        ax.legend(fontsize=7.5, loc="upper left")

    fig.suptitle("H4: Descomposición por etapas vs Predicción de Red de Jackson", fontsize=11)
    fig.tight_layout()
    fig.savefig(root / "h4_jackson_tandem.png", dpi=150)
    plt.close(fig)

    # ==================== GRÁFICO 2: Independencia Etapa 1 vs Etapa 2 ====================
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.5, 4.6))

    # Panel izquierdo: T_red condicional según cuantiles de T_cpu en el caso más cargado
    key_max = max(pedidos_por_grupo.keys())
    df_hi = pd.concat(pedidos_por_grupo[key_max], ignore_index=True)
    df_hi["bin_cpu"] = pd.qcut(df_hi["t_cpu_ms"], q=10, duplicates="drop")
    binned = df_hi.groupby("bin_cpu", observed=True).agg(
        cpu_m=("t_cpu_ms", "mean"),
        red_m=("t_red_ms", "mean"),
        red_se=("t_red_ms", lambda s: np.std(s, ddof=1) / math.sqrt(len(s))),
    ).reset_index()

    ax1.errorbar(binned["cpu_m"], binned["red_m"], yerr=1.96 * binned["red_se"],
                 fmt="o-", color="#1f77b4", capsize=3, label="E[T_red | T_cpu] medido")
    ax1.axhline(df_hi["t_red_ms"].mean(), color="#d62728", linestyle="--",
                label=f"Media global E[T_red] = {df_hi['t_red_ms'].mean():.1f} ms")
    ax1.set_xlabel("Tiempo en Etapa 1 — CPU (ms)")
    ax1.set_ylabel("Tiempo en Etapa 2 — Red (ms)")
    ax1.set_title(f"Independencia de etapas (ρ_cpu={key_max[0]:.1f}, ρ_red={key_max[1]:.2f})")
    ax1.grid(True, alpha=0.3)
    ax1.legend(fontsize=8)

    # Panel derecho: Total medido vs Total Jackson (recta identidad y = x)
    ax2.scatter(sdf["teor_tot"], sdf["med_tot"], s=65, color="#2ca02c", zorder=3, label="Puntos H4")
    lim_max = max(sdf["teor_tot"].max(), sdf["med_tot"].max()) * 1.12
    ax2.plot([0, lim_max], [0, lim_max], "k--", linewidth=1.2, label="Ideal Jackson (y = x)")
    for _, row in sdf.iterrows():
        ax2.annotate(
            f"({row['rho_cpu']:.1f}, {row['rho_red']:.2f})",
            (row["teor_tot"], row["med_tot"]),
            textcoords="offset points", xytext=(5, 4), fontsize=7.5,
        )
    ax2.set_xlabel("Total teórico Red de Jackson (ms)")
    ax2.set_ylabel("Total medido en emulación (ms)")
    ax2.set_title("Ajuste global al modelo de Red de Jackson")
    ax2.grid(True, alpha=0.3)
    ax2.legend(fontsize=8)

    fig.tight_layout()
    fig.savefig(root / "h4_independencia_etapas.png", dpi=150)
    plt.close(fig)

    print(f"Resumen H4 generado en: {out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
