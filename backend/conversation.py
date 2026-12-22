"""一次尝试由后台线程持有。浏览器只订阅，关闭连接不改变写入许可。"""
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from queue import SimpleQueue
from threading import Event, RLock, Thread

from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import MessagesState

from backend import journal, store
from backend.journal import database, dump
from backend.tools import confirmation, final_conflicts, request_id
from main import WRITES, before_call, build_agent, system_message, write_result


@dataclass
class Attempt:
    session: str
    key: str
    inputs: list
    listeners: list = field(default_factory=list)
    done: Event = field(default_factory=Event)
    writing: bool = False
    cancelled: bool = False
    finished: bool = False

    def subscribe(self):
        queue = SimpleQueue()
        self.listeners.append(queue)
        return iter(queue.get, None)

    def publish(self, frame):
        for queue in self.listeners:
            queue.put(frame)


class Conversations:
    def __init__(self, model):
        self.agent = build_agent(model)
        self.active = {}
        self.lock = RLock()

    def send(self, session, key, message):
        with self.lock, database() as db:
            if db.execute("SELECT 1 FROM session_info WHERE session=? AND deleted", (session,)).fetchone():
                raise HTTPException(409, "会话已删除，请新建会话")
            if not journal.register(db, key, [session, message], "running"):
                row = db.execute("SELECT * FROM turn WHERE request=?", (key,)).fetchone()
                return iter([{"turn": journal.public(row)}])
            old = self.active.get(session)
            if old and old.finished and not old.writing:
                old = None
            pending = db.execute("SELECT 1 FROM turn WHERE session=? AND phase='queued'", (session,)).fetchone()
            if pending and not old:
                raise HTTPException(409, "请先继续或取消暂存的输入")
            db.execute("""INSERT INTO turn(session,message,request,phase,sent)
                        VALUES (?,?,?,'running',?)""",
                       (session, message, key, datetime.now().isoformat(timespec="minutes")))
            if old and old.writing:
                journal.phase(db, key, "queued")
                row = db.execute("SELECT * FROM turn WHERE request=?", (key,)).fetchone()
                return iter([{"turn": journal.public(row)}])
            inputs = [message]
            if old:
                journal.phase(db, old.key, "interrupted")
                inputs = [*old.inputs, message]
            db.commit()
            if old:
                old.cancelled = True
                old.publish({"interrupted": True})
                old.publish(None)
                old.done.set()
            return self.start(session, key, inputs)

    def start(self, session, key, inputs):
        attempt = Attempt(session, key, inputs)
        self.active[session] = attempt
        frames = attempt.subscribe()
        Thread(target=self.run, args=(attempt,), daemon=True).start()
        return frames

    def watch(self, turn_id):
        with self.lock, database() as db:
            row = db.execute("SELECT * FROM turn WHERE id=?", (turn_id,)).fetchone()
            if not row:
                raise HTTPException(404)
            attempt = self.active.get(row["session"])
            frames = attempt.subscribe() if attempt and attempt.key == row["request"] else ()
            snapshot = journal.public(row)
            if snapshot["running"] and not frames:
                snapshot.update(running=False, phase="stopped")
        yield {"turn": snapshot}
        yield from frames

    def release(self, session, cancel=False):
        with self.lock, database() as db:
            if session in self.active:
                raise HTTPException(409, "仍在运行")
            rows = db.execute("SELECT * FROM turn WHERE session=? AND phase='queued' ORDER BY id",
                              (session,)).fetchall()
            if not rows:
                raise HTTPException(409, "没有等待执行的消息")
            if not cancel:
                previous = db.execute("""SELECT request FROM turn WHERE session=? AND id<?
                                      AND request IS NOT NULL ORDER BY id DESC LIMIT 1""",
                                      (session, rows[0]["id"])).fetchone()
                if previous and journal.check(previous["request"])["state"] not in ("saved", "absent"):
                    raise HTTPException(409, "请先核对上一轮写入结果")
            for row in rows:
                journal.phase(db, row["request"], "cancelled" if cancel else "merged")
            if cancel:
                return
            key = rows[-1]["request"]
            journal.phase(db, key, "running")
            db.commit()
            return self.start(session, key, [r["message"] for r in rows])

    def run(self, attempt):
        def guard(name):
            with self.lock:
                if attempt.cancelled:
                    raise InterruptedError
                if name in WRITES:
                    attempt.writing = True
                    try:
                        with database() as db:
                            journal.phase(db, attempt.key, "writing")
                    except (OSError, sqlite3.Error):
                        # 已登记的请求仍由业务库原子回执保护。
                        pass

        request_id.set(attempt.key)
        before_call.set(guard)
        try:
            self.process(attempt)
        finally:
            with self.lock:
                attempt.done.set()
                if self.active.get(attempt.session) is attempt:
                    self.active.pop(attempt.session)
                if not attempt.cancelled:
                    try:
                        if attempt.writing:
                            self.release(attempt.session)
                    except (HTTPException, sqlite3.Error, OSError):
                        pass  # 未能自动放行时仍可从持久化队列继续。
                    attempt.publish(None)

    def process(self, attempt):
        key = attempt.key
        history = []
        meta = {"trace": [], "merged": len(attempt.inputs)}
        steps = []
        snapshot = None
        saved = []
        row_id = None

        def record(**fields):
            with self.lock:
                if attempt.cancelled:
                    raise InterruptedError
                if "step" in fields:
                    steps.append(fields["step"])
                if "answer" in fields:
                    attempt.finished = True
                    meta["status"] = meta.get("status", "已答复")
                try:
                    with database() as db:
                        db.execute("UPDATE turn SET steps=?,people=?,answer=?,meta=? WHERE request=?",
                                   (dump(steps), snapshot, fields.get("answer"), dump(meta), key))
                        if "answer" in fields:
                            journal.phase(db, key, "done")
                except (OSError, sqlite3.Error):
                    fields["warning"] = "历史保存失败，请保留本页结果。"
                fields["meta"] = {**meta, "trace": list(meta["trace"]), "id": row_id, "request": key}
                attempt.publish(fields)

        try:
            with database() as db:
                rows = db.execute("SELECT * FROM turn WHERE session=? ORDER BY id", (attempt.session,)).fetchall()
            previous = []
            for row in rows:
                if row["request"] == key:
                    row_id = row["id"]
                    break
                if row["phase"] in ("interrupted", "merged"):
                    previous.append(row["message"])
                if row["answer"]:
                    answer = row["answer"]
                    if row["people"]:
                        answer += "\n当时的查询或方案（仅用于指代，现状须重新查询）：" + row["people"]
                    message = "\n".join([*previous, row["message"]])
                    if row["sent"] and row["sent"][:10] != datetime.now().date().isoformat():
                        message = f"【发送于 {row['sent']}】{message}"
                    history.extend([HumanMessage(message), AIMessage(answer)])
                    previous.clear()
                elif row["phase"] == "stopped":
                    previous.clear()
                    checked = journal.check(row["request"])
                    if checked["state"] == "saved":
                        history.extend([HumanMessage(row["message"]), AIMessage(confirmation(checked["result"]))])

            system = system_message()
            if len(attempt.inputs) > 1:
                system = system.model_copy(update={"content": system.text + "\n最后一轮合并了连续输入，按最后更正执行。"})
            state: MessagesState = {"messages": [system, *history, HumanMessage("\n".join(attempt.inputs))]}
            for part in self.agent.stream(state, stream_mode=["custom", "updates"], version="v2"):
                if attempt.cancelled:
                    return
                if part["type"] == "custom":
                    data = part["data"]
                    if data == "model_start":
                        meta["trace"].append(["model", "请求模型"])
                        record(step="正在请求模型")
                        continue
                    kind, value = data
                    if kind == "progress":
                        meta["progress"] = value
                        meta["trace"].append(["note", f"核对本轮目标 · 已提交 {value['writes']} 次写入"])
                        continue
                    if kind == "result":
                        tool = value.name
                        if value.status == "error":
                            meta["trace"].append(["error", value.text])
                            continue
                        payload = json.loads(value.text)
                        if tool == "search_schedule":
                            meta["references"] = [{"id": i["id"], "title": i["title"]} for i in payload[:5]]
                        if tool in WRITES:
                            meta.pop("references", None)
                            if tool == "save_schedule":
                                item = payload["item"]
                                meta["references"] = [{"id": item["id"], "title": item["title"]}]
                            elif tool == "delete_schedule":
                                meta["deleted"] = True
                            meta["saved"] = True
                            result = write_result(value)
                            saved.append(result)
                            text = confirmation(result)
                            meta["trace"].append(["result", text])
                            if tool in ("save_schedule", "delete_schedule"):
                                meta["charts"] = [r for r in final_conflicts(saved) if r.get("conflicts")]
                            record(step=f"{tool} {text}")
                        else:
                            if tool not in ("query_database", "recall_memory"):
                                snapshot = value.text
                            if tool == "recall_memory":
                                summary = f"读取记忆 · {len(payload['memories'])} 条"
                            elif tool == "query_database":
                                summary = f"只读查询 · {len(payload['rows'])} 行" + ("（已截断）" if payload["truncated"] else "")
                            elif tool == "availability":
                                summary = f"空闲 {len(payload['free'])} 段 · 忙碌 {payload['busy_minutes']} 分钟"
                            elif tool == "compare_schedule":
                                meta.setdefault("charts", []).append(payload)
                                summary = f"时间比较 · {len(payload['comparison'])} 项"
                            else:
                                unit = "人" if tool == "list_people" else "项"
                                summary = f"{tool} 返回 {len(payload)} {unit}"
                            meta["trace"].append(["result", summary])
                            record(step=summary)
                    else:
                        meta["trace"].append([kind, value])
                        if kind == "tool":
                            record(step=f"正在调用 {value}")
                        if kind == "program":
                            meta["status"] = value
                if part["type"] == "updates" and "model" in part["data"]:
                    reply = part["data"]["model"]["messages"][-1]
                    if reply.tool_calls:
                        continue
                    if not reply.text.strip():
                        meta["status"] = "模型未返回答复"
                    if not meta.get("status"):
                        meta["trace"].append(["note", "模型答复"])
                    answer = reply.text.strip() or "模型未返回有效答复，请稍后再试。"
                    record(answer=answer)
                    return
        except Exception:
            if attempt.cancelled:
                return
            meta["status"] = "执行失败"
            meta["trace"].append(["error", "处理未完成，程序已停止本次尝试"])
            if snapshot:
                meta["status"] = "查询已返回 · 答复未收全"
            if attempt.writing:
                # 会话库本身可能已不可用，直接从业务库取本次全部已提交回执。
                try:
                    with store.database() as db:
                        result = store.request_result(db, key)
                except (OSError, sqlite3.Error):
                    result = None
                confirmed = confirmation(result or {"action": "sequence", "results": saved})
                if confirmed:
                    meta.update(saved=True, status="已保存 · 答复未收全")
                    record(answer=confirmed + "\n执行中断，请核对剩余要求。")
                    return
            record(answer="模型请求失败，请稍后再试。")
