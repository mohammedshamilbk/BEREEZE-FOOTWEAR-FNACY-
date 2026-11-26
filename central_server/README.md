# Central Server (`central_server/`)

Central **Flask + SQLAlchemy + PostgreSQL** aggregation server and **Chart.js** Admin Dashboard for multi-branch **Bereeze Footwear Fancy** POS terminals.

## Local Development

```bash
cd central_server
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python run.py
```

Open **http://127.0.0.1:5000** (default seeded dev admin: `admin` / `Admin@2026!`).

## Production Stack (`Docker Compose`)

```bash
cp .env.example .env
# Edit .env with strong secrets, PostgreSQL credentials, and ADMIN password
# Update server_name in deploy/nginx.conf and issue Let's Encrypt certs
docker compose -f docker-compose.prod.yml up -d --build
```

## Tests

Run from the repository root:

```bash
python -m unittest discover -s central_server/tests -p "test_*.py" -v
```
