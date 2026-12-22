import pytest

from moderation.database import ApprovalError, ModerationDB, categorize_sanction
from moderation.tools import make_read_tools


@pytest.fixture
def db():
    return ModerationDB()


def test_data_loaded(db):
    assert db.channels == ["channel_1", "channel_2", "channel_3", "channel_4", "channel_5"]
    assert "Harcèlement et comportements abusifs" in db.rule_names("channel_3")
    assert "Pas de spam" in db.rule_names("channel_3")
    assert "Pas de spam" not in db.rule_names("channel_1")


def test_categorize_sanction():
    assert categorize_sanction({"reason": "Menace explicite envers un joueur."}) == "violence_threat"
    assert categorize_sanction({"reason": "Spoiler sur la fin du jeu."}) == "spoiler"
    assert categorize_sanction({"reason": "Insulte directe."}) == "harassment"
    assert categorize_sanction({"reason": "???"}) == "other"


def test_history_is_per_channel(db):
    local = db.history_for("player_15", "channel_3")
    assert [h["sanction"] for h in local] == ["warning", "timeout"]
    assert all(h["category"] == "harassment" for h in local)


def test_ban_requires_a_valid_token(db):
    args = dict(
        user="player_04",
        channel="channel_5",
        reason="r",
        message="m",
        timestamp="2026-12-14T10:00:00",
        category="harassment",
    )
    for token in [None, "fake-token"]:
        with pytest.raises(ApprovalError):
            db.ban_user(approval_token=token, **args)

    other = db.issue_approval("player_04", "channel_1")
    with pytest.raises(ApprovalError):
        db.ban_user(approval_token=other, **args)

    token = db.issue_approval("player_04", "channel_5")
    assert db.ban_user(approval_token=token, **args)["action"] == "ban_user"
    with pytest.raises(ApprovalError):
        db.ban_user(approval_token=token, **args)


def test_timeout_duration_is_bounded(db):
    with pytest.raises(ValueError):
        db.timeout_user("player_03", "channel_4", 999999, "r", "m", "2026-12-14T10:00:00", "spam")


def test_reset_restores_initial_state(db):
    n = len(db.history)
    db.warn_user("player_01", "channel_1", "r", "m", "2026-12-14T10:00:00", "harassment")
    assert len(db.history) == n + 1
    db.reset()
    assert len(db.history) == n and db.actions_log == []


def test_read_tools(db):
    tools = {t.name: t for t in make_read_tools(db)}
    assert set(tools) == {
        "get_platform_rules",
        "get_channel_rules",
        "search_history",
        "search_ban",
        "search_other_channels",
    }
    assert "error" in tools["get_channel_rules"].invoke({"channel": "channel_99"})
    assert "channel_3" not in tools["search_other_channels"].invoke({"user": "player_15", "channel": "channel_3"})
