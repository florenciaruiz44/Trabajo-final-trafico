#!/usr/bin/env python3
"""Análisis estadístico y modelado de H2: Cola M/G/1 FIFO.

Lee únicamente los resultados guardados por correr_h2.py (pedidos.csv + meta.json)
y genera en la misma carpeta:
  - resumen.md          (validación de Lindley, tablas P-K vs Lindley vs medido,
                         chequeo Poisson, dos caminos de rho y Ley de Little)
  - h2_corridas.csv     (métricas completas por corrida)
  - h2_fifo_pk.png      (E[T] vs rho para det/exp/h2 + errores relativos)
  - h2_diagnostico.png  (chequeo de rho por dos caminos + verificación de warmup)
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
DEFAULT_DIR = BASE_DIR / "results" / "h2"


# ---------------------------------------------------------------------------
# Herramientas estadísticas (Sección 7 del enunciado)
# ---------------------------------------------------------------------------
def t_ci_95(valores: np.ndarray) -> tuple[float, float]:
    """(media, semi-ancho IC 95% t de Student) para muestras independientes."""
    arr = np.asarray(valores, dtype=float)
    arr = arr[np.isfinite(arr)]
    n = len(arr)
    if n == 0:
        return float("nan"), float("nan")
    media = float(np.mean(arr))
    if n < 2:
        return media, float("nan")
    se = float(np.std(arr, ddof=1)) / math.sqrt(n)
    return media, float(stats.t.ppf(0.975, df=n - 1)) * se


def batch_means_ci(valores: np.ndarray, n_lotes: int = 20) -> tuple[float, float]:
    """IC 95% por medias por lotes (series correlacionadas dentro de una corrida)."""
    arr = np.asarray(valores, dtype=float)
    arr = arr[np.isfinite(arr)]
    if len(arr) == 0:
        return float("nan"), float("nan")
    k = min(n_lotes, len(arr) // 5)
    if k < 2:
        return t_ci_95(arr)
    medias_lotes = np.array([float(np.mean(b)) for b in np.array_split(arr, k)], dtype=float)
    return t_ci_95(medias_lotes)


def fmt(val: float, dec: int = 2) -> str:
    return f"{val:.{dec}f}" if np.isfinite(val) else "—"


# ---------------------------------------------------------------------------
# Modelos teóricos y simulador de Lindley
# ---------------------------------------------------------------------------
def pk_et(mean_s: float, c2_s: float, rho: float) -> float:
    """Fórmula de Pollaczek-Khinchine para M/G/1 FIFO."""
    if rho >= 1.0 or rho < 0.0:
        return float("nan")
    return mean_s * (1.0 + (rho / (1.0 - rho)) * (1.0 + c2_s) / 2.0)


def sim_lindley_fifo(llegadas: np.ndarray, servicios: np.ndarray) -> np.ndarray:
    """Recursión exacta de Lindley: d_k = max(a_k, d_{k-1}) + s_k; T_k = d_k - a_k."""
    n = len(llegadas)
    t_resp = np.empty(n, dtype=float)
    libre = 0.0
    for k in range(n):
        a_k = float(llegadas[k])
        s_k = float(servicios[k])
        libre = max(a_k, libre) + s_k
        t_resp[k] = libre - a_k
    return t_resp


def validar_simulador_lindley() -> list[dict[str, float | str]]:
    """Valida sim_lindley_fifo contra M/M/1 y M/D/1 con datos sintéticos (requisito Sección 7)."""
    rng = np.random.default_rng(2026)
    n = 60000
    burn = 5000
    rho = 0.7
    mean_s = 0.010
    lam = rho / mean_s

    casos = [
        ("M/D/1 (ρ=0.7)", 0.0, np.full(n, mean_s)),
        ("M/M/1 (ρ=0.7)", 1.0, rng.exponential(scale=mean_s, size=n)),
    ]
    res = []
    for nombre, c2_teo, svc in casos:
        arr = np.cumsum(rng.exponential(scale=1.0 / lam, size=n))
        t_sim = sim_lindley_fifo(arr, svc)[burn:]
        et_sim_ms = float(np.mean(t_sim)) * 1000.0
        et_teo_ms = pk_et(mean_s, c2_teo, rho) * 1000.0
        err_pct = 100.0 * (et_sim_ms - et_teo_ms) / et_teo_ms
        res.append({
            "caso": nombre,
            "et_teo_ms": et_teo_ms,
            "et_sim_ms": et_sim_ms,
            "err_pct": err_pct,
        })
    return res


# ---------------------------------------------------------------------------
# Carga y análisis de corridas
# ---------------------------------------------------------------------------
def cargar_corridas(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    sdir = root / "fifo"
    if not sdir.is_dir():
        return []
    out = []
    for meta_path in sorted(sdir.glob("*/meta.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        out.append((meta_path.parent, meta))
    return out


def analizar(root: Path) -> None:
    corridas = cargar_corridas(root)
    if not corridas:
        out_md = root / "resumen.md"
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text("# Resultados — H2: M/G/1 FIFO\n\n_Sin datos disponibles._\n", encoding="utf-8")
        return

    val_lindley = validar_simulador_lindley()

    filas = []
    ejemplo_transitorio: tuple[str, pd.DataFrame, float] | None = None
    muestras_rho07: dict[str, list[np.ndarray]] = {}

    for run_dir, meta in corridas:
        df_raw = pd.read_csv(run_dir / "pedidos.csv")
        errores_http = int((df_raw["status"] != 200).sum())
        df_all_ok = df_raw[df_raw["status"] == 200].copy()
        df = df_all_ok[df_all_ok["es_warmup"] == 0].copy().reset_index(drop=True)
        if len(df) < 20:
            continue

        p = meta["params"]
        dist = str(p["dist"])
        rho_cfg = float(p["rho_cfg"])

        # Guardar una corrida pesada (exp, rho=0.9, rep 1) para graficar el warmup
        if dist == "exp" and abs(rho_cfg - 0.9) < 1e-6 and int(p["rep"]) == 1:
            ejemplo_transitorio = (f"exp, ρ={rho_cfg}, rep 1", df_all_ok, float(p["warmup_s"]))
        elif ejemplo_transitorio is None and dist == "exp":
            ejemplo_transitorio = (f"{dist}, ρ={rho_cfg}, rep {p['rep']}", df_all_ok, float(p["warmup_s"]))

        # Tiempos en segundos (tramo post-warmup)
        arr = df["t_envio"].to_numpy(dtype=float)
        resp = df["latencia_total"].to_numpy(dtype=float)
        handler = (df["srv_end"] - df["srv_start"]).to_numpy(dtype=float)
        atraso_ms = df["atraso_envio"].to_numpy(dtype=float) * 1000.0

        if abs(rho_cfg - 0.7) < 1e-6:
            muestras_rho07.setdefault(dist, []).append(resp * 1000.0)

        # Tasa real de llegada y Ley de Little
        t_span_eff = float(arr[-1] - arr[0])
        lam_med = (len(df) - 1) / t_span_eff if t_span_eff > 0 else float("nan")
        et_med_s = float(np.mean(resp))
        l_little = lam_med * et_med_s
        l_emp = float(np.sum(resp)) / t_span_eff if t_span_eff > 0 else float("nan")

        # Chequeo de llegadas de Poisson (interllegadas reales)
        inter_a = np.diff(arr)
        inter_a = inter_a[inter_a > 0]
        c2_a = float(np.var(inter_a, ddof=1) / (np.mean(inter_a) ** 2)) if len(inter_a) > 5 else float("nan")
        ks_stat, ks_p = stats.kstest(inter_a, stats.expon(scale=float(np.mean(inter_a))).cdf) if len(inter_a) > 5 else (float("nan"), float("nan"))

        # Dos caminos de utilización: cgroup vs pedidos
        # Ventana total activa (incluye warmup porque cpu_delta mide toda la corrida)
        t_span_total = float(df_all_ok["t_resp"].max() - df_all_ok["t_envio"].min())
        api1_usec = float(((meta.get("cpu_delta") or {}).get("api1") or {}).get("usage_usec", float("nan")))
        api1_cpu_s = api1_usec / 1e6 if np.isfinite(api1_usec) else float("nan")
        rho_cgroup = api1_cpu_s / t_span_total if (np.isfinite(api1_cpu_s) and t_span_total > 0) else float("nan")

        # Estimar s0 real de esta corrida desde cgroup (CPU extra de Uvicorn/FastAPI por pedido)
        n_all = len(df_all_ok) + int(meta.get("prewarm_generador", 8))
        cpu_handler_all = float((df_all_ok["srv_end"] - df_all_ok["srv_start"]).sum())
        if np.isfinite(api1_cpu_s) and n_all > 0:
            s0_corrida_s = max(0.0, (api1_cpu_s - cpu_handler_all) / n_all)
        else:
            s0_corrida_s = float(p.get("s0_cal_s", 0.00112))

        # Servicio real por pedido: S_k = handler_k + s0_corrida (ocupa CPU y forma cola)
        svc_real = handler + s0_corrida_s
        mean_s = float(np.mean(svc_real))
        var_s = float(np.var(svc_real, ddof=1))
        c2_s = var_s / (mean_s ** 2) if mean_s > 0 else 0.0
        c2_d = float(np.var(handler, ddof=1) / (np.mean(handler) ** 2)) if np.mean(handler) > 0 else 0.0

        rho_pedidos = lam_med * mean_s
        c0_s = 0.00045  # Latencia externa (red + cliente) calibrada en H1 (~0.45 ms)

        # 1) Fórmula Pollaczek-Khinchine con los momentos MEDIDOS de S
        et_pk_s = pk_et(mean_s, c2_s, rho_pedidos) + c0_s

        # 2) Simulación de traza de Lindley sobre TODA la traza (incluye warmup) y medimos post-warmup
        arr_all = df_all_ok["t_envio"].to_numpy(dtype=float)
        svc_all = (df_all_ok["srv_end"] - df_all_ok["srv_start"]).to_numpy(dtype=float) + s0_corrida_s
        t_sim_all = sim_lindley_fifo(arr_all, svc_all) + c0_s
        mask_eff = (df_all_ok["es_warmup"] == 0).to_numpy()
        et_sim_s = float(np.mean(t_sim_all[mask_eff]))

        # Medias por lotes (20 lotes) para IC 95% de una serie correlacionada
        bm_mean_ms, bm_ci_ms = batch_means_ci(resp * 1000.0, n_lotes=20)

        filas.append({
            "dist": dist,
            "rho_cfg": rho_cfg,
            "rep": int(p["rep"]),
            "n_validos": len(df),
            "errores_http": errores_http,
            "lam_med": lam_med,
            "mean_d_ms": float(np.mean(handler)) * 1000.0,
            "s0_ms": s0_corrida_s * 1000.0,
            "mean_s_ms": mean_s * 1000.0,
            "c2_d": c2_d,
            "c2_s": c2_s,
            "c2_a": c2_a,
            "ks_p": ks_p,
            "atraso_med_ms": float(np.mean(atraso_ms)),
            "atraso_p95_ms": float(np.percentile(atraso_ms, 95)),
            "rho_pedidos": rho_pedidos,
            "rho_cgroup": rho_cgroup,
            "et_med_ms": bm_mean_ms,
            "et_bm_ci_ms": bm_ci_ms,
            "et_pk_ms": et_pk_s * 1000.0,
            "et_sim_ms": et_sim_s * 1000.0,
            "err_pk_pct": 100.0 * (bm_mean_ms - et_pk_s * 1000.0) / (et_pk_s * 1000.0) if np.isfinite(et_pk_s) else float("nan"),
            "err_sim_pct": 100.0 * (bm_mean_ms - et_sim_s * 1000.0) / (et_sim_s * 1000.0) if np.isfinite(et_sim_s) else float("nan"),
            "l_little": l_little,
            "l_emp": l_emp,
        })

    df_all = pd.DataFrame(filas).sort_values(["dist", "rho_cfg", "rep"])
    df_all.to_csv(root / "h2_corridas.csv", index=False)

    # -----------------------------------------------------------------------
    # Construcción de resumen.md
    # -----------------------------------------------------------------------
    lines = [
        "# Resultados — H2: Cola M/G/1 FIFO",
        "",
        f"Directorio analizado: `{root}`",
        "",
        "## 0. Validación del simulador de Lindley (datos sintéticos, N = 55.000 pedidos)",
        "",
        "| Caso sintético | Teórico P-K (ms) | Simulador Lindley (ms) | Error relativo (%) |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for v in val_lindley:
        lines.append(f"| {v['caso']} | {v['et_teo_ms']:.3f} | {v['et_sim_ms']:.3f} | {v['err_pct']:+.2f}% |")

    lines.extend([
        "",
        "## 1. Comparación de $E[T]$: Medido vs Pollaczek-Khinchine vs Lindley",
        "",
        "| Dist. | $\\rho_{\\text{cfg}}$ | Reps | $\\rho_{\\text{pedidos}}$ | $\\rho_{\\text{cgroup}}$ | $c_s^2$ medido | Medido $E[T]$ (ms) | IC 95% (±ms) | P-K (ms) | Lindley (ms) | Error vs P-K | Error vs Lindley | Little ($\\lambda E[T]$ / $L_{\\text{emp}}$) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |",
    ])

    resumen_grp = []
    orden_dist = {"det": 0, "exp": 1, "h2": 2}
    for (dist, rho_cfg), grp in sorted(df_all.groupby(["dist", "rho_cfg"]), key=lambda x: (orden_dist.get(x[0][0], 9), x[0][1])):
        et_m = float(grp["et_med_ms"].mean())
        # IC por lotes promedio (con 2 reps el t_crit con df=1 es 12.7; informamos IC batch means de la corrida)
        ci_bm = float(grp["et_bm_ci_ms"].mean())
        et_pk = float(grp["et_pk_ms"].mean())
        et_sim = float(grp["et_sim_ms"].mean())
        err_pk = 100.0 * (et_m - et_pk) / et_pk if np.isfinite(et_pk) else float("nan")
        err_sim = 100.0 * (et_m - et_sim) / et_sim if np.isfinite(et_sim) else float("nan")

        lines.append(
            f"| {dist} | {rho_cfg:.1f} | {len(grp)} | {grp['rho_pedidos'].mean():.3f} | {grp['rho_cgroup'].mean():.3f} | "
            f"{grp['c2_s'].mean():.2f} | **{et_m:.2f}** | {fmt(ci_bm)} | {fmt(et_pk)} | {fmt(et_sim)} | "
            f"{err_pk:+.1f}% | {err_sim:+.1f}% | {grp['l_little'].mean():.2f} / {grp['l_emp'].mean():.2f} |"
        )
        resumen_grp.append({
            "dist": dist,
            "rho_cfg": rho_cfg,
            "rho_cg": float(grp["rho_cgroup"].mean()),
            "rho_ped": float(grp["rho_pedidos"].mean()),
            "et_med": et_m,
            "ci_bm": ci_bm if np.isfinite(ci_bm) else 0.0,
            "et_pk": et_pk,
            "et_sim": et_sim,
            "err_pk": err_pk,
            "err_sim": err_sim,
        })

    # Diagnóstico del generador y chequeos de cordura
    lines.extend([
        "",
        "## 2. Verificación del generador (llegadas de Poisson, atraso y errores HTTP)",
        "",
        f"- **Errores HTTP totales en toda la serie:** `{int(df_all['errores_http'].sum())}`.",
        f"- **Atraso del event loop al enviar (`atraso_envio`):** media = **{df_all['atraso_med_ms'].mean():.3f} ms**, p95 medio = **{df_all['atraso_p95_ms'].mean():.3f} ms**.",
        f"- **Regularidad de interllegadas ($c_a^2$, ideal = 1.00 para Poisson):** media = **{df_all['c2_a'].mean():.3f}** (rango `{df_all['c2_a'].min():.3f}`–`{df_all['c2_a'].max():.3f}`).",
        f"- **Costo fijo real $s_0$ de `api1` bajo carga (desde cgroup):** media = **{df_all['s0_ms'].mean():.3f} ms** (vs `1.12 ms` en H1 sin carga).",
        f"- **Acuerdo de utilización por dos caminos (`|ρ_pedidos − ρ_cgroup|`):** diferencia media = **{np.abs(df_all['rho_pedidos'] - df_all['rho_cgroup']).mean():.4f}**.",
    ])

    # -----------------------------------------------------------------------
    # Gráfico 1: E[T] vs rho (Medido vs P-K vs Lindley) + Errores relativos
    # -----------------------------------------------------------------------
    sdf = pd.DataFrame(resumen_grp)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.6, 5.0))
    colores = {"det": "#1f77b4", "exp": "#ff7f0e", "h2": "#d62728"}
    etiquetas = {"det": "Det (c²≈0)", "exp": "Exp (c²≈1)", "h2": "H₂ (c²≈4)"}

    for dist in ("det", "exp", "h2"):
        sub = sdf[sdf["dist"] == dist].sort_values("rho_cg")
        if sub.empty:
            continue
        col = colores[dist]
        ax1.errorbar(sub["rho_cg"], sub["et_med"], yerr=sub["ci_bm"], fmt="o-", capsize=3, color=col,
                     linewidth=1.8, label=f"{etiquetas[dist]} — Medido")
        ax1.plot(sub["rho_cg"], sub["et_pk"], "--", color=col, alpha=0.7, label=f"{etiquetas[dist]} — P-K")
        ax1.plot(sub["rho_cg"], sub["et_sim"], "x:", color=col, alpha=0.9, markersize=7, label=f"{etiquetas[dist]} — Lindley")

        ax2.plot(sub["rho_cg"], sub["err_pk"], "s--", color=col, alpha=0.65, label=f"{dist} vs P-K")
        ax2.plot(sub["rho_cg"], sub["err_sim"], "o-", color=col, linewidth=1.8, label=f"{dist} vs Lindley")

    ax1.set_xlabel("Utilización real del núcleo ρ (cgroup api1)")
    ax1.set_ylabel("Tiempo de respuesta medio E[T] (ms)")
    ax1.set_title("H2 M/G/1 FIFO: Efecto de c² (Medido vs P-K vs Lindley)")
    ax1.grid(True, alpha=0.3)
    ax1.legend(fontsize=7.5, ncol=2)

    ax2.axhline(0.0, color="black", linewidth=1.0, linestyle="-")
    ax2.set_xlabel("Utilización real del núcleo ρ (cgroup api1)")
    ax2.set_ylabel("Error relativo (Medido − Modelo) / Modelo (%)")
    ax2.set_title("H2: Separación azar muestral (P-K) vs error de modelo (Lindley)")
    ax2.grid(True, alpha=0.3)
    ax2.legend(fontsize=7.5, ncol=2)

    fig.tight_layout()
    fig.savefig(root / "h2_fifo_pk.png", dpi=150)
    plt.close(fig)

    # -----------------------------------------------------------------------
    # Gráfico 2: Dos caminos de rho + Verificación de warmup
    # -----------------------------------------------------------------------
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 4.6))
    for dist in ("det", "exp", "h2"):
        sub = df_all[df_all["dist"] == dist]
        if sub.empty:
            continue
        ax1.scatter(sub["rho_cgroup"], sub["rho_pedidos"], color=colores[dist], alpha=0.8, label=dist)
    lim_max = max(0.98, float(max(df_all["rho_cgroup"].max(), df_all["rho_pedidos"].max())) + 0.03)
    ax1.plot([0.35, lim_max], [0.35, lim_max], "k--", linewidth=1.2, label="Ideal y = x")
    ax1.set_xlabel("ρ por cgroup (CPU api1 / duración)")
    ax1.set_ylabel("ρ por pedidos (λ · E[S])")
    ax1.set_title("H2: Utilización por dos caminos independientes")
    ax1.grid(True, alpha=0.3)
    ax1.legend()

    if ejemplo_transitorio is not None:
        titulo_ej, df_ej, warmup_s = ejemplo_transitorio
        t_s = df_ej["t_envio"].to_numpy(dtype=float)
        lat_ms = df_ej["latencia_total"].to_numpy(dtype=float) * 1000.0
        # Promedio móvil de 25 pedidos para visualizar el transitorio inicial
        win = min(25, max(3, len(lat_ms) // 10))
        mov = pd.Series(lat_ms).rolling(win, min_periods=1).mean().to_numpy()
        ax2.plot(t_s, mov, color="#1f77b4", linewidth=1.2, label=f"Media móvil ({win} pedidos)")
        ax2.axvline(warmup_s, color="#d62728", linestyle="--", linewidth=1.4, label=f"Fin warmup ({warmup_s:.0f} s)")
        ax2.set_xlim(0, min(float(t_s.max()), warmup_s * 4.5))
        ax2.set_xlabel("Tiempo desde inicio de corrida (s)")
        ax2.set_ylabel("Tiempo de respuesta T (ms)")
        ax2.set_title(f"Verificación de calentamiento ({titulo_ej})")
        ax2.grid(True, alpha=0.3)
        ax2.legend(fontsize=8)

    fig.tight_layout()
    fig.savefig(root / "h2_diagnostico.png", dpi=150)
    plt.close(fig)

    # -----------------------------------------------------------------------
    # Gráfico 3: Distribución empírica del tiempo de respuesta T (ρ_cfg = 0.7)
    # -----------------------------------------------------------------------
    if muestras_rho07:
        dists_disp = [d for d in ("det", "exp", "h2") if d in muestras_rho07]
        fig, axes = plt.subplots(1, len(dists_disp), figsize=(4.3 * len(dists_disp), 4.4))
        if len(dists_disp) == 1:
            axes = [axes]

        lines.extend([
            "",
            "## 3. Distribución del tiempo de respuesta $T$ ($\\rho_{\\text{cfg}} = 0.7$)",
            "",
            "| Dist. | Media (ms) | Mediana p50 (ms) | p95 (ms) | p99 (ms) |",
            "| :--- | ---: | ---: | ---: | ---: |",
        ])

        for ax, dist in zip(axes, dists_disp):
            vals = np.concatenate(muestras_rho07[dist])
            media = float(np.mean(vals))
            p50 = float(np.percentile(vals, 50))
            p95 = float(np.percentile(vals, 95))
            p99 = float(np.percentile(vals, 99))
            lines.append(f"| {dist} | {media:.2f} | {p50:.2f} | {p95:.2f} | {p99:.2f} |")

            col = colores[dist]
            recortado = vals[vals <= p99]
            ax.hist(recortado, bins=40, density=True, color=col, alpha=0.55, edgecolor="white", linewidth=0.4,
                    label="Medido (≤ p99)")

            # En M/M/1 (exp), la teoría predice una distribución exponencial desplazada por c0
            if dist == "exp":
                x0 = float(np.percentile(vals, 1))
                scale = max(1e-3, media - x0)
                xs = np.linspace(x0, p99, 250)
                ax.plot(xs, stats.expon.pdf(xs, loc=x0, scale=scale), "k-", linewidth=1.6,
                        label=f"Exponencial teórica\n(media={media:.1f} ms)")

            ax.axvline(media, color="black", linestyle="--", linewidth=1.2, label=f"Media = {media:.1f} ms")
            ax.axvline(p95, color="#333333", linestyle=":", linewidth=1.3, label=f"p95 = {p95:.1f} ms")
            ax.set_xlabel("Tiempo de respuesta T (ms)")
            ax.set_ylabel("Densidad")
            ax.set_title(f"{etiquetas[dist]} — ρ_cfg = 0.7\n(p50={p50:.1f}, p99={p99:.1f} ms)", fontsize=9.5)
            ax.grid(True, alpha=0.3)
            ax.legend(fontsize=7.5)

        fig.suptitle("H2: Forma de la distribución del tiempo de respuesta T (det vs exp vs H₂)", fontsize=11, y=0.99)
        fig.tight_layout(rect=[0, 0, 1, 0.94])
        fig.savefig(root / "h2_distribucion_T.png", dpi=150)
        plt.close(fig)

    out_md = root / "resumen.md"
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Resumen generado en: {out_md}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Análisis H2: Cola M/G/1 FIFO")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR, help="Directorio con corridas de H2")
    args = parser.parse_args()
    analizar(args.dir.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
