#!/usr/bin/env python3
"""Análisis estadístico y gráficos de H1: Caracterización del servicio HTTP.

Lee únicamente los resultados guardados por correr_h1.py (pedidos.csv + meta.json)
y genera en la misma carpeta:
  - resumen.md         (tablas, IC 95% t de Student, regresiones y explicación clara)
  - h1_demanda.csv     (resumen por corrida de Serie 1)
  - h1_cupo.csv        (resumen por corrida de Serie 2)
  - h1_demanda.png     (linealidad de CPU/respuesta + descomposición s0 y c0)
  - h1_cupo_cfs.png    (distribución del handler bajo cupos CFS 100/50/25%)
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
DEFAULT_DIR = BASE_DIR / "results" / "h1"


def t_ci_95(valores: np.ndarray) -> tuple[float, float]:
    """Devuelve (media, semi-ancho IC 95% t de Student) entre repeticiones independientes."""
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


def fmt_ci(half: float, dec: int = 3) -> str:
    return f"{half:.{dec}f}" if not math.isnan(half) else "—"


def cargar_corridas(root: Path, serie: str) -> list[tuple[Path, dict[str, Any]]]:
    sdir = root / serie
    if not sdir.is_dir():
        return []
    out: list[tuple[Path, dict[str, Any]]] = []
    for meta_path in sorted(sdir.glob("*/meta.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        out.append((meta_path.parent, meta))
    return out


def leer_pedidos_validos(run_dir: Path) -> tuple[pd.DataFrame, int]:
    """Carga pedidos.csv descartando warmup (es_warmup == 1) y contando errores HTTP."""
    df = pd.read_csv(run_dir / "pedidos.csv")
    errores = int((df["status"] != 200).sum())
    df_ok = df[(df["es_warmup"] == 0) & (df["status"] == 200)].copy()
    # Columnas en milisegundos para interpretación directa
    df_ok["cpu_ms"] = df_ok["cpu_sec"] * 1000.0
    df_ok["handler_ms"] = (df_ok["srv_end"] - df_ok["srv_start"]) * 1000.0
    df_ok["total_ms"] = df_ok["latencia_total"] * 1000.0
    df_ok["fuera_handler_ms"] = df_ok["total_ms"] - df_ok["handler_ms"]
    return df_ok, errores


def analizar_demanda(root: Path) -> str:
    corridas = cargar_corridas(root, "demanda")
    if not corridas:
        return "## 1. Serie Demanda\n\n_Sin datos disponibles._\n"

    filas = []
    for run_dir, meta in corridas:
        df, errores = leer_pedidos_validos(run_dir)
        if df.empty:
            continue
        p = meta["params"]
        d_ms = float(p["d_ms"])
        n_ped = int(p["n_pedidos"])
        n_prewarm = int(meta.get("prewarm_generador", 8))

        # CPU real consumida por el contenedor api1 durante generador.py (en ms)
        api1_usec = float(((meta.get("cpu_delta") or {}).get("api1") or {}).get("usage_usec", float("nan")))
        api1_cpu_total_ms = api1_usec / 1000.0 if not math.isnan(api1_usec) else float("nan")

        # Generador manda n_prewarm pedidos con d=0 + n_ped pedidos con d=d_ms
        # => CPU_api1 ≈ n_ped * D + (n_ped + n_prewarm) * s0_servidor
        if not math.isnan(api1_cpu_total_ms):
            s0_srv_ms = (api1_cpu_total_ms - n_ped * d_ms) / (n_ped + n_prewarm)
        else:
            s0_srv_ms = float("nan")

        cpu_ms = float(df["cpu_ms"].mean())
        handler_ms = float(df["handler_ms"].mean())
        total_ms = float(df["total_ms"].mean())
        fuera_handler_ms = float(df["fuera_handler_ms"].mean())
        # Costo fuera de la CPU del servidor (red + cliente aiohttp)
        c0_red_cli_ms = total_ms - (cpu_ms + s0_srv_ms) if not math.isnan(s0_srv_ms) else float("nan")

        filas.append({
            "modo": p["modo"],
            "d_ms": d_ms,
            "rep": int(p["rep"]),
            "n_validos": len(df),
            "errores_http": errores,
            "cpu_ms": cpu_ms,
            "handler_ms": handler_ms,
            "total_ms": total_ms,
            "s0_srv_ms": s0_srv_ms,
            "fuera_handler_ms": fuera_handler_ms,
            "c0_red_cli_ms": c0_red_cli_ms,
        })

    df_all = pd.DataFrame(filas).sort_values(["modo", "d_ms", "rep"])
    df_all.to_csv(root / "h1_demanda.csv", index=False)

    lines = [
        "## 1. Serie Demanda (`D ∈ {0, 1, 2, 5, 10, 20}` ms × `{fifo, ps}`, cupo 100 %)",
        "",
        "| Modo | D pedido (ms) | Reps | CPU `thread_time` (ms) | Handler `srv_end−srv_start` (ms) | Resp. total (ms) | IC 95% resp (±ms) | $s_0$ CPU servidor cgroup (ms) | $c_0$ red + cliente (ms) | Errores HTTP |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    resumen_grp = []
    for (modo, d_ms), grp in df_all.groupby(["modo", "d_ms"], sort=True):
        cpu_m, _ = t_ci_95(grp["cpu_ms"].to_numpy())
        hdl_m, _ = t_ci_95(grp["handler_ms"].to_numpy())
        tot_m, tot_ci = t_ci_95(grp["total_ms"].to_numpy())
        s0_m, _ = t_ci_95(grp["s0_srv_ms"].to_numpy())
        c0_m, _ = t_ci_95(grp["c0_red_cli_ms"].to_numpy())
        errs = int(grp["errores_http"].sum())

        lines.append(
            f"| {modo} | {d_ms:.0f} | {len(grp)} | {cpu_m:.3f} | {hdl_m:.3f} | "
            f"{tot_m:.3f} | {fmt_ci(tot_ci)} | {s0_m:.3f} | {c0_m:.3f} | {errs} |"
        )
        resumen_grp.append({
            "modo": modo, "d_ms": d_ms, "cpu_ms": cpu_m, "handler_ms": hdl_m,
            "total_ms": tot_m, "total_ci": tot_ci, "s0_srv_ms": s0_m, "c0_red_cli_ms": c0_m,
        })

    # Regresiones lineales y parámetros s0 y c0
    lines.extend([
        "",
        "### Parámetros del modelo de servicio ($S = D + s_0$ y latencia externa $c_0$)",
        "",
    ])
    for modo, grp in df_all.groupby("modo", sort=True):
        lr_cpu = stats.linregress(grp["d_ms"].to_numpy(), grp["cpu_ms"].to_numpy())
        lr_tot = stats.linregress(grp["d_ms"].to_numpy(), grp["total_ms"].to_numpy())
        d0 = grp[grp["d_ms"] == 0.0]
        s0_d0 = float(d0["s0_srv_ms"].mean()) if not d0.empty else float(grp["s0_srv_ms"].mean())
        s0_prom = float(grp["s0_srv_ms"].mean())
        c0_prom = float(grp["c0_red_cli_ms"].mean())
        tot_d0 = float(d0["total_ms"].mean()) if not d0.empty else float(lr_tot.intercept)
        hdl_d0 = float(d0["handler_ms"].mean()) if not d0.empty else 0.0

        lines.append(
            f"- **{modo.upper()}:**\n"
            f"  - Precisión de quema (`cpu_ms` vs `D`): pendiente = **{lr_cpu.slope:.5f}**, "
            f"intercepto = {lr_cpu.intercept:.4f} ms ($R^2 = {lr_cpu.rvalue**2:.7f}$).\n"
            f"  - Respuesta total (`total_ms` vs `D`): pendiente = **{lr_tot.slope:.4f}**, "
            f"intercepto = **{lr_tot.intercept:.3f} ms** ($R^2 = {lr_tot.rvalue**2:.6f}$); "
            f"en $D = 0$: respuesta total = **{tot_d0:.3f} ms** (dentro del handler: {hdl_d0:.3f} ms).\n"
            f"  - Costo fijo en CPU del servidor ($s_0$, medido por cgroup `api1`): "
            f"**{s0_d0:.3f} ms** en $D=0$ (media global en todo $D$: **{s0_prom:.3f} ms**).\n"
            f"  - Latencia fuera de la CPU del servidor ($c_0$, red + cliente `gen`): "
            f"**{c0_prom:.3f} ms**."
        )

    # Gráfico Serie 1
    sdf = pd.DataFrame(resumen_grp)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 4.8))

    d_vals = sorted(sdf["d_ms"].unique())
    ax1.plot(d_vals, d_vals, "k--", linewidth=1.2, label="Ideal y = D")
    colores = {"fifo": "#1f77b4", "ps": "#d62728"}
    for modo, grp in sdf.groupby("modo"):
        grp = grp.sort_values("d_ms")
        col = colores.get(modo, None)
        ax1.plot(grp["d_ms"], grp["cpu_ms"], "o-", color=col, label=f"{modo.upper()} — CPU quemada (thread_time)")
        ax1.plot(grp["d_ms"], grp["total_ms"], "s--", color=col, alpha=0.75, label=f"{modo.upper()} — Respuesta total")

    ax1.set_xlabel("Demanda pedida D (ms)")
    ax1.set_ylabel("Tiempo (ms)")
    ax1.set_title("H1 Serie 1: Linealidad de CPU y tiempo de respuesta")
    ax1.grid(True, alpha=0.3)
    ax1.legend(fontsize=8)

    # Panel derecho: s0 (CPU servidor) y c0 (red + cliente) por D
    for modo, grp in sdf.groupby("modo"):
        grp = grp.sort_values("d_ms")
        col = colores.get(modo, None)
        ax2.plot(grp["d_ms"], grp["s0_srv_ms"], "o-", color=col, label=f"{modo.upper()} — s₀ CPU servidor (cgroup)")
        ax2.plot(grp["d_ms"], grp["c0_red_cli_ms"], "^--", color=col, alpha=0.75, label=f"{modo.upper()} — c₀ red + cliente")

    ax2.set_xlabel("Demanda pedida D (ms)")
    ax2.set_ylabel("Overhead por pedido (ms)")
    ax2.set_title("H1 Serie 1: Separación de costo fijo s₀ y latencia externa c₀")
    ax2.grid(True, alpha=0.3)
    ax2.legend(fontsize=8)

    fig.tight_layout()
    fig.savefig(root / "h1_demanda.png", dpi=150)
    plt.close(fig)

    return "\n".join(lines) + "\n"


def analizar_cupo(root: Path) -> str:
    corridas = cargar_corridas(root, "cupo")
    if not corridas:
        return "## 2. Serie Cupo CFS\n\n_Sin datos disponibles._\n"

    filas = []
    muestras_por_cupo: dict[int, list[np.ndarray]] = {}
    for run_dir, meta in corridas:
        df, errores = leer_pedidos_validos(run_dir)
        if df.empty:
            continue
        p = meta["params"]
        cupo = int(p["cupo_pct"])
        hdl = df["handler_ms"].to_numpy()
        muestras_por_cupo.setdefault(cupo, []).append(hdl)

        api1_delta = (meta.get("cpu_delta") or {}).get("api1") or {}
        nr_thr = float(api1_delta.get("nr_throttled", float("nan")))
        thr_ms = float(api1_delta.get("throttled_usec", float("nan"))) / 1000.0

        filas.append({
            "cupo_pct": cupo,
            "rep": int(p["rep"]),
            "n_validos": len(df),
            "errores_http": errores,
            "cpu_media_ms": float(df["cpu_ms"].mean()),
            "handler_media_ms": float(np.mean(hdl)),
            "handler_p50_ms": float(np.percentile(hdl, 50)),
            "handler_p95_ms": float(np.percentile(hdl, 95)),
            "handler_p99_ms": float(np.percentile(hdl, 99)),
            "handler_max_ms": float(np.max(hdl)),
            "nr_throttled": nr_thr,
            "throttled_ms": thr_ms,
        })

    df_all = pd.DataFrame(filas).sort_values(["cupo_pct", "rep"], ascending=[False, True])
    df_all.to_csv(root / "h1_cupo.csv", index=False)

    lines = [
        "## 2. Serie Cupo CFS (`D = 10 ms`, modo `fifo`, período CFS = 10 ms)",
        "",
        "| Cupo CPU (%) | Reps | Teórico $D/\\text{cupo}$ (ms) | Handler medio (ms) | IC 95% (±ms) | Error vs teórico (%) | p50 (ms) | p95 (ms) | p99 (ms) | `nr_throttled` medio |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    cupos_ord = sorted(df_all["cupo_pct"].unique(), reverse=True)
    res_cupo = []
    for cupo in cupos_ord:
        grp = df_all[df_all["cupo_pct"] == cupo]
        teorico = 10.0 / (cupo / 100.0)
        media, ci = t_ci_95(grp["handler_media_ms"].to_numpy())
        err_pct = 100.0 * (media - teorico) / teorico
        p50 = float(grp["handler_p50_ms"].mean())
        p95 = float(grp["handler_p95_ms"].mean())
        p99 = float(grp["handler_p99_ms"].mean())
        thr = float(grp["nr_throttled"].mean())

        lines.append(
            f"| {cupo}% | {len(grp)} | {teorico:.2f} | {media:.3f} | {fmt_ci(ci)} | "
            f"{err_pct:+.2f}% | {p50:.2f} | {p95:.2f} | {p99:.2f} | {thr:.1f} |"
        )
        res_cupo.append({
            "cupo_pct": cupo, "teorico": teorico, "media": media, "p50": p50, "p95": p95, "p99": p99,
        })

    lines.extend([
        "",
        "### Por qué aparece esa forma/cola en el handler bajo CFS",
        "",
        "- El planificador **CFS bandwidth control** entrega una cuota cada período $P = 10\\,\\text{ms}$:",
        "  - Con **100 %**: no hay recorte (`nr_throttled ≈ 0`), el pedido quema 10 ms seguidos y termina en ~10 ms.",
        "  - Con **50 %** (cuota = 5 ms cada 10 ms): para quemar 10 ms de CPU necesita atravesar cortes de 5 ms de espera. Según en qué momento del período CFS llegue el pedido, puede sufrir 1 o 2 pausas de 5 ms (tiempo entre ~15 ms y ~20+ ms).",
        "  - Con **25 %** (cuota = 2.5 ms cada 10 ms): cada bloque de 2.5 ms de CPU queda seguido por 7.5 ms de espera forzada (`throttling`), estirando el tiempo pared hacia ~35–45 ms y generando saltos discretos/cola en `p95` y `p99`.",
    ])

    # Gráfico Serie 2: 3 histogramas apilados a la izquierda (para ver bien cada cupo) + barras a la derecha
    fig = plt.figure(figsize=(12.6, 5.4))
    gs = fig.add_gridspec(len(cupos_ord), 2, width_ratios=[1.25, 1.0], hspace=0.22, wspace=0.25)
    colores_q = {100: "#2ca02c", 50: "#ff7f0e", 25: "#d62728"}
    bins = np.arange(8.0, 51.5, 0.5)

    ax_hist_first = None
    for idx_q, cupo in enumerate(cupos_ord):
        ax = fig.add_subplot(gs[idx_q, 0], sharex=ax_hist_first)
        if ax_hist_first is None:
            ax_hist_first = ax
        vals = np.concatenate(muestras_por_cupo[cupo])
        col = colores_q.get(cupo, None)
        teorico = 10.0 / (cupo / 100.0)
        pesos = np.full(len(vals), 100.0 / len(vals))
        ax.hist(vals, bins=bins, weights=pesos, color=col, alpha=0.75, edgecolor="white", linewidth=0.4)
        ax.axvline(teorico, color="black", linestyle="--", linewidth=1.2, label=f"Teórico = {teorico:.0f} ms")
        ax.axvline(float(np.mean(vals)), color=col, linestyle="-", linewidth=1.3, label=f"Media = {np.mean(vals):.1f} ms")
        ax.set_ylabel("% pedidos", fontsize=8)
        ax.set_title(f"Cupo {cupo}% (p50={np.percentile(vals, 50):.1f} ms, p95={np.percentile(vals, 95):.1f} ms)", fontsize=9, loc="left")
        ax.grid(True, alpha=0.3)
        ax.legend(fontsize=7.5, loc="upper right")
        if idx_q < len(cupos_ord) - 1:
            plt.setp(ax.get_xticklabels(), visible=False)
        else:
            ax.set_xlabel("Tiempo dentro del handler (ms)")

    # Panel derecho: Media, p95 y p99 vs cupo
    ax2 = fig.add_subplot(gs[:, 1])
    rc = pd.DataFrame(res_cupo)
    x = np.arange(len(rc))
    w = 0.20
    ax2.bar(x - 1.5 * w, rc["teorico"], width=w, color="#7f7f7f", alpha=0.65, label="Teórico D/cupo")
    ax2.bar(x - 0.5 * w, rc["media"], width=w, color="#1f77b4", label="Handler medio")
    ax2.bar(x + 0.5 * w, rc["p95"], width=w, color="#ff7f0e", label="p95")
    ax2.bar(x + 1.5 * w, rc["p99"], width=w, color="#d62728", label="p99")
    ax2.set_xticks(x)
    ax2.set_xticklabels([f"{c}%" for c in rc["cupo_pct"]])
    ax2.set_xlabel("Cupo CFS en api1 (período 10 ms)")
    ax2.set_ylabel("Tiempo dentro del handler (ms)")
    ax2.set_title("H1 Serie 2: Media y cola (p95 / p99) por cupo")
    ax2.grid(True, axis="y", alpha=0.3)
    ax2.legend(fontsize=8)

    fig.suptitle("H1 Serie 2: Efecto del throttling CFS en el handler (D = 10 ms, período = 10 ms)", fontsize=11, y=0.98)
    fig.subplots_adjust(top=0.90, bottom=0.11, left=0.07, right=0.98)
    fig.savefig(root / "h1_cupo_cfs.png", dpi=150)
    plt.close(fig)

    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Análisis H1: Caracterización del servicio HTTP")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR, help="Directorio con corridas de H1")
    args = parser.parse_args()

    root = args.dir.resolve()
    sec1 = analizar_demanda(root)
    sec2 = analizar_cupo(root)

    md = "\n".join([
        f"# Resultados — H1: Caracterización del servicio HTTP",
        "",
        f"Directorio analizado: `{root}`",
        "",
        sec1,
        sec2,
    ])
    out_md = root / "resumen.md"
    out_md.write_text(md, encoding="utf-8")
    print(f"Resumen generado en: {out_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
