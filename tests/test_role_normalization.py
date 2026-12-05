"""Unit tests for speaker-line role normalization (no personal-name aggregation)."""

from __future__ import annotations

from meeting_demo.preprocess import infer_role, normalize_roles_in_text, normalize_speaker_line


def test_infer_role_委員() -> None:
    assert infer_role("山田委員") == "委員"
    assert infer_role("委員") == "委員"


def test_infer_role_事務局() -> None:
    assert infer_role("事務局") == "事務局"
    assert infer_role("金融庁事務局") == "事務局"


def test_infer_role_座長_and_observer() -> None:
    assert infer_role("座長") == "座長"
    assert infer_role("オブザーバー") == "オブザーバー"


def test_infer_role_unknown() -> None:
    assert infer_role("関係者") == "不明"


def test_normalize_speaker_line_drops_personal_name() -> None:
    line = "山田委員：制度の対象範囲について確認したい。"
    out = normalize_speaker_line(line)
    assert out == "[委員] 制度の対象範囲について確認したい。"
    assert "山田" not in out


def test_normalize_speaker_line_secretariat() -> None:
    assert normalize_speaker_line("事務局：資料1を説明する。") == "[事務局] 資料1を説明する。"


def test_normalize_speaker_line_chair_without_colon() -> None:
    # Label-only line still becomes a role marker
    assert normalize_speaker_line("座長") == "[座長]"


def test_normalize_speaker_line_non_speaker_unchanged() -> None:
    prose = "本日の議題は次のとおりである。"
    assert normalize_speaker_line(prose) == prose


def test_normalize_roles_in_text_multiline() -> None:
    text = "\n".join(
        [
            "開会",
            "佐藤委員：質問があります。",
            "事務局：回答します。",
            "以上",
        ]
    )
    out = normalize_roles_in_text(text)
    assert "[委員] 質問があります。" in out
    assert "[事務局] 回答します。" in out
    assert "佐藤" not in out
    assert "開会" in out
    assert "以上" in out


def test_normalize_never_emits_name_as_role_bucket() -> None:
    """Roles must be from the fixed set; names must not become aggregation keys."""
    samples = [
        "田中委員：意見です。",
        "鈴木座長：進めます。",
        "オブザーバー：補足します。",
    ]
    allowed = {"委員", "座長", "事務局", "オブザーバー", "不明"}
    for sample in samples:
        out = normalize_speaker_line(sample)
        assert out.startswith("[")
        role = out[1 : out.index("]")]
        assert role in allowed
