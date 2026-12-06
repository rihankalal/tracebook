from app.services.embeddings import HashingEmbedder
from app.services.fingerprint import Frame
from app.services.retrieval import drop_question_words, reciprocal_rank_fusion
from app.services.text_cleaning import clean_query, trace_keywords, trace_summary

TRACEBACK = """Traceback (most recent call last):
  File "/home/rihan/proj/app/main.py", line 42, in <module>
    run()
  File "/home/rihan/proj/app/config.py", line 7, in get_setting
    return SETTINGS[name]
KeyError: 'region'
"""


def test_traceback_is_reduced_to_the_exception_line() -> None:
    assert clean_query(TRACEBACK) == "KeyError: 'region'"


def test_paths_numbers_and_ids_are_stripped() -> None:
    query = (
        "FileNotFoundError: [Errno 2] No such file or directory: '/data/run_17/config.yaml' "
        "at 0x7f3a2b1c for job 3f2c9a4e-1b2c-4d5e-8f90-123456789abc"
    )
    cleaned = clean_query(query)
    assert cleaned.startswith("FileNotFoundError: [Errno ] No such file or directory")
    for noise in ("/data", "config.yaml", "17", "0x7f3a2b1c", "3f2c9a4e"):
        assert noise not in cleaned


def test_exception_type_and_words_are_kept() -> None:
    cleaned = clean_query(
        "torch.cuda.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB"
    )
    assert cleaned == "torch.cuda.OutOfMemoryError: CUDA out of memory. Tried to allocate GiB"


def test_a_query_that_is_only_noise_is_kept_as_is() -> None:
    assert clean_query("  /etc/hosts  ") == "/etc/hosts"


def test_trace_summary_uses_modules_not_paths() -> None:
    frames = [
        Frame("/usr/lib/python3.12/site-packages/requests/api.py", "get", in_app=False),
        Frame("/home/me/proj/app/main.py", "main", context_line="run()"),
        Frame("/home/me/proj/app/config.py", "get_setting", context_line="return SETTINGS[name]"),
    ]
    summary = trace_summary(frames)
    assert summary == (
        "Call path: main (main) > get_setting (config)\nFailing code: return SETTINGS[name]"
    )
    assert "/home" not in trace_keywords(frames)
    assert trace_summary([]) == ""


def test_question_words_are_dropped_but_identifiers_kept() -> None:
    assert drop_question_words("How did I fix CUDA out of memory last time?") == "CUDA out memory ?"
    assert drop_question_words("KeyError 'region' again") == "KeyError 'region'"


def test_reciprocal_rank_fusion() -> None:
    scores = reciprocal_rank_fusion([[1, 2, 3], [3, 1]], k=60)
    assert scores[1] == 1 / 61 + 1 / 62
    assert scores[3] == 1 / 63 + 1 / 61
    assert scores[2] == 1 / 62
    # Agreement between the two lists beats a single first place.
    assert scores[1] > scores[3] > scores[2]


def test_hashing_embedder_is_deterministic_and_normalised() -> None:
    embedder = HashingEmbedder()
    a, b, c = embedder.embed(["KeyError region config", "KeyError region config", ""])
    assert a == b
    assert len(a) == 384
    assert abs(sum(v * v for v in a) - 1) < 1e-9
    assert abs(sum(v * v for v in c) - 1) < 1e-9  # empty text still gets a unit vector

    def cosine(x: list[float], y: list[float]) -> float:
        return sum(p * q for p, q in zip(x, y, strict=True))

    near, far = embedder.embed(["KeyError missing region key", "CUDA out of memory"])
    assert cosine(a, near) > cosine(a, far)
