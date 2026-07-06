"""Confluence client — unified interface combining all mixins."""

from .client import ConfluenceClientBase
from .images import ConfluenceImagesMixin
from .pages import ConfluencePagesMixin


class ConfluenceClient(
    ConfluenceClientBase,
    ConfluencePagesMixin,
    ConfluenceImagesMixin,
):
    """Unified Confluence client with all functionality.

    Combines base HTTP client with page and image operations.
    """

    pass


__all__ = ["ConfluenceClient"]
