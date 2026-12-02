"""Images imported during a review must join that round, not sit in the folder."""

import server as server_mod


class FakeJob:
    def __init__(self, name: str, status: str = "review", files=None):
        self.name = name
        self.status = status
        self.review_files = files
        self.events: list[dict] = []
        self.saved = 0

    def emit(self, event: dict) -> None:
        self.events.append(event)

    def save(self) -> None:
        self.saved += 1


def test_imported_images_join_a_running_review(monkeypatch):
    job = FakeJob("demo", files=["a.jpg"])
    monkeypatch.setitem(server_mod.manager.jobs, "t1", job)

    added = server_mod._attach_imports_to_review("demo", ["a.jpg", "b.jpg"])

    assert added == 1
    assert job.review_files == ["a.jpg", "b.jpg"]
    assert job.saved == 1
    assert any("手动导入" in str(e.get("message")) for e in job.events)


def test_a_pipeline_review_lists_the_folder_so_nothing_to_attach(monkeypatch):
    job = FakeJob("demo", files=None)          # None = the whole raw folder
    monkeypatch.setitem(server_mod.manager.jobs, "t2", job)

    assert server_mod._attach_imports_to_review("demo", ["b.jpg"]) == 0
    assert job.saved == 0


def test_other_jobs_and_jobs_past_review_are_left_alone(monkeypatch):
    done = FakeJob("demo", status="done", files=["a.jpg"])
    monkeypatch.setitem(server_mod.manager.jobs, "t3", done)

    assert server_mod._attach_imports_to_review("demo", ["b.jpg"]) == 0
    assert server_mod._attach_imports_to_review("nope", ["b.jpg"]) == 0
    assert done.review_files == ["a.jpg"]
