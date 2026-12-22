import pytest

from backend import store
from backend.query import query_database


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def query(sql):
    return query_database.invoke({"sql": sql})


def test_shared_meetings():
    assert query("SELECT * FROM people")["rows"] == [[0, "", 1]]
    assert not store.DB.exists()
    for name in ["甲", "甲", "乙", "丙", "丁", "戊"]:
        store.write(None, "person", name=name)
    for n, ids in enumerate([[1, 2, 3, 4, 5, 6], [1, 3, 4], [3], [2]]):
        store.write(None, "schedule", fields=dict(title="会", start=f"2026-01-0{n+1}T09:00",
                                                  person_ids=ids, attending=n != 3))
    store.write(None, "merge", first=1, second=3)
    store.write(None, "delete_person", person_id=5)
    assert query("SELECT * FROM person_aliases")["rows"] == [[1, "乙"]]
    assert query("""SELECT p.id, p.name, count(*) AS n FROM events e
        JOIN event_participants ep ON e.id=ep.event_id JOIN people p ON ep.person_id=p.id
        WHERE e.attending AND NOT p.is_self GROUP BY p.id ORDER BY n DESC,p.id LIMIT 3""") == {
        "columns": ["id", "name", "n"], "rows": [[1, "甲", 3], [4, "丙", 2], [2, "甲", 1]], "truncated": False}


@pytest.mark.parametrize("sql", ["DELETE FROM people", "SELECT * FROM receipt", "SELECT * FROM sqlite_master",
    "PRAGMA database_list", "SELECT 1; SELECT 2", "SELECT randomblob(10)", "ATTACH ':memory:' AS other",
    "SELECT * FROM pragma_table_info('events')", "SELECT x'FF'", "SELECT 1e999", "SELECT " + "1," * 5000 + "1"])
def test_limits(sql):
    with pytest.raises(store.Invalid):
        query(sql)
    assert not store.DB.exists()


def test_bounded_results():
    result = query("WITH t AS (SELECT 1 UNION ALL SELECT 2) SELECT a.* FROM t a,t b,t c,t d,t e,t f,t g")
    assert len(result["rows"]) == 100 and result["truncated"]


def test_query_timeout():
    with pytest.raises(store.Invalid, match="interrupted"):
        query("WITH t AS (SELECT 1 UNION ALL SELECT 2) SELECT count(*) FROM " + ",".join(f"t a{i}" for i in range(32)))


def test_history_counts_committed_changes_once():
    for n in (1, 2):
        store.write(str(n), "schedule", fields=dict(title="例会", start=f"2026-0{n}-01T09:00"))
    store.write(store.Operation("move", 1), "schedule", item_id=1, fields={"start": "2026-01-01T10:00"})
    store.write("rename", "schedule", item_id=1, fields={"title": "评审"})
    store.write("batch", "delete_items", ids=[1, 2])
    store.write("undo", "restore_items", deletion="batch")
    store.write("remove", "delete", fields={}, item_id=2, delete=True)
    assert query("""SELECT event_id,source,old_end,new_end FROM event_history
        WHERE action='update' AND old_start<>new_start""")["rows"] == [
            [1, "agent", "2026-01-01T10:00", "2026-01-01T11:00"]]
    assert query("""SELECT action,count(*),count(distinct operation_id) FROM event_history
        GROUP BY action ORDER BY action""")["rows"] == [
            ["create", 2, 2], ["delete", 3, 2], ["restore", 2, 1], ["update", 2, 2]]


def test_monthly_trend():
    store.write(None, "person", name="甲")
    for n, month in enumerate([1, 1, 1, 2, 2, 3]):
        store.write(None, "schedule", fields=dict(title="例会", start=f"2026-0{month}-0{n+1}T09:00", person_ids=[1]))
    assert query("""WITH counts AS (SELECT person_id,substr(start_at,1,7) month,count(*) n
        FROM event_participants JOIN events ON event_id=events.id WHERE attending AND person_id<>0
        GROUP BY person_id,month) SELECT month,n,n-lag(n) OVER (PARTITION BY person_id ORDER BY month)
        FROM counts ORDER BY month""")["rows"] == [["2026-01", 3, None], ["2026-02", 2, -1], ["2026-03", 1, -1]]


def test_joint_role_ranking_only_current_memories():
    store.write(None, "people", names=["甲", "乙", "丙"])
    for person in (1, 2, 3):
        store.write(None, "remember", person_id=person, content="产品负责人")
    store.write(None, "remember", person_id=1, content="前产品负责人助理")
    store.write(None, "remember", person_id=3, content="销售", memory_id=3)
    for n, ids in enumerate([[1, 2, 3], [2, 3], [3]]):
        store.write(None, "schedule", fields=dict(title="评审", start=f"2026-02-0{n+1}T09:00", person_ids=ids))
    sql = """SELECT p.name,count(distinct ep.event_id) AS n FROM people p
        JOIN memories m ON m.person_id=p.id JOIN event_participants ep ON ep.person_id=p.id
        JOIN events e ON e.id=ep.event_id WHERE e.attending AND m.content LIKE '%产品负责人%'
        GROUP BY p.id ORDER BY n DESC"""
    assert query(sql)["rows"] == [["乙", 2], ["甲", 1]]
    store.write(None, "forget", person_id=2, memory_id=2)
    assert query(sql)["rows"] == [["甲", 1]]
    with pytest.raises(store.Invalid):
        query("SELECT source_request FROM memories")
