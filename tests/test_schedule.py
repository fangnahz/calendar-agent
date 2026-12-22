import pytest

from backend import store
from backend.tools import (compare_schedule, create_person, delete_schedule, history, list_people, merge_people,
                           preview_schedule, request_id, save_schedule, search_schedule)


@pytest.fixture(autouse=True)
def workspace(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)


def test_cross_midnight_preview_and_changes():
    token = request_id.set("create")
    try:
        review = save_schedule.invoke(dict(title="评审", start="2026-09-04T23:30", location="A"))
    finally:
        request_id.reset(token)
    assert review["item"]["end"] == "2026-09-05T00:30"
    other = save_schedule.invoke(dict(title="面试", start="2026-09-05T00:30"))
    assert not other["conflicts"]
    assert compare_schedule.invoke({"item_ids": [2, 1]})["comparison"] == [review["item"], other["item"]]
    with pytest.raises(store.Invalid):
        compare_schedule.invoke({"item_ids": [1, 3]})
    assert len(search_schedule.invoke(dict(start="2026-09-05", end="2026-09-06"))) == 2
    args = dict(item_id=1, start="2026-09-05T00:00")
    preview = preview_schedule.invoke(args)
    assert preview["conflicts"] == [other["item"]]
    assert search_schedule.invoke({"item_id": 1}) == [review["item"]]
    result = save_schedule.invoke(args)
    assert result["item"]["location"] == "A"
    assert result["conflicts"] == preview["conflicts"]
    assert history.invoke({"item_id": 1})[0]["item"] == review["item"]
    assert delete_schedule.invoke({"item_id": 1})["before"] == result["item"]
    assert search_schedule.invoke({}) == [other["item"]]


def test_alias_disambiguation_and_merge():
    for name in ["王明", "王明", "李华"]:
        create_person.invoke({"name": name})
    args = dict(title="一对一", start="2026-12-20T10:00")
    with pytest.raises(store.Invalid, match="1、2"):
        save_schedule.invoke(dict(args, names=["王明"]))
    store.write("rename", "person", name="王总", aliases=["老王"], person_id=1)
    save_schedule.invoke(dict(args, names=["老王", "李华"]))
    save_schedule.invoke(dict(args, person_ids=[3]))
    result = merge_people.invoke({"first": 3, "second": 1})
    assert result["person"]["aliases"] == ["老王", "李华"]
    assert result["person"]["id"] == 1
    assert "李华" in list_people.invoke({})
    assert all(item["people"] == [{"id": 1, "name": "王总"}] for item in search_schedule.invoke({}))
    assert create_person.invoke({"name": "李华"})["id"] == 4
    assert save_schedule.invoke(dict(args, person_ids=[3]))["item"]["people"][0]["id"] == 1
    with pytest.raises(store.Invalid):
        store.write("invalid", "person", name="误改", person_id=3)


def test_reject_bad_range_and_rollback():
    with pytest.raises(store.Invalid):
        save_schedule.invoke(dict(title="测试", start="2026-12-20T13:00", end="2026-12-20T12:00"))
    assert search_schedule.invoke({}) == []


def test_batch_people_rollback_and_replay():
    with pytest.raises(store.Invalid):
        store.write("batch", "people", names=["甲", " "])
    with store.database() as db:
        assert not store.has_table(db, "person") or not store.people(db)
        assert store.receipt(db, "batch") is None
    saved = store.write("batch", "people", names=["甲", "乙"])
    assert store.write("batch", "people", names=["甲", "乙"]) == saved
    with store.database() as db:
        assert store.people(db) == saved["people"] == [{"id": 1, "name": "甲"}, {"id": 2, "name": "乙"}]
