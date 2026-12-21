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
