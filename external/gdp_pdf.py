"""Wave 1b candidate only. No variant selected and no eligible score."""
from statistics import mean

COUNT, K = 100, 5
TOOLS = "local Python with PDF"


def strict_pass(criteria):
    if not criteria or any(type(x) is not bool for x in criteria):
        raise ValueError("expected a verdict per criterion")
    return int(all(criteria))


def aggregate(runs):
    if len(runs) != K or any(len(run) != COUNT for run in runs):
        raise ValueError("incomplete PDF evaluation")
    return 100 * mean(mean(map(strict_pass, run)) for run in runs)
