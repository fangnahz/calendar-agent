"""本机日程与人物。时间按服务端当地时间保存，精度到分钟。"""
import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

SELF_ID = 0
SELF_NAMES = {"我", "本人", "我自己", "自己"}
DB = Path("data/calendar.sqlite3")


@dataclass(frozen=True)
class Operation:
    request: str
    step: int

    @property
    def key(self):
        return f"{self.request}:{self.step}"


class Invalid(ValueError):
    """可直接告诉用户的业务校验结果。"""


@contextmanager
def database(*, write=False):
    if write:
        DB.parent.mkdir(exist_ok=True)
    else:
        try:
            DB.stat()
        except FileNotFoundError:
            yield None
            return
    with closing(sqlite3.connect(f"file:{DB}?mode={'rwc' if write else 'ro'}", uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if write:
            # 保留已有的 person 表与数字 ID。被合并的人物留作旧 ID 的重定向。
            db.execute("CREATE TABLE IF NOT EXISTS person(id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS deleted_person(id INTEGER PRIMARY KEY REFERENCES person)")
            db.execute("""CREATE TABLE IF NOT EXISTS alias(
                person INTEGER REFERENCES person, name TEXT NOT NULL, PRIMARY KEY(person,name))""")
            db.execute("""CREATE TABLE IF NOT EXISTS merged(
                old INTEGER PRIMARY KEY REFERENCES person, current INTEGER NOT NULL REFERENCES person)""")
            db.execute("""CREATE TABLE IF NOT EXISTS item(
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                start TEXT NOT NULL, end TEXT NOT NULL, location TEXT NOT NULL)""")
            columns = {r["name"] for r in db.execute("PRAGMA table_info(item)")}
            if "busy" not in columns:
                db.execute("ALTER TABLE item ADD COLUMN busy INTEGER NOT NULL DEFAULT 1")
            db.execute("""CREATE TABLE IF NOT EXISTS participant(
                item INTEGER REFERENCES item ON DELETE CASCADE,
                person INTEGER REFERENCES person, PRIMARY KEY(item,person))""")
            if not has_self(db):
                me = profile(db)
                db.execute("INSERT INTO person(id,name) VALUES (?,?)", (SELF_ID, me["name"]))
                db.executemany("INSERT OR IGNORE INTO alias VALUES (?,?)",
                               [(SELF_ID, alias) for alias in me.get("aliases", [])])
                # 旧日历默认本人参加，上一版已允许退出。
                condition = " WHERE attending" if "attending" in columns else ""
                db.execute("INSERT INTO participant SELECT id,? FROM item" + condition, (SELF_ID,))
                if "attending" in columns:
                    db.execute("ALTER TABLE item DROP COLUMN attending")
                db.execute("DROP TABLE IF EXISTS profile")
            db.execute("""CREATE TABLE IF NOT EXISTS memory(
                id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER NOT NULL REFERENCES person,
                content TEXT NOT NULL, source_request TEXT, replaces INTEGER REFERENCES memory(id),
                created_at TEXT DEFAULT (datetime('now','localtime')), invalidated_at TEXT)""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS active_memory
                          ON memory(person_id,content) WHERE invalidated_at IS NULL""")
            db.execute("""CREATE TABLE IF NOT EXISTS receipt(
                request TEXT PRIMARY KEY, action TEXT NOT NULL, result TEXT NOT NULL,
                saved TEXT DEFAULT (datetime('now','localtime')))""")
            db.execute("""CREATE TABLE IF NOT EXISTS operation(
                parent TEXT NOT NULL, step INTEGER NOT NULL, payload TEXT NOT NULL,
                key TEXT UNIQUE NOT NULL REFERENCES receipt(request), PRIMARY KEY(parent,step))""")
        yield db


def has_table(db, table):
    return db is not None and db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def has_self(db):
    return has_table(db, "person") and db.execute(
        "SELECT 1 FROM person WHERE id=?", (SELF_ID,)
    ).fetchone() is not None


def legacy_self(db):
    # 旧库在首次写入前仍可只读访问。
    me = {"id": SELF_ID, "name": ""}
    if has_table(db, "profile") and (row := db.execute("SELECT * FROM profile").fetchone()):
        if row["name"] not in SELF_NAMES:
            me["name"] = row["name"]
        aliases = [a for a in json.loads(row["aliases"]) if a not in SELF_NAMES]
        if aliases:
            me["aliases"] = aliases
    return me


def profile(db):
    return people(db, include_self=True)[0]


def people(db, *, include_self=False):
    rows = {}
    if has_table(db, "person"):
        rows = {r["id"]: dict(r) for r in db.execute("SELECT id,name FROM person ORDER BY id")}
    if has_table(db, "merged"):
        for r in db.execute("SELECT * FROM merged"):
            rows.pop(r["old"])
            rows[r["current"]].setdefault("former_ids", []).append(r["old"])
        for r in db.execute("SELECT * FROM alias ORDER BY rowid"):
            rows[r["person"]].setdefault("aliases", []).append(r["name"])
    if has_table(db, "deleted_person"):
        for r in db.execute("SELECT id FROM deleted_person"):
            rows.pop(r["id"])
    me = rows.pop(SELF_ID, None)
    if include_self:
        return [{**(me or legacy_self(db)), "is_self": True}, *rows.values()]
    return list(rows.values())


def clean(value, field="姓名"):
    if not isinstance(value, str) or not value.strip():
        raise Invalid(f"{field}不能为空")
    return value.strip()


def current_id(db, person_id):
    row = db.execute("SELECT current FROM merged WHERE old=?", (person_id,)).fetchone()
    return row[0] if row else person_id


def save_person(db, name, person_id=None, aliases=None):
    name = name.strip() if person_id == SELF_ID and isinstance(name, str) else clean(name)
    if name in SELF_NAMES or any(a.strip() in SELF_NAMES for a in aliases or []):
        raise Invalid("“我”和“本人”等是身份称呼，请填写姓名或其他别名。")
    if person_id is None:
        person_id = db.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
    elif current_id(db, person_id) != person_id or not db.execute(
        "UPDATE person SET name=? WHERE id=? AND id NOT IN (SELECT id FROM deleted_person)", (name, person_id)
    ).rowcount:
        raise Invalid("人物已合并或不存在，请刷新名单。")
    if aliases is not None:
        db.execute("DELETE FROM alias WHERE person=?", (person_id,))
        db.executemany("INSERT OR IGNORE INTO alias VALUES (?,?)",
                       [(person_id, clean(a, "别名")) for a in aliases if a.strip() != name])
    db.execute("DELETE FROM alias WHERE person=? AND name=?", (person_id, name))
    return next(p for p in people(db, include_self=True) if p["id"] == person_id)


def delete_person(db, person_id):
    if person_id == SELF_ID:
        raise Invalid("不能删除本人。")
    person = next((p for p in people(db) if p["id"] == person_id), None)
    if not person:
        raise Invalid("人物已合并或不存在，请刷新名单。")
    # 保留占用的 ID，防止历史会话和撤销日程时误关联新人物。
    db.execute("INSERT INTO deleted_person VALUES (?)", (person_id,))
    db.execute("DELETE FROM alias WHERE person=?", (person_id,))
    db.execute("DELETE FROM participant WHERE person=?", (person_id,))
    db.execute("DELETE FROM memory WHERE person_id=?", (person_id,))
    return {"deleted_person": person}


def merge_people(db, first, second):
    if SELF_ID in (first, second):
        raise Invalid("本人不能与其他人物合并。")
    keep, old = sorted([first, second])
    persons = {p["id"]: p for p in people(db)}
    if keep == old or not {keep, old} <= persons.keys():
        raise Invalid("请提供两个不同且仍有效的人物 ID。")
    a, b = persons[keep], persons[old]
    db.execute("UPDATE merged SET current=? WHERE current=?", (keep, old))
    db.execute("INSERT INTO merged VALUES (?,?)", (old, keep))
    db.execute("INSERT OR IGNORE INTO participant SELECT item,? FROM participant WHERE person=?", (keep, old))
    db.execute("DELETE FROM participant WHERE person=?", (old,))
    db.execute("DELETE FROM alias WHERE person=?", (old,))
    existing = {m["content"] for m in memories(db, keep)}
    for row in memories(db, old):
        if row["content"] in existing:
            purge_memory(db, row["id"])
    db.execute("UPDATE memory SET person_id=? WHERE person_id=?", (keep, old))
    aliases = [*a.get("aliases", []), b["name"], *b.get("aliases", [])]
    return save_person(db, a["name"], keep, aliases)


def memories(db, person_id=None, limit=-1):
    if not has_table(db, "memory"):
        return []
    return [dict(r) for r in db.execute("""SELECT id,person_id,content,created_at,source_request
        FROM memory WHERE invalidated_at IS NULL AND (? IS NULL OR person_id=?) ORDER BY id DESC LIMIT ?""",
        (person_id, person_id, limit))]


def purge_memory(db, memory_id):
    db.execute("""WITH RECURSIVE versions(id) AS (
        SELECT ? UNION ALL SELECT m.replaces FROM memory m JOIN versions v ON m.id=v.id
        WHERE m.replaces IS NOT NULL)
        DELETE FROM memory WHERE id IN versions""", (memory_id,))


def change_memory(db, action, source, person_id, memory_id=None, content=None):
    if not any(p["id"] == person_id for p in people(db, include_self=True)):
        raise Invalid("人物已合并或不存在，请重新核实名单。")
    if memory_id is not None or action == "forget":
        if not db.execute("""UPDATE memory SET invalidated_at=datetime('now','localtime')
                WHERE id=? AND person_id=? AND invalidated_at IS NULL""", (memory_id, person_id)).rowcount:
            raise Invalid("该人物的记忆已变化或不存在，请重新读取。")
    if action == "forget":
        purge_memory(db, memory_id)
        return {"person_id": person_id, "memory_id": memory_id}
    content = clean(content, "记忆")
    if len(content) > 500:
        raise Invalid("请将单条记忆精简至 500 字以内。")
    if db.execute("SELECT 1 FROM memory WHERE person_id=? AND content=? AND invalidated_at IS NULL",
                  (person_id, content)).fetchone():
        raise Invalid("这条记忆已经存在，无需重复记录。")
    key = db.execute("""INSERT INTO memory(person_id,content,source_request,replaces) VALUES (?,?,?,?)""",
                     (person_id, content, source, memory_id)).lastrowid
    return {"person_id": person_id, "memory_id": key, "replaces": memory_id}


def minute(value):
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo or dt.second or dt.microsecond:
            raise ValueError
        return dt.isoformat(timespec="minutes")
    except (TypeError, ValueError):
        raise Invalid("请提供有效的本地日期与时间，精确到分钟。") from None


def schedule(db, start=None, end=None, item_id=None):
    if start:
        start = minute(start)
    if end:
        end = minute(end)
    if start and end and end <= start:
        raise Invalid("结束时间须晚于开始时间。")
    if not has_table(db, "item"):
        return []
    rows = db.execute("""SELECT * FROM item WHERE (? IS NULL OR id=?)
        AND (? IS NULL OR end>?) AND (? IS NULL OR start<?) ORDER BY start,id""",
        (item_id, item_id, start, start, end, end))
    items = []
    unified = has_self(db)
    for row in rows:
        members = db.execute("""SELECT p.id,p.name FROM person p JOIN participant m
            ON p.id=m.person WHERE m.item=? ORDER BY p.id""", (row["id"],))
        participants = {p["id"]: dict(p) for p in members}
        attending = participants.pop(SELF_ID, None) is not None
        item = {**row, "people": list(participants.values())}
        item["attending"] = attending if unified else bool(item.get("attending", True))
        item["busy"] = bool(item.get("busy", True))
        items.append(item)
    return items


def change(db, fields, item_id=None, *, delete=False, keep_duration=True, only_if_free=False):
    before = None
    if item_id is not None:
        found = schedule(db, item_id=item_id)
        if not found:
            raise Invalid("未找到该日程，请重新查询。")
        before = found[0]
    if delete:
        if not before:
            raise Invalid("请先确定要删除的日程。")
        db.execute("DELETE FROM item WHERE id=?", (item_id,))
        return {"before": before, "item": None, "conflicts": []}

    item = {"people": [], "location": "", "attending": True, "busy": True, **(before or {}), **fields}
    if "busy" not in fields and (not before or before["attending"] != item["attending"]):
        item["busy"] = item["attending"]
    item["title"] = clean(item.get("title"), "日程标题")
    if not item.get("start"):
        raise Invalid("请提供开始时间。")
    if any(len(fields[key].strip()) <= 10 for key in ("start", "end") if key in fields):
        raise Invalid("请同时提供日期与具体时间。")
    start = minute(item["start"])
    if "end" not in fields and (not before or (keep_duration and "start" in fields)):
        duration = (datetime.fromisoformat(before["end"]) - datetime.fromisoformat(before["start"])
                    if before else timedelta(hours=1))
        item["end"] = (datetime.fromisoformat(start) + duration).isoformat(timespec="minutes")
    end = minute(item["end"])
    if end <= start:
        raise Invalid("结束时间须晚于开始时间。")
    item.update(start=start, end=end)
    if "person_ids" in item or "names" in item:
        entries = people(db)
        ids = {p["id"]: p for p in entries}
        selected = []
        me = profile(db)
        for key in item.pop("person_ids", []):
            if key == SELF_ID:
                raise Invalid("请用 attending 设置本人参与状态，person_ids 只填写其他人。")
            person = next((p for p in entries if key in p.get("former_ids", [])), ids.get(key))
            if not person:
                raise Invalid(f"人物 ID {key} 不存在，请先查询名单。")
            selected.append(person["id"])
        for name in item.pop("names", []):
            matches = [p for p in entries if name.strip() in [p["name"], *p.get("aliases", [])]]
            if name.strip() in SELF_NAMES or name.strip() in [me["name"], *me.get("aliases", [])]:
                raise Invalid("该称呼可能指本人，请用 attending 设置本人，其他同名人物请用 ID。")
            if len(matches) > 1:
                raise Invalid("有多位同名人物，请指定 ID：" + "、".join(str(p["id"]) for p in matches))
            if not matches:
                raise Invalid(f"名单中没有「{name}」，请先创建人物或更正姓名。")
            selected.append(matches[0]["id"])
        item["people"] = [{"id": key, "name": ids[key]["name"]} for key in sorted(set(selected))]
    conflicts = []
    if item["busy"]:
        conflicts = [other for other in schedule(db, start, end) if other["id"] != item_id and other["busy"]]
    if only_if_free and conflicts:
        raise Invalid("时间与" + "、".join(f"「{c['title']}」" for c in conflicts) + "重叠，未保存。")
    if before == item:
        raise Invalid("日程已是这个安排，无需修改。")
    params = (item["title"], start, end, item["location"].strip(), item["busy"])
    if item_id is None:
        item_id = db.execute("INSERT INTO item(title,start,end,location,busy) VALUES (?,?,?,?,?)", params).lastrowid
    else:
        db.execute("UPDATE item SET title=?,start=?,end=?,location=?,busy=? WHERE id=?", (*params, item_id))
        db.execute("DELETE FROM participant WHERE item=?", (item_id,))
    save_participants(db, item_id, item["attending"], [p["id"] for p in item["people"]])
    item = schedule(db, item_id=item_id)[0]
    return {"before": before, "item": item, "conflicts": conflicts}


def save_participants(db, item_id, attending, contacts):
    ids = set(contacts)
    if attending:
        ids.add(SELF_ID)
    db.executemany("INSERT INTO participant VALUES (?,?)", [(item_id, key) for key in ids])


def receipt(db, request):
    if has_table(db, "receipt"):
        row = db.execute("SELECT * FROM receipt WHERE request=?", (request,)).fetchone()
        if row:
            return json.loads(row["result"])
    return None


def request_result(db, request):
    # 表单和旧版本对话仍使用原请求 ID。
    if has_table(db, "operation"):
        results = [json.loads(row["result"]) for row in db.execute(
            """SELECT result FROM operation JOIN receipt ON receipt.request=operation.key
               WHERE parent=? ORDER BY step""", (request,))]
        if results:
            return results[0] if len(results) == 1 else {"action": "sequence", "results": results}
    return receipt(db, request)


def restore_items(db, deletion):
    # 一次删除仅允许撤销一次，避免旧回执覆盖后来重新删除的日程。
    saved = request_result(db, deletion) or {}
    rows = saved.get("deleted")
    if saved.get("action") == "sequence":
        rows = [part["before"] for part in saved["results"] if part["action"] == "delete"]
    elif saved.get("before") and saved.get("item") is None:
        rows = [saved["before"]]
    db.execute("CREATE TABLE IF NOT EXISTS restored(deletion TEXT PRIMARY KEY)")
    if not rows or not db.execute("INSERT OR IGNORE INTO restored VALUES (?)", (deletion,)).rowcount:
        raise Invalid("删除记录无效或已经撤销。")
    active = {p["id"] for p in people(db)}
    restored = []
    for row in rows:
        db.execute("""INSERT INTO item(id,title,start,end,location,busy)
                      VALUES (:id,:title,:start,:end,:location,:busy)""", {"busy": True, **row})
        contacts = [key for p in row["people"] if (key := current_id(db, p["id"])) in active]
        save_participants(db, row["id"], row.get("attending", True), contacts)
        restored.extend(schedule(db, item_id=row["id"]))
    return {"restored": restored}


def submission_payload(action, args):
    # 避免在幂等校验凭据中再存一份记忆正文。
    if action == "remember":
        return [action, {**args, "content": hashlib.sha256(args["content"].encode()).hexdigest()}]
    return [action, args]


def write(request, action, **args):
    with database(write=True) as db:
        assert db is not None
        op = request if isinstance(request, Operation) else None
        if op:
            request = op.key
            payload = json.dumps(submission_payload(action, args), ensure_ascii=False, sort_keys=True)
            previous_op = db.execute("SELECT payload FROM operation WHERE key=?", (request,)).fetchone()
            if previous_op and previous_op["payload"] != payload:
                raise Invalid("操作编号与已保存的内容不一致，请核对记录。")
        if request and (saved := receipt(db, request)):
            return saved
        if action in ("person", "update_person"):
            previous = None
            if action == "update_person" and args.get("person_id") is None:
                raise Invalid("请指定要修改的人物 ID。")
            if args.get("person_id") is not None:
                previous = next(
                    (p for p in people(db, include_self=True) if p["id"] == args["person_id"]), None)
                if action == "update_person":
                    if not previous:
                        raise Invalid("人物已合并或不存在，请刷新名单。")
                    remove = {clean(a, "别名") for a in args.pop("remove_aliases")}
                    add = [clean(a, "别名") for a in args.pop("add_aliases")]
                    if remove.intersection(add):
                        raise Invalid("不能同时添加和移除同一别名。")
                    args["aliases"] = [a for a in previous.get("aliases", []) if a not in remove] + add
                if previous and args.get("name") is None and args.get("aliases") is not None:
                    args["name"] = previous["name"]
            result = {"person": save_person(db, **args)}
            if previous:
                result["previous_person"] = previous
        elif action in ("remember", "forget"):
            result = change_memory(db, action, op.request if op else None, **args)
        elif action == "delete_person":
            result = delete_person(db, **args)
        elif action == "people":
            names = args["names"]
            if not names:
                raise Invalid("请提供人物姓名")
            aliases = args.get("aliases", [None] * len(names))
            result = {"people": [save_person(db, name, aliases=group)
                                 for name, group in zip(names, aliases, strict=True)]}
        elif action == "delete_items":
            result = {"deleted": [change(db, {}, key, delete=True)["before"] for key in args["ids"]]}
        elif action == "restore_items":
            result = restore_items(db, **args)
        elif action == "merge":
            result = {"person": merge_people(db, **args), "sources": list(args.values())}
        else:
            result = change(db, **args)
        result["action"] = action
        if request:
            result["actor_id"] = SELF_ID
            result["source"] = "agent" if op else "manual"
            db.execute("INSERT INTO receipt(request,action,result) VALUES (?,?,?)",
                       (request, action, json.dumps(result, ensure_ascii=False)))
            if op:
                db.execute("INSERT INTO operation(parent,step,payload,key) VALUES (?,?,?,?)",
                           (op.request, op.step, payload, request))
        return result
