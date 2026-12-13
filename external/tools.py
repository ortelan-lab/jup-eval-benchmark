"""Native tool execution. Agent arguments never select paths, commands or endpoints."""
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from . import frontier_finance as finance, officeqa
from .common import append, digest, encode, require, scrub, stamp
from .plan import asset
from .praus_client import image_part, post


def schema(name, field, description):
    params = dict(type="object", properties={field: {"type": "string"}}, required=[field],
                  additionalProperties=False)
    return dict(type="function", function=dict(name=name, description=description, parameters=params))


def sandbox(image, paths, code):
    """Give the isolated interpreter copies of this item's images only."""
    require(isinstance(code, str) and len(code) <= 64000)
    with tempfile.TemporaryDirectory() as tmp:
        os.chmod(tmp, 0o755)
        for i, path in enumerate(paths):
            target = Path(tmp) / ("image%d" % i)
            shutil.copyfile(path, target)
            target.chmod(0o444)
        cmd = ["docker", "run", "--rm", "--pull=never", "--network=none",
               "--read-only", "--user=65534:65534", "--cap-drop=ALL",
               "--security-opt=no-new-privileges", "--pids-limit=32", "--memory=512m",
               "--cpus=1", "--tmpfs=/tmp:size=32m,noexec,nosuid", "--workdir=/tmp",
               "--mount", "type=bind,src=" + tmp + ",dst=/input,readonly", "-i",
               "--entrypoint=/bin/sh", image, "-c",
               "timeout -k 1 25 python3 -I - 2>&1 | head -c 16000"]
        result = subprocess.run(cmd, input=code.encode(), timeout=35, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, check=True, env={"PATH": os.environ["PATH"]})
        return result.stdout.decode(errors="replace")


def gateway(url, key, body):
    return post(url, {"Authorization": "Bearer " + os.environ[key]}, encode(body).encode())


class Tools:
    def __init__(self, job, slot, item):
        self.job, self.slot, self.item = job, slot, item
        self.paths = [asset(job.root, p) for p in item.get("images", [])]
        if job.mod is finance:
            self.schemas = list(finance.schemas(job.root))
        elif job.mod is officeqa:
            self.schemas = [schema("search", "query", "Find local pages by name or text"),
                            schema("read", "page", "Read a local page and its image")]
        else:
            self.schemas = [schema("python", "code", "Run isolated Python. Images in order at "
                                   "/input/image0, /input/image1, etc. Print to return results.")]

    def image(self, name):
        path = asset(self.job.root, name)
        return image_part(path.read_bytes(), path.suffix[1:].lower().replace("jpg", "jpeg"))

    def execute(self, name, args):
        job = self.job
        spec = next(s["function"]["parameters"] for s in self.schemas if s["function"]["name"] == name)
        require(set(spec["required"]) <= args.keys() <= spec["properties"].keys())
        if job.mod is finance:
            cfg = job.cfg["search"]
            def request(payload):
                event = uuid.uuid4().hex
                def send():
                    return gateway(cfg["url"], "WAVE1_SEARCH_KEY", dict(payload, event=event))
                return job.meter.call(self.slot, "search", send, event)["results"]

            def audit(url, status):
                from urllib.parse import urlsplit
                parsed = urlsplit(url)
                public = (parsed.scheme + "://" + (parsed.hostname or "") + parsed.path)
                append(job.dir / "urls.jsonl", dict(slot=self.slot, utc=stamp(), url=scrub(public),
                                                    sha256=digest(url), status=status))
            return finance.search(cfg, name, args, self.item["date"], request, audit)
        if job.mod is officeqa:
            return officeqa.retrieve(job.data["pages"], name, args, self.image)
        return sandbox(job.cfg["sandbox"], self.paths, args["code"]), []
