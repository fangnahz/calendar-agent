import io
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from langchain_core.messages import AIMessage
from main import main


def run_cli(reply):
    model = Mock()
    model.bind_tools.return_value.invoke.side_effect = reply
    main(model)


@pytest.mark.parametrize("people", [[], [{"id": 1, "name": "张三"}, {"id": 2, "name": "张三"}]])
def test_list_people(monkeypatch, tmp_path, capsys, people):
    database = tmp_path / "data/calendar.sqlite3"
    before = None
    if people:
        (tmp_path / "data").mkdir()
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE person(id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
            db.executemany("INSERT INTO person VALUES (:id, :name)", people)
        before = database.read_bytes()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO("现在有哪些人？\n"))

    def reply(messages):
        if messages[-1].type == "human":
            return AIMessage(content="", tool_calls=[
                {"name": "list_people", "args": {}, "id": "query"}
            ])
        rows = json.loads(messages[-1].content)
        assert rows == people
        names = "、".join(row["name"] for row in rows)
        return AIMessage(content=f"目前有 {len(rows)} 人，{names}")

    run_cli(reply)
    output = capsys.readouterr().out
    assert f"{len(people)} 人" in output
    if people:
        assert output.count("张三") == 2
        assert database.read_bytes() == before
    else:
        assert not database.exists()


@pytest.mark.parametrize("blocked_path", [False, True])
def test_read_failure_after_greeting(monkeypatch, tmp_path, capsys, blocked_path):
    monkeypatch.chdir(tmp_path)
    if blocked_path:
        (tmp_path / "data").touch()
    else:
        (tmp_path / "data").mkdir()
        (tmp_path / "data/calendar.sqlite3").write_bytes(b"broken database")
    monkeypatch.setattr(sys, "stdin", io.StringIO("你好\n有几个人？\n"))

    def reply(messages):
        if messages[-1].type == "tool":
            assert messages[-1].status == "error"
            return AIMessage(content="无法读取名单")
        if messages[-1].content == "你好":
            return AIMessage(content="你好！")
        return AIMessage(content="", tool_calls=[
            {"name": "list_people", "args": {}, "id": "query"}
        ])

    run_cli(reply)
    assert capsys.readouterr().out.splitlines() == ["你好！", "无法读取名单"]


def test_missing_model_config(tmp_path):
    script = Path(__file__).resolve().parents[1] / "main.py"
    result = subprocess.run(
        [sys.executable, script], cwd=tmp_path, input="", capture_output=True, text=True,
        env={"LLM_BASE_URL": "https://example.invalid", "LLM_MODEL": "  ",
             "OPENAI_API_KEY": "unrelated-key"},
    )
    assert result.returncode != 0
    assert "LLM_MODEL" in result.stderr and "LLM_API_KEY" in result.stderr
    assert "unrelated-key" not in result.stderr


def request_list():
    return {"name": "list_people", "args": {}, "id": "read"}


def request_person(name, call_id="create"):
    return {"name": "create_person", "args": {"name": name}, "id": call_id}


def test_create_and_list_after_restart(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    names = ["张三", "李四", "张三"]
    listings = []

    def reply(messages):
        last = messages[-1]
        if last.type == "human":
            if last.content == "名单":
                call = request_list()
            else:
                call = request_person(last.content)
            return AIMessage(content="", tool_calls=[call])
        if last.name == "create_person":
            return AIMessage(content="核对完毕")
        result = json.loads(last.content)
        assert last.name == "list_people"
        listings.append(result)
        return AIMessage(content=f"共 {len(result)} 人")

    monkeypatch.setattr(sys, "stdin", io.StringIO("张三\n李四\n张三\n"))
    run_cli(reply)
    confirmations = capsys.readouterr().out.splitlines()
    monkeypatch.setattr(sys, "stdin", io.StringIO("名单\n名单\n"))
    run_cli(reply)
    assert capsys.readouterr().out.splitlines() == ["共 3 人", "共 3 人"]
    people, repeated = listings
    assert people == repeated
    assert [p["name"] for p in people] == names
    assert all(type(p["id"]) is int for p in people)
    assert len({p["id"] for p in people}) == 3
    assert confirmations == [f"已创建{p['name']}（ID {p['id']}）" for p in people]


def test_blocked_database(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").touch()
    monkeypatch.setattr(sys, "stdin", io.StringIO("新建人物\n"))

    def reply(messages):
        if messages[-1].type == "human":
            return AIMessage(content="", tool_calls=[request_person("张三")])
        return AIMessage(content="已成功创建张三")

    run_cli(reply)
    assert capsys.readouterr().out.strip() == "未能创建"
    assert not (tmp_path / "data/calendar.sqlite3").exists()


def test_repeated_tool_calls_create_only_one_person(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO("创建张三\n查名单\n"))

    def reply(messages):
        last = messages[-1]
        if last.type == "human":
            if last.content == "查名单":
                return AIMessage(content="", tool_calls=[
                    request_list()
                ])
            return AIMessage(content="", tool_calls=[
                request_person("张三", "first"), request_person("张三", "second")
            ])
        if last.name == "list_people":
            assert [p["name"] for p in json.loads(last.content)] == ["张三"]
            return AIMessage(content="共 1 人")
        assert last.name == "create_person"
        return AIMessage(content="核对完毕")

    run_cli(reply)
    assert "共 1 人" in capsys.readouterr().out


def test_multiple_creations_in_one_turn(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO("创建张三和李四\n"))

    def reply(messages):
        if messages[-1].type == "tool":
            return AIMessage(content="核对完毕")
        return AIMessage(content="", tool_calls=[
            request_person("张三", "first"), request_person("李四", "second")
        ])

    run_cli(reply)
    answer = capsys.readouterr().out
    assert "张三（ID 1）" in answer and "李四（ID 2）" in answer


def report_single_person(result):
    assert json.loads(result.content) == [{"id": 1, "name": "张三"}]
    return AIMessage(content="只有张三")


@pytest.mark.parametrize("args", [{}, {"name": "  "}])
def test_clarify_then_create_once(monkeypatch, tmp_path, capsys, args):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO("帮我创建一个人\n张三\n名单\n"))

    def reply(messages):
        last = messages[-1]
        if last.type == "tool":
            if last.name == "create_person":
                return AIMessage(content="核对完毕")
            return report_single_person(last)
        if last.content == "帮我创建一个人":
            call = {"id": "missing", "name": "create_person", "args": args}
        elif last.content == "张三":
            assert "姓名" in messages[-2].text
            assert not (tmp_path / "data/calendar.sqlite3").exists()
            call = request_person("张三")
        else:
            call = request_list()
        return AIMessage(content="", tool_calls=[call])

    run_cli(reply)
    question, confirmation, listing = capsys.readouterr().out.splitlines()
    assert "姓名" in question and "张三" in confirmation and listing == "只有张三"


def test_read_and_write_failures_preserve_people(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO("创建张三\n查名单\n创建李四\n再查名单\n"))
    db = tmp_path / "data/calendar.sqlite3"
    backup = tmp_path / "saved"

    def reply(messages):
        last = messages[-1]
        if last.type == "tool":
            if last.status == "error":
                return AIMessage(content="0 人")
            if last.name == "create_person":
                return AIMessage(content="核对完毕")
            return report_single_person(last)
        if last.text == "创建张三":
            call = request_person("张三")
        elif last.text == "查名单":
            db.rename(backup)
            db.mkdir()
            call = request_list()
        elif last.text == "创建李四":
            call = request_person("李四")
        else:
            db.rmdir()
            backup.rename(db)
            call = request_list()
        return AIMessage(content="", tool_calls=[call])

    run_cli(reply)
    _, read_error, write_error, restored = capsys.readouterr().out.splitlines()
    assert any(word in read_error for word in ("无法", "失败", "未能"))
    assert "0 人" not in read_error and "为空" not in read_error
    assert any(word in write_error for word in ("无法", "失败", "未能"))
    assert "已创建" not in write_error
    assert restored == "只有张三"


def test_duplicate_list_requests_share_one_result(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO("有哪些人，一共几人？\n"))

    def reply(messages):
        if messages[-1].type == "human":
            return AIMessage(content="", tool_calls=[request_list(), dict(request_list(), id="again")])
        results = [m.content for m in messages if m.type == "tool"]
        assert results == ["[]"]
        return AIMessage(content="0 人")

    run_cli(reply)
    assert "0 人" in capsys.readouterr().out
