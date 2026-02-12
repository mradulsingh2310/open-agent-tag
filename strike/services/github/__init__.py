"""GitHub client — unified interface combining all mixins."""

from .client import GitHubClientBase, parse_github_url
from .prs import GitHubPRsMixin
from .releases import GitHubReleasesMixin
from .workflows import GitHubWorkflowsMixin


class GitHubClient(
    GitHubClientBase,
    GitHubPRsMixin,
    GitHubReleasesMixin,
    GitHubWorkflowsMixin,
):
    """Unified GitHub client with all functionality.

    Combines base HTTP client with PR, release, and workflow operations.
    """

    pass


__all__ = ["GitHubClient", "parse_github_url"]
