# Docker Compose Operations

The complete setup is documented in [README.md](README.md). This file is the
short operator command reference.

## Configure

```bash
cp .env.example .env
```

Set `JWT_SECRET`, the RDS connection values (`DATABASE_URL` or `DB_HOST`,
`DB_USER`, `DB_PASSWORD`, `DB_NAME`, `DB_SSLMODE=require`), and the other values
described in the README. Never commit `.env`.

For local development only, Compose can inject a dedicated CloudCost operator
AWS identity through `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and optional
`AWS_SESSION_TOKEN`. These must never be customer credentials. The backend uses
them only to assume `CloudCostBackendRole`, then assumes customer roles.

Production must remove static AWS keys and attach `CloudCostBackendRole` to the
backend workload.

## Start

Against Amazon RDS:

```bash
docker compose up -d --build
docker compose ps
```

Fully local (no RDS) — adds a Postgres container:

```bash
DB_HOST=postgres DB_USER=postgres DB_PASSWORD=postgres DB_SSLMODE=disable \
  docker compose --profile local-db up -d --build
```

- Application: <http://localhost:5173>
- FastAPI: <http://localhost:8000>
- OpenAPI: <http://localhost:8000/docs>

## Verify

```bash
docker compose exec -T backend python -c \
"import boto3; print(boto3.client('sts').get_caller_identity())"

curl -s localhost:8000/api/health   # {"status":"ok"} means the RDS pool connected
```

## Logs

```bash
docker compose logs -f backend
docker compose logs -f frontend
```

AWS SDK causes appear in backend logs. Frontend logs only show Nginx proxy
status codes.

## Recreate after environment/code changes

```bash
docker compose up -d --build --force-recreate backend frontend
```

If an old backend contains stale environment variables:

```bash
docker compose rm -sf backend
docker compose up -d --build backend
```

The backend container is stateless. Data lives in RDS (or in the named volume
with the local-db profile).

## Stop

```bash
docker compose down
```

`docker compose down` retains `postgres_data` (local-db profile). This command
permanently deletes local database data and must only be used intentionally:

```bash
docker compose down -v
```
