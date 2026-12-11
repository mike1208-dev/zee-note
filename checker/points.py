import re

from checker.report import LOCAL_OFF
from checker.result import PASS, SKIP
from checker.writer import TO_FILL_IN

AI_OFF = "AI checks are turned off."  # the message of run_checks
NOT_POINTS = (AI_OFF, LOCAL_OFF)  # rules skipped on purpose, not something the person can fix

# The rules that look at the same thing as a question
SAME_POINT = {"status_or_result": "What is the status", "concrete_tasks": "What exactly", "terms_explained": "A reader who", "real_blockers": "Do you have any blockers"}


# The writer's question that asks for each part still to fill in
FILL_IN_ASKS = dict(zip(TO_FILL_IN, (("What did you do yesterday?", "What will you do today?"), ("Do you have any blockers?",), ("What is the title of:",))))


def _asked(text: str, questions: list[str]) -> bool:
    """
    Whether the text is about parts still to fill in, and an open question asks for each of them.
    """
    parts = [part for part in TO_FILL_IN if part in text]
    return bool(parts) and all(any(question.startswith(FILL_IN_ASKS[part]) for question in questions) for part in parts)


def points_to_check(questions: list[str], results, edited: bool) -> list[str]:
    """
    The questions and the failed rules, with each point only once.
    """
    points, skipped = list(questions), {}
    for result in results:
        if _asked(f"{result.message} {result.where}", questions):
            continue  # such as a missing title, which an open question already asks for
        same = [point for point in points if result.rule_id in SAME_POINT and point.startswith(SAME_POINT[result.rule_id])]
        if result.status == PASS and edited:  # the edits answered it
            points = [point for point in points if point not in same]
        elif result.status == SKIP and result.message not in NOT_POINTS:
            skipped.setdefault(result.message, []).append(result.title)
        elif result.status != PASS and result.message not in NOT_POINTS and not same:
            points.append(" ".join(f"{result.title}: {result.message} {result.where}".split()))
    # the same reason for several rules is one point
    return points + [f"{len(titles)} rule{'' if len(titles) == 1 else 's'} not checked. {reason}" for reason, titles in skipped.items()]


# The writer's questions that list what they ask about, so that each item can be answered on its own
ASKS = (
    "What is the title of:",
    "What exactly was done, or will be done?",
    "Your notes say both that this is finished and that it isn't. Which is right?",
    "What is the status (Done or In progress)?",
    "What is the status of the PR (for example Merged or In review)?",
    "Which task is this status for? It matches none in the report:",
    "Which issue is this PR for?",
    "Which issue is this for?",
    "Is this right? It isn't clearly in your notes:",
    "Is this a plan, or is it done already?",
    "Is this a blocker?",
    "Your notes say this PR is merged, but GitHub says it isn't. Which is right?",
    "This is finished on GitHub already. Is it still a plan for today?",
    "This PR is under another issue in your notes. Which issue is it for?",
    "Write this in English:",
    "This looks like older work, so it isn't in the report. Should it be?",
    "These plans are for later, so they aren't in the report. Should they be?",
    "These remarks were left out of the report:",
    "This part of your notes may be missing in the report:",
    "A reader who isn't technical may not know:",
)


def split_point(point: str) -> dict:
    """
    The question and the items it lists. A point that isn't one of these questions has no items.
    """
    for ask in ASKS:
        if point.startswith(ask + " "):
            joiner = ", " if ask.startswith("A reader") else "; "
            return {"ask": ask, "items": [item.strip() for item in point[len(ask) :].split(joiner) if item.strip()]}
    return {"ask": point, "items": []}


EXACT = "What exactly was done, or will be done?"


def vague_asks(questions: list[str], results, tasks: list[str]) -> list[str]:
    """
    The questions, with the tasks a failed concrete_tasks rule quotes asked about as the writer asks: "What exactly was
    done, or will be done?". So a vague task is fixed in step 2, before the report, and not only found after it.
    """
    said = " ".join(f"{result.message} {result.where}" for result in results if result.rule_id == "concrete_tasks" and result.status not in (PASS, SKIP))
    # each task looked for in quotes, as it is: a task with an apostrophe, "Update the user's settings", is quoted too
    found = [task for task in tasks if task.strip(" .") and re.search(rf"(?i)['\"‘“]{re.escape(task.strip(' .'))}\.?['\"’”]", said)]
    if not found:
        return questions
    old = next((question for question in questions if question.startswith(EXACT + " ")), None)
    items = split_point(old)["items"] if old else []
    new = f"{EXACT} {'; '.join(dict.fromkeys([*items, *found]))}"
    return [new if question == old else question for question in questions] if old else [*questions, new]
