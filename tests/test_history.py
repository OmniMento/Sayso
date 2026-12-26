from voice_input.history import TranscriptHistory


def test_history_survives_restart_and_keeps_newest_within_utf8_budget(tmp_path):
    path = tmp_path / "history.sqlite3"
    history = TranscriptHistory(path, limit=8)
    assert history.save("first")
    assert history.save("éé")
    assert history.save("last")
    assert not history.save("ééééé")

    reopened = TranscriptHistory(path, limit=8)
    entries = reopened.entries()
    assert [entry.preview for entry in entries] == ["last", "éé"]
    assert [reopened.text(entry.id) for entry in entries] == ["last", "éé"]


def test_delete_persists_and_does_not_delete_a_reused_id(tmp_path):
    history = TranscriptHistory(tmp_path / "history.sqlite3")
    assert history.save("keep")
    assert history.save("remove")
    entry, kept = history.entries()

    assert history.delete(entry)
    reopened = TranscriptHistory(history.path)
    assert reopened.entries() == [kept]
    assert reopened.text(entry.id) is None

    assert reopened.save("new")
    replacement, _ = reopened.entries()
    assert replacement.id == entry.id
    assert not reopened.delete(entry)
    assert reopened.text(replacement.id) == "new"
