# Calendar Agent 文档导航

| 任务 | 查阅位置 |
| --- | --- |
| 了解项目和目录分工 | [README 项目结构](README.md#项目结构) |
| 快速了解功能与扩展设想 | [交互式项目导览](docs/design/showcase.html)，标注待实现的内容仅用于讨论 |
| 运行、配置和演练 | [本地运行](README.md#本地运行)、[三分钟演示](README.md#三分钟演示)、[测试](README.md#测试) |
| 设计工具、匹配策略、冲突处理与会话恢复 | [系统框架](docs/design/DESIGN.md#3-系统框架)，变更时同步记录决策、理由和限制 |
| 核对领域概念 | [领域模型与决策](docs/design/domain-model.md)，当前实现以代码和设计记录为准 |
| 学习工具调用 | [单页实战教程](docs/guides/calendar-agent.html)提供独立练习 |

新增文档按用途放入 `docs/requirements/`（需求）、`docs/design/`（设计）或 `docs/guides/`（教程）。根目录的 README.md 和 AGENTS.md 保留项目入口与导航。移动文档时同步更新引用。

## 本地服务的启动与清理

- 用户平时在终端手动启动服务。除非用户明确要求，不得用 `launchctl` 等方式注册后台服务、配置自动启动或让服务在任务结束后继续运行。
- 开发或测试确有需要时，可以正常停止当前运行的本项目服务，再临时启动测试实例。停止前核对进程归属，等待正在处理的请求结束。不要删除 `data/service.lock` 来绕过独占锁。
- 开发或测试结束时（包括失败或中断），关闭本次启动的所有服务实例，确认进程已退出、占用的端口和独占锁已释放。若曾停止原服务，不要自动恢复，留给用户下次手动启动。未接管的用户实例保持原状。

## 语言与命名规范

- Git 提交信息优先使用中文，包括标题和正文。
- Issue 和 Pull Request 的标题与描述优先使用中文。
- 分支名、Git 标签、Issue 标签等工程标识符在英文更符合行业惯例时使用英文。
- 技术术语、代码标识符和第三方工具名称保留惯用英文表达。

## Agent skills

### Issue tracker

使用 GitHub Issues 管理开发任务。详见[任务管理规范](docs/agents/issue-tracker.md)。

### Triage labels

使用 Matt Pocock Skills 默认的五种任务分诊标签。详见[任务分诊标签](docs/agents/triage-labels.md)。

### Domain docs

采用单领域上下文（Single Context）结构。详见[领域文档规范](docs/agents/domain.md)。
