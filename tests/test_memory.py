import json

import pytest

from backend import store
from backend.tools import recall_memory
from main import system_message


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def test_correct_forget_and_replay():
    op = store.Operation("turn", 1)
    first = store.write(op, "remember", person_id=0, content="偏好下午")
    assert "偏好下午" in system_message().text
    with store.database() as db:
        assert store.memories(db, 0)[0]["source_request"] == "turn"
        assert "偏好下午" not in db.execute("SELECT payload FROM operation").fetchone()[0]
    assert "偏好下午" not in json.dumps(first, ensure_ascii=False)
    with pytest.raises(store.Invalid):
        store.write(op, "remember", person_id=0, content="不同参数")
    with pytest.raises(store.Invalid):
        store.write(None, "remember", person_id=0, content=" 偏好下午 ")
    update = store.write("change", "remember", person_id=0, memory_id=1, content="偏好上午")
    assert update["replaces"] == 1
    assert "偏好下午" not in system_message().text and "偏好上午" in system_message().text
    with pytest.raises(store.Invalid):
        store.write(None, "remember", person_id=0, memory_id=1, content="冲突版本")
    with pytest.raises(store.Invalid):
        store.write(None, "remember", person_id=0, memory_id=2, content=" ")
    assert recall_memory.invoke({"person_id": 0})["memories"] == [{"id": 2, "content": "偏好上午"}]
    store.write("forget", "forget", person_id=0, memory_id=2)
    assert store.write(op, "remember", person_id=0, content="偏好下午") == first
    with store.database() as db:
        assert not db.execute("SELECT * FROM memory").fetchall()
    assert "偏好上午" not in system_message().text
    assert store.write(None, "remember", person_id=0, content="偏好晚上")["memory_id"] == 3


def test_contact_identity():
    store.write(None, "people", names=["甲", "甲"])
    for key in (1, 2):
        store.write(None, "remember", person_id=key, content="来自杭州")
    store.write(None, "remember", person_id=2, content="担任产品经理")
    assert "来自杭州" not in system_message().text
    with pytest.raises(store.Invalid):
        store.write(None, "forget", person_id=1, memory_id=3)
    store.write(None, "merge", first=2, second=1)
    with pytest.raises(store.Invalid):
        store.write(None, "remember", person_id=2, content="已合并")
    assert [m["content"] for m in recall_memory.invoke({"person_id": 1})["memories"]] == ["担任产品经理", "来自杭州"]
    store.write(None, "delete_person", person_id=1)
    with store.database() as db:
        assert not db.execute("SELECT * FROM memory").fetchall()
