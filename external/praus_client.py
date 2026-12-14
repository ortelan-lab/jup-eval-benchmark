"""Bench v1 wire protocol. Do not put credentials or private route data in errors."""
import base64
import copy
import http.client
import json
import os
import subprocess
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlsplit

from .common import encode, require

BASE = "https://praus-bench-aligned-ai1.vercel.app"
PATH = "/api/chat/compound-pipeline-sync"
LIMIT = 4_000_000
OUTPUT = 32768
TIMEOUT = 780


class ItemError(Exception):
    """A public reason code for an unsuccessful sample."""


class Transport(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def post(url, headers, body, *, with_status=False):
    require(len(body) <= LIMIT, "body too large")
    target = urlsplit(url)
    require(target.scheme == "https" or (target.scheme == "http" and target.hostname == "127.0.0.1"))
    require(target.hostname and not (target.username or target.password or target.fragment or target.query))
    req = urllib.request.Request(url, body, {"Content-Type": "application/json", **headers})
    try:
        try:
            response = urllib.request.build_opener(NoRedirect()).open(req, timeout=TIMEOUT)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read(16_000_001)
            require(len(raw) <= 16_000_000)
            if with_status:
                # A missing API version may return HTML. Only trust the HTTP status.
                try:
                    data = json.loads(raw)
                except ValueError:
                    data = {}
                return response.status, data if isinstance(data, dict) else {}
            if response.status in (401, 403):
                # Authentication failures may return an HTML error page.
                try:
                    data = json.loads(raw)
                except ValueError:
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                data["_grant"] = True
            else:
                data = json.loads(raw)
            if response.status != 200 or data.get("error"):
                data["_failed"] = True
                data["_budget"] = b"BENCH_BUDGET_EXHAUSTED" in raw
                data["_grant"] = data.get("_grant", False) or b"BENCH_GRANT" in raw
                data["_ledger"] = b"BENCH_LEDGER" in raw
            return data
    except (OSError, http.client.HTTPException):
        raise Transport() from None


def image_part(raw, kind="png"):
    require(kind in ("png", "jpeg", "webp"))
    url = "data:image/%s;base64," % kind + base64.b64encode(raw).decode()
    return {"type": "image_url", "image_url": {"url": url}}


def pack(messages, tools, event):
    messages = copy.deepcopy(messages)
    require(messages[0]["role"] == "system" and
            all(m["role"] != "system" for m in messages[1:]))

    def body():
        return encode(dict(eventId=event, agent=dict(version=1, mode="frontier",
                                                     messages=messages, tools=tools))).encode()

    # Keep the initial task and newest complete assistant/tool exchange intact.
    while len(body()) > LIMIT:
        starts = [i for i, m in enumerate(messages) if m["role"] == "assistant"]
        if len(starts) < 2:
            break
        del messages[starts[0]:starts[1]]
    for edge in (2048, 1536, 1024, 768, 512, 256):
        if len(body()) <= LIMIT:
            break
        for m in messages:
            if m["role"] != "user" or not isinstance(m["content"], list):
                continue
            for p in m["content"]:
                if p["type"] != "image_url":
                    continue
                prefix, encoded = p["image_url"]["url"].split(",", 1)
                kind = prefix.split("/")[1].split(";")[0]
                require(kind in ("jpeg", "png", "webp"))
                raw = subprocess.run(["magick", kind + ":-", "-thumbnail", f"{edge}x{edge}>",
                                      "-strip", "-quality", "82", "jpeg:-"],
                                     input=base64.b64decode(encoded, validate=True), timeout=30,
                                     check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     env={"PATH": os.defpath + ":/usr/local/bin"}).stdout
                p.update(image_part(raw, "jpeg"))
    result = body()
    require(len(result) <= LIMIT, "task and latest tool exchange exceed body limit")
    return result


class Client:
    def __init__(self):
        self.url = os.environ.get("PRAUS_BENCH_URL", BASE).rstrip("/")
        require(self.url == BASE or self.url.startswith("http://127.0.0.1:"))
        key, bypass = os.environ["PRAUS_BENCH_KEY"], os.environ["PRAUS_BENCH_BYPASS"]
        require(key.strip() and bypass.strip())
        self.headers = {"Authorization": "Bearer " + key, "x-vercel-protection-bypass": bypass}

    def step(self, messages, tools, metered):
        event = uuid.uuid4().hex
        body = pack(messages, tools, event)
        def send():
            response = post(self.url + PATH, self.headers, body)
            if response.get("_failed"):
                return response
            agent = response["result"]["agent"]
            if "cost_micro_usd" not in agent and "cost_micro_usd" in response:
                agent["cost_micro_usd"] = response["cost_micro_usd"]
            return agent
        return metered(send, event)


def transcript(client, messages, tools, execute, metered):
    for _ in range(64):
        result = client.step(messages, tools, metered)
        msg = result["message"]
        require(msg["role"] == "assistant")
        if result["status"] == "completed":
            require(not msg.get("tool_calls") and isinstance(msg["content"], str))
            return msg["content"]
        require(result["status"] == "requires_action" and msg.get("tool_calls"))
        messages.append(msg)  # Opaque continuation is covered by the server signature.
        images = []
        for call in msg["tool_calls"]:
            fn = call["function"]
            output, parts = execute(fn["name"], json.loads(fn["arguments"]))
            messages.append(dict(role="tool", tool_call_id=call["id"], content=encode(output)))
            images.extend(parts)
        if images:
            messages.append(dict(role="user", content=images))
    raise ItemError("step_limit")
