# tracebook-client

Python client for [Tracebook](../README.md). It reports exceptions to the Tracebook API from a
background thread, so your project keeps running even when Tracebook is down. No dependencies
beyond the standard library; Python 3.11+.

```bash
pip install -e client/       # from a checkout of the Tracebook repository
```

## Three ways to capture

```python
import logging
import tracebook_client as tracebook

# 1. Global capture: hooks sys.excepthook and threading.excepthook.
tracebook.init("http://localhost:8000", "tb_...", environment="production")


# 2. A decorator: reports the exception, then re-raises it. Works on async functions too.
@tracebook.track
def import_orders(path): ...


@tracebook.track(context={"job": "nightly-import"})
async def sync(): ...


# 3. A logging handler for ERROR and CRITICAL records.
logging.getLogger().addHandler(tracebook.TracebookHandler())
```

And for errors you handle yourself:

```python
try:
    charge(order)
except PaymentError:
    tracebook.capture_exception(context={"order_id": order.id})
```

`init()` with no arguments reads `TRACEBOOK_URL`, `TRACEBOOK_API_KEY` and, optionally,
`TRACEBOOK_ENVIRONMENT` and `TRACEBOOK_PROJECT_ROOT`. If no URL or key is set, the client stays
disabled and every call is a no-op, so the same code runs with or without Tracebook.

## What it promises

- **Never blocks.** Events go into a bounded queue (100 by default) and a daemon thread posts
  them. A full queue drops new events rather than waiting.
- **Gives up fast.** Each request times out in under two seconds (`timeout`, capped at 1.9 s).
  At interpreter exit the client waits at most that long to deliver an uncaught crash.
- **Never raises.** Failures are logged on the `tracebook_client` logger, at most one warning
  a minute, and the event is discarded.
- **Scrubs secrets.** Values under keys like `password`, `token`, `api_key`, `authorization`,
  `cookie` and `secret` are replaced with `[REDACTED]`, and messages, stack traces and source
  lines are searched for `key=value` pairs, bearer tokens, URL credentials, JWTs, private key
  blocks and common key formats (AWS, GitHub, Slack, `sk-...`, Tracebook). Add your own keys
  with `init(..., sensitive_keys=["ssn"])`. The server scrubs again before storing.
- **Reports each exception once.** An exception reported by `@track` is not reported again
  when it reaches `sys.excepthook`.

## Project root

`project_root` (default: `TRACEBOOK_PROJECT_ROOT`, then the current directory) decides which
frames are your code. Their paths are sent relative to it, so the same bug gets the same
fingerprint on every machine. Frames under `site-packages` and the standard library are marked
as library frames and do not count toward the fingerprint.
