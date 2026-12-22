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


def test_profile_and_personal_availability():
    import json
    assert json.loads(list_people.invoke({"include_self": True}))[0]["is_self"]
    assert not store.DB.exists()
    store.write("me", "person", person_id=0, name="小陈", aliases=["陈总"])
    store.write("alias", "person", person_id=0, name=None, aliases=["小陈同学"])
    assert json.loads(list_people.invoke({"include_self": True}))[0]["name"] == "小陈"
    assert create_person.invoke({"name": "老王"})["id"] == 1
    with pytest.raises(store.Invalid):
        create_person.invoke({"name": "本人"})
    with pytest.raises(store.Invalid):
        store.write("remove", "delete_person", person_id=0)
    with pytest.raises(store.Invalid):
        merge_people.invoke({"first": 0, "second": 1})
    start = "2027-01-02T09:00"
    first = save_schedule.invoke(dict(title="晨会", start=start, names=["老王"]))["item"]
    assert first["attending"] and first["busy"]
    second = save_schedule.invoke(dict(title="代记", start=start, attending=False))
    assert not second["conflicts"] and not second["item"]["busy"]
    assert not preview_schedule.invoke(dict(start=start, item_id=2))["conflicts"]
    assert preview_schedule.invoke(dict(start=start, item_id=2, busy=True))["conflicts"] == [first]
    assert save_schedule.invoke(dict(item_id=2, busy=True))["conflicts"] == [first]
    assert search_schedule.invoke(dict(attending=False, busy=True))[0]["id"] == 2
    assert not save_schedule.invoke(dict(item_id=1, busy=False))["conflicts"]
    assert not save_schedule.invoke(dict(item_id=1, title="周会"))["item"]["busy"]
    store.write("delete", "delete_items", ids=[1, 2])
    restored = store.write("restore", "restore_items", deletion="delete")["restored"]
    assert [(r["attending"], r["busy"]) for r in restored] == [(True, False), (False, True)]
    assert restored[0]["people"] == first["people"]
    assert history.invoke({})[0]["source"] == "manual"


def test_old_schedule_read_and_upgrade():
    import sqlite3
    store.DB.parent.mkdir()
    with sqlite3.connect(store.DB) as db:
        db.executescript("""
            CREATE TABLE person(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE item(id INTEGER PRIMARY KEY, title TEXT, start TEXT, end TEXT, location TEXT);
            CREATE TABLE participant(item INTEGER, person INTEGER, PRIMARY KEY(item,person));
            INSERT INTO item VALUES(7,'午餐','2027-01-02T12:00','2027-01-02T13:00','');
            INSERT INTO person VALUES(3,'小王');
            INSERT INTO participant VALUES(7,3);
        """)
    before = store.DB.read_bytes()
    item = search_schedule.invoke({})[0]
    assert item["attending"] and item["busy"] and store.DB.read_bytes() == before
    result = save_schedule.invoke(dict(item_id=7, attending=False))
    assert not result["item"]["busy"] and result["item"]["people"] == [{"id": 3, "name": "小王"}]


@pytest.mark.parametrize(("old_name", "name"), [("陈明", "陈明"), ("我", "")])
def test_migrate_self_into_person_and_participant(old_name, name):
    import sqlite3
    store.DB.parent.mkdir()
    with sqlite3.connect(store.DB) as db:
        db.executescript("""
            CREATE TABLE profile(id INTEGER PRIMARY KEY, name TEXT, aliases TEXT);
            CREATE TABLE person(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
            INSERT INTO person VALUES(1,'老王');
            CREATE TABLE item(id INTEGER PRIMARY KEY, title TEXT, start TEXT, end TEXT,
                              location TEXT, attending INTEGER NOT NULL DEFAULT 1, busy INTEGER NOT NULL DEFAULT 1);
            INSERT INTO item VALUES(1,'例会','2027-01-02T09:00','2027-01-02T10:00','',1,0);
            INSERT INTO item VALUES(2,'代记','2027-01-02T11:00','2027-01-02T12:00','',0,1);
            CREATE TABLE participant(item INTEGER, person INTEGER, PRIMARY KEY(item,person));
            INSERT INTO participant VALUES(1,1),(2,1);
        """)
        db.execute("INSERT INTO profile VALUES(0,?,?)", (old_name, '["小陈"]'))
    before = search_schedule.invoke({})
    with store.database() as db:
        assert store.profile(db)["name"] == name
        assert store.has_table(db, "profile")
    assert create_person.invoke({"name": "小李"})["id"] == 2
    assert search_schedule.invoke({}) == before
    with store.database() as db:
        assert not store.has_table(db, "profile")
        assert db.execute("SELECT name FROM person WHERE id=0").fetchone()[0] == name
        assert db.execute("SELECT name FROM alias WHERE person=0").fetchone()[0] == "小陈"
        assert [tuple(r) for r in db.execute("SELECT * FROM participant ORDER BY item,person")] == [
            (1, 0), (1, 1), (2, 1)]
    with pytest.raises(store.Invalid):
        store.write(None, "person", person_id=0, name="我")
    store.write(None, "person", person_id=0, name="陈先生")
    assert search_schedule.invoke({}) == before
    save_schedule.invoke({"item_id": 1, "attending": False})
    with store.database() as db:
        assert not db.execute("SELECT 1 FROM participant WHERE person=0").fetchone()
        assert store.profile(db)["aliases"] == ["小陈"]


@pytest.mark.parametrize("start,end,overlap", [
    ("14:00", "15:00", False), ("14:30", "15:30", True),
    ("14:00", "17:00", True), ("15:00", "16:00", True),
    ("15:15", "15:45", True), ("15:59", "16:01", True),
    ("16:00", "16:30", False),
])
def test_conflict_boundaries(start, end, overlap):
    day = "2026-09-05T"
    review = save_schedule.invoke(dict(title="评审", start=day+"15:00"))["item"]
    args = dict(title="讨论", start=day+start, end=day+end)
    expected = [review] if overlap else []
    assert preview_schedule.invoke(args)["conflicts"] == expected
    assert save_schedule.invoke(args)["conflicts"] == expected


def test_conditional_save_checks_latest_availability():
    args = dict(title="读书", start="2026-09-05T14:00")
    assert not preview_schedule.invoke(args)["conflicts"]
    other = save_schedule.invoke(dict(title="临时会", start="2026-09-05T14:30"))["item"]
    with pytest.raises(store.Invalid, match="临时会"):
        save_schedule.invoke(dict(args, only_if_free=True))
    assert search_schedule.invoke({}) == [other]
    assert not save_schedule.invoke(dict(args, only_if_free=True, busy=False))["conflicts"]


def test_availability_clips_merges_and_ignores_free():
    from backend.tools import availability

    day = "2026-09-05T"
    window = dict(start=day+"09:00", end=day+"18:00")
    assert availability.invoke(window)["busy_minutes"] == 0
    for a, b in [("08:00", "10:00"), ("09:15", "09:30"), ("09:45", "11:00"),
                 ("11:00", "11:30"), ("15:00", "16:00"), ("16:30", "19:00")]:
        save_schedule.invoke(dict(title="会议", start=day+a, end=day+b))
    save_schedule.invoke(dict(title="旁听", start=day+"12:00", busy=False))
    assert availability.invoke(window) == {"busy_minutes": 300, "free": [
        {"start": day+"11:30", "end": day+"15:00", "minutes": 210},
        {"start": day+"16:00", "end": day+"16:30", "minutes": 30}]}
    with pytest.raises(store.Invalid):
        availability.invoke(dict(start=window["end"], end=window["start"]))
