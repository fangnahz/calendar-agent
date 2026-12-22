# Calendar Agent 文档导航

| 任务 | 查阅位置 |
| --- | --- |
| 了解项目和目录分工 | [README 项目结构](README.md#项目结构) |
| 学习工具调用和日程助手实现 | [单页实战教程](docs/guides/calendar-agent.html)供学习参考，具体方案以设计记录为准。 |
| 确定功能范围 | [编程题原文](docs/requirements/task-spec.md)的[功能需求](docs/requirements/task-spec.md#二功能需求)和[测试偏好](docs/requirements/task-spec.md#三测试偏好说明)。增删改查仅供参考，重点考察 Agent 如何自主决策和调用工具。 |
| 实现网页交互、配置模型或选择存储 | [输入与输出格式](docs/requirements/task-spec.md#四输入与输出格式)、[技术约束](docs/requirements/task-spec.md#五技术约束) |
| 设计推理、目标匹配、冲突处理、检索和多轮对话 | 对照[设计决策要求](docs/requirements/task-spec.md#六设计决策要求留白考察点)，在 [DESIGN.md](docs/design/DESIGN.md) 记录方案、理由和限制。文档中的待答问题仍属开放决策。 |
| 编写测试或准备演示 | [示例对话](docs/requirements/task-spec.md#九示例场景供参考)、[跨天冲突案例](docs/requirements/task-spec.md#63-冲突处理策略)、[异常处理与取舍](docs/requirements/task-spec.md#八注意事项) |
| 核对提交内容 | 对照[交付物要求](docs/requirements/task-spec.md#七交付物要求)逐项检查 [README 交付清单](README.md#交付前检查)。 |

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
