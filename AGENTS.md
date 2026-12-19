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
