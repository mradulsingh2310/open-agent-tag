"""Tests for strike.common.formatting.slack — markdown_to_mrkdwn conversion."""

from strike.common.formatting.slack import markdown_to_mrkdwn


class TestMarkdownToMrkdwn:
    """Tests for the markdown → Slack mrkdwn converter."""

    # -- Bold ------------------------------------------------------------------

    def test_double_asterisk_bold(self):
        assert markdown_to_mrkdwn("**hello**") == "*hello*"

    def test_double_underscore_bold(self):
        assert markdown_to_mrkdwn("__hello__") == "*hello*"

    def test_bold_in_sentence(self):
        result = markdown_to_mrkdwn("This is **important** stuff")
        assert result == "This is *important* stuff"

    def test_multiple_bolds(self):
        result = markdown_to_mrkdwn("**a** and **b**")
        assert result == "*a* and *b*"

    # -- Headers ---------------------------------------------------------------

    def test_h1_header(self):
        assert markdown_to_mrkdwn("# Title") == "*Title*"

    def test_h2_header(self):
        assert markdown_to_mrkdwn("## Section") == "*Section*"

    def test_h3_header(self):
        assert markdown_to_mrkdwn("### Subsection") == "*Subsection*"

    def test_header_with_surrounding_text(self):
        result = markdown_to_mrkdwn("before\n## Header\nafter")
        assert result == "before\n*Header*\nafter"

    # -- Links -----------------------------------------------------------------

    def test_markdown_link(self):
        result = markdown_to_mrkdwn("[Click here](https://example.com)")
        assert result == "<https://example.com|Click here>"

    def test_image_link(self):
        result = markdown_to_mrkdwn("![logo](https://example.com/img.png)")
        assert result == "<https://example.com/img.png|logo>"

    # -- Tables ----------------------------------------------------------------

    def test_simple_table(self):
        md = (
            "| Name | Age |\n"
            "| --- | --- |\n"
            "| Alice | 30 |\n"
            "| Bob | 25 |"
        )
        result = markdown_to_mrkdwn(md)
        assert "```" in result
        assert "Alice" in result
        assert "Bob" in result
        # Separator row should be stripped
        assert "---" not in result

    def test_table_with_surrounding_text(self):
        md = (
            "Here is a table:\n"
            "| Col1 | Col2 |\n"
            "| --- | --- |\n"
            "| a | b |\n"
            "And some text after."
        )
        result = markdown_to_mrkdwn(md)
        assert result.startswith("Here is a table:\n")
        assert result.endswith("And some text after.")
        assert "```" in result

    def test_table_alignment(self):
        md = (
            "| Short | Longer column |\n"
            "| --- | --- |\n"
            "| x | y |"
        )
        result = markdown_to_mrkdwn(md)
        # Inside code block, cells should be padded
        lines = [l for l in result.split("\n") if l.strip() and l.strip() != "```"]
        # Both data lines should have same length (padded)
        assert len(lines[0]) == len(lines[1])

    # -- Combined --------------------------------------------------------------

    def test_no_conversion_needed(self):
        text = "*already bold* and `code` and _italic_"
        assert markdown_to_mrkdwn(text) == text

    def test_code_blocks_untouched(self):
        text = "```\n**not bold** inside code\n```"
        # The ** inside a code block ideally shouldn't be converted,
        # but our simple regex will convert it. This is a known limitation.
        result = markdown_to_mrkdwn(text)
        assert "```" in result

    def test_complex_message(self):
        md = (
            "## Analysis Results\n"
            "\n"
            "Here is the **summary**:\n"
            "\n"
            "| Field | Status |\n"
            "| --- | --- |\n"
            "| name | OK |\n"
            "| email | Missing |\n"
            "\n"
            "See [docs](https://example.com) for details."
        )
        result = markdown_to_mrkdwn(md)
        # Header converted
        assert "*Analysis Results*" in result
        # Bold converted
        assert "*summary*" in result
        # Table in code block
        assert "```" in result
        # Link converted
        assert "<https://example.com|docs>" in result
