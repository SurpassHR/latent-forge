"""Named backend instances: the flat-to-instances migration and CRUD rules."""

from __future__ import annotations

import pytest

from ldp import backend_instances as store


def coerce(raw: dict) -> dict:
    return {
        "url": str(raw.get("url") or "").strip().rstrip("/"),
        "token": str(raw.get("token") or "").strip(),
    }


def document(raw: dict | None = None, legacy: dict | None = None) -> dict:
    return store.document(raw or {}, prefix="bs", coerce=coerce, legacy=legacy)


def test_flat_config_becomes_one_default_instance():
    doc = document(legacy={"url": "https://old.example/", "token": "secret"})
    assert doc["active_id"] == "bs_default"
    assert [item["name"] for item in doc["instances"]] == ["默认"]
    instance = store.active(doc)
    assert instance["url"] == "https://old.example"
    assert instance["token"] == "secret"
    assert instance["created"] and instance["updated"]


def test_stored_instances_keep_their_ids_and_active_selection():
    doc = document({
        "active_id": "bs_b",
        "instances": [
            {"id": "bs_a", "name": "本地", "url": "http://127.0.0.1:1/"},
            {"id": "bs_b", "name": "远端", "url": "https://remote/", "token": "t"},
        ],
    })
    assert [item["id"] for item in doc["instances"]] == ["bs_a", "bs_b"]
    assert store.active(doc)["name"] == "远端"
    assert doc["instances"][0]["url"] == "http://127.0.0.1:1"


def test_unknown_active_id_falls_back_to_the_first_instance():
    doc = document({"active_id": "gone", "instances": [{"id": "bs_a", "url": "https://a/"}]})
    assert doc["active_id"] == "bs_a"


def test_create_names_the_instance_after_its_url_and_keeps_names_unique():
    doc = document()
    first = store.create(doc, prefix="bs", coerce=coerce, values={"url": "http://h:1/"})
    assert first["name"] == "http://h:1"
    second = store.create(doc, prefix="bs", coerce=coerce, values={"url": "http://h:1/"})
    assert second["name"] == "http://h:1 2"
    assert len(doc["instances"]) == 3


def test_update_only_touches_given_fields_and_keeps_the_token():
    doc = document(legacy={"url": "https://a/", "token": "keep-me"})
    updated = store.update(doc, "bs_default", coerce=coerce, patch={"url": "https://b/"})
    assert updated["url"] == "https://b"
    assert updated["token"] == "keep-me"
    assert updated["name"] == "默认"


def test_update_rejects_unknown_instances():
    with pytest.raises(store.InstanceError):
        store.update(document(), "nope", coerce=coerce, patch={"url": "https://x/"})


def test_delete_keeps_at_least_one_instance_and_reselects():
    doc = document()
    with pytest.raises(store.InstanceError, match="至少保留一个实例"):
        store.delete(doc, "bs_default")

    active = store.create(doc, prefix="bs", coerce=coerce, values={"url": "https://a/"})
    store.select(doc, active["id"])
    store.delete(doc, active["id"])
    assert doc["active_id"] == "bs_default"
    assert len(doc["instances"]) == 1


def test_select_requires_a_real_instance():
    doc = document()
    with pytest.raises(store.InstanceError):
        store.select(doc, "nope")


def test_nested_patch_merges_instead_of_replacing():
    def coerce(raw: dict) -> dict:
        nested = raw.get("nested") if isinstance(raw.get("nested"), dict) else {}
        return {
            "url": str(raw.get("url") or ""),
            "nested": {"one": nested.get("one", 0), "two": nested.get("two", 0)},
        }

    doc = store.document(
        {"instances": [{"id": "bs_a", "name": "A",
                        "nested": {"one": 1, "two": 2}}]},
        prefix="bs", coerce=coerce)
    store.update(doc, "bs_a", coerce=coerce, patch={"nested": {"one": 5}})
    assert doc["instances"][0]["nested"] == {"one": 5, "two": 2}
