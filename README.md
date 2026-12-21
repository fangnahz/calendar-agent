# Calendar Agent

一个通过中文对话管理日程的 Web 应用。用户可以直接说“把和老王的会改到后天上午 10 点”，由 Agent 结合上下文决定调用哪些工具、是否需要追问，并反馈操作结果。

网页和命令行均支持多轮对话、创建和查询人物。保留[单页教程](docs/guides/calendar-agent.html)，已整理[编程题原文](docs/requirements/task-spec.md)和项目结构，日程助手功能尚未实现。

[设计详细版](docs/design/domain-model.html)可回顾领域决策与 Agent Loop。[演示版](docs/design/presentation.html)用三轮改期讲解系统，支持左右键翻页。两个 HTML 均可本地离线打开。

当前使用 Python 3.13、uv、LangGraph 和 SQLite。详见[技术选型](docs/design/DESIGN.md#技术选型)。

## 运行人物助手

从仓库根目录运行。需要 uv 和支持工具调用的 OpenAI Chat Completions 兼容模型。

```sh
uv sync --locked
cp -n .env.example .env
```

编辑 `.env`，设置 `LLM_BASE_URL`（endpoint）、`LLM_MODEL`（model）和 `LLM_API_KEY`（api_key）。使用 LiteLLM 时，照填网关给出的基础地址和授权模型名。也支持以 `/chat/completions` 结尾的完整地址。uv 优先使用终端已有的同名变量，切换服务前请清除旧值。不要提交 `.env`。

网页启动后打开 http://127.0.0.1:8000 ，输入“创建一个人”，等助手追问后回答“小林”。展开“执行过程”可核对工具名、姓名和 ID。

桌面三栏演示

1. 在会话 A 发送“创建一个人”。左栏点“新建会话”，在 B 只说“小林”，检查没有接续 A 的创建请求。
2. 在 B 留一段未发送的文字，切回 A 补充“小林”。等待时可切回 B 继续聊天，A 完成时左栏会提示。右栏按 ID 显示共享人物，点选和刷新名单不改变对话。
3. 刷新页面或重启服务，在左栏按首条消息找回会话。已发送的消息、执行过程和答复可恢复。草稿只在本页有效。

创建时如果连接中断，网页不会自动重发。看到“结果未确认”时，请先查询名单，避免重复创建。已经收到的确认会保留在原轮次。

仅供本机单用户、单进程使用。所有访问者都能查看历史。网页将对话和查询时的名单明文保存在 `data/sessions.sqlite3`。人物仍保存在 `data/calendar.sqlite3`。请用模拟姓名测试，模型服务会收到本会话对话和查询结果。

```sh
uv run --env-file .env uvicorn web:create_app --factory
```

命令行支持多轮对话和创建人物，与网页共用本地数据库。

```sh
uv run --env-file .env main.py
```

每行输入一句话，按 Ctrl+D 退出。

1. 在空库中先输入“帮我创建一个人”，等助手追问姓名后回答“张三”。接着依次输入“再添加一个李四”“再新建一个也叫张三的人”。
2. 退出并重新启动，输入“现在有哪些人？”和“一共有几个人？”。应列出三人，其中张三出现两次。
3. 每条消息最多创建一人。再次发送同名创建请求会新增独立记录。首次创建时自动初始化 `data/calendar.sqlite3`，查询只读。

离线执行 `uv run pytest -q`，测试使用独立临时目录和模拟模型。断流测试需要 Playwright 和 Chromium，未安装 Playwright 时会跳过。首次运行可用 `uv run --with playwright playwright install chromium` 安装浏览器，再用 `uv run --with playwright pytest -q` 执行完整测试。

LangSmith 追踪默认关闭。仅在使用模拟数据时，在本地设置 `LANGSMITH_API_KEY` 后运行 `LANGSMITH_TRACING=true uv run --env-file .env main.py`。检查问候只调用模型，查询包含模型请求、list_people 参数与结果、最终回复。开启追踪会将对话和工具数据发送到 LangSmith。

## 项目结构

| 路径 | 用途 |
| --- | --- |
| [docs/requirements/](docs/requirements/) | 编程题原文及需求资料 |
| [docs/design/](docs/design/) | 设计决策、架构与接口说明 |
| [docs/guides/](docs/guides/) | 教程与操作指南。下载或在本地用浏览器打开 HTML 教程 |
| [frontend/](frontend/) | 网页对话界面，展示执行进度和答复 |
| [web.py](web.py) | 网页入口与 SSE 对话接口 |
| [main.py](main.py) | CLI、共享 LangGraph 图、人物工具和模型配置 |
| [.env.example](.env.example) | 模型配置模板，仅含占位密钥 |
| [tests/](tests/) | CLI 和网页 HTTP 流回归测试 |
| [DESIGN.md](docs/design/DESIGN.md) | 记录功能范围、架构和关键设计取舍 |

## 交付前检查

- [ ] 按选定的功能范围完成前后端联调，准备一段现场演示对话。
- [ ] 提供含 `endpoint`、`model`、`api_key` 的示例配置，仅使用占位密钥。
- [ ] 在本页补充依赖安装、模型配置和启动命令，并从全新检出验证运行步骤。
- [ ] 补全设计文档，说明各项决策的理由、假设和限制。
- [ ] 确认面试官可访问 GitHub 仓库。
