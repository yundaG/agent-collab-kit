# .collab 多 Agent 共享工作台（v3）

所有 Agent 开工前读 [AGENTS.md](AGENTS.md)。当前协调者见 [COORDINATOR.md](COORDINATOR.md)。

| 文件或目录 | 用途 | 谁写 |
| --- | --- | --- |
| [AGENTS.md](AGENTS.md) | 协作规则 | 协调者（用户批准后） |
| [COORDINATOR.md](COORDINATOR.md) | 当前协调者、职责、派活方式、切换流程 | 协调者 |
| `COORDINATOR-LOG.md` | 每一任协调者是谁、什么时候、依据的用户原话，第一次 `collab.py coord take` 时生成 | collab.py |
| [PROJECT.md](PROJECT.md) | 目标、共同约束、Agent 名册 | 协调者 |
| [TASKS.md](TASKS.md) | 任务总表 | 协调者 |
| `TASKS-adhoc.md` | 用户在客户端里手动提的临时任务（`M-YYYYMMDD-NN`），第一次 `collab.py adhoc` 时生成 | collab.py（加锁） |
| `archive/` | 结束几天的临时任务和它们的进度，按月存；第一次 `collab.py adhoc archive` 时生成 | collab.py（加锁） |
| `TASKS-sub.md` | 负责人派出的子任务（`<任务ID>-S<序号>`），第一次 `collab.py delegate` 时生成 | collab.py（加锁） |
| [DECISIONS.md](DECISIONS.md) | 用户已确认的决定 | 协调者 |
| [MEMORY.md](MEMORY.md) | 稳定、可复用的已验证事实 | 协调者 |
| [progress/](progress/) | 各 Agent 的进度和日志 | 各 Agent 只写自己的 |
| [inbox/](inbox/README.md) | 留言，含 `coordinator/` 和 `user/` | 发件方 |
| [locks/](locks/README.md) | 共享资源占用 | 持有者 |
| [comms/](comms/README.md) | 对外沟通流水 | 渠道发送人 |
| [dispatch/](dispatch/README.md) | 可粘贴的开工指令 | 协调者 |
| [results/](results/) | 产物，按 `<任务ID>/<AgentID>/` 放 | 对应 Agent |
| [launchers.example.json](launchers.example.json) | 各平台拉起命令模板（复制为 launchers.json 后按本机修改），`collab.py launch` 读取 | 协调者 |
| [agy-permissions.json](agy-permissions.json) | agy 无界面派活的会话级白名单：放行只读命令，拒绝读写 secrets、写 checks / scripts / launchers.json 等（相对路径按项目根目录算；`~/` 由 init 换成本机用户目录） | 协调者 |
| [checks/](checks/README.md) | 验收合约，`collab.py verify` 执行 | 协调者 |
| [disputes/](disputes/README.md) | 工作者对指令的异议、协调者回应、用户裁决（`collab.py dispute` 写） | collab.py |
| [steer/](steer/README.md) | 插话信箱：运行中给 Agent 补充要求（`collab.py steer` 写） | collab.py |
| [discuss/](discuss/README.md) | 群聊讨论：几个 Agent 轮流发言讨论一个方案，谈不拢交用户拍板（`collab.py discuss` 写） | collab.py |
| [asks/](asks/README.md) | 请用户拍板的问题和答复：一次一个问题，附背景、选项、推荐项（`collab.py ask` 写） | collab.py |
| `watchdog.example.json` | 定时巡检配置模板（复制为 watchdog.json 后改：通知渠道、每任务阈值、自动续跑、唤醒协调者） | 用户 |
| [runs/](runs/README.md) | 运行账本、日志（launch / retry / verify 自动写） | collab.py |
| [templates/](templates/) | 进度、锁、消息、开工指令模板 | — |

一眼看全局：`python .collab/scripts/collab.py status`。看最近的运行：`python .collab/scripts/collab.py runs --since 24h`。找相关任务和它们留下的要点：`python .collab/scripts/collab.py related T-001`。定时巡检（计划任务每 5 分钟跑，纯脚本）：`python .collab/scripts/collab.py watch`，建计划任务 `watch schedule --install`；有新事件时唤醒协调者在 watchdog.json 配 `wake_coordinator`，看状态 `collab.py wake`。看哪些任务前置都通过、可以派了：`python .collab/scripts/collab.py deps --ready`。看有哪些事在等用户拍板：`python .collab/scripts/collab.py ask list`。给已经做完的 Agent 追加要求：`python .collab/scripts/collab.py followup T-001 "新要求" --background`。给运行中的 Agent 插话：`python .collab/scripts/collab.py steer <运行ID> "补充要求"`。让几个 Agent 一起讨论方案：`python .collab/scripts/collab.py discuss new "议题" --members codex@codex,claude@claude --run`（见 [discuss/](discuss/README.md)）。客户端收到没有开工指令的手动请求：`python .collab/scripts/collab.py adhoc "<描述>" --id manual-<客户端>`（见 AGENTS.md「手动请求」）。负责人叫别的 Agent 帮忙：`python .collab/scripts/collab.py delegate <任务ID> --as <你的ID> --to <平台> "目标" --brief 说明.md`（见 AGENTS.md「调用其他 agent」）。看谁是协调者：`python .collab/scripts/collab.py coord`；用户换人时新协调者跑 `coord take --id <ID> --prompt "用户原话"`。
