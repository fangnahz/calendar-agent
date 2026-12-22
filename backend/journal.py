"""一次提交只有一个登记。对话历史和运行标记不代替业务库中的提交凭据。"""
import json
import sqlite3
from contextlib import closing, contextmanager

from fastapi import HTTPException

from backend import store


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


@contextmanager
def database():
    with closing(sqlite3.connect(store.DB.with_name("sessions.sqlite3"))) as db, db:
        db.row_factory = sqlite3.Row
        yield db


def initialize():
    store.DB.parent.mkdir(exist_ok=True)
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS turn(
            id INTEGER PRIMARY KEY, session TEXT NOT NULL, message TEXT NOT NULL,
            answer TEXT, people TEXT, steps TEXT DEFAULT '[]')""")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(turn)")}
        for name, kind in [("request", "TEXT"), ("meta", "TEXT DEFAULT '{}'"),
                           ("phase", "TEXT DEFAULT 'done'"), ("sent", "TEXT")]:
            if name not in columns:
                db.execute(f"ALTER TABLE turn ADD COLUMN {name} {kind}")
        db.execute("""CREATE TABLE IF NOT EXISTS submission(
            request TEXT PRIMARY KEY, payload TEXT, phase TEXT NOT NULL, reason TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS session_info(
            session TEXT PRIMARY KEY, title TEXT, pinned INTEGER DEFAULT 0, deleted INTEGER DEFAULT 0)""")
        # 服务独占锁已经取得，旧工作线程不可能再提交，排队的输入仍需用户决定。
        db.execute("UPDATE submission SET phase='stopped' WHERE phase IN ('running','writing')")
        db.execute("""UPDATE turn SET phase='stopped' WHERE phase IN ('running','writing')
                   OR (request IS NULL AND answer IS NULL)""")


def register(db, key, payload, phase):
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT * FROM submission WHERE request=?", (key,)).fetchone()
    if row:
        if row["payload"] is None:
            raise HTTPException(409, "请求已终止")
        if row["payload"] != dump(payload):
            raise HTTPException(409, "请求 ID 与原内容不一致")
        return False
    db.execute("INSERT INTO submission VALUES (?,?,?,NULL)", (key, dump(payload), phase))
    return True


def phase(db, key, value, reason=None):
    db.execute("UPDATE submission SET phase=?,reason=? WHERE request=?", (value, reason, key))
    db.execute("UPDATE turn SET phase=? WHERE request=?", (value, key))


def check(key, stop=False):
    with database() as db:
        if stop:
            db.execute("INSERT OR IGNORE INTO submission VALUES (?,NULL,'cancelled','已终止，未写入')", (key,))
        row = db.execute("SELECT * FROM submission WHERE request=?", (key,)).fetchone()
    if not row:
        return {"state": "unknown"}
    if row["phase"] in ("running", "queued"):
        return {"state": row["phase"]}
    if row["phase"] in ("cancelled", "interrupted", "merged", "failed"):
        return {"state": "absent", "reason": row["reason"] or "未写入"}
    try:
        with store.database() as db:
            result = store.request_result(db, key)
    except (sqlite3.Error, OSError):
        return {"state": "unknown"}
    if result:
        status = {"state": "saved", "result": result}
        if row["phase"] == "writing":
            status["running"] = True  # 已提交的步骤可核对，整轮仍可能继续写入。
        return status
    if row["phase"] == "writing":
        return {"state": "running"}
    return {"state": "absent", "reason": row["reason"] or "未写入"}


def public(row):
    data = {k: row[k] for k in ("id", "session", "request", "message", "answer", "phase", "sent")}
    data.update(json.loads(row["meta"]))
    data["steps"] = json.loads(row["steps"])
    data["running"] = row["phase"] in ("running", "writing")
    return data
