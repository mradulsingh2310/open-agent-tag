"""Enum types used across the database models."""

from __future__ import annotations

from enum import Enum


class ConversationSource(str, Enum):
    SLACK = "slack"
    WEB = "web"
    DESKTOP = "desktop"
    REVIEW = "review"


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


class PRReviewStatus(str, Enum):
    OPEN = "open"
    CLOSED = "closed"
    MERGED = "merged"
    DRAFT = "draft"


class PRReviewIterationSource(str, Enum):
    WEB = "web"
    SLACK = "slack"
    WEBHOOK = "webhook"
    CHAT = "chat"


class PRReviewIterationStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class PRFixRequestStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
