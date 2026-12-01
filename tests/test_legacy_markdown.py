from bme_bot.utils.legacy_markdown import rich_to_legacy, split_legacy


def test_heading_becomes_bold():
    assert rich_to_legacy("## ✅ مزایا") == "*✅ مزایا*"


def test_table_becomes_bullets():
    t = "| نوع | ویژگی |\n|---|---|\n| **الف** | توضیح |"
    assert rich_to_legacy(t) == "• *الف* — توضیح"


def test_double_star_and_list():
    assert rich_to_legacy("- **الف:** ب") == "• *الف:* ب"


def test_unbalanced_star_removed():
    assert "*" not in rich_to_legacy("متن * تنها")


def test_underscore_escaped():
    assert rich_to_legacy("a_b") == "a\\_b"


def test_no_rich_syntax_left():
    out = rich_to_legacy("## T\n\n| a | b |\n|---|---|\n| **x** | y |\n\n- **k:** v")
    assert "##" not in out and "|" not in out and "**" not in out


def test_split_respects_limit():
    text = "\n".join(["خط " * 50] * 200)
    parts = split_legacy(text)
    assert len(parts) > 1 and all(len(p) <= 4096 for p in parts)
    assert " ".join(parts).split() == text.split()


def test_split_hard_cut_long_line():
    parts = split_legacy("x" * 9000)
    assert [len(p) for p in parts] == [4096, 4096, 808]


def test_short_text_single_part():
    assert split_legacy("abc") == ["abc"]


def test_legacy_to_plain_removes_formatting_and_unescapes_specials():
    from bme_bot.utils.legacy_markdown import legacy_to_plain

    assert legacy_to_plain("*بولد* و a\\_b") == "بولد و a_b"


def test_split_legacy_respects_utf16_limit_for_astral_emoji():
    parts = split_legacy("😀" * 3000)
    assert len(parts) == 2
    assert all(len(part.encode("utf-16-le")) // 2 <= 4096 for part in parts)


def test_rich_to_plain_removes_formatting_but_keeps_table_content():
    from bme_bot.utils.legacy_markdown import rich_to_plain

    text = "## عنوان\n\n| نوع | ویژگی |\n|---|---|\n| **الف** | توضیح |"
    plain = rich_to_plain(text)
    assert "عنوان" in plain and "الف" in plain and "توضیح" in plain
    assert "**" not in plain and "##" not in plain and "|" not in plain
