"""GitHub client — unified interface combining all mixins."""

from .auth import GitHubAppAuth
from .checks import GitHubChecksMixin
from .client import GitHubClientBase, parse_github_url
from .git_api import FileChange, GitHubGitAPIMixin, MergeConflictError
from .prs import GitHubPRsMixin
from .releases import GitHubReleasesMixin
from .reviews import GitHubReviewsMixin
from .workflows import GitHubWorkflowsMixin


class GitHubClient(
    GitHubClientBase,
    GitHubChecksMixin,
    GitHubGitAPIMixin,
    GitHubPRsMixin,
    GitHubReleasesMixin,
    GitHubReviewsMixin,
    GitHubWorkflowsMixin,
):
    """Unified GitHub client with all functionality.

    Combines base HTTP client with Git Data API, PR, release, review,
    check runs, and workflow operations.
    """

    pass


__all__ = [
    "FileChange",
    "GitHubAppAuth",
    "GitHubClient",
    "MergeConflictError",
    "parse_github_url",
]
