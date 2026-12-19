# Calendar Agent

一个通过中文对话管理日程的 Web 应用。用户可以直接说“把和老王的会改到后天上午 10 点”，由 Agent 结合上下文决定调用哪些工具、是否需要追问，并反馈操作结果。

当前已有 Python 项目骨架和[单页教程](docs/guides/calendar-agent.html)，已整理[编程题原文](docs/requirements/task-spec.md)和项目结构，日程助手功能尚未实现。

## 项目结构

| 路径 | 用途 |
| --- | --- |
| [docs/requirements/](docs/requirements/) | 编程题原文及需求资料 |
| [docs/design/](docs/design/) | 设计决策、架构与接口说明 |
| [docs/guides/](docs/guides/) | 教程与操作指南。下载或在本地用浏览器打开 HTML 教程 |
| [frontend/](frontend/) | 网页对话界面，展示回复、候选日程和操作结果 |
| [backend/](backend/) | 对话接口、Agent 决策与工具调用、日程读写 |
| [config/](config/) | 存放 LLM 连接配置示例。本地密钥放在后端读取的环境变量或 `config/local.*` 中 |
| [tests/](tests/) | 验证日程操作和多轮对话，覆盖同名日程、跨天冲突和模型超时 |
| [DESIGN.md](docs/design/DESIGN.md) | 记录功能范围、架构和关键设计取舍 |

## 交付前检查

- [ ] 按选定的功能范围完成前后端联调，准备一段现场演示对话。
- [ ] 提供含 `endpoint`、`model`、`api_key` 的示例配置，仅使用占位密钥。
- [ ] 在本页补充依赖安装、模型配置和启动命令，并从全新检出验证运行步骤。
- [ ] 补全设计文档，说明各项决策的理由、假设和限制。
- [ ] 确认面试官可访问 GitHub 仓库。
