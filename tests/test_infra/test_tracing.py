"""Tests for open-agent-tag/infra/tracing.py - MLflow tracing setup.

Includes unit tests with mocked MLflow and integration tests for
tracing initialization scenarios.
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest


class TestSetupMlflowTracing:
    """Tests for setup_mlflow_tracing function."""

    def test_disabled_when_missing_host(self, monkeypatch):
        monkeypatch.delenv("DATABRICKS_HOST", raising=False)
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")

        from open_agent_tag.infra.tracing import setup_mlflow_tracing

        result = setup_mlflow_tracing()

        assert result is False

    def test_disabled_when_missing_client_id(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://test.cloud.databricks.com")
        monkeypatch.delenv("DATABRICKS_CLIENT_ID", raising=False)
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")

        from open_agent_tag.infra.tracing import setup_mlflow_tracing

        result = setup_mlflow_tracing()

        assert result is False

    def test_disabled_when_missing_client_secret(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://test.cloud.databricks.com")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client_id")
        monkeypatch.delenv("DATABRICKS_CLIENT_SECRET", raising=False)

        from open_agent_tag.infra.tracing import setup_mlflow_tracing

        result = setup_mlflow_tracing()

        assert result is False

    def test_disabled_when_all_missing(self, monkeypatch):
        monkeypatch.delenv("DATABRICKS_HOST", raising=False)
        monkeypatch.delenv("DATABRICKS_CLIENT_ID", raising=False)
        monkeypatch.delenv("DATABRICKS_CLIENT_SECRET", raising=False)

        from open_agent_tag.infra.tracing import setup_mlflow_tracing

        result = setup_mlflow_tracing()

        assert result is False


class TestSetupMlflowTracingWithCredentials:
    """Tests for setup_mlflow_tracing with valid credentials."""

    @pytest.fixture
    def mock_env(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://test.cloud.databricks.com")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "test_client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "test_secret")

    def test_enabled_with_valid_credentials(self, mock_env):
        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            result = setup_mlflow_tracing()

            assert result is True
            mock_mlflow.set_tracking_uri.assert_called_once_with("databricks")
            mock_mlflow.set_experiment.assert_called_once_with("/Shared/open-agent-tag-agent")
            mock_mlflow.anthropic.autolog.assert_called_once()

    def test_sets_tracking_uri_to_databricks(self, mock_env):
        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            setup_mlflow_tracing()

            mock_mlflow.set_tracking_uri.assert_called_with("databricks")

    def test_sets_experiment_path(self, mock_env):
        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            setup_mlflow_tracing()

            mock_mlflow.set_experiment.assert_called_with("/Shared/open-agent-tag-agent")

    def test_enables_anthropic_autolog(self, mock_env):
        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            setup_mlflow_tracing()

            mock_mlflow.anthropic.autolog.assert_called_once()


class TestSetupMlflowTracingErrors:
    """Tests for error handling in setup_mlflow_tracing."""

    @pytest.fixture
    def mock_env(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://test.cloud.databricks.com")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "test_client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "test_secret")

    def test_handles_import_error(self, mock_env):
        with patch.dict("sys.modules", {}):
            import importlib

            import open_agent_tag.infra.tracing

            importlib.reload(open_agent_tag.infra.tracing)
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            with patch("builtins.__import__", side_effect=ImportError("mlflow not installed")):
                result = setup_mlflow_tracing()

            assert result is False

    def test_handles_general_exception(self, mock_env):
        mock_mlflow = MagicMock()
        mock_mlflow.set_tracking_uri.side_effect = RuntimeError("Connection failed")

        with patch.dict("sys.modules", {"mlflow": mock_mlflow}):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            result = setup_mlflow_tracing()

            assert result is False

    def test_handles_auth_error(self, mock_env):
        mock_mlflow = MagicMock()
        mock_mlflow.set_tracking_uri.side_effect = PermissionError("Authentication failed")

        with patch.dict("sys.modules", {"mlflow": mock_mlflow}):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            result = setup_mlflow_tracing()

            assert result is False


class TestIsMlflowEnabled:
    """Tests for is_mlflow_enabled function."""

    def test_returns_false_by_default(self, monkeypatch):
        monkeypatch.delenv("DATABRICKS_HOST", raising=False)
        monkeypatch.delenv("DATABRICKS_CLIENT_ID", raising=False)
        monkeypatch.delenv("DATABRICKS_CLIENT_SECRET", raising=False)

        from open_agent_tag.infra.tracing import is_mlflow_enabled, setup_mlflow_tracing

        setup_mlflow_tracing()

        assert is_mlflow_enabled() is False

    def test_returns_true_after_successful_setup(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://test.cloud.databricks.com")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "test_client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "test_secret")

        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import is_mlflow_enabled, setup_mlflow_tracing

            setup_mlflow_tracing()

            assert is_mlflow_enabled() is True

    def test_returns_false_after_failed_setup(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://test.cloud.databricks.com")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "test_client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "test_secret")

        with patch.dict("sys.modules", {}):
            from open_agent_tag.infra.tracing import is_mlflow_enabled, setup_mlflow_tracing

            with patch("builtins.__import__", side_effect=ImportError()):
                result = setup_mlflow_tracing()

            assert result is False


class TestMlflowTracingIntegration:
    """Integration tests for MLflow tracing scenarios."""

    def test_full_initialization_flow(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://my-workspace.cloud.databricks.com")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "my-service-principal")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "my-oauth-secret")

        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import is_mlflow_enabled, setup_mlflow_tracing

            result = setup_mlflow_tracing()

            assert result is True
            assert is_mlflow_enabled() is True

            mock_mlflow.set_tracking_uri.assert_called_once()
            mock_mlflow.set_experiment.assert_called_once()
            mock_mlflow.anthropic.autolog.assert_called_once()

    def test_partial_credentials_fail_safely(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://test.cloud.databricks.com")
        monkeypatch.delenv("DATABRICKS_CLIENT_ID", raising=False)
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")

        from open_agent_tag.infra.tracing import setup_mlflow_tracing

        result = setup_mlflow_tracing()

        assert result is False

    def test_empty_string_credentials_treated_as_missing(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")

        from open_agent_tag.infra.tracing import setup_mlflow_tracing

        result = setup_mlflow_tracing()

        assert result is False


class TestMlflowTracingEnvironmentVariations:
    """Tests for different environment configurations."""

    def test_aws_databricks_host(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://my-workspace.aws.databricks.com")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")

        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            result = setup_mlflow_tracing()

            assert result is True

    def test_azure_databricks_host(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://adb-123456789.1.azuredatabricks.net")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")

        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            result = setup_mlflow_tracing()

            assert result is True

    def test_gcp_databricks_host(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://my-workspace.gcp.databricks.com")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")

        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            result = setup_mlflow_tracing()

            assert result is True

    def test_host_without_protocol(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "my-workspace.cloud.databricks.com")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "secret")

        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            result = setup_mlflow_tracing()

            assert result is True


class TestMlflowAutologSetup:
    """Tests specifically for autolog configuration."""

    @pytest.fixture
    def mock_env(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://test.cloud.databricks.com")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "test_client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "test_secret")

    def test_anthropic_autolog_called(self, mock_env):
        mock_mlflow = MagicMock()
        mock_anthropic = MagicMock()
        mock_mlflow.anthropic = mock_anthropic

        with patch.dict("sys.modules", {"mlflow": mock_mlflow, "mlflow.anthropic": mock_anthropic}):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            setup_mlflow_tracing()

            mock_anthropic.autolog.assert_called_once_with()

    def test_experiment_name_standardized(self, mock_env):
        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            setup_mlflow_tracing()

            mock_mlflow.set_experiment.assert_called_with("/Shared/open-agent-tag-agent")


class TestMlflowTracingIdempotency:
    """Tests for idempotent behavior of setup calls."""

    @pytest.fixture
    def mock_env(self, monkeypatch):
        monkeypatch.setenv("DATABRICKS_HOST", "https://test.cloud.databricks.com")
        monkeypatch.setenv("DATABRICKS_CLIENT_ID", "test_client_id")
        monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "test_secret")

    def test_multiple_setup_calls_safe(self, mock_env):
        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import setup_mlflow_tracing

            result1 = setup_mlflow_tracing()
            result2 = setup_mlflow_tracing()

            assert result1 is True
            assert result2 is True

    def test_enabled_state_persists(self, mock_env):
        mock_mlflow = MagicMock()
        mock_mlflow.anthropic = MagicMock()
        mock_mlflow.anthropic.autolog = MagicMock()

        with patch.dict(
            "sys.modules",
            {"mlflow": mock_mlflow, "mlflow.anthropic": mock_mlflow.anthropic},
        ):
            from open_agent_tag.infra.tracing import is_mlflow_enabled, setup_mlflow_tracing

            setup_mlflow_tracing()
            assert is_mlflow_enabled() is True

            setup_mlflow_tracing()
            assert is_mlflow_enabled() is True
