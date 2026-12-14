"""Load only dependency-free definitions from byte-verified publisher files."""
import ast
import hashlib
import json
import logging
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from types import SimpleNamespace
from typing import ClassVar, TypedDict

from .common import require

HASHES = {
    "reward.py": "0d91698c87df6d889339aac36f63ae0966607f169890b0bf8b472b26bfe8138f",
    "prompts.py": "fb4a32270b39423ed2139dad80e15f36e759d4028510ef05c04f169e1eef3396",
    "scorer.py": "e6aa3a9b9c7114074ab495ef4aaf7f4aef1eb9d556f0206176b367dce208646a",
    "tools.py": "d58fc6af24f5b64136671798e0da6ae307710db230f98aa7a8602dd2ad4e232a",
}


def load(path, names=()):
    import __future__
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == HASHES[path.name], "official source drift")
    tree = ast.parse(raw)
    if names:
        def selected(node):
            if isinstance(node, ast.Assign):
                return node.targets[0].id in names
            return getattr(node, "name", None) in names
        tree.body = [n for n in tree.body if selected(n)]
    if path.name == "tools.py":
        # Take the original search descriptions and schemas only. Never import
        # SDK clients, unmetered network code or LLM-backed retrieval.
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                node.bases = []
                node.body = [s for s in node.body if isinstance(s, (ast.Assign, ast.AnnAssign))]
    env = dict(globals(), logger=logging.Logger("discard", logging.CRITICAL + 1),
               JSONSchema=dict, ResponseSchema=dict)
    exec(compile(tree, path.name, "exec", flags=__future__.annotations.compiler_flag), env)
    return SimpleNamespace(**env)
