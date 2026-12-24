# Optional Docker setup

The [backtesting worker](STUDIES.md) and [settlement book](SETTLEMENT.md) run inside the application process. No extra container is required. Set `EDGE_EOD_AUDIT=1` before starting Compose to enable optional end-of-day snapshots. Settlement batches still require manual confirmation.

The default stack uses memory for WebSocket events. See [the Redis overlay](STREAMING.md#optional-compose-overlay) to add a private Redis Streams service. You can also run the full dashboard without Docker using **PaperDesk.cmd**.

Use **PaperDesk.cmd** on Windows for a local Python session. Docker is optional. Choose this setup to demonstrate the dashboard and an isolated PostgreSQL 16 paper account together. You can leave the machine's own PostgreSQL services running.

This configuration starts FastAPI with fictional prices and a separate paper account. It has no published database port. The dashboard binds to the host's loopback address on port 8787. Stop another Edge Desk instance using that port before starting Compose. [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)

## First run

Use Linux containers and Docker Compose 2.23.1 or newer for the inline database initialization script. [Compose configs](https://docs.docker.com/reference/compose-file/configs/)

Run the following in the folder containing `compose.yaml`. The first command works in PowerShell, macOS and Linux shells. Use `python3` where needed. It creates a private `.env` file with two generated passwords. Exclusive creation preserves an existing file. If you already use `.env`, add distinct random values for `EDGE_PG_ADMIN_PASSWORD` and `EDGE_PG_PASSWORD` to it instead. Leave both values private and keep the file out of version control. Shell variables with those names take precedence over the file. [Compose variable interpolation](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/)

```sh
python -c "import os,secrets; f=os.fdopen(os.open('.env',os.O_CREAT|os.O_WRONLY|os.O_EXCL,0o600),'w'); print('EDGE_PG_ADMIN_PASSWORD='+secrets.token_hex(32),file=f); print('EDGE_PG_PASSWORD='+secrets.token_hex(32),file=f); f.close()"
docker compose config --quiet
docker compose up --build --wait
docker compose ps
```

Open [Edge Desk](http://127.0.0.1:8787/) and check the [health endpoint](http://127.0.0.1:8787/api/v1/health). Both containers should be healthy. The database check authenticates with the dedicated application role. The API receives only the application password and applies the database migrations on startup. The Docker build excludes local settings, saved reports, journals and broker tools. [Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/)

## Persistence check

1. Submit a simulated order and record its ID and the resulting balance.
2. Stop the stack with `docker compose down`. Keep the named volume.
3. Run `docker compose up --wait` and refresh the dashboard. Compare the balance and order ID. The dashboard's temporary scanner cache may reset while the paper account persists.

To verify the database user, run the following in PowerShell or a POSIX shell.

```sh
docker compose exec db psql -U edgedesk -d edgedesk -c "SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user"
```

Expect `edgedesk` and `f` for the superuser flag. If startup fails, check `docker compose ps` and `docker compose logs --tail 50`. Avoid sharing raw logs or expanded Compose configuration. The official PostgreSQL image runs initialization scripts on an empty volume only. Preserve the original credentials with the volume. Changing `.env` alone cannot rotate existing database passwords. [PostgreSQL image initialization](https://github.com/docker-library/docs/blob/master/postgres/README.md#initialization-scripts)
