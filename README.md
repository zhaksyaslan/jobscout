# Jobscout

Local Telegram vacancy search with date and keyword filters, saved results,
resume PDFs, recipient verification and manually approved applications.
Russian and English UI. All application data stays on the machine running it.

## Docker

Requires Docker Engine with Compose.

```sh
cp .env.example .env
# Fill TELEGRAM_API_ID and TELEGRAM_API_HASH locally.
docker compose build
docker compose run --rm auth
docker compose up -d web
```

Enter the Telegram phone number, login code and 2FA password only in the local
interactive auth command. Do not share the session or the credentials file.
Open http://127.0.0.1:8000/. Set JOBSCOUT_PORT in .env to change the host port.

```sh
docker compose logs --tail=50 web
docker compose down
```

`down` preserves the named volume. `down -v` deletes stored sessions, resumes,
searches and applications; do not use it unless you intend to delete those data.

## Data separation

- `.env` is a Compose secret mounted at runtime; it is not copied into the image.
- `app_data` is a local Docker volume containing SQLite, resumes and the
  Telegram session under `/app/data`.
- The web port binds to `127.0.0.1` only. No internet-facing deployment is included.
- Containers run as UID/GID 10001 with a read-only root filesystem.
- `.gitignore` and the Docker build allowlist exclude credentials and user data.
- A private GitHub repository stores source code only; it is not a data backup.

Docker volumes and Compose secret source files are not encrypted by this project.
Anyone with Docker/host administrative access can access them. Keep local backups
private; inspect logs before sharing them because Telegram errors can contain IDs.

## MCP in Docker

```sh
docker compose run --rm -T mcp
```

Use that command as the stdio MCP server command in your client. It shares the
same data volume and session lock. Run only one web backend per data volume.

## Existing local installation

Docker uses a separate data volume by default. Existing local `.env`, root
`telegram.session` and `data/` are never uploaded or added to the image.
For local migration, stop the Python web server before copying SQLite/session
files. With the image built, populate the volume locally:

```sh
docker compose create web
# Substitute the container ID returned by docker compose ps -a -q web.
docker cp data/. CONTAINER_ID:/app/data/
docker cp telegram.session CONTAINER_ID:/app/data/telegram/telegram.session
docker compose run --rm --user 0 --cap-add CHOWN auth sh -c 'chown -R 10001:10001 /app/data'
docker compose up -d web
```

Skip missing paths on a new installation. Never run local auth/MCP and Docker
against separate copies of the same session at the same time. After migration,
use the Docker installation consistently.

## Tests

```sh
docker build --target test -t jobscout:test .
docker run --rm --network none --tmpfs /app/data:uid=10001,gid=10001 jobscout:test
```

Tests use temporary databases and mocked Telegram clients. They do not send
messages. For host development, Python 3.14+ and Node.js are sufficient:

```sh
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -q
node tests/test_i18n.cjs
node tests/test_validation.cjs
```

Before publishing:

```sh
python scripts/check_publish.py
```

## Scope

The vacancy classifier is heuristic. Review the recipient, message and resume
before sending. No background bulk sending is implemented. Unknown delivery
results block retries until manually reviewed in Telegram.

Detailed implementation notes are in `docs/`.
