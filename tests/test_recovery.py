import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage

from backend import store
from test_web import create, query, running_client


@pytest.fixture
def model(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return Mock()


def chat(client, session, message, key=None):
    response = client.post("/chat", json={"session": session, "message": message,
                                          "request": key or str(uuid4())}, timeout=15)
    response.raise_for_status()
    return [json.loads(s[6:]) for s in response.text.splitlines() if s][-1]


def test_interrupt_twice(model):
    stop = Event()
    ready = [Event(), Event()]

    def reply(messages):
        if messages[-1].type == "tool":
            return AIMessage(content="核对完毕")
        text = messages[-1].text
        if "张小三" in text:
            assert text == "创建一个人物\n叫张三\n不对，叫张小三"
            return create("张小三")
        ready[int("张三" in text)].set()
        assert stop.wait(10)
        return create("不应执行")

    model.bind_tools.return_value.invoke.side_effect = reply
    session = str(uuid4())
    with running_client(model) as client, ThreadPoolExecutor() as pool:
        try:
            first = pool.submit(chat, client, session, "创建一个人物")
            assert ready[0].wait(4)
            second = pool.submit(chat, client, session, "叫张三")
            assert ready[1].wait(4)
            result = chat(client, session, "不对，叫张小三")
            assert result["meta"]["merged"] == 3
            assert first.result()["interrupted"] and second.result()["interrupted"]
        finally:
            stop.set()
        rows = client.get("/sessions").json()[session]
        assert [t["phase"] for t in rows] == ["interrupted", "interrupted", "done"]
        assert [t["answer"] for t in rows] == [None, None, "已创建张小三（ID 1）"]
        assert client.get("/people").json() == [{"id": 1, "name": "张小三"}]


def test_wait_after_write(model, monkeypatch):
    entered, release, processed = Event(), Event(), Event()
    save = store.write

    def write(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return save(*args, **kwargs)

    def reply(messages):
        if messages[-1].type == "tool":
            return AIMessage(content="核对完毕")
        if len(messages) == 2:
            return create("王明")
        assert messages[-1].text == "刚才建了谁？\n给我 ID"
        assert messages[-2].text == "已创建王明（ID 1）"
        processed.set()
        return AIMessage(content="王明 ID 1")

    monkeypatch.setattr(store, "write", write)
    model.bind_tools.return_value.invoke.side_effect = reply
    session = str(uuid4())
    with running_client(model) as client, ThreadPoolExecutor() as pool:
        try:
            first = pool.submit(chat, client, session, "创建王明")
            assert entered.wait(5)
            assert chat(client, session, "刚才建了谁？")["turn"]["phase"] == "queued"
            last = chat(client, session, "给我 ID")["turn"]
            assert last["phase"] == "queued" and not last["steps"]
        finally:
            release.set()
        assert "王明" in first.result()["answer"]
        assert processed.wait(4)
        assert client.get(f"/turns/{last['id']}").json()["answer"] == "王明 ID 1"


def test_form_and_chat_receipts(model):
    model.bind_tools.return_value.invoke.side_effect = [create("老王"), AIMessage(content="核对完毕")]
    key, session, other = [str(uuid4()) for _ in range(3)]
    with running_client(model) as client, ThreadPoolExecutor() as pool:
        body = {"request": key, "name": " 老王 "}
        assert client.get(f"/requests/{key}").json()["state"] == "unknown"
        results = list(pool.map(lambda _: client.post("/people", json=body), range(6)))
        assert {r.json()["state"] for r in results} <= {"saved", "running"}
        assert client.post("/people", json=dict(body, name="李")).status_code == 409
        assert chat(client, session, "创建老王", other)["meta"]["saved"]
        chat(client, session, "创建老王", other)
        assert client.post("/chat", json={"request": other, "session": session, "message": "李"}).status_code == 409
        assert client.post("/people", json={"request": str(uuid4()), "name": "王总", "id": 2}).is_success
        assert len(client.get("/people").json()) == 2
    with running_client(model) as client:
        assert client.get(f"/requests/{other}").json()["result"]["person"] == {"id": 2, "name": "老王"}
        assert client.get(f"/requests/{key}").json()["result"]["person"]["id"] == 1
        late = str(uuid4())
        assert client.post(f"/requests/{late}/stop").json()["state"] == "absent"
        assert client.post("/people", json=dict(body, request=late)).status_code == 409
        assert client.post(f"/requests/{other}/stop").json()["state"] == "saved"
        assert model.bind_tools.return_value.invoke.call_count == 2


def test_counts_failure_and_intercept(model):
    model.bind_tools.return_value.invoke.side_effect = [
        create(" "), create("甲", "乙"), AIMessage(content="核对完毕"),
        create("甲", "甲"), AIMessage(content="核对完毕"), query(), RuntimeError("secret")
    ]
    with running_client(model) as client:
        for counts in [(1, 0), (2, 1), (2, 1), (2, 1)]:
            result = chat(client, str(uuid4()), "测试")
            kinds = [pair[0] for pair in result["meta"]["trace"]]
            assert (kinds.count("model"), kinds.count("tool")) == counts
        assert "查询已返回" in result["meta"]["status"]
        assert "secret" not in client.get("/sessions").text


@pytest.mark.parametrize("committed,cancel", [(True, False), (False, False), (True, True)])
def test_restart_does_not_replay_pending(model, tmp_path, committed, cancel):
    """真正停止持有 SQLite 锁的服务，分别在事务前、提交后截断。"""
    import os
    import socket
    import subprocess
    import sys
    import time
    from pathlib import Path

    import httpx

    script = """
import sys, threading, uvicorn
from pathlib import Path
from unittest.mock import Mock
from langchain_core.messages import AIMessage
from backend import store
from web import create_app
original = store.write
def gate(*args, **kwargs):
    if sys.argv[2] == 'True':
        original(*args, **kwargs)
    Path('blocked').touch()
    threading.Event().wait(30)
store.write = gate
model = Mock()
model.bind_tools.return_value.invoke.return_value = AIMessage(content='',tool_calls=[
    dict(id='call',name='create_person',args=dict(name='甲'))])
uvicorn.run(create_app(model),port=int(sys.argv[1]),log_level='error')
"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-c", script, str(port), str(committed)],
                            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])})
    session, key = str(uuid4()), str(uuid4())
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}") as client:
            for _ in range(100):
                try:
                    if client.get("/sessions").is_success:
                        break
                except httpx.ConnectError:
                    time.sleep(.05)
            with client.stream("POST", "/chat", json=dict(message="创建甲", session=session, request=key)) as r:
                assert "正在请求模型" in next(r.iter_lines())
            for _ in range(100):
                if (tmp_path / "blocked").exists():
                    break
                time.sleep(.02)
            assert (tmp_path / "blocked").exists()
            assert client.get(f"/requests/{key}").json()["state"] == ("saved" if committed else "running")
            for text in ["名单", "还有谁"]:
                assert chat(client, session, text)["turn"]["phase"] == "queued"
    finally:
        proc.kill()
        proc.wait()
    invoke = model.bind_tools.return_value.invoke
    invoke.return_value = AIMessage(content="继续完成")
    with running_client(model) as client:
        rows = client.get("/sessions").json()[session]
        assert [row["phase"] for row in rows] == ["stopped", "queued", "queued"]
        assert not any(row["running"] for row in rows)
        assert client.get(f"/requests/{key}").json()["state"] == ("saved" if committed else "absent")
        assert not invoke.called
        path = f"/sessions/{session}/pending?cancel={cancel}"
        assert client.post(path).is_success
        assert client.post(path).status_code == 409
        assert invoke.call_count == int(not cancel)
        if not cancel:
            assert invoke.call_args.args[0][-1].text == "名单\n还有谁"
        rows = client.get("/sessions").json()[session]
        assert rows[-1]["phase"] == ("cancelled" if cancel else "done")
        assert len(client.get("/people").json()) == int(committed)


def test_registration_racing_stop(model):
    with running_client(model) as client, ThreadPoolExecutor() as pool:
        successes = 0
        for n in range(8):
            key = str(uuid4())
            payload = {"request": key, "name": f"人物{n}"}
            stop = pool.submit(client.post, f"/requests/{key}/stop")
            saved = client.post("/people", json=payload)
            stop.result().raise_for_status()
            result = client.get(f"/requests/{key}").json()
            if saved.status_code == 409:
                assert result["state"] == "absent"
                assert client.post("/people", json=payload).status_code == 409
            else:
                assert saved.json() == result and result["state"] == "saved"
                successes += 1
        assert len(client.get("/people").json()) == successes


def test_model_success_without_a_tool_is_not_an_acknowledgement(model):
    invoke = model.bind_tools.return_value.invoke
    invoke.side_effect = [AIMessage(content="已合并：保留 ID 1"), AIMessage(content="已合并")]
    with running_client(model) as client:
        frame = chat(client, str(uuid4()), "合并 ID 1 和 ID 2")
        assert "未执行" in frame["answer"] and "已合并" not in frame["answer"]
        assert not frame["meta"].get("saved")
        assert invoke.call_count == 2
        assert client.get("/people").json() == []


def test_chat_idempotency_without_session(model):
    model.bind_tools.return_value.invoke.side_effect = [create("王明"), AIMessage(content="核对完毕")]
    with running_client(model) as client:
        body = {"message": "创建王明", "request": str(uuid4())}
        for _ in range(2):
            assert client.post("/chat", json=body).is_success
        assert client.get("/people").json() == [{"id": 1, "name": "王明"}]
        assert model.bind_tools.return_value.invoke.call_count == 2


def test_no_delete_by_stale_id_and_manual_field_patch(model):
    store.write("meeting", "schedule", fields={"title": "评审", "start": "2026-09-05T10:00"})
    delete = AIMessage(content="", tool_calls=[{"name": "delete_schedule", "args": {"item_id": 1}, "id": "d"}])
    model.bind_tools.return_value.invoke.return_value = delete
    with running_client(model) as client:
        frame = chat(client, str(uuid4()), "取消刚才那个会")
        assert frame["meta"]["status"] == "未执行"
        result = client.patch("/items/1", json={"request": str(uuid4()), "start": "2026-09-05T10:30"}).json()
        assert result["result"]["item"]["end"] == "2026-09-05T11:00"


def test_batch_receipt_after_restart(model):
    key = str(uuid4())
    model.bind_tools.return_value.invoke.side_effect = [create("甲", "乙"), AIMessage(content="核对完毕")]
    with running_client(model) as client:
        result = chat(client, str(uuid4()), "创建甲，乙", key)
        tools = [value for kind, value in result["meta"]["trace"] if kind == "tool"]
        assert tools == ["create_people"]
    with running_client(model) as client:
        receipt = client.get(f"/requests/{key}").json()
        assert receipt["state"] == "saved"
        assert receipt["result"]["people"] == client.get("/people").json() == [
            {"id": 1, "name": "甲"}, {"id": 2, "name": "乙"}
        ]


def test_operation_receipts_are_ordered_and_idempotent(model):
    from backend import journal
    from backend.tools import confirmation

    journal.initialize()
    key = str(uuid4())
    with journal.database() as db:
        journal.register(db, key, ["session", "创建甲乙"], "writing")
    first = store.Operation(key, 1)
    a = store.write(first, "person", name="甲")
    with pytest.raises(store.Invalid):
        store.write(store.Operation(key, 2), "people", names=["丙", " "])
    b = store.write(store.Operation(key, 3), "person", name="乙")
    assert store.write(first, "person", name="甲") == a
    with pytest.raises(store.Invalid):
        store.write(first, "person", name="丙")
    journal.initialize()
    outcome = journal.check(key)
    assert outcome["state"] == "saved"
    assert outcome["result"]["results"] == [a, b]
    assert confirmation(outcome["result"]) == "已创建甲（ID 1）\n已创建乙（ID 2）"
    with store.database() as db:
        assert store.people(db) == [a["person"], b["person"]]


def test_undo_restores_only_deletions_from_sequence(model):
    for i in (1, 2):
        store.write(str(i), "schedule", fields={"title": str(i), "start": "2027-01-01T09:00"})
        store.write(store.Operation("chat", i), "delete", item_id=i, fields={}, delete=True)
    store.write(store.Operation("chat", 3), "person", name="甲")
    result = store.write("undo", "restore_items", deletion="chat")
    assert [r["id"] for r in result["restored"]] == [1, 2]
    with pytest.raises(store.Invalid):
        store.write("again", "restore_items", deletion="chat")


def test_partial_progress_reconnect_and_no_replay(model):
    key, session = str(uuid4()), str(uuid4())
    entered, release = Event(), Event()
    invoke = model.bind_tools.return_value.invoke

    def reply(messages):
        if messages[-1].type == "human":
            return create("甲")
        if json.loads(messages[-1].text)["name"] == "甲":
            entered.set()
            assert release.wait(10)
            return create("乙")
        raise TimeoutError("private")

    invoke.side_effect = reply
    with running_client(model) as client, ThreadPoolExecutor() as pool:
        future = pool.submit(chat, client, session, "创建甲和乙", key)
        try:
            assert entered.wait(5)
            partial = client.get(f"/requests/{key}").json()
            assert partial["running"] and partial["result"]["person"]["name"] == "甲"
            assert chat(client, session, "创建甲和乙", key)["turn"]["running"]
        finally:
            release.set()
        last = future.result()
        assert last["meta"]["progress"] == dict(tools=2, writes=2, people_created=2, errors=0, deferred=0)
        assert "已创建甲" in last["answer"] and "已创建乙" in last["answer"]
        assert "核对失败" in last["answer"] and "private" not in last["answer"]
    with running_client(model) as client:
        final = client.get(f"/requests/{key}").json()
        assert not final.get("running")
        assert [r["person"] for r in final["result"]["results"]] == client.get("/people").json()
        assert chat(client, session, "创建甲和乙", key)["turn"]["answer"] == last["answer"]
        assert invoke.call_count == 3


def test_stream_failure_with_session_store_unavailable(model, monkeypatch):
    from backend import conversation, journal

    class InterruptedGraph:
        def stream(self, *args, **kwargs):
            conversation.before_call.get()("create_person")
            key = conversation.request_id.get()
            for i, name in enumerate(["甲", "乙"], 1):
                store.write(store.Operation(key, i), "person", name=name)
            path = store.DB.with_name("sessions.sqlite3")
            path.rename(path.with_suffix(".backup"))
            path.mkdir()
            raise RuntimeError("private")

    journal.initialize()
    monkeypatch.setattr(conversation, "build_agent", lambda model: InterruptedGraph())
    frames = list(conversation.Conversations(model).send("s", "k", "创建甲乙"))
    assert "已创建甲" in frames[-1]["answer"] and "已创建乙" in frames[-1]["answer"]
    assert "执行中断" in frames[-1]["answer"] and "历史保存失败" in frames[-1]["warning"]


def test_bulk_reschedule_drops_intermediate_conflict(model):
    from test_loop import call
    for name, hour in [("晨会", "09"), ("评审", "10")]:
        store.write(str(uuid4()), "schedule", fields={"title": name, "start": f"2027-01-01T{hour}:00"})
    model.bind_tools.return_value.invoke.side_effect = [
        call("search_schedule"),
        call("save_schedule", item_id=1, start="2027-01-01T09:30"),
        call("save_schedule", item_id=2, start="2027-01-01T10:30"),
        AIMessage(content="核对完毕"),
    ]
    with running_client(model) as client:
        frame = chat(client, str(uuid4()), "晨会和评审都推迟半小时")
        assert frame["answer"].count("已修改") == 2
        assert "重叠" not in frame["answer"]
        assert not frame["meta"]["charts"]
        assert any("重叠" in text for kind, text in frame["meta"]["trace"] if kind == "result")
