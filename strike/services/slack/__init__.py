"""Slack context client — unified interface combining all mixins."""

from .client import SlackContextClientBase
from .images import SlackImagesMixin
from .links import SlackLinksMixin
from .search import SlackSearchMixin
from .threads import SlackThreadsMixin


class SlackContextClient(
    SlackContextClientBase,
    SlackSearchMixin,
    SlackThreadsMixin,
    SlackImagesMixin,
    SlackLinksMixin,
):
    """Unified Slack context client with all functionality.

    Combines base dual-token client with search, thread reading,
    image fetching, and permalink resolution.
    """

    pass


__all__ = ["SlackContextClient"]
