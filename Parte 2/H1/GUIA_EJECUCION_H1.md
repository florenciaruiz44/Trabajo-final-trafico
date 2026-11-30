# Guía de Ejecución — H1 (Caracterización del servicio HTTP)

Todo se ejecuta desde la carpeta `parte2_http/` usando el entorno virtual `.venv` del proyecto y fijando los scripts del host en el **núcleo 0** (`taskset -c 0`) para no interferir con los contenedores (`CPUs 2, 4, 6, 8, 10, 12, 14`).

> **Consejo antes de empezar:** dejá la notebook enchufada y con el mismo plan de energía durante toda la corrida para que la frecuencia de CPU no cambie entre repeticiones.

---

## Paso 0 — Entrar a la carpeta y activar `.venv`

```bash
cd /home/malena/Desktop/TRAFICOFINALNUEVO/parte2_http
source ../.venv/bin/activate
```

Verificar que los contenedores de Parte 2 estén activos (si reiniciaste la PC, levantá el perfil y la red):

```bash
docker ps --format "table {{.Names}}\t{{.Status}}"
```

*(Si no aparecen `r_wan`, `r_bn`, `gen`, `lb`, `api1..api4`, corré:)*
```bash
docker compose --profile parte2 up -d && ./setup_network.sh
```

---

## Paso 1 — Prueba rápida de verificación (~20 segundos)

Corre **1 repetición** con 40 pedidos (20 de calentamiento + 20 válidos) para comprobar que todo funciona sin errores antes de lanzar las 45 corridas completas:

```bash
taskset -c 0 python3 h1/correr_h1.py --rapido
```

Analizar la prueba rápida:

```bash
taskset -c 0 python3 h1/analizar_h1.py --dir results/h1_rapido
cat results/h1_rapido/resumen.md
```

---

## Paso 2 — Corrida completa de H1 (~4 a 5 minutos)

Ejecuta las **45 corridas completas** en orden aleatorio reproducible:
- **Serie `demanda`:** `D ∈ {0, 1, 2, 5, 10, 20} ms × {fifo, ps} × 3 reps` (36 corridas, 220 pedidos c/u → 200 válidos).
- **Serie `cupo`:** `cupo ∈ {100, 50, 25}% × 3 reps` con `D = 10 ms` en `fifo` (9 corridas, 220 pedidos c/u → 200 válidos).

```bash
taskset -c 0 python3 h1/correr_h1.py
```

*(Si se interrumpe, volver a ejecutar el mismo comando retoma solo las corridas que faltan porque saltea las que ya tienen `meta.json`.)*

---

## Paso 3 — Generar tablas, CSVs y gráficos finales

```bash
taskset -c 0 python3 h1/analizar_h1.py
cat results/h1/resumen.md
```

Archivos generados en `parte2_http/results/h1/`:
- `resumen.md` — tablas con IC 95% (t de Student), regresiones lineales, $s_0$, $c_0$ y explicación de CFS.
- `h1_demanda.csv` y `h1_cupo.csv` — datos por corrida.
- `h1_demanda.png` y `h1_cupo_cfs.png` — gráficos listos para el informe.
