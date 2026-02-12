"""Handlers for external integrations (Slack, webhooks, etc.)."""

from strike.handlers.slack import start_slack

__all__ = ["start_slack"]
