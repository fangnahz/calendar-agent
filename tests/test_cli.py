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


def request_person(name, call_id="create"):
    return {"name": "create_person", "args": {"name": name}, "id": call_id}


def test_create_and_list_after_restart(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    names = ["张三", "李四", "张三"]
    created = []

    def reply(messages):
        last = messages[-1]
        if last.type == "human":
            if last.content == "名单":
                call = {"name": "list_people", "args": {}, "id": "read"}
            else:
                call = request_person(last.content)
            return AIMessage(content="", tool_calls=[call])
        result = json.loads(last.content)
        if last.name == "create_person":
            created.append(result)
            return AIMessage(content="已创建" + result["name"])
        assert result == created
        return AIMessage(content=f"共 {len(result)} 人")

    monkeypatch.setattr(sys, "stdin", io.StringIO("张三\n李四\n张三\n"))
    run_cli(reply)
    assert [p["name"] for p in created] == names
    assert all(type(p["id"]) is int for p in created)
    assert len({p["id"] for p in created}) == 3

    monkeypatch.setattr(sys, "stdin", io.StringIO("名单\n名单\n"))
    run_cli(reply)
    assert capsys.readouterr().out.splitlines() == [
        "已创建张三", "已创建李四", "已创建张三", "共 3 人", "共 3 人"
    ]


@pytest.mark.parametrize("name", ["  ", "张三"])
def test_invalid_name_or_blocked_database(monkeypatch, tmp_path, capsys, name):
    monkeypatch.chdir(tmp_path)
    if name.strip():
        (tmp_path / "data").touch()
    monkeypatch.setattr(sys, "stdin", io.StringIO("新建人物\n"))

    def reply(messages):
        if messages[-1].type == "human":
            return AIMessage(content="", tool_calls=[request_person(name)])
        assert messages[-1].status == "error"
        assert "读取" not in messages[-1].content
        return AIMessage(content="未能创建")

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
                    {"id": "read", "name": "list_people", "args": {}}
                ])
            return AIMessage(content="", tool_calls=[
                request_person("张三", "first"), request_person("张三", "second")
            ])
        if last.name == "list_people":
            assert [p["name"] for p in json.loads(last.content)] == ["张三"]
            return AIMessage(content="共 1 人")
        if last.tool_call_id == "second":
            return AIMessage(content="", tool_calls=[request_person("张三", "retry")])
        return AIMessage(content="完成")

    run_cli(reply)
    assert "共 1 人" in capsys.readouterr().out
