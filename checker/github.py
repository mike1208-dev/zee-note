"""
What GitHub says about the PRs and issues in the notes, in the words of a report. The API looks them up (api/github.py)
and the writer uses them in code: they're never sent to the AI service.
"""

from dataclasses import dataclass, field


@dataclass
class Found:
    kind: str  # "pr" or "issue"
    title: str
    status: str  # as a report says it: Merged, Approved, Changes requested, In review, Draft, Closed for a PR; Done, Open, Closed for an issue
    closes: list[str] = field(default_factory=list)  # the issues a PR closes, such as ["131"]


# number -> what GitHub has, or None when the repo has no such number. A number that wasn't looked up isn't in it
Facts = dict[str, "Found | None"]


def pr_status(state: str, merged: bool, draft: bool, review: str | None) -> str:
    if merged:
        return "Merged"
    if state == "CLOSED":
        return "Closed"
    if draft:
        return "Draft"
    return {"APPROVED": "Approved", "CHANGES_REQUESTED": "Changes requested"}.get(review or "", "In review")


def issue_status(state: str, reason: str | None) -> str:
    if state == "CLOSED":
        return "Done" if reason in (None, "COMPLETED") else "Closed"  # "not planned" isn't done
    return "Open"


def from_graphql(node: dict | None) -> Found | None:
    """
    One `issueOrPullRequest` of GitHub's GraphQL answer as a Found, or None when the repo has no such number.
    """
    if not node:
        return None
    if node.get("__typename") == "PullRequest":
        closes = [str(issue["number"]) for issue in (node.get("closingIssuesReferences") or {}).get("nodes") or [] if issue]
        return Found("pr", node.get("title") or "", pr_status(node.get("state", ""), bool(node.get("merged")), bool(node.get("isDraft")), node.get("reviewDecision")), closes)
    return Found("issue", node.get("title") or "", issue_status(node.get("state", ""), node.get("stateReason")))
