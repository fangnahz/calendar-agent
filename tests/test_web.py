import json
import socket
import sqlite3
from contextlib import closing
from threading import Event, Thread
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
import uvicorn
from langchain_core.messages import AIMessage

from web import create_app


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    model = Mock()
    app = create_app(model)
    with socket.create_server(("127.0.0.1", 0)) as sock:
        runner = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = Thread(target=runner.run, args=([sock],))
        thread.start()
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{sock.getsockname()[1]}") as client:
                yield client, model.bind_tools.return_value.invoke
        finally:
            runner.should_exit = True
            thread.join()


def test_greeting_streams_before_reply(server):
    client, invoke = server
    release = Event()

    def slow_reply(messages):
        assert release.wait(5)
        return AIMessage(content="你好！", response_metadata={"private": "secret"})

    invoke.side_effect = slow_reply
    with client.stream("POST", "/chat", json={"message": "你好"}) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = response.iter_lines()
        try:
            assert next(lines) == 'data: {"step": "正在请求模型"}'
            assert next(lines) == ""
        finally:
            release.set()
        assert list(lines) == ['data: {"answer": "你好！"}', ""]


def query():
    return AIMessage(content="内部内容", tool_calls=[
        {"name": "list_people", "args": {}, "id": "private"}
    ])


def events(client, message="有哪些人？", session=None):
    body = {"message": message, "session": session or str(uuid4())}
    response = client.post("/chat", json=body)
    response.raise_for_status()
    return [json.loads(line.removeprefix("data: ")) for line in response.text.splitlines() if line]


@pytest.mark.parametrize("names", [[], ["小林", "小林"]])
def test_list_people(server, names):
    from main import create_person

    client, invoke = server
    for name in names:
        create_person.invoke({"name": name})

    def reply(messages):
        if messages[-1].type == "human":
            return query()
        rows = json.loads(messages[-1].text)
        return AIMessage(content="、".join(row["name"] for row in rows) or "暂无人物")

    invoke.side_effect = reply
    assert events(client) == [
        {"step": "正在请求模型"},
        {"step": "正在调用 list_people"},
        {"step": f"list_people 返回 {len(names)} 人"},
        {"step": "正在请求模型"},
        {"answer": "、".join(names) or "暂无人物"},
    ]


def test_failures_do_not_leak_details(server, tmp_path):
    client, invoke = server
    invoke.side_effect = RuntimeError("secret")
    assert events(client) == [{"step": "正在请求模型"}, {"answer": "模型请求失败，请稍后再试。"}]

    (tmp_path / "data").touch()
    invoke.side_effect = [query()]
    assert events(client) == [
        {"step": "正在请求模型"},
        {"step": "正在调用 list_people"},
        {"answer": "无法读取名单"},
    ]


def test_unknown_tool_is_rejected(server):
    client, invoke = server
    invoke.side_effect = [AIMessage(content="", tool_calls=[
        {"name": "delete_person", "args": {"name": "小林"}, "id": "write"}
    ])]
    assert events(client) == [
        {"step": "正在请求模型"},
        {"answer": "不支持该操作。"},
    ]


def test_empty_model_reply_shows_failure(server):
    client, invoke = server
    invoke.return_value = AIMessage(content="  ", response_metadata={"finish_reason": "length"})
    assert events(client)[-1] == {"answer": "模型未返回有效答复，请稍后再试。"}


def create(*names):
    return AIMessage(content="内部内容", tool_calls=[
        {"name": "create_person", "args": {"name": name}, "id": f"private-{i}"}
        for i, name in enumerate(names)
    ])


def test_clarify_and_create_once(server, tmp_path):
    client, invoke = server
    session = str(uuid4())
    other = str(uuid4())
    question = "请问要创建的人物姓名是什么？"

    def reply(messages):
        if messages[-1].type == "tool":
            return AIMessage(content=json.loads(messages[-1].text)[0]["name"])
        if messages[-1].text == "名单":
            return query()
        if messages[-1].text == "你好":
            assert len(messages) == 2
            return AIMessage(content="你好！")
        if messages[-1].text == "创建一个人":
            return AIMessage(content=question)
        assert [m.text for m in messages[1:]] == ["创建一个人", question, "小林"]
        return create("小林", "小林")

    invoke.side_effect = reply
    assert events(client, "创建一个人", session)[-1] == {"answer": question}
    assert events(client, "你好", other)[-1] == {"answer": "你好！"}
    database = tmp_path / "data/calendar.sqlite3"
    assert not database.exists()
    assert events(client, "小林", session) == [
        {"step": "正在请求模型"},
        {"step": "正在调用 create_person"},
        {"step": "create_person 已创建小林（ID 1）"},
        {"answer": "已创建小林（ID 1）"},
    ]
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT id, name FROM person").fetchall() == [(1, "小林")]
    assert events(client, "名单", other)[-1] == {"answer": "小林"}


def test_conflicting_names_and_write_failure(server, tmp_path):
    client, invoke = server
    invoke.side_effect = [create("甲", "乙"), create("小林")]
    assert events(client, "创建甲和乙") == [
        {"step": "正在请求模型"},
        {"answer": "请每次只创建一位人物。"},
    ]
    assert not (tmp_path / "data/calendar.sqlite3").exists()
    (tmp_path / "data").touch()
    assert events(client, "创建小林") == [
        {"step": "正在请求模型"},
        {"step": "正在调用 create_person"},
        {"answer": "未能创建"},
    ]
