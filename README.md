# Trabajo Final — Tráfico 2026

Evaluación experimental y contraste con modelos analíticos de control de congestión TCP (Parte 1) y sistemas de colas HTTP con balanceo de carga (Parte 2) sobre una red emulada con contenedores Docker, `tc` (`netem` / `tbf`) y aislamiento de CPU mediante `cgroups v2`.

---

## 1. Requisitos del entorno

* **Sistema operativo:** Linux con `cgroups v2` habilitado.
* **Hardware recomendado:** 8 núcleos de CPU y 8 GB de RAM.
* **Software:** Docker Engine, Docker Compose v2 y Python 3.11 o superior.
* **Módulo TCP BBR:** debe estar cargado en el kernel del host antes de iniciar la Parte 1:

      sudo modprobe tcp_bbr

---

## 2. Asignación de núcleos de CPU

La configuración por defecto en `compose.yaml` y `.env` aísla cada componente en un núcleo dedicado:

| Núcleo | Componente | Rol |
| :---: | :--- | :--- |
| **0** | Host / Análisis | Sistema operativo, runner y scripts de análisis (`taskset -c 0`) |
| **1** | `r_wan`, `r_bn` | Routers de retardo/pérdida (`netem`) y cuello de botella (`tbf`) |
| **2** | `cli` / `gen` | Cliente `iperf3` (Parte 1) o generador de carga Poisson (Parte 2) |
| **3** | `lb` | Balanceador HAProxy (Parte 2) |
| **4 – 7** | `api1` .. `api4` | Servidores FastAPI aislados (1 núcleo por réplica) |

*(En máquinas con menos de 8 núcleos, editar las variables `CPU_*` en `.env` antes de levantar los contenedores).*

---

## 3. Instalación del entorno Python

Desde la raíz del repositorio, crear el entorno virtual e instalar las dependencias fijadas:

    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt

---

## 4. Reproducción — Parte 1: TCP (`T1` a `T4`)

1. **Levantar la topología de Parte 1 y configurar rutas/interfaces:**

       docker compose --profile parte1 up -d --build
       ./setup_network.sh

2. **Ejecutar los experimentos (desde cada carpeta en `parte1/`):**

       cd parte1/T1 && python3 correr_t1.py
       cd ../T2 && python3 correr_t2.py
       cd ../T3 && python3 correr_t3.py
       cd ../T4 && python3 correr_t4.py
       cd ../..

3. **Generar tablas y gráficos de análisis (fijado al núcleo 0):**

       taskset -c 0 python3 parte1/T1/analizar_t1.py
       taskset -c 0 python3 parte1/T2/analizar_t2.py
       taskset -c 0 python3 parte1/T3/analizar_t3.py
       taskset -c 0 python3 parte1/T4/analizar_t4.py

4. **Bajar los contenedores de Parte 1 antes de pasar a Parte 2:**

       docker compose --profile parte1 down

---

## 5. Reproducción — Parte 2: Colas HTTP (`H1` a `H5`)

1. **Levantar los contenedores de Parte 2 (`gen`, `lb`, `api1..api4` y routers):**

       docker compose --profile parte2 up -d --build
       ./setup_network.sh

2. **Ejecutar las corridas de cada experimento:**

       python3 parte2/h1/correr_h1.py
       python3 parte2/h2/correr_h2.py
       python3 parte2/h3/correr_h3.py
       python3 parte2/h4/correr_h4.py
       python3 parte2/h5/correr_h5.py

3. **Ejecutar el análisis estadístico y simulaciones de traza (en núcleo 0):**

       taskset -c 0 python3 parte2/h1/analizar_h1.py
       taskset -c 0 python3 parte2/h2/analizar_h2.py
       taskset -c 0 python3 parte2/h3/analizar_h3.py
       taskset -c 0 python3 parte2/h4/analizar_h4.py
       taskset -c 0 python3 parte2/h5/analizar_h5.py

4. **Detener la infraestructura al finalizar:**

       docker compose --profile parte2 down

---

## 6. Estructura del repositorio

    ├── compose.yaml          # Definición de redes, perfiles (parte1 / parte2) y cpuset
    ├── .env                  # Asignación de núcleos por contenedor
    ├── Dockerfile            # Imagen base con herramientas de red y Python
    ├── setup_network.sh      # Configuración de ruteo, sysctl y desactivación de offloads
    ├── requirements.txt      # Dependencias Python del entorno de análisis y ejecución
    ├── app/                  # Servicio FastAPI (FIFO/PS) y generador de carga abierto
    ├── config/               # Scripts de configuración de routers y colas tc
    ├── parte1/               # Scripts de corrida y análisis de TCP (T1–T4)
    └── parte2/               # Scripts de corrida, análisis y resultados de HTTP (H1–H5)
