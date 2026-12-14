"""Shared storage and public-output policy. All money is integer micro-USD."""
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WAVE = ROOT / "results/wave1"
PRIVATE = ROOT / "private"
SYSTEM = "Praus"
USD = 1_000_000
DENY = re.compile(
    r"openai|anthropic|claude|opus|fable|gpt|astra|gemini|google|kimi|moonshot|"
    r"deepseek|glm|fireworks|zhipu|qwen|alibaba|mistral|llama|openrouter|"
    r"vercel|firecrawl|tavily|azure|grok|xai|\b(?:router|meta|o[134]|k[23])\b", re.I)
SECRETS = ("PRAUS_BENCH_URL", "PRAUS_BENCH_KEY", "PRAUS_BENCH_BYPASS",
           "WAVE1_JUDGE_KEY", "WAVE1_SEARCH_KEY")


def require(ok, message="invalid wave-1 input"):
    if not ok:
        raise ValueError(message)


def integer(value, minimum=0):
    require(type(value) is int and value >= minimum, "invalid integer")
    return value


def stamp():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def encode(obj):
    return json.dumps(obj, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, allow_nan=False).encode()).hexdigest()


def file_hash(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def scrub(s):
    for var in SECRETS:
        secret = os.environ.get(var)
        if secret:
            s = s.replace(secret, "[redacted]" + (secret[-4:] if len(secret) > 4 else ""))
    return DENY.sub("[redacted]", s)


def check_public(s):
    require(scrub(s) == s, "private label or credential in output")


def save(path, obj, private=False):
    data = obj if isinstance(obj, str) else json.dumps(obj, indent=2, allow_nan=False)
    if not private:
        check_public(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf8") as f:
        f.write(data + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


# A JSONL record can exceed the buffered writer's chunk size. Serialize the
# whole write and fsync within a process. Run and ledger locks cover processes.
_append_lock = threading.Lock()


def append(path, obj):
    line = encode(dict(obj, system=SYSTEM))
    check_public(line)
    with _append_lock, path.open("a", encoding="utf8") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines()]
