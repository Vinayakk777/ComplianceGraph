# Deployment runbook

Production shape:

```text
Internet :80/:443
      |
   Caddy  (TLS, HTTP basic auth, gzip)      deploy/Caddyfile
      |
   app    (FastAPI/uvicorn :8000)           compose.prod.yaml
      |
   db     (PostgreSQL 16 + pgvector)        internal only
      |
  neo4j   (optional, --profile graph)       internal only
```

PostgreSQL is the canonical store for search, answers, the agent, and the
entire GraphRAG pipeline. Neo4j is an optional read projection used by the
`/graph` explorer and `graph_traverse`; without it those routes degrade and
everything else keeps working.

The app has **no user authentication** and exposes mutating graph endpoints
(`POST /api/graph/reconcile`, `POST /api/graph/graphrag/reconcile`). Caddy
basic auth is therefore part of the deployment, not an optional extra.

## 1. Prerequisites

- VPS with 2 vCPU / 4 GB RAM / 20 GB disk (2 GB is enough without Neo4j).
- Docker Engine + Compose plugin:
  ```bash
  curl -fsSL https://get.docker.com | sh
  sudo usermod -aG docker "$USER"   # re-login
  ```
- DNS `A` record for `DOMAIN` pointing at the server.
- Firewall: allow 22, 80, 443 only:
  ```bash
  sudo ufw allow 22,80,443/tcp && sudo ufw enable
  ```

## 2. First deploy

```bash
git clone <repo-url> /opt/lexgraph
cd /opt/lexgraph

cp .env.production.example .env
# edit .env: DOMAIN, BASIC_AUTH_USER, POSTGRES_PASSWORD, BASIC_AUTH_HASH,
# optionally NEO4J_PASSWORD and GROQ_API_KEY

# bcrypt hash for basic auth (single-quote it in .env):
docker run --rm caddy:2-alpine caddy hash-password --plaintext 'your-password'

docker compose -f compose.prod.yaml up -d --build
docker compose -f compose.prod.yaml logs -f app
```

First start applies `db/migrations/*.sql`, ingests `INGEST_MANIFEST`
(default: 8 synthetic fixtures), and downloads the local embedding model
(`BAAI/bge-small-en-v1.5`, ~130 MB) into the `lexgraph-models` volume. Allow a
few minutes before the app reports healthy.

## 3. Verify

```bash
# app health directly on the host (localhost-only port)
curl -s localhost:8000/health

# through Caddy (will prompt for basic auth)
curl -u admin:your-password https://lexgraph.example.com/health

# graph status: neo4j_reachable=false is expected without the graph profile
curl -u admin:your-password https://lexgraph.example.com/api/graph/status
```

Open `https://lexgraph.example.com/` for search, `/chat`, `/agent`,
`/documents`, and `/graph`.

## 4. Optional: enable the graph explorer (Neo4j)

```bash
# NEO4J_PASSWORD must be set in .env (min 8 characters)
docker compose -f compose.prod.yaml --profile graph up -d neo4j

# project the citation + GraphRAG graphs into Neo4j
docker compose -f compose.prod.yaml exec app \
  python scripts/reconcile_graphrag.py --auto-remediate
docker compose -f compose.prod.yaml exec app \
  python scripts/reconcile_graphrag.py    # expect "is_consistent": true
```

Re-run the reconcile after any GraphRAG pipeline run.

## 5. GraphRAG pipeline in production

Run stages explicitly instead of on every boot:

```bash
docker compose -f compose.prod.yaml exec app \
  python -m app.graphrag.extraction --manifest corpus/manifest.csv
docker compose -f compose.prod.yaml exec app \
  python -m app.graphrag.resolution --no-llm
docker compose -f compose.prod.yaml exec app python scripts/detect_communities.py
docker compose -f compose.prod.yaml exec app python -m app.graphrag.summarize --limit 0
```

Notes:

- With `GROQ_API_KEY` set, extraction/resolution/summaries call Groq. For a
  large corpus prefer `--extractor heuristic` and `--no-llm` to stay offline.
- `GRAPHRAG_MAX_SUMMARIES` caps LLM summary cost per run.
- Project to Neo4j afterwards (step 4).

### Real-India corpus (250 documents, ~9.6k chunks)

```bash
# one-off ingestion (do not put this in the startup command: it is slow)
docker compose -f compose.prod.yaml exec app \
  python -m app.ingest --manifest corpus/real_india/manifest.csv
```

Ingestion is idempotent (SHA-256 skip/update counts), so an interrupted run can
be resumed by re-running the same command. Local embeddings make this the
slowest step (~3-4 chunks/second on a small VPS).

## 6. Operations

```bash
# status / logs
docker compose -f compose.prod.yaml ps
docker compose -f compose.prod.yaml logs -f --tail=200 app

# restart after editing .env
docker compose -f compose.prod.yaml up -d

# update code
git pull
docker compose -f compose.prod.yaml up -d --build

# backups (cron: 15 3 * * *)
./deploy/backup.sh

# restore
gunzip -c backups/lexgraph-YYYY-MM-DD-HHMMSS.sql.gz \
  | docker compose -f compose.prod.yaml exec -T db psql -U lexgraph -d lexgraph
```

- `deploy/backup.sh` writes gzipped `pg_dump` files to `backups/` and keeps 14
  days by default (`BACKUP_DIR`, `RETENTION_DAYS` override). Run
  `chmod +x deploy/backup.sh` once on the server.
- Named volumes: `lexgraph-db`, `lexgraph-models`, `lexgraph-neo4j`,
  `caddy-data`, `caddy-config`. Deleting `lexgraph-db` destroys the corpus.
- Model downloads and ingest happen once per volume, not once per deploy.

## 7. Security checklist

- [ ] `.env` contains real secrets, is not committed, and is `chmod 600`.
- [ ] Only Caddy publishes ports; `db` and `neo4j` have no `ports:` entries.
- [ ] Basic auth is enabled in `deploy/Caddyfile` (the app has no auth).
- [ ] `POST /api/graph/*/reconcile` stays behind the proxy.
- [ ] `GROQ_API_KEY` is treated as a secret; empty means offline heuristics.
- [ ] Backups run on a schedule and are copied off the server.
- [ ] TLS renewal is automatic (Caddy); confirm with `curl -vI https://...`.

Known gaps in the application itself: no multi-user auth, no rate limiting, no
OCR for scanned PDFs, `pytest` still ships in the runtime image, and the graph
page loads Cytoscape from `unpkg.com` (needs egress or a vendored copy).

## 8. Free hosting options ($0)

The app is one Docker service plus a pgvector Postgres, so any free container
host + free Postgres works. Caddy, Neo4j, and persistent volumes are optional;
without Neo4j `/graph` degrades and Postgres GraphRAG still works. The Docker
image itself now runs migrate + ingest + uvicorn on `$PORT`.

### Hugging Face Spaces (free, 16 GB RAM) + Neon (free Postgres)

Best free fit: enough RAM for the embedding model, sleeps only after ~48 h idle.

1. Create a free Neon project (neon.com) and copy the connection string
   (`postgresql://...?sslmode=require`). Neon supports pgvector.
2. Create a Hugging Face Space with SDK **Docker** (public).
3. Prepend the Space metadata to the README in the Space repo:
   ```yaml
   ---
   title: LexGraph
   sdk: docker
   app_port: 8000
   pinned: false
   ---
   ```
   then push this repository to the Space remote.
4. In Space **Settings → Secrets and variables** add `DATABASE_URL`,
   `APP_BASIC_AUTH_USER`, `APP_BASIC_AUTH_PASSWORD`, and optionally
   `GROQ_API_KEY`.
5. First build runs migrate + synthetic ingest + uvicorn automatically.

Notes: disk is ephemeral, so each restart re-downloads the ~130 MB embedding
model; one-off jobs (real corpus, GraphRAG stages) run from the Space terminal.

### Render free web service + Neon

`render.yaml` deploys a free Docker web service; create a Neon/Supabase
database and set `DATABASE_URL` when Render prompts.

- Free instance: 512 MB RAM, no disk, sleeps after ~15 min idle; first request
  is slow (boot + model download).
- Render's own free Postgres expires, so use Neon/Supabase instead.
- Auth uses the app's optional basic auth (`APP_BASIC_AUTH_USER` /
  `APP_BASIC_AUTH_PASSWORD`); `/health` stays public for Render checks.

### Full stack with Neo4j at $0

- Oracle Cloud "Always Free" ARM VM (card needed for identity verification,
  not charged) can run `compose.prod.yaml` with `--profile graph`.
- Or an always-on home PC running `docker compose -f compose.prod.yaml up -d`
  behind a free `cloudflared` quick tunnel.

### Notes

- `db/migrations/001_extensions.sql` runs `CREATE EXTENSION vector`; Neon and
  Supabase support it.
- One-off commands on managed hosts:

  ```bash
  python -m app.ingest --manifest corpus/real_india/manifest.csv
  python -m app.graphrag.extraction --manifest corpus/manifest.csv
  python scripts/detect_communities.py
  python -m app.graphrag.summarize --limit 0
  ```

## 9. Troubleshooting

| Symptom | Check |
|---|---|
| `app` unhealthy / restarting | `logs app`; usually a migration or ingest error, or DB not healthy yet |
| Caddy cannot get a certificate | DNS must already resolve to the server; ports 80/443 open |
| `502` from Caddy | `app` not healthy yet (`docker compose ps`) |
| `neo4j_reachable: false` | graph profile not started; expected if you skipped Neo4j |
| Graph page empty but no error | Neo4j running but not reconciled: run `reconcile_graphrag.py --auto-remediate` |
| Slow first boot | embedding model download + initial ingest |
| `bind: address already in use` | something else on 80/443 or `APP_PORT`; change `APP_PORT` or stop the other service |
