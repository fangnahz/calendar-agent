# Calendar Agent

一个用中文管理个人日程的网页助手。你可以先问“评审推迟一小时会怎样？”，比较两个时间方案，再决定要不要改。对话里保留当时的推演，右侧周历显示当前已保存的安排。

![示例工作空间。评审若推迟一小时会与面试重叠半小时，右侧周历仍显示原安排](docs/guides/workspace.png)

截图使用虚构人物和日程。每条答复前默认展开 SSE 详情，可以核对模型请求、工具调用和实际结果。正文末尾的「✓ 回复完成」表示本轮回复已结束，写入结果以回执为准。[设计记录](docs/design/DESIGN.md)说明了助手怎样识别目标、发现冲突和恢复断开的对话。

## 本地运行

需要 [uv](https://docs.astral.sh/uv/)、Python 3.13 和支持原生工具调用的 OpenAI Chat Completions 兼容模型。uv 可以自动安装项目指定的 Python。前端无需构建。

在仓库根目录执行

```sh
uv sync --locked
cp -n .env.example .env
```

在本地编辑 `.env`，填入模型服务提供的值。终端已有的同名环境变量优先。

| 配置 | 对应字段 | 填写方式 |
| --- | --- | --- |
| `LLM_BASE_URL` | endpoint | 服务基础地址，如 `https://example.com/v1`，也接受以 `/chat/completions` 结尾的地址 |
| `LLM_MODEL` | model | 服务授权的模型名 |
| `LLM_API_KEY` | api_key | 本地密钥，请勿提交 |

```sh
uv run --locked --env-file .env uvicorn web:create_app --factory --host 127.0.0.1 --port 8001
```

打开 [本机工作空间](http://127.0.0.1:8001/)。建议用桌面版 Chromium，在同一个数据目录只启动一个服务进程。可拖动两条分隔线、收起会话栏、复位布局或切换浅色。命令行入口为 `uv run --locked --env-file .env main.py`，每行一轮，Ctrl+D 结束。

## 三分钟演示

使用空库时按下表逐条发送。模型的措辞和工具调用次数可以变化。演示前可在月历中点选明天，必要时滚动到下午。

| 发送的消息或操作 | 观察点 |
| --- | --- |
| 创建一个人 | 助手追问姓名。切换会话不会把待回答的问题带过去 |
| 老王 | 返回人物 ID，右栏「人物」可查看、改名、维护别名 |
| 明天下午三点到四点和老王在会议室 A 开项目评审 | 在「日程」中找到评审。重名时按实际 ID 补充 |
| 明天下午四点半到五点半安排产品面试 | 两场会相隔半小时 |
| 如果把项目评审推迟一小时，会怎样？ | 回复内的时间图标出与面试重叠的 30 分钟，周历不变 |
| 那改到三点半呢？ | 第二张图显示首尾相接。点开右栏的面试详情 |
| 确认把刚才讨论的评审改到三点半 | 只有评审改期，面试仍被选中，旧图保持原样 |
| 评审实际改了几次？为什么没有改到四点？ | 对照本会话的假设和已提交的操作记录 |
| 取消明天的产品面试 | 核对删除回执和周历。也可刷新后询问明天的安排 |

右栏保存详情直接写入本地数据库。对话和表单共享数据，同一字段以后一次成功保存为准。一次可以创建多位人物，例如「创建小李，小王，小林」，回执列出每个人的 ID。每轮最多写一项日程。人物合并要明确给出两个 ID，保留较小 ID 和主名。合并与删除没有一键撤销。

## 数据与恢复

- 面向本机单用户，未设置访问控制。请使用模拟数据，保持服务仅监听回环地址。模型服务会收到本会话消息及相关工具结果。LangSmith 追踪默认关闭，开启后还会向 LangSmith 发送追踪数据。
- `data/calendar.sqlite3` 保存人物、日程、参与关系及操作回执，`data/sessions.sqlite3` 保存网页消息、执行记录和请求状态。数据为明文，重启沿用原目录。CLI 与网页共用业务库，CLI 会话本身只保留到退出。
- 写入前可连续发送更正，写入开始后的补充会等待原结果。连接中断先点「核对结果」，不要重复创建。重启后可继续或取消尚未执行的暂存消息。浏览器本地保存布局和未决请求凭据，清除网站数据会丢失这些凭据。未发送草稿仅保留在当前页面。

## 测试

自动化使用模拟模型和临时 SQLite，无需模型密钥。运行 `uv run --locked pytest -q` 可执行基础测试。完整测试还需要 Playwright 和 Chromium。

```sh
uv run --with playwright playwright install chromium
uv run --locked --with playwright pytest -q
```

## 项目结构

| 路径 | 用途 |
| --- | --- |
| [main.py](main.py) | 提示词、LangGraph 循环、模型配置与 CLI |
| [web.py](web.py) | FastAPI、SSE、工作空间读写及核对接口 |
| [backend/](backend/) | 工具、领域操作、SQLite、会话与并发控制 |
| [frontend/](frontend/) | 原生 HTML、CSS、JavaScript 工作空间 |
| [tests/](tests/) | 工具、CLI、HTTP、浏览器及进程重启测试 |
| [docs/requirements/](docs/requirements/task-spec.md) | 编程题原文 |
| [docs/design/](docs/design/DESIGN.md) | 架构、领域决策及限制 |
| [docs/guides/](docs/guides/) | 截图及学习教程 |

## 交付前检查

用独立检出验证依赖和启动命令，按上表演练，检查 [.env.example](.env.example) 仅含占位配置。分享私有仓库时，需另行确认评审账号有读取权限。
