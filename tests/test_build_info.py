from autonomous_betting_agent.build_info import build_id, source_fingerprint


def test_release_identifier_without_git_metadata(tmp_path):
    app = tmp_path / "app_streamlit.py"
    app.write_text("release = 1")
    tag = build_id(tmp_path)
    assert len(tag) == 16
    (tmp_path / "secrets.toml").write_text("ignored")
    source_fingerprint.cache_clear()
    assert build_id(tmp_path) == tag
    app.write_text("release = 2")
    source_fingerprint.cache_clear()
    assert build_id(tmp_path) != tag
