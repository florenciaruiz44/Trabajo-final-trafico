
import csv
import math
import os
import numpy as np
from collections import defaultdict

import matplotlib.pyplot as plt

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_FILE = os.path.join(BASE_DIR, "resultados_t4_perdida_nuevo.csv")
CARPETA = os.path.join(BASE_DIR, "graficas_t4")
PNG_FILE = os.path.join(CARPETA, "t4_comparacion_modelos.png")

os.makedirs(CARPETA, exist_ok=True)

MSS = 1448.0
FRAME = 1514.0
C_MBPS = 100.0
ETA_C = C_MBPS * (MSS / FRAME)

datos = defaultdict(list)

with open(CSV_FILE, newline="") as f:
    reader = csv.DictReader(f)

    for row in reader:
        rtt = int(float(row["RTT_Config_ms"]))
        p_pct = float(row["Perdida_pct"])
        alg = row["Algoritmo"].strip().lower()
        gp = float(row["Goodput_Mbps"])
        srtt = float(row["SRTT_Medido_ms"])
        retr = int(float(row["Retransmisiones"]))

        datos[(rtt, p_pct, alg)].append((gp, srtt, retr))


def modelo_mathis(p, rtt_s, b=2):
    c1 = math.sqrt(3.0 / (2.0 * b))
    x = (MSS * 8.0 / rtt_s) * (c1 / math.sqrt(p)) / 1e6
    return min(ETA_C, x)


def modelo_pftk(p, rtt_s, b=2):
    t0 = max(0.2, 4.0 * rtt_s)

    term_ca = rtt_s * math.sqrt(2.0 * b * p / 3.0)

    term_to = (
        t0
        * min(1.0, 3.0 * math.sqrt(3.0 * b * p / 8.0))
        * p
        * (1.0 + 32.0 * (p ** 2))
    )

    x = (MSS * 8.0 / (term_ca + term_to)) / 1e6

    return min(ETA_C, x)


def modelo_cubic_rfc9438(p, rtt_s, b=2):
    factor = (0.4 * 1.7 / (2.0 * 0.3)) ** 0.25

    x_cubic = (
        MSS * 8.0 * factor
        / ((rtt_s ** 0.25) * (p ** 0.75))
    ) / 1e6

    x_reno = modelo_mathis(p, rtt_s, b=b)

    return min(ETA_C, max(x_cubic, x_reno))


def modelo_bbr(p):
    return ETA_C * (1.0 - p)


def ajuste_loglog(p_list, x_list):
    px = [
        (p, x)
        for p, x in zip(p_list, x_list)
        if p > 0 and x > 0
    ]

    lx = np.log10([v[0] for v in px])
    ly = np.log10([v[1] for v in px])

    m, b = np.polyfit(lx, ly, 1)

    y_pred = m * lx + b

    ss_res = np.sum((ly - y_pred) ** 2)
    ss_tot = np.sum((ly - np.mean(ly)) ** 2)

    r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 0 else 1.0

    return m, r2


rtts = sorted({k[0] for k in datos})
ps_pct = sorted({k[1] for k in datos})

algs = ["reno", "cubic", "bbr"]

resumen_graf = {}

for rtt in rtts:

    rtt_s = rtt / 1000.0

    print("\n" + "=" * 96)
    print(
        f"ESCENARIO RTT = {rtt} ms "
        f"(BDP = {int(C_MBPS * rtt / 8)} kB | "
        f"Techo eta*C = {ETA_C:.2f} Mbps)"
    )
    print("=" * 96)

    print(
        f"{'p [%]':>7} | {'Reno [Mbps]':>11} | "
        f"{'Cubic [Mbps]':>12} | {'BBR [Mbps]':>10} | "
        f"{'Mathis':>8} | {'PFTK':>8} | "
        f"{'RFC9438':>8} | {'BBR teo':>8}"
    )

    print("-" * 96)

    p_fracs = [p / 100.0 for p in ps_pct]

    medias = {a: [] for a in algs}
    stds = {a: [] for a in algs}
    srtts = {a: [] for a in algs}
    retrs = {a: [] for a in algs}

    for p_pct, p in zip(ps_pct, p_fracs):

        for a in algs:

            vals = datos[(rtt, p_pct, a)]

            gps = [v[0] for v in vals]

            medias[a].append(np.mean(gps))

            stds[a].append(
                np.std(gps, ddof=1)
                if len(gps) > 1 else 0.0
            )

            srtts[a].append(
                np.mean([v[1] for v in vals])
            )

            retrs[a].append(
                np.mean([v[2] for v in vals])
            )

        print(
            f"{p_pct:7.2f} | "
            f"{medias['reno'][-1]:11.3f} | "
            f"{medias['cubic'][-1]:12.3f} | "
            f"{medias['bbr'][-1]:10.3f} | "
            f"{modelo_mathis(p, rtt_s):8.2f} | "
            f"{modelo_pftk(p, rtt_s):8.2f} | "
            f"{modelo_cubic_rfc9438(p, rtt_s):8.2f} | "
            f"{modelo_bbr(p):8.2f}"
        )

    print("\nSRTT medio [ms] y Retransmisiones medias por algoritmo:")

    print(
        f"{'p [%]':>7} | {'SRTT Reno':>10} | "
        f"{'SRTT Cubic':>10} | {'SRTT BBR':>10} | "
        f"{'Retr Reno':>10} | {'Retr Cubic':>10} | "
        f"{'Retr BBR':>10}"
    )

    print("-" * 82)

    for idx_p, p_pct in enumerate(ps_pct):

        print(
            f"{p_pct:7.2f} | "
            f"{srtts['reno'][idx_p]:10.2f} | "
            f"{srtts['cubic'][idx_p]:10.2f} | "
            f"{srtts['bbr'][idx_p]:10.2f} | "
            f"{retrs['reno'][idx_p]:10.1f} | "
            f"{retrs['cubic'][idx_p]:10.1f} | "
            f"{retrs['bbr'][idx_p]:10.1f}"
        )

    print(
        "\nPendientes log10(Goodput) vs log10(p) "
        "— Rango completo y zona no saturada:"
    )

    for a in algs:

        m_all, r2_all = ajuste_loglog(
            p_fracs, medias[a]
        )

        m_sub, r2_sub = ajuste_loglog(
            p_fracs[1:], medias[a][1:]
        )

        print(
            f"  - Exp. {a.upper():<6}: "
            f"m_total = {m_all:+.4f} (R2={r2_all:.4f}) | "
            f"m_0.1..5% = {m_sub:+.4f} "
            f"(R2={r2_sub:.4f})"
        )

    for nombre, fn in [
        ("Mathis", lambda p: modelo_mathis(p, rtt_s)),
        ("PFTK", lambda p: modelo_pftk(p, rtt_s)),
        (
            "Cubic RFC9438",
            lambda p: modelo_cubic_rfc9438(p, rtt_s)
        ),
        ("BBRv1", modelo_bbr),
    ]:

        m_all, _ = ajuste_loglog(
            p_fracs,
            [fn(p) for p in p_fracs]
        )

        m_sub, _ = ajuste_loglog(
            p_fracs[1:],
            [fn(p) for p in p_fracs[1:]]
        )

        print(
            f"  - Teo. {nombre:<13}: "
            f"m_total = {m_all:+.4f} | "
            f"m_0.1..5% = {m_sub:+.4f}"
        )

    resumen_graf[rtt] = (medias, stds)


# ==========================================================
# GRAFICAS
# ==========================================================

fig, axes = plt.subplots(
    1,
    len(rtts),
    figsize=(14, 6),
    sharey=True
)

if len(rtts) == 1:
    axes = [axes]

for idx, rtt in enumerate(rtts):

    rtt_s = rtt / 1000.0

    medias, stds = resumen_graf[rtt]

    ax = axes[idx]

    p_grid = np.logspace(
        -4,
        math.log10(0.05),
        120
    )

    # Modelos teóricos

    ax.plot(
        p_grid * 100,
        [modelo_mathis(p, rtt_s) for p in p_grid],
        "--",
        color="#1f77b4",
        alpha=0.65,
        label="Teórico Mathis (-0.5)"
    )

    ax.plot(
        p_grid * 100,
        [modelo_pftk(p, rtt_s) for p in p_grid],
        ":",
        color="#1f77b4",
        alpha=0.95,
        label="Teórico PFTK"
    )

    ax.plot(
        p_grid * 100,
        [modelo_cubic_rfc9438(p, rtt_s) for p in p_grid],
        "--",
        color="#ff7f0e",
        alpha=0.65,
        label="Teórico Cubic (RFC 9438)"
    )

    ax.plot(
        p_grid * 100,
        [modelo_bbr(p) for p in p_grid],
        "--",
        color="#2ca02c",
        alpha=0.65,
        label="Teórico BBRv1 ηC(1-p)"
    )

    # Resultados medidos

    ax.errorbar(
        ps_pct,
        medias["reno"],
        yerr=stds["reno"],
        fmt="o-",
        color="#1f77b4",
        linewidth=2,
        capsize=4,
        label="Exp. Reno"
    )

    ax.errorbar(
        ps_pct,
        medias["cubic"],
        yerr=stds["cubic"],
        fmt="s-",
        color="#ff7f0e",
        linewidth=2,
        capsize=4,
        label="Exp. Cubic"
    )

    ax.errorbar(
        ps_pct,
        medias["bbr"],
        yerr=stds["bbr"],
        fmt="^-",
        color="#2ca02c",
        linewidth=2,
        capsize=4,
        label="Exp. BBRv1"
    )

    ax.set_xscale("log")
    ax.set_yscale("log")

    ax.set_title(
        f"RTT = {rtt} ms "
        f"(Buffer = {int(C_MBPS * rtt / 8)} kB)"
    )

    ax.set_xlabel(
        "Probabilidad de pérdida p [%] (escala log)"
    )

    if idx == 0:
        ax.set_ylabel(
            "Goodput [Mbps] (escala log)"
        )

    ax.grid(
        True,
        which="both",
        linestyle="--",
        alpha=0.35
    )

    ax.legend(
        fontsize=8,
        loc="lower left"
    )

plt.tight_layout()

plt.savefig(
    PNG_FILE,
    dpi=200
)

plt.close()

print(f"\nGráfico guardado en: {PNG_FILE}")
print("\nAnálisis T4 finalizado correctamente.")
