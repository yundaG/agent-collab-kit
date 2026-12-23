# 运行账本

`collab.py launch`、`retry`、`verify` 每次运行都往 `runs/YYYY-MM-DD.jsonl` 追加记录，一次运行先写一行「运行中」，结束再写一行同一运行 ID 的终态。只追加不修改，由脚本写，人和 Agent 都只读。

| 位置 | 内容 |
| --- | --- |
| `YYYY-MM-DD.jsonl` | 运行 ID、任务、Agent、平台、模型、强度、CLI 版本、工作目录、起止时间、用时、退出码、结果、验收结论、会话 ID（取得到时）、续自哪次运行 |
| `logs/<运行ID>.log` | 平台的完整输出 |
| `snapshots/<运行ID>.json` | launch 时受保护文件的哈希，verify 用 |
| `plans/<运行ID>.json` | 后台运行的完整命令（含开工指令），给监督进程用 |
| `claims/<运行ID>.retry` | 谁续跑了这次运行，防两个 retry 同时拉起 |
| `subs/<子任务ID>.json` | 子任务的完整记录（说明、权限、状态、改动文件），`TASKS-sub.md` 由它生成 |
| `requests/<子任务ID>.json` | 等巡检在沙箱外代为拉起的请求；处理完移到 `requests/done/` |
| `settings/<运行ID>.json` | 按运行生成的 agy 权限文件（白名单加上 `deny_paths`） |
| `coord/terms.json`、`coord/<时间>-<旧ID>/` | 每一任协调者的记录；换人前五份总表的快照 |
| `watchdog/state.json` | 定时巡检（`collab.py watch`）的状态：最近一次运行时间和用时、报过的消息（同一事件只报一次）、进度段落指纹、自动续跑次数、外部通知命令的结果 |
| `watch/<链ID>.json` | 看门狗（`launch --watch`）的状态和心跳：在管哪次运行、续了几次、在等什么；`watch/<链ID>.stop` 是停止请求 |

结果有：正常结束、非零退出、超时（未完成，待检查）、没拉起来、被中断、额度/限流用完。

没正常结束时，脚本看日志尾部给错误归类，写进 `error_class`（`quota` 额度/限流、`auth` 登录失效、`network` 网络、`timeout` 超时、`unknown` 未识别）和命中的那一行 `error_line`：

- **额度/限流用完**（如 Codex 的 `You've hit your usage limit`、`429 Too Many Requests`、`insufficient_quota`）：结果记为 `quota`，错误里给了重置时间就记 `reset_at`。立即停止、不自动重试，同时给 `inbox/coordinator/` 和 `inbox/user/` 各写一封信，launch / retry 退出码为 75。重置前对同一平台 `retry` 会被拒绝，换平台用 `--platform`。
- **网络错误、超时**：照旧，`retry` 有进度就发「继续」，没进度整段重发。
- **登录失效**：`retry` 会被拒绝，先在本机重新登录，再加 `--force`。

`retry` 续跑前查账本防重复：同一次运行只续一次（之后要续就对最新那次 retry），同一任务同一 Agent 正在跑或之后已有新运行时也拒绝；另在 `claims/<运行ID>.retry` 原子认领，两个 retry 同时开跑只有一个能拉起。确认情况后可加 `--force` 跳过这些检查。查看：`python .collab/scripts/collab.py runs --since 24h`。

群聊讨论（3.7.0，`collab.py discuss`）每次发言和总结是一次运行，`kind` 为 `discuss`、任务是讨论 ID（`DSC-001`），只读、不拿锁、结束时不写信；指令存在 `discuss/<讨论ID>/prompts/<运行ID>.md`。额度用完的发言也算进账号的额度判断。

唤醒协调者（3.6.0，`watchdog.json` 的 `wake_coordinator`）的运行 `kind` 为 `wake`、任务 `WAKE`，指令存在 `watchdog/wakes/<运行ID>.md`；巡检状态 `watchdog/state.json` 的 `wake` 记着冷却、今天的次数、正在跑的和上一次结果。

看门狗的事件（开始看守、判定中断、自动续跑、等额度恢复、完成、停下、放弃、接手）也记在 `YYYY-MM-DD.jsonl`，`kind` 为 `watch`，运行 ID 写成 `<链ID>~w<序号>`；它续跑出来的运行带 `watch_chain`。

定时巡检发现「进程已死但账本还是运行中」（监督进程和平台进程都不在了）时，会替它补记一行终态：结果「被中断」，`error_line` 写明是巡检补记，`scan_marked` 为 true，并释放它的工作区锁。平台进程还活着（成了孤儿）的不动，只报消息。3.5.0 起运行行多记 `pid_started`（监督进程启动时间），用来识别 PID 被复用。

账本写失败只报消息，不影响任务本身。日志和计划里有开工指令全文，项目要发给别人时不要带上本目录。
