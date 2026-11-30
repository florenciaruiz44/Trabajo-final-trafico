# Guía de Ejecución — H2 (Cola M/G/1 FIFO)

Todo se ejecuta desde `parte2_http/` usando `.venv` y fijando los scripts del host en el **núcleo 0** (`taskset -c 0`).

> **Consejo antes de empezar:** dejá la notebook enchufada y sin suspender la pantalla durante la corrida completa (~50–55 minutos).

---

## Paso 0 — Entrar a la carpeta, activar `.venv` y levantar contenedores

*(Antes chequeamos con `docker ps` que los contenedores estaban apagados, así que primero hay que levantarlos y aplicar `setup_network.sh`.)*

```bash
cd /home/malena/Desktop/TRAFICOFINALNUEVO/parte2_http
source ../.venv/bin/activate
docker compose --profile parte2 up -d && ./setup_network.sh
```

---

## Paso 1 — Prueba rápida de verificación (~3,5 a 4 minutos)

Corre **1 repetición corta** (15 s efectivos + 3 s de warmup) de los 12 puntos (`4 rhos × 3 dists`) para confirmar que `api1` responde sin errores, que $\rho_{\text{cgroup}} < 1$ y que P-K y Lindley ya se ven coherentes:

```bash
taskset -c 0 python3 h2/correr_h2.py --rapido
taskset -c 0 python3 h2/analizar_h2.py --dir results/h2_rapido
cat results/h2_rapido/resumen.md
```

---

## Paso 2 — Corrida completa de H2 (~50 a 55 minutos)

Ejecuta las **24 corridas completas** del enunciado en orden aleatorio:
- Modo `fifo`, $E[D] = 10\,\text{ms}$, $s_0 = 1{,}12\,\text{ms}$ (calibrado en H1)
- $\rho \in \{0.5, 0.7, 0.8, 0.9\} \times \{\text{det}, \text{exp}, \text{h2}~(c^2=4)\} \times 2$ repeticiones
- 120 s efectivos + 10 s de warmup = 130 s por corrida

```bash
taskset -c 0 python3 h2/correr_h2.py
```

*(Si se corta en la mitad, volver a ejecutar el mismo comando saltea las corridas que ya tienen `meta.json` y retoma solo las faltantes.)*

---

## Paso 3 — Analizar y generar tablas, CSV y gráficos finales

```bash
taskset -c 0 python3 h2/analizar_h2.py
cat results/h2/resumen.md
```

Archivos generados en `parte2_http/results/h2/`:
- `resumen.md` — validación del simulador de Lindley, tabla Medido vs P-K vs Lindley, IC 95% por medias por lotes, dos caminos de $\rho$, Ley de Little y chequeo de Poisson.
- `h2_corridas.csv` — métricas detalladas por corrida.
- `h2_fifo_pk.png` — $E[T]$ vs $\rho$ (`det`, `exp`, `h2`) y errores relativos.
- `h2_diagnostico.png` — verificación $\rho_{\text{pedidos}}$ vs $\rho_{\text{cgroup}}$ y gráfico del transitorio (warmup).
