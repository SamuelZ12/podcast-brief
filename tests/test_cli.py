import pytest

from podcast_brief.cli import main


def test_fetch_without_key_fails_fast(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("EXA_API_KEY", raising=False)
    (tmp_path / "shows.yaml").write_text("shows: []\n")
    assert main(["fetch", "--root", str(tmp_path)]) == 2
    assert "EXA_API_KEY" in capsys.readouterr().err
    assert not (tmp_path / "data").exists()  # no run, no manifest


def test_fetch_without_shows_file_points_to_example(tmp_path, monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", "test")
    with pytest.raises(SystemExit, match="shows.example.yaml"):
        main(["fetch", "--root", str(tmp_path)])
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize("value", ["-1", "x", "99999"])
def test_fetch_rejects_bad_keep_days(value, capsys):
    with pytest.raises(SystemExit):
        main(["fetch", "--keep-days", value])
    assert "--keep-days" in capsys.readouterr().err
