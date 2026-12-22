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
