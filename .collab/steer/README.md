# 插话信箱

后台派出的 Codex / opencode / agy 是一次性命令，运行中收不到新话。用户或协调者要给正在跑的运行补充要求（比如循环跑用例时临时加一项），就往它的插话信箱里追加一条，不用等下一轮、也不用杀掉重跑。

| 位置 | 内容 |
| --- | --- |
| `<运行ID>.md` | 给 Agent 和人看的信箱：每条 `## steer#n \| 未读/已读 \| 时间 \| 来自 谁`，下面是内容 |
| `<运行ID>.json` | 同样的内容，脚本读写用 |

两份都由 `collab.py steer` 写（加文件锁），不要手改。

## 发插话（用户或协调者）

```
python .collab/scripts/collab.py steer <运行ID> "加测换节点重入耗时"
python .collab/scripts/collab.py steer T-017 "……" --from <协调者ID>      # 给任务ID 就找它正在跑的那次；几个 Agent 在跑加 --agent
python .collab/scripts/collab.py steer list                               # 哪些运行有未读插话
```

不写 `--from` 时发送人取环境变量 `COLLAB_STEER_FROM`，再没有记为「用户」。编号 `steer#n` 按 Agent 递增，续跑、换任务都不重号。

## Agent 怎么处理

`collab.py launch` 拉起的会话，开工指令末尾写着自己的信箱和命令（运行 ID 也在环境变量 `COLLAB_RUN_ID`）。规则见 AGENTS.md「插话」：

1. 长任务、循环任务每完成一步跑 `python .collab/scripts/collab.py steer check <运行ID>`：退出码 0 没有未读；10 有未读，内容会打印出来。
2. 有未读就照做（和指令冲突、做不到的按「对指令有异议」提），在进度里写一行「已收到 steer#n，处理方式…」。
3. `python .collab/scripts/collab.py steer ack <运行ID> <n> --text "处理方式"` 标记已读（`all` 一次标完）。进度里写了「已收到 steer#n」巡检也会当作已确认。

一次就能做完的短任务不用查，跑完再派新任务就行。

## 循环脚本直接唤醒模型

gate 类预检脚本（纯脚本循环、只在需要时才调模型）可以每轮先看一眼信箱，有新插话就立刻唤醒模型，不等下一轮：

```
python .collab/scripts/collab.py steer check %COLLAB_RUN_ID% --quiet
if errorlevel 10 ( 调模型处理插话 )
```

Python 里：

```python
import subprocess, sys
r = subprocess.run([sys.executable, ".collab/scripts/collab.py", "steer", "check", run_id, "--quiet"])
if r.returncode == 10:
    wake_model()          # 让模型读 .collab/steer/<运行ID>.md、照做、在进度里确认、steer ack
```

## 没处理的插话

- 超过 `steer_ack_minutes`（默认 30 分钟，`watchdog.json` 可按任务改）没被确认，定时巡检（`collab.py watch`）会报一条消息，说明 Agent 可能卡住或没在看信箱。
- 运行结束时还没处理的插话，下次 `launch` / `retry` 同一任务同一 Agent 时会自动转进新运行的信箱，并写进开工指令（`followup` 也一样）。
- Agent 已经做完、现在就要它接着做的，不用插话，用 `collab.py followup <任务ID> "新要求"`（3.9.0）。
