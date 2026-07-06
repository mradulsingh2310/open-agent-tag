"""Tests for open_agent_tag.common.formatting.hud."""

from open_agent_tag.common.formatting.hud import _format_tokens, format_context_hud


class TestFormatTokens:
    def test_small(self):
        assert _format_tokens(500) == "500"

    def test_thousands(self):
        assert _format_tokens(1_000) == "1.0k"
        assert _format_tokens(1_500) == "1.5k"
        assert _format_tokens(10_000) == "10k"
        assert _format_tokens(150_000) == "150k"

    def test_millions(self):
        assert _format_tokens(1_000_000) == "1M"
        assert _format_tokens(1_200_000) == "1.2M"
        assert _format_tokens(2_500_000) == "2.5M"


class TestFormatContextHud:
    def test_basic(self):
        result = format_context_hud(
            input_tokens=150_000,
            context_window_size=200_000,
            total_cost_usd=0.42,
            turn_count=12,
        )
        assert "Context" in result
        assert "75%" in result
        assert "150k/200k" in result
        assert "$0.42" in result
        assert "12 turns" in result

    def test_zero_percent(self):
        result = format_context_hud(0, 200_000, 0.0, 0)
        assert "0%" in result
        # All empty blocks
        assert "\u2591" * 10 in result

    def test_hundred_percent(self):
        result = format_context_hud(200_000, 200_000, 1.50, 5)
        assert "100%" in result
        assert "\u2588" * 10 in result

    def test_over_hundred_clamped(self):
        result = format_context_hud(250_000, 200_000, 2.0, 8)
        assert "100%" in result

    def test_single_turn(self):
        result = format_context_hud(10_000, 200_000, 0.05, 1)
        assert "1 turn" in result
        assert "turns" not in result

    def test_custom_bar_width(self):
        result = format_context_hud(100_000, 200_000, 0.20, 3, bar_width=5)
        # 50% with bar_width=5 → 2-3 filled (round(2.5)=2)
        assert "50%" in result

    def test_zero_context_window(self):
        result = format_context_hud(100, 0, 0.01, 1)
        assert "0%" in result
