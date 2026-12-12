# 异议

工作者觉得指令不对时提的异议，一条一个目录 `disputes/<异议ID>/`（`OBJ-<任务ID>-<序号>`），全部由 `collab.py dispute` 写：

| 文件 | 内容 |
| --- | --- |
| `01-<发言人>-open.md`、`02-<发言人>-rebut.md`…… | 每次发言一个编号文件，由发言人经脚本写一次，之后不改 |
| `state.json` | 状态、轮次、上限、结论、裁决，由脚本维护 |

状态：待协调者回应 → 待工作者回应 → ……，最后是「已解决」「已撤回」或「已裁决」；来回超过上限（默认 2 轮）或有人提请时变成「待用户仲裁」。

```
python .collab/scripts/collab.py dispute open T-003 --agent codex --kind conflict --text "理由和依据" --proposal "建议"
python .collab/scripts/collab.py dispute reply OBJ-T-003-1 --action adopt|revise|rebut --text "..."        # 协调者
python .collab/scripts/collab.py dispute reply OBJ-T-003-1 --as codex --action accept|object|withdraw     # 工作者
python .collab/scripts/collab.py dispute escalate OBJ-T-003-1 --text "为什么要用户定"
python .collab/scripts/collab.py dispute rule OBJ-T-003-1 --side worker|coordinator|other --text "用户原话" --source "出处"
python .collab/scripts/collab.py dispute list [--all]  /  dispute show OBJ-T-003-1
```

规则见 [AGENTS.md](../AGENTS.md)「对指令有异议」和 [COORDINATOR.md](../COORDINATOR.md)「异议与仲裁」。
