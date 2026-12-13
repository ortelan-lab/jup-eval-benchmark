"""Wave 1b. Reads only pages in the frozen index."""
from .official import load
from .common import require

COUNT, K = 90, 1
PINS = {"databricks/officeqa": "7b9a3c154ef9fb40215bb67934afc43e6799de16"}
DATA = "databricks/officeqa-pro-v2"
TOOLS = "local pages and parsed text"


def scorer(root):
    return load(root / "reward.py")


def grade(official, item, answer):
    return official.score_answer(item["answer"], answer, tolerance=0.0)


def retrieve(pages, name, args, image):
    if name == "search":
        query = args["query"].casefold()
        return [key for key, page in pages.items()
                if query in (key + " " + page.get("text", "")).casefold()][:50], []
    require(name == "read")
    page = pages[args["page"]]
    return page.get("text", ""), [image(page["image"])]
