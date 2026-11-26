"""D217 round six: ordinary compose files, as real apps write them (common layouts written from memory: a web app with
Postgres, Redis and a worker, a reverse proxy, an AI app with a GPU and profiles, a Nextcloud-style app with a cron
sidecar, healthchecks, limits...), to show the closed key list refuses nothing ordinary. Each entry: the file, the
files beside it, and ``""`` when it must pass or the words its refusal must contain (a decision made before)."""

from __future__ import annotations

CORPUS: dict[str, tuple[str, dict[str, str], str]] = {
    "web app with Postgres": ("""
services:
  web:
    build: .
    command: gunicorn app.wsgi:application --bind 0.0.0.0:8000
    ports:
      - "8000:8000"
    env_file: .env
    environment:
      DATABASE_URL: postgres://app:app@db:5432/app
      DEBUG: "0"
    depends_on:
      db:
        condition: service_healthy
    restart: unless-stopped
  db:
    image: postgres:16
    environment:
      POSTGRES_USER: app
      POSTGRES_PASSWORD: app
      POSTGRES_DB: app
    volumes:
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U app"]
      interval: 10s
      timeout: 5s
      retries: 5
      start_period: 10s
volumes:
  pgdata:
""", {".env": "SECRET_KEY=dev\n", "Dockerfile": "FROM python:3.12-slim\n"}, ""),

    "Redis and a queue worker": ("""
services:
  api:
    image: ghcr.io/example/api:1.4
    ports: ["3000:3000"]
    environment:
      - REDIS_URL=redis://redis:6379/0
      - NODE_ENV=production
    depends_on: [redis]
  worker:
    image: ghcr.io/example/api:1.4
    command: ["node", "worker.js"]
    environment:
      - REDIS_URL=redis://redis:6379/0
    depends_on:
      - redis
    deploy:
      replicas: 2
      resources:
        limits:
          cpus: "0.50"
          memory: 512M
      restart_policy:
        condition: on-failure
  redis:
    image: redis:7-alpine
    command: redis-server --appendonly yes
    volumes:
      - redis-data:/data
    expose: ["6379"]
volumes:
  redis-data: {}
""", {}, ""),

    "a reverse proxy": ("""
services:
  proxy:
    image: nginx:1.27-alpine
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - ./nginx.conf:/etc/nginx/nginx.conf:ro
      - ./certs:/etc/nginx/certs:ro
    depends_on: [app]
    restart: always
  app:
    image: traefik/whoami
    labels:
      traefik.enable: "true"
      com.example.team: web
""", {"nginx.conf": "events {}\n", "certs/.keep": ""}, ""),

    "an AI app with a GPU and profiles": ("""
services:
  ollama:
    image: ollama/ollama:latest
    volumes:
      - ollama:/root/.ollama
    ports: ["11434:11434"]
    deploy:
      resources:
        reservations:
          devices:
            - driver: nvidia
              count: all
              capabilities: [gpu]
  webui:
    image: ghcr.io/open-webui/open-webui:main
    profiles: ["ui"]
    ports: ["3001:8080"]
    environment:
      OLLAMA_BASE_URL: http://ollama:11434
    depends_on: [ollama]
    volumes:
      - webui:/app/backend/data
  cpu-only:
    image: ollama/ollama:latest
    profiles: ["cpu"]
    gpus: all
volumes:
  ollama: {}
  webui: {}
""", {}, ""),

    "Nextcloud-style with a cron sidecar": ("""
services:
  db:
    image: mariadb:11
    command: --transaction-isolation=READ-COMMITTED --log-bin=binlog --binlog-format=ROW
    restart: always
    volumes:
      - db:/var/lib/mysql
    env_file:
      - db.env
  app:
    image: nextcloud:29-apache
    restart: always
    ports: ["8080:80"]
    volumes:
      - nextcloud:/var/www/html
    environment:
      - MYSQL_HOST=db
    env_file:
      - path: db.env
        required: true
    depends_on: [db]
  cron:
    image: nextcloud:29-apache
    restart: always
    volumes:
      - nextcloud:/var/www/html
    entrypoint: /cron.sh
    depends_on: [db]
volumes:
  db:
  nextcloud:
""", {"db.env": "MYSQL_PASSWORD=x\nMYSQL_DATABASE=nextcloud\n"}, ""),

    "every ordinary service setting": ("""
x-defaults: &defaults
  restart: unless-stopped
  logging:
    driver: json-file
    options:
      max-size: "10m"
      max-file: "3"
services:
  app:
    <<: *defaults
    image: python:3.12-slim
    command: ["python", "-m", "http.server", "8000"]
    init: true
    tty: true
    stdin_open: true
    shm_size: "256m"
    tmpfs:
      - /tmp
      - /run:size=64m
    user: "1000:1000"
    working_dir: /srv
    expose: ["8000"]
    labels:
      - "com.example.role=web"
    environment:
      - PLAIN=1
      - FROM_FILE
    extra_hosts:
      - "api.internal:10.0.0.5"
    dns: [1.1.1.1]
    dns_search: [example.internal]
    hostname: app
    domainname: example.internal
    platform: linux/amd64
    pull_policy: missing
    stop_grace_period: 30s
    stop_signal: SIGTERM
    ulimits:
      nofile:
        soft: 65536
        hard: 65536
      nproc: 4096
    mem_limit: 1g
    cpus: 1.5
    pids_limit: 200
    read_only: false
    cap_drop: [ALL]
    cap_add: [NET_BIND_SERVICE, CHOWN]
    security_opt: ["no-new-privileges:true"]
    healthcheck:
      test: ["CMD", "python", "-c", "print(1)"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 5s
      start_interval: 2s
    ports:
      - target: 8000
        published: "8000"
        protocol: tcp
        mode: host
    volumes:
      - type: bind
        source: ./data
        target: /srv/data
        bind:
          create_host_path: true
      - type: volume
        source: cache
        target: /cache
        volume:
          nocopy: true
      - type: tmpfs
        target: /scratch
        tmpfs:
          size: 1000000
  side:
    <<: *defaults
    image: busybox:1.36
    command: ["sleep", "infinity"]
    depends_on:
      app:
        condition: service_started
        restart: true
    networks:
      backend:
        aliases: [side]
    post_start:
      - command: ["echo", "started"]
    pre_stop:
      - command: ["echo", "stopping"]
networks:
  backend:
    driver: bridge
volumes:
  cache: {}
""", {"data/.keep": ""}, ""),

    "secrets and configs from its own folder": ("""
services:
  db:
    image: postgres:16
    environment:
      POSTGRES_PASSWORD_FILE: /run/secrets/db_password
    secrets: [db_password]
    configs:
      - source: initdb
        target: /docker-entrypoint-initdb.d/init.sql
  app:
    image: python:3.12-slim
    configs:
      - settings
secrets:
  db_password:
    file: ./secrets/db_password.txt
configs:
  initdb:
    file: ./init.sql
  settings:
    content: |
      level=info
""", {"secrets/db_password.txt": "pw\n", "init.sql": "select 1;\n"}, ""),

    "compose watch in development": ("""
services:
  web:
    build:
      context: .
      dockerfile: docker/Dockerfile
      target: dev
      args:
        PYTHON_VERSION: "3.12"
    ports: ["5000:5000"]
    develop:
      watch:
        - action: sync
          path: ./src
          target: /app/src
          ignore: [__pycache__/]
        - action: rebuild
          path: requirements.txt
""", {"docker/Dockerfile": "FROM python:3.12-slim AS dev\n", "src/.keep": "", "requirements.txt": ""}, ""),

    # Decisions made before (kept): each refused for its own reason, never because a key was missing from the list.
    "host-gateway (dropped by the wall, round nine)": ("""
services:
  app:
    image: ghcr.io/open-webui/open-webui:main
    extra_hosts:
      - "host.docker.internal:host-gateway"
""", {}, ""),
    "network_mode host (kept refused, D30)": ("""
services:
  ha:
    image: ghcr.io/home-assistant/home-assistant:stable
    network_mode: host
    volumes:
      - ./config:/config
""", {"config/.keep": ""}, "network_mode host"),
    "a net.* sysctl (allowed, round nine)": ("""
services:
  redis:
    image: redis:7
    sysctls:
      net.core.somaxconn: 1024
""", {}, ""),

    # Round seven, the owner's over-blocking question: each case says what happens now and why.
    "Elasticsearch-style search engine": ("""
services:
  es:
    image: docker.elastic.co/elasticsearch/elasticsearch:8.15.0
    environment:
      - discovery.type=single-node
      - ES_JAVA_OPTS=-Xms512m -Xmx512m
      - bootstrap.memory_lock=true
    ulimits:
      memlock:
        soft: -1
        hard: -1
      nofile:
        soft: 65536
        hard: 65536
    cap_add: [IPC_LOCK]
    volumes:
      - esdata:/usr/share/elasticsearch/data
    ports: ["9200:9200"]
volumes:
  esdata: {}
""", {}, ""),
    "a database asking for its usual powers": ("""
services:
  db:
    image: mysql:8.4
    cap_add: [SYS_NICE]
    security_opt: ["no-new-privileges:true"]
    oom_score_adj: 100
    volumes: [mysql:/var/lib/mysql]
volumes:
  mysql: {}
""", {}, ""),
    "home automation with a USB stick (network_mode host refused)": ("""
services:
  ha:
    image: ghcr.io/home-assistant/home-assistant:stable
    network_mode: host
    devices:
      - /dev/ttyUSB0:/dev/ttyUSB0
    volumes:
      - ./config:/config
""", {"config/.keep": ""}, "network_mode host"),
    "home automation with a USB stick, bridged (device: floor Yes)": ("""
services:
  zigbee:
    image: koenkk/zigbee2mqtt:1.40.0
    devices:
      - /dev/ttyUSB0:/dev/ttyUSB0
    volumes:
      - ./data:/app/data
    ports: ["8080:8080"]
""", {"data/.keep": ""}, "FLOOR:devices"),
    "a media server with her media folder (floor Yes)": ("""
services:
  jellyfin:
    image: jellyfin/jellyfin:10.9.11
    volumes:
      - ./config:/config
      - ../../../media:/media:ro
    ports: ["8096:8096"]
""", {"config/.keep": ""}, "FLOOR:binds a place on this computer outside"),
    "a VPN asking for NET_ADMIN (refused)": ("""
services:
  vpn:
    image: lscr.io/linuxserver/wireguard:latest
    cap_add: [NET_ADMIN, SYS_MODULE]
    volumes: [./config:/config]
""", {"config/.keep": ""}, "power over this computer's Docker"),
    "a debugger asking for SYS_PTRACE (refused)": ("""
services:
  app:
    image: python:3.12-slim
    cap_add: [SYS_PTRACE]
""", {}, "power over this computer's Docker"),
    "a dashboard asking for the Docker engine (refused)": ("""
services:
  portainer:
    image: portainer/portainer-ce:2.21.0
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - portainer:/data
volumes:
  portainer: {}
""", {}, "docker.sock"),
    "NAS storage through a volume driver (refused)": ("""
services:
  app:
    image: nginx:1.27-alpine
    volumes: [nas:/usr/share/nginx/html]
volumes:
  nas:
    driver_opts:
      type: cifs
      o: "username=x,password=y"
      device: "//nas.local/share"
""", {}, "not its own"),
}
