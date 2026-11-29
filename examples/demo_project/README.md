# Demo project

A small app that fails on purpose, so anyone can watch Tracebook turn errors into deduplicated
tickets. One run reports **15 error events** that are **9 unique bugs**:

| Where | What fails | Events | Tickets |
| --- | --- | --- | --- |
| `config.get_setting` | `KeyError` for two different missing settings | 2 | 1 |
| `stats.average` | `ZeroDivisionError` on an empty list | 3 | 1 |
| `users.load_user` | `KeyError` on `record["name"]` | 2 | 1 |
| `users.load_user` | `KeyError` on `record["email"]` (same function, different bug) | 1 | 1 |
| `orders.process_order` | `ValueError`, reported by `@tracebook.track` | 2 | 1 |
| `orders.charge` | `log.error(...)` with no exception, via the logging handler | 2 | 1 |
| `orders.parse_webhook` | `JSONDecodeError`, via `log.exception(...)` | 1 | 1 |
| `worker._sync_inventory` | `RuntimeError` in a background thread | 1 | 1 |
| `scenarios.crash` | uncaught `ConnectionError`, via `sys.excepthook` | 1 | 1 |

Run it twice and the ticket count stays at 9; only the occurrence counts grow.

## Run it

Start Tracebook (`docker compose up` from the repository root), then:

```bash
pip install -e client/            # from the repository root

# Register the demo project and keep the key (it is shown once)
curl -s -X POST http://localhost:8000/api/v1/projects \
  -H "Content-Type: application/json" -d '{"name": "demo"}'

export TRACEBOOK_URL=http://localhost:8000
export TRACEBOOK_API_KEY=tb_...    # from the response above

cd examples/demo_project
python run_demo.py                 # ends with a deliberate crash (exit code 1)

curl -s "http://localhost:8000/api/v1/tickets?limit=20" | python -m json.tool
```

The same scenarios run in CI: `server/tests/test_demo_gate.py` sends them through the real
client into the API and checks that exactly these 9 tickets come out.
