"""Enum types used across the database models."""

from __future__ import annotations

from enum import Enum


class ConversationSource(str, Enum):
    SLACK = "slack"
    WEB = "web"
    DESKTOP = "desktop"


class ConversationStatus(str, Enum):
    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class AccessRole(str, Enum):
    OWNER = "owner"
    PARTICIPANT = "participant"
    VIEWER = "viewer"


class MessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"


class MessageType(str, Enum):
    TEXT = "text"
    REASONING = "reasoning"
    TOOL = "tool"
    FILE = "file"
    AGENT_STATUS = "agent_status"
    FILE_DIFF = "file_diff"
    STEP_START = "step_start"
    STEP_FINISH = "step_finish"
    SNAPSHOT = "snapshot"
    SUBTASK = "subtask"
    ERROR = "error"
