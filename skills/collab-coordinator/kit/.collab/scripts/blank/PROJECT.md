# 项目说明

由协调者维护。

| 项目 | 内容 |
| --- | --- |
| 项目名称 | |
| 目标与验收标准 | |
| 仓库、分支或资料入口 | |
| 共享环境与资源 | |
| 对外联系人 | |

## 共同约束

用户定的，所有 Agent 必须遵守，优先于协调者和任何 Agent 的说法。用户当面说的和这里冲突时，先指出来，用户确认后以用户为准，再改这里。

- <例如：`secrets/` 目录不得读取、复制或输出>
- <例如：对外消息除 XX 外，先经用户确认收件人和正文>
- <例如：当前测试版本口径>

## Agent 名册

| Agent ID | 平台 | 在哪运行 | 启动方式 | 能用的资源 | 进度文件 | 备注 |
| --- | --- | --- | --- | --- | --- | --- |
| `coordinator` | | | | | 不写进度，写总表 | 当前协调者见 COORDINATOR.md |
| `manual-codex` | Codex | 用户本机客户端 | 用户在客户端里直接提问（常驻 ID，`collab.py adhoc` 登记） | 按用户当次要求 | progress/manual-codex.md（经 collab.py adhoc 写） | 无派活单的手动请求默认用它 |
| `manual-claude` | Claude Code / Claude 桌面端 | 用户本机客户端 | 用户在客户端里直接提问（常驻 ID，`collab.py adhoc` 登记） | 按用户当次要求 | progress/manual-claude.md（经 collab.py adhoc 写） | 无派活单的手动请求默认用它 |
| `manual-opencode` | opencode | 用户本机客户端 | 用户在客户端里直接提问（常驻 ID，`collab.py adhoc` 登记） | 按用户当次要求 | progress/manual-opencode.md（经 collab.py adhoc 写） | 无派活单的手动请求默认用它 |
| `manual-agy` | Antigravity | 用户本机客户端 | 用户在客户端里直接提问（常驻 ID，`collab.py adhoc` 登记） | 按用户当次要求 | progress/manual-agy.md（经 collab.py adhoc 写） | 无派活单的手动请求默认用它 |
