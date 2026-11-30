FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    iproute2 \
    iperf3 \
    ethtool \
    iputils-ping \
    traceroute \
    tcpdump \
    procps \
    haproxy \
    python3 \
    python3-pip \
    && pip3 install --no-cache-dir fastapi uvicorn aiohttp numpy \
    && rm -rf /var/lib/apt/lists/*
