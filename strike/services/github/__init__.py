"""GitHub client — unified interface combining all mixins."""

from .client import GitHubClientBase, parse_github_url
from .prs import GitHubPRsMixin
from .releases import GitHubReleasesMixin
from .reviews import GitHubReviewsMixin
from .workflows import GitHubWorkflowsMixin


class GitHubClient(
    GitHubClientBase,
    GitHubPRsMixin,
    GitHubReleasesMixin,
    GitHubReviewsMixin,
    GitHubWorkflowsMixin,
):
    """Unified GitHub client with all functionality.

    Combines base HTTP client with PR, release, review, and workflow operations.
    """

    pass


__all__ = ["GitHubClient", "parse_github_url"]
