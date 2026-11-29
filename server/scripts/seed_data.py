"""Sample resolved tickets for ``python -m scripts.seed``.

Fifty bugs of the kind real Python projects hit, spread over three projects, each with a root
cause and a fix written the way you would write them after fixing the bug. Frames are
``(path, function, failing code)``, innermost last. Phase 4's evaluation set paraphrases some of
these, so edit them only to fix mistakes.
"""

from typing import NamedTuple


class SeedTicket(NamedTuple):
    project: str
    exception_type: str
    message: str
    frames: list[tuple[str, str, str]]
    root_cause: str
    fix: str
    days_ago: int
    hours_to_fix: float
    severity: str = "medium"
    commit: str | None = None


WEB = "web-api"
ML = "ml-pipeline"
ETL = "data-etl"

SEED_TICKETS: list[SeedTicket] = [
    # --- web-api: a FastAPI service -------------------------------------------------------
    SeedTicket(
        WEB,
        "KeyError",
        "'REGION'",
        [
            ("app/main.py", "startup", "settings = load_settings()"),
            ("app/settings.py", "load_settings", 'region = os.environ["REGION"]'),
        ],
        "The REGION environment variable was missing from the staging deploy, and settings "
        "read it with os.environ[...] which raises instead of falling back.",
        "Added REGION to the staging env file and switched to a pydantic Settings field with a "
        "default of eu-west-1, so a missing variable is reported clearly at startup.",
        120,
        2,
        "high",
        "a41c9e2",
    ),
    SeedTicket(
        WEB,
        "sqlalchemy.exc.OperationalError",
        '(psycopg.OperationalError) connection to server at "db" (172.18.0.2), port 5432 '
        "failed: Connection refused",
        [("app/db.py", "get_session", "with engine.connect() as conn:")],
        "The API container started before Postgres was accepting connections; depends_on only "
        "waited for the container to start, not for the database to be ready.",
        "Added a pg_isready healthcheck to the db service and depends_on condition: "
        "service_healthy, plus pool_pre_ping=True on the engine.",
        112,
        1.5,
        "critical",
        "77b01fd",
    ),
    SeedTicket(
        WEB,
        "sqlalchemy.exc.IntegrityError",
        'duplicate key value violates unique constraint "uq_users_email"',
        [("app/routes/users.py", "register", "db.commit()")],
        "Sign-up checked for an existing email and then inserted, so two quick double-clicks "
        "raced past the check and the second insert hit the unique constraint.",
        "Removed the pre-check and catch IntegrityError on insert, returning 409 Conflict. The "
        "frontend now disables the button while the request is in flight.",
        105,
        4,
        "medium",
        "c2d9e10",
    ),
    SeedTicket(
        WEB,
        "pydantic_core.ValidationError",
        "1 validation error for OrderOut\ntotal\n  Input should be a valid decimal",
        [("app/routes/orders.py", "get_order", "return OrderOut.model_validate(order)")],
        "Legacy orders have total stored as NULL, and the response model declared total as a "
        "required Decimal.",
        "Backfilled NULL totals from order lines with a migration, made the column NOT NULL and "
        "added a test with a legacy order fixture.",
        99,
        6,
        "medium",
    ),
    SeedTicket(
        WEB,
        "jwt.exceptions.ExpiredSignatureError",
        "Signature has expired",
        [("app/auth.py", "current_user", "payload = jwt.decode(token, KEY, algorithms=[ALG])")],
        "Expired access tokens were not caught, so the route returned 500 instead of 401 and "
        "the frontend never tried its refresh token.",
        "Catch ExpiredSignatureError in current_user and raise HTTPException(401) with a "
        "WWW-Authenticate header; the client refreshes on 401.",
        95,
        1,
        "high",
        "e81aa03",
    ),
    SeedTicket(
        WEB,
        "RuntimeError",
        "Task attached to a different loop",
        [
            ("tests/conftest.py", "client", "async with AsyncClient(app=app) as c:"),
            ("app/cache.py", "get_redis", "await redis.ping()"),
        ],
        "The redis client was created at import time on one event loop, and pytest-asyncio "
        "ran each test on a new loop.",
        "Create the redis client in the FastAPI lifespan and store it on app.state, and set "
        "asyncio_default_fixture_loop_scope = session in pytest config.",
        90,
        3,
        "low",
    ),
    SeedTicket(
        WEB,
        "httpx.ReadTimeout",
        "The read operation timed out",
        [("app/clients/payments.py", "create_charge", "resp = client.post(url, json=body)")],
        "The payment provider's sandbox sometimes takes over 5 seconds, and httpx's default "
        "timeout is 5 seconds with no retry.",
        "Set an explicit timeout of 15 seconds for the charge call, retry once with an "
        "idempotency key, and show the user a pending state instead of an error.",
        86,
        5,
        "high",
        "1f4be7c",
    ),
    SeedTicket(
        WEB,
        "AttributeError",
        "'NoneType' object has no attribute 'email'",
        [("app/routes/orders.py", "send_receipt", "mailer.send(order.customer.email, body)")],
        "Guest checkouts have no customer row, so order.customer is None.",
        "Store the guest email on the order and use order.contact_email, which is set for both "
        "guests and customers.",
        80,
        2,
        "medium",
    ),
    SeedTicket(
        WEB,
        "OSError",
        "[Errno 98] Address already in use",
        [("run.py", "main", 'uvicorn.run("app.main:app", port=8000, reload=True)')],
        "An old uvicorn reload worker kept port 8000 after the terminal was closed.",
        "Killed the stale process (lsof -i :8000) and made run.py read PORT from the "
        "environment so a second instance can use another port.",
        77,
        0.3,
        "low",
    ),
    SeedTicket(
        WEB,
        "sqlalchemy.orm.exc.DetachedInstanceError",
        "Parent instance <User at 0x7f8a2c> is not bound to a Session; lazy load operation of "
        "attribute 'roles' cannot proceed",
        [("app/routes/admin.py", "list_admins", "return [u for u in users if 'admin' in u.roles]")],
        "Users were loaded in a session that closed before the lazy-loaded roles relationship "
        "was read.",
        "Load roles eagerly with selectinload(User.roles) in the query, and set "
        "lazy='raise' on the relationship so this fails in tests instead of production.",
        71,
        3,
        "medium",
        "9d0c2ab",
    ),
    SeedTicket(
        WEB,
        "TypeError",
        "Object of type datetime is not JSON serializable",
        [("app/events.py", "publish", "payload = json.dumps(event)")],
        "Events were serialised with json.dumps, which cannot encode datetime values.",
        "Serialise events through the pydantic model (event.model_dump_json()), which encodes "
        "datetimes as ISO 8601.",
        66,
        1,
        "medium",
    ),
    SeedTicket(
        WEB,
        "redis.exceptions.ConnectionError",
        "Error 111 connecting to localhost:6379. Connection refused.",
        [("app/cache.py", "get_cached", "value = r.get(key)")],
        "Inside Docker, localhost points at the API container itself, not the redis service.",
        "Set REDIS_URL=redis://redis:6379/0 in compose, and made the cache fail open: on a "
        "connection error the request is served without the cache and a warning is logged.",
        60,
        1.5,
        "high",
    ),
    SeedTicket(
        WEB,
        "ValueError",
        "invalid literal for int() with base 10: 'abc'",
        [("app/routes/search.py", "search", 'page = int(request.query_params.get("page", 1))')],
        "The page query parameter was parsed by hand, so bad input raised instead of returning "
        "a 422.",
        "Declared page as a typed query parameter (page: int = Query(1, ge=1)) so FastAPI "
        "validates it.",
        55,
        0.5,
        "low",
    ),
    SeedTicket(
        WEB,
        "PermissionError",
        "[Errno 13] Permission denied: '/app/uploads/avatar.png'",
        [("app/routes/profile.py", "upload_avatar", "with open(dest, 'wb') as f:")],
        "The container runs as a non-root user but the uploads volume was created owned by root.",
        "Create /app/uploads in the Dockerfile and chown it to the app user before switching "
        "USER, so the named volume inherits the right owner.",
        48,
        2,
        "medium",
        "3be8f61",
    ),
    SeedTicket(
        WEB,
        "starlette.requests.ClientDisconnect",
        "ClientDisconnect",
        [("app/routes/uploads.py", "upload", "body = await request.body()")],
        "Mobile clients dropped large uploads mid-request, and reading the full body raised "
        "ClientDisconnect, which was logged as a server error.",
        "Catch ClientDisconnect in the upload route and log it at info level; stream uploads "
        "to disk in chunks instead of reading the whole body.",
        40,
        3,
        "low",
    ),
    SeedTicket(
        WEB,
        "KeyError",
        "'user_id'",
        [("app/middleware.py", "audit_log", 'user = request.session["user_id"]')],
        "The audit middleware assumed every request had a logged-in session, but health checks "
        "and the login page do not.",
        "Use request.session.get('user_id') and record anonymous requests as user None.",
        33,
        0.5,
        "medium",
    ),
    SeedTicket(
        WEB,
        "ssl.SSLCertVerificationError",
        "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer "
        "certificate",
        [("app/clients/geo.py", "lookup", "resp = httpx.get(GEO_URL, params=params)")],
        "The slim Docker image had no CA certificates bundle, so outbound HTTPS could not "
        "verify any server.",
        "Install ca-certificates in the Dockerfile; never disable verification.",
        25,
        1,
        "high",
    ),
    # --- ml-pipeline: training and inference ----------------------------------------------
    SeedTicket(
        ML,
        "torch.cuda.OutOfMemoryError",
        "CUDA out of memory. Tried to allocate 2.00 GiB (GPU 0; 7.79 GiB total capacity)",
        [
            ("train.py", "main", "trainer.fit(model, loader)"),
            ("pipeline/trainer.py", "train_step", "loss = self.model(**batch).loss"),
        ],
        "Batch size 64 with sequence length 512 does not fit on the 8 GB GPU.",
        "Lowered batch size to 16 and used gradient accumulation over 4 steps to keep the "
        "effective batch size at 64; enabled torch.autocast for mixed precision.",
        130,
        3,
        "high",
        "b7e9d24",
    ),
    SeedTicket(
        ML,
        "torch.cuda.OutOfMemoryError",
        "CUDA out of memory. Tried to allocate 512.00 MiB",
        [("pipeline/evaluate.py", "evaluate", "outputs = model(inputs)")],
        "Evaluation ran without torch.no_grad(), so activations for backprop were kept for "
        "every batch.",
        "Wrapped evaluation in torch.inference_mode() and called model.eval(); memory use "
        "dropped by about 60 percent.",
        101,
        1,
        "medium",
    ),
    SeedTicket(
        ML,
        "RuntimeError",
        "Expected all tensors to be on the same device, but found at least two devices, cuda:0 "
        "and cpu!",
        [("pipeline/trainer.py", "train_step", "logits = self.model(x)")],
        "The class-weight tensor for the loss was created on the CPU while the model was on "
        "the GPU.",
        "Register class weights as a buffer on the module (register_buffer) so .to(device) "
        "moves them with the model.",
        94,
        0.8,
        "medium",
    ),
    SeedTicket(
        ML,
        "RuntimeError",
        "mat1 and mat2 shapes cannot be multiplied (32x512 and 768x10)",
        [("pipeline/model.py", "forward", "return self.head(pooled)")],
        "Switched the encoder to a small model with hidden size 512 but the classification "
        "head was still sized for 768.",
        "Read the hidden size from encoder.config.hidden_size when building the head instead "
        "of hard-coding 768.",
        88,
        0.5,
        "medium",
        "0aa3c55",
    ),
    SeedTicket(
        ML,
        "ValueError",
        "Input contains NaN, infinity or a value too large for dtype('float64').",
        [("pipeline/features.py", "fit_scaler", "scaler.fit(X)")],
        "Rows with a zero denominator produced inf in the ratio features.",
        "Compute ratios with np.divide(..., where=den != 0) and fill missing values with the "
        "training median before scaling; added a data check that fails on non-finite values.",
        83,
        4,
        "medium",
    ),
    SeedTicket(
        ML,
        "FileNotFoundError",
        "[Errno 2] No such file or directory: 'checkpoints/best.pt'",
        [("serve.py", "load_model", "state = torch.load(CKPT_PATH, map_location='cpu')")],
        "The checkpoint path was relative, so it depended on the directory the server was "
        "started from.",
        "Resolve CKPT_PATH relative to the project root with pathlib (Path(__file__).parent) "
        "and make it configurable through MODEL_PATH.",
        78,
        0.5,
        "high",
    ),
    SeedTicket(
        ML,
        "_pickle.UnpicklingError",
        "Weights only load failed. Re-running torch.load with weights_only set to False will "
        "likely succeed",
        [("serve.py", "load_model", "state = torch.load(CKPT_PATH, map_location='cpu')")],
        "PyTorch 2.6 made weights_only=True the default, and the old checkpoint pickled the "
        "whole optimizer config object.",
        "Re-saved checkpoints as plain state_dicts (model.state_dict() only) so they load with "
        "weights_only=True; did not turn the safety check off.",
        70,
        2,
        "high",
        "f3c1d88",
    ),
    SeedTicket(
        ML,
        "KeyError",
        "'label'",
        [("pipeline/dataset.py", "__getitem__", 'return row["text"], row["label"]')],
        "The new export renamed the target column from label to target.",
        "Map column names in one place (COLUMNS = {...}) and validate the schema when the "
        "dataset is loaded, so a rename fails fast with a clear message.",
        64,
        1,
        "medium",
    ),
    SeedTicket(
        ML,
        "RuntimeError",
        "DataLoader worker (pid 4121) is killed by signal: Killed.",
        [("pipeline/trainer.py", "fit", "for batch in loader:")],
        "Each of 8 workers held its own copy of a 3 GB in-memory dataframe and the container "
        "hit its memory limit.",
        "Store the dataset as memory-mapped Arrow files, and reduce num_workers to 4.",
        58,
        5,
        "high",
    ),
    SeedTicket(
        ML,
        "OSError",
        "We couldn't connect to 'https://huggingface.co' to load this file",
        [("pipeline/model.py", "build_tokenizer", "AutoTokenizer.from_pretrained(name)")],
        "The CI runner has no internet access and the tokenizer was not cached.",
        "Cache the model directory as a CI artifact and set HF_HUB_OFFLINE=1 in CI.",
        52,
        1,
        "low",
    ),
    SeedTicket(
        ML,
        "ValueError",
        "Found input variables with inconsistent numbers of samples: [1000, 998]",
        [("pipeline/evaluate.py", "report", "f1 = f1_score(y_true, y_pred, average='macro')")],
        "Two rows with empty text were dropped from predictions but not from labels.",
        "Drop empty rows once in the dataset loader so labels and predictions come from the "
        "same filtered frame.",
        46,
        1,
        "medium",
    ),
    SeedTicket(
        ML,
        "RuntimeError",
        "element 0 of tensors does not require grad and does not have a grad_fn",
        [("pipeline/trainer.py", "train_step", "loss.backward()")],
        "The encoder was frozen with requires_grad=False on every parameter, including the "
        "new head.",
        "Freeze only encoder parameters (model.encoder.parameters()) and assert that at least "
        "one parameter requires grad before training.",
        41,
        0.5,
        "medium",
    ),
    SeedTicket(
        ML,
        "IndexError",
        "index out of range in self",
        [("pipeline/model.py", "forward", "emb = self.embedding(input_ids)")],
        "Added special tokens to the tokenizer without resizing the model's embedding matrix.",
        "Call model.resize_token_embeddings(len(tokenizer)) after adding tokens.",
        36,
        2,
        "medium",
        "6c2e9b0",
    ),
    SeedTicket(
        ML,
        "mlflow.exceptions.MlflowException",
        "API request to endpoint /api/2.0/mlflow/runs/create failed with error code 403",
        [("pipeline/tracking.py", "start_run", "mlflow.start_run(run_name=name)")],
        "The tracking server token expired, and runs failed at startup.",
        "Rotated the token in the secret store and made tracking optional: when MLflow is "
        "unreachable the run logs locally and training continues.",
        30,
        1,
        "low",
    ),
    SeedTicket(
        ML,
        "numpy.core._exceptions._ArrayMemoryError",
        "Unable to allocate 11.2 GiB for an array with shape (150000, 10000) and data type float64",
        [("pipeline/features.py", "tfidf", "X = vectorizer.fit_transform(texts).toarray()")],
        "The sparse TF-IDF matrix was densified with toarray().",
        "Keep the matrix sparse end to end (LogisticRegression accepts scipy sparse input) and "
        "cap max_features at 50,000.",
        22,
        1,
        "high",
    ),
    SeedTicket(
        ML,
        "ZeroDivisionError",
        "division by zero",
        [("pipeline/metrics.py", "precision", "return tp / (tp + fp)")],
        "A class with no predictions in a small validation batch gave tp + fp = 0.",
        "Return 0.0 when the denominator is zero, matching sklearn's zero_division=0, and "
        "compute metrics over the whole epoch instead of per batch.",
        15,
        0.5,
        "low",
    ),
    # --- data-etl: scheduled jobs and scrapers --------------------------------------------
    SeedTicket(
        ETL,
        "UnicodeDecodeError",
        "'utf-8' codec can't decode byte 0xe9 in position 1042: invalid continuation byte",
        [("etl/extract.py", "read_vendor_csv", "df = pd.read_csv(path)")],
        "The vendor started sending CSV files encoded as Windows-1252.",
        "Detect the encoding with charset-normalizer before reading, and pass encoding= to "
        "read_csv; unknown encodings fail with the file name in the error.",
        125,
        2,
        "medium",
        "d10f3a7",
    ),
    SeedTicket(
        ETL,
        "pandas.errors.ParserError",
        "Error tokenizing data. C error: Expected 12 fields in line 3077, saw 13",
        [("etl/extract.py", "read_vendor_csv", "df = pd.read_csv(path)")],
        "A free-text column contained unquoted commas.",
        "Asked the vendor to quote fields; meanwhile read with on_bad_lines='warn' and write "
        "skipped lines to a quarantine file for review.",
        117,
        3,
        "medium",
    ),
    SeedTicket(
        ETL,
        "KeyError",
        "\"['customer_id'] not in index\"",
        [("etl/transform.py", "select_columns", "return df[COLUMNS]")],
        "The upstream export renamed customer_id to customerId.",
        "Normalise column names to snake_case right after extraction and validate the schema "
        "with pandera, so a rename fails with a clear message.",
        108,
        1,
        "high",
    ),
    SeedTicket(
        ETL,
        "requests.exceptions.HTTPError",
        "429 Client Error: Too Many Requests for url: https://api.vendor.example/v2/items",
        [("etl/scrape.py", "fetch_page", "resp.raise_for_status()")],
        "The scraper fired requests in a tight loop and hit the API rate limit.",
        "Added exponential backoff that honours the Retry-After header (tenacity), and limited "
        "the job to 5 requests per second.",
        100,
        2,
        "medium",
        "88e2b41",
    ),
    SeedTicket(
        ETL,
        "requests.exceptions.ConnectionError",
        "HTTPSConnectionPool(host='api.vendor.example', port=443): Max retries exceeded with "
        "url: /v2/items (Caused by NameResolutionError)",
        [("etl/scrape.py", "fetch_page", "resp = session.get(url, timeout=10)")],
        "DNS resolution failed during a short network outage on the runner.",
        "Mount an HTTPAdapter with Retry(total=5, backoff_factor=1) on the session so brief "
        "outages are retried.",
        92,
        1,
        "medium",
    ),
    SeedTicket(
        ETL,
        "psycopg.errors.UniqueViolation",
        'duplicate key value violates unique constraint "daily_sales_pkey"',
        [("etl/load.py", "load_daily_sales", "cur.executemany(INSERT_SQL, rows)")],
        "A job retry re-inserted a day that had already been loaded.",
        "Made the load idempotent with INSERT ... ON CONFLICT (day, store_id) DO UPDATE.",
        85,
        1.5,
        "high",
        "4ac7e19",
    ),
    SeedTicket(
        ETL,
        "MemoryError",
        "",
        [("etl/extract.py", "read_events", "df = pd.read_json(path, lines=True)")],
        "A month of event logs (9 GB) was loaded into one dataframe.",
        "Process the file in chunks (chunksize=100_000) and write each chunk to Parquet.",
        79,
        4,
        "high",
    ),
    SeedTicket(
        ETL,
        "ValueError",
        "time data '2026-03-31T24:00:00' does not match format '%Y-%m-%dT%H:%M:%S'",
        [("etl/transform.py", "parse_timestamps", "pd.to_datetime(col, format=FMT)")],
        "One source writes midnight as 24:00:00, which strptime rejects.",
        "Replace T24:00:00 with T00:00:00 plus one day before parsing, with a test for the "
        "edge case.",
        73,
        1,
        "low",
    ),
    SeedTicket(
        ETL,
        "TypeError",
        "can't compare offset-naive and offset-aware datetimes",
        [("etl/schedule.py", "is_due", "return last_run + interval < datetime.now()")],
        "last_run comes from the database as timezone-aware UTC but datetime.now() is naive.",
        "Use datetime.now(UTC) everywhere and added a ruff rule (DTZ) to catch naive datetimes.",
        68,
        0.5,
        "medium",
    ),
    SeedTicket(
        ETL,
        "botocore.exceptions.NoCredentialsError",
        "Unable to locate credentials",
        [("etl/load.py", "upload_to_s3", "s3.upload_file(local, BUCKET, key)")],
        "The cron container did not receive the AWS credentials; only the web container had "
        "them in its env file.",
        "Moved the job to the instance role (no static keys) and documented the required IAM "
        "policy.",
        61,
        2,
        "critical",
    ),
    SeedTicket(
        ETL,
        "json.decoder.JSONDecodeError",
        "Expecting value: line 1 column 1 (char 0)",
        [("etl/scrape.py", "parse_items", "data = resp.json()")],
        "The API returned an HTML maintenance page with status 200.",
        "Check the Content-Type header before parsing and treat a non-JSON response as a "
        "retryable error.",
        54,
        1,
        "medium",
    ),
    SeedTicket(
        ETL,
        "sqlite3.OperationalError",
        "database is locked",
        [("etl/state.py", "save_checkpoint", "conn.execute(UPDATE_SQL, params)")],
        "Two overlapping cron runs wrote to the same SQLite state file.",
        "Added a file lock so only one run executes at a time, and enabled WAL mode.",
        47,
        2,
        "medium",
    ),
    SeedTicket(
        ETL,
        "AssertionError",
        "row count dropped by 38 percent compared to yesterday",
        [("etl/checks.py", "check_row_count", "assert ratio > 0.8, msg")],
        "A vendor file arrived half-written because the job started before the upload finished.",
        "Wait for the vendor's _SUCCESS marker file before reading, and keep the row-count "
        "check as a guard.",
        39,
        3,
        "high",
        "b55d0c6",
    ),
    SeedTicket(
        ETL,
        "subprocess.CalledProcessError",
        "Command '['pg_dump', '-Fc', 'analytics']' returned non-zero exit status 1.",
        [("etl/backup.py", "dump_database", "subprocess.run(cmd, check=True)")],
        "pg_dump 14 refused to dump a Postgres 16 server (client older than server).",
        "Run pg_dump from the postgres:16 image in the backup job so the versions match.",
        31,
        1,
        "high",
    ),
    SeedTicket(
        ETL,
        "pyarrow.lib.ArrowInvalid",
        "Could not convert '12,5' with type str: tried to convert to double",
        [("etl/load.py", "write_parquet", "table = pa.Table.from_pandas(df, schema=SCHEMA)")],
        "A European source uses a comma as the decimal separator.",
        "Parse that source with decimal=',' in read_csv and validate numeric columns before "
        "writing Parquet.",
        24,
        1,
        "medium",
    ),
    SeedTicket(
        ETL,
        "TimeoutError",
        "timed out waiting for lock on table staging.orders",
        [("etl/load.py", "swap_tables", "cur.execute(SWAP_SQL)")],
        "A long-running analyst query held a lock on the staging table during the swap.",
        "Set lock_timeout = '10s' for the swap and retry, and gave analysts a read replica.",
        17,
        2,
        "medium",
    ),
    SeedTicket(
        ETL,
        "KeyError",
        "'price'",
        [("etl/transform.py", "normalise_item", 'item["price"] = float(item["price"])')],
        "Out-of-stock items in the vendor feed omit the price field entirely.",
        "Use item.get('price') and store NULL for out-of-stock items; the schema now allows "
        "a missing price.",
        9,
        0.5,
        "low",
    ),
]
