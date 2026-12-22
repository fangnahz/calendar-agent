"""在独立的内存库中物化业务视图，不向模型连接业务库。"""
import json
import sqlite3
import time
from contextlib import closing

from langchain_core.tools import tool

from backend import store

SCHEMA = """统计、排名、趋势和跨表检索用 query_database，自行生成一条 SQLite SELECT 或 WITH 查询。
people(id,name,is_self) 仅有效人物，本人 ID 0。按 ID 分组，不能按姓名去重。
person_aliases(person_id,alias) 每个别名一行。
events(id,title,start_at,end_at,location,attending,busy) 本地 YYYY-MM-DDTHH:MM，时间相交用 start_at < 终点 AND end_at > 起点。
event_participants(event_id,person_id) 每人每场一行，含参加的本人。共同参会要筛 events.attending=1 且对方 person_id<>0。布尔值为 0/1。
memories(id,person_id,content,created_at) 仅有效记忆。按角色找人用 content LIKE 关键词，连接多条记忆时用 EXISTS 或 COUNT(DISTINCT event_id) 避免重复计数。
event_history(operation_id,event_id,action,saved_at,source,title,old_start,old_end,new_start,new_end) 每次提交每个日程一行。action 为 create/update/delete/restore，改期只数 update 且 old_start<>new_start，批量操作共用 operation_id。按操作顺序看 operation_id。
返回 columns、rows 和 truncated。截断时缩小范围或聚合，不能当作全部结果。SQL 结果不能直接授权写入，改删前仍须 search_schedule 按 ID 核实。"""

FUNCTIONS = set("""abs avg coalesce count date datetime dense_rank first_value group_concat
    ifnull instr julianday lag last_value lead length like lower ltrim max min nullif rank
    replace round row_number rtrim strftime substr substring sum time total trim unixepoch upper""".split())


def snapshot(db, source):
    db.executescript("""
        CREATE TABLE memories(id INTEGER PRIMARY KEY, person_id INTEGER, content TEXT, created_at TEXT);
        CREATE TABLE event_history(operation_id INTEGER, event_id INTEGER, action TEXT, saved_at TEXT,
            source TEXT, title TEXT, old_start TEXT, old_end TEXT, new_start TEXT, new_end TEXT);
        CREATE TABLE people(id INTEGER PRIMARY KEY, name TEXT, is_self INTEGER);
        CREATE TABLE person_aliases(person_id INTEGER, alias TEXT);
        CREATE TABLE events(id INTEGER PRIMARY KEY, title TEXT, start_at TEXT, end_at TEXT,
                            location TEXT, attending INTEGER, busy INTEGER);
        CREATE TABLE event_participants(event_id INTEGER, person_id INTEGER, PRIMARY KEY(event_id,person_id));
    """)
    db.executemany("INSERT INTO memories VALUES (:id,:person_id,:content,:created_at)", store.memories(source))
    if store.has_table(source, "receipt"):
        for row in source.execute("""SELECT rowid,saved,result FROM receipt
                WHERE action IN ('schedule','delete','delete_items','restore_items')"""):
            result = json.loads(row["result"])
            before, after = result.get("before"), result.get("item")
            if "deleted" in result:
                changes = [("delete", item, None) for item in result["deleted"]]
            elif "restored" in result:
                changes = [("restore", None, item) for item in result["restored"]]
            else:
                action = "delete" if not after else "update" if before else "create"
                changes = [(action, before, after)]
            for action, old, new in changes:
                item = new or old
                db.execute("INSERT INTO event_history VALUES (?,?,?,?,?,?,?,?,?,?)", (
                    row["rowid"], item["id"], action, row["saved"], result.get("source"), item["title"],
                    (old or {}).get("start"), (old or {}).get("end"), (new or {}).get("start"), (new or {}).get("end")))
    for p in store.people(source, include_self=True):
        db.execute("INSERT INTO people VALUES (?,?,?)", (p["id"], p["name"], p["id"] == store.SELF_ID))
        db.executemany("INSERT INTO person_aliases VALUES (?,?)", [(p["id"], a) for a in p.get("aliases", [])])
    for item in store.schedule(source):
        db.execute("INSERT INTO events VALUES (:id,:title,:start,:end,:location,:attending,:busy)", item)
        ids = [p["id"] for p in item["people"]]
        if item["attending"]:
            ids.append(store.SELF_ID)
        db.executemany("INSERT INTO event_participants VALUES (?,?)", [(item["id"], key) for key in ids])


def authorize(action, table, column, database, source):
    if action == sqlite3.SQLITE_SELECT or (action == sqlite3.SQLITE_READ and database is None and column == ""):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and table in {"people", "person_aliases", "events", "event_participants", "event_history", "memories"}:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and column in FUNCTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


@tool
def query_database(sql: str) -> dict:
    """对业务视图执行一条只读 SQLite 查询。最多返回 100 行，建议聚合并为结果列指定别名。"""
    with closing(sqlite3.connect(":memory:")) as db:
        with store.database() as source:
            snapshot(db, source)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 8192)
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
        db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 32)
        db.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 64)
        db.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 8)
        db.setlimit(sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 256)
        db.set_authorizer(authorize)
        deadline = time.monotonic() + 0.5
        db.set_progress_handler(lambda: time.monotonic() > deadline, 1000)
        try:
            cursor = db.execute(sql)
            if not cursor.description:
                raise store.Invalid("请输入一条只读查询。")
            result = {"columns": [c[0] for c in cursor.description], "rows": [], "truncated": False}
            remaining = 24000 - len(json.dumps(result, ensure_ascii=False))
            for row in cursor:
                remaining -= len(json.dumps(row, ensure_ascii=False, allow_nan=False)) + 2
                if remaining < 0 or len(result["rows"]) == 100:
                    result["truncated"] = True
                    break
                result["rows"].append(list(row))
            return result
        except (sqlite3.Error, TypeError, ValueError, OverflowError) as error:
            raise store.Invalid(f"请修正只读查询或缩小范围：{str(error)[:200]}") from None
