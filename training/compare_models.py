"""
Puts the scores of several models side by side, and says whether the trained model meets the goals in the README on
the made-up notes. They come from the same generator as the training notes, so they don't decide the default model:
notes written by hand do (#9).

    python -m training.compare_models untrained trained groq-20b --trained trained --cloud groq-20b

Each name is a scores_<name>.json in data/notes/, made by training.score_notes on the same test notes. The table is in
Markdown, to paste into the issue.
"""

import argparse
import json
from pathlib import Path

from training.make_notes import OUTPUT

# The goals in the README's "Our own AI" table
MOST_SILENT_PER_100 = 2
FIELDS_BEHIND_CLOUD = 5  # points
MOST_SECONDS = 30
ROWS = [
    "notes",
    "readable answers %",
    "tasks found %",
    "right section %",
    "right fields %",
    "blockers found %",
    "invented tasks",
    "reports with a wrong fact and no warning",
    "points to check per report",
    "seconds per report (middle)",
]


def read_scores(name: str, folder: Path = OUTPUT) -> dict:
    path = folder / f"scores_{name}.json"
    if not path.exists():
        raise SystemExit(f"{path} is missing. Make it first: python -m training.score_notes --name {name} ...")
    return json.loads(path.read_text(encoding="utf-8").split("\n")[0])


def table(scores: dict[str, dict]) -> str:
    names = list(scores)
    lines = ["| Measure | " + " | ".join(names) + " |", "| --- |" + " --- |" * len(names)]
    for row in ROWS:
        values = ["" if scores[name].get(row) is None else str(scores[name][row]) for name in names]
        lines.append(f"| {row} | " + " | ".join(values) + " |")
    return "\n".join(lines)


def goals(trained: dict, cloud: list[dict]) -> list[tuple[str, bool]]:
    """
    Each goal of the README, and whether the trained model meets it.
    """
    silent = 100 * trained["reports with a wrong fact and no warning"] / trained["notes"] if trained["notes"] else 100
    best_cloud = max((scores["right fields %"] or 0 for scores in cloud), default=0)
    seconds = trained["seconds per report (middle)"]
    return [
        (f"At most {MOST_SILENT_PER_100} of 100 reports with a wrong fact and no warning ({silent:.1f})", silent <= MOST_SILENT_PER_100),
        (f"Right fields within {FIELDS_BEHIND_CLOUD} points of the best cloud model ({trained['right fields %']} vs {best_cloud})", (trained["right fields %"] or 0) >= best_cloud - FIELDS_BEHIND_CLOUD),
        (f"Under {MOST_SECONDS} seconds per report ({seconds})", seconds is not None and seconds < MOST_SECONDS),
    ]


def report(scores: dict[str, dict], trained: str, cloud: list[str]) -> str:
    different = {scores[name]["notes"] for name in scores}
    lines = [table(scores), ""]
    if len(different) > 1:
        lines += [f"Warning: the models were scored on different numbers of notes ({', '.join(map(str, sorted(different)))}). Score them on the same notes.", ""]
    met = goals(scores[trained], [scores[name] for name in cloud])
    lines += [f"- [{'x' if ok else ' '}] {goal}" for goal, ok in met]
    missed = sum(not ok for _, ok in met)
    result = "meets every goal" if not missed else f"misses {missed} goal{'' if missed == 1 else 's'}"
    lines += ["", f"On the made-up notes, the trained model {result}. Notes written by hand decide the default model."]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="+", help="names of the scores files, in the order of the columns")
    parser.add_argument("--trained", required=True, help="the trained model's name")
    parser.add_argument("--cloud", nargs="+", required=True, help="the cloud models' names")
    args = parser.parse_args()
    if args.trained not in args.names or not set(args.cloud) <= set(args.names):
        parser.error("--trained and --cloud must be among the names")
    print(report({name: read_scores(name) for name in args.names}, args.trained, args.cloud))


if __name__ == "__main__":
    main()
