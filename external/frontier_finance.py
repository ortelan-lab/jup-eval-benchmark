"""Restricted Finance Agent v2 search surface + Samaya rubric scoring."""
from statistics import mean
from types import SimpleNamespace

from .common import require
from .search_gateway import Contamination, allowed, search
from .official import load

COUNT, K = 220, 1
PINS = {"samaya-ai/frontier-finance": "e90588236c921506d1597dca3be38d917d17bda8",
        "vals-ai/finance-agent-v2": "88867d772a7a4d0e0299985760f3fb338f352c0e"}
DATA = "samaya-ai/FrontierFinance"
TOOLS = "date-bounded filings and news"


def scorer(root):
    return load(root / "prompts.py", {"RubricPrompt"}).RubricPrompt


def schemas(root):
    src = load(root / "tools.py", {"MAX_END_DATE", "TavilyWebSearch", "EDGARSearch"})
    for tool in (src.TavilyWebSearch, src.EDGARSearch):
        for prop in tool.parameters.values():
            prop.pop("default", None)
        params = dict(type="object", properties=tool.parameters, required=tool.required,
                      additionalProperties=False)
        yield dict(type="function", function=dict(name=tool.name, description=tool.description,
                                                   parameters=params))


def grade(official, item, answer, judge):
    labels = []
    for offset in range(0, len(item["rubrics"]), 30):
        batch = [SimpleNamespace(rubric_text=r) for r in item["rubrics"][offset:offset + 30]]
        prompt = official.build_user(item["question"], item["date"], answer, batch)
        raw = judge([dict(role="system", content=official.SYSTEM),
                     dict(role="user", content=prompt)], dict(type="json_object"))
        verdict = official.try_parse(raw)
        require(isinstance(verdict, dict))
        for i in range(len(batch)):
            value = verdict[str(i)]["label"]
            require(type(value) is bool)
            labels.append(int(value))
    return mean(labels)
