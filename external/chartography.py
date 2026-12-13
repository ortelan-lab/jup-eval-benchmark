from .official import load

COUNT, K = 100, 5
PINS = {"surge-ai/chartography": "3f1bf837232d3918c2cc35c6e2418c9e70d2a57b"}
DATA = "surgeai/chartography"
TOOLS = "local Python"


def scorer(root):
    return load(root / "scorer.py", {"JUDGE_PROMPT_TEMPLATE", "RESPONSE_SCHEMA",
                "ParseError", "CriterionVerdict", "_judge_prompt", "_parse_verdict",
                "_parse_criterion", "_scalar_str", "_verdict_passes"})


def grade(official, item, answer, judge):
    prompt = official._judge_prompt(item["question"], item["answer"], answer)
    schema = dict(official.RESPONSE_SCHEMA)
    schema["schema"] = schema.pop("json_schema")
    reply = judge([dict(role="user", content=prompt)],
                  dict(type="json_schema", json_schema=schema))
    verdict = official._parse_verdict(reply)
    return int(all(official._verdict_passes(v["score"]) for v in verdict))
