"""GitHub client — unified interface combining all mixins."""

from .auth import GitHubAppAuth
from .client import GitHubClientBase, parse_github_url
from .git_api import FileChange, GitHubGitAPIMixin
from .prs import GitHubPRsMixin
from .releases import GitHubReleasesMixin
from .reviews import GitHubReviewsMixin
from .workflows import GitHubWorkflowsMixin


class GitHubClient(
    GitHubClientBase,
    GitHubGitAPIMixin,
    GitHubPRsMixin,
    GitHubReleasesMixin,
    GitHubReviewsMixin,
    GitHubWorkflowsMixin,
):
    """Unified GitHub client with all functionality.

    Combines base HTTP client with Git Data API, PR, release, review,
    and workflow operations.
    """

    pass


__all__ = ["FileChange", "GitHubAppAuth", "GitHubClient", "parse_github_url"]
