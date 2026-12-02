# 运行账本

`collab.py launch`、`retry`、`verify` 每次运行都往 `runs/YYYY-MM-DD.jsonl` 追加记录，一次运行先写一行「运行中」，结束再写一行同一运行 ID 的终态。只追加不修改，由脚本写，人和 Agent 都只读。

| 位置 | 内容 |
| --- | --- |
| `YYYY-MM-DD.jsonl` | 运行 ID、任务、Agent、平台、模型、强度、CLI 版本、工作目录、起止时间、用时、退出码、结果、验收结论、会话 ID（取得到时）、续自哪次运行 |
| `logs/<运行ID>.log` | 平台的完整输出 |
| `snapshots/<运行ID>.json` | launch 时受保护文件的哈希，verify 用 |
| `plans/<运行ID>.json` | 后台运行的完整命令（含开工指令），给监督进程用 |

结果有：正常结束、非零退出、超时（未完成，待检查）、没拉起来、被中断。查看：`python .collab/scripts/collab.py runs --since 24h`。

账本写失败只告警，不影响任务本身。日志和计划里有开工指令全文，项目要发给别人时不要带上本目录。
