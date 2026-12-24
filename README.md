# Agent Collab Kit：让多个 AI Agent 在同一个项目里协作

一个放在项目根目录的 `.collab/` 文件夹，加一套约定和一个小脚本。让 Codex、Claude Code、云端 Claude、opencode、Antigravity 等不同平台的 Agent 共用同一块「工作台」：谁在做什么、做到哪、卡在哪、谁占着环境、用户拍过什么板，都写在固定的位置。

不依赖任何服务，只要各 Agent 能读写同一个文件夹。

## 核心思路

- **用户最终说了算，协调者是一个位置**：协调者负责拆任务、派活、对账、记录决定。用户一句话委托给哪个 Agent 就是谁，也可以是用户自己，随时可换。
- **一个文件一个写入人**：总表只由协调者写；每个 Agent 只写自己的进度文件；留言、锁、对外沟通都是一人一文件。不会出现两个 Agent 同时改一张表。
- **两种派活方式**：能用命令行非交互启动的平台由协调者自动拉起；其他的生成一段开工指令，用户复制粘贴给客户端会话。
- **防过期**：进度带时间戳和追加式日志，看板脚本自动标出超过 4 小时没更新的任务；共享事实写明核实时间和失效条件。
- **完成由脚本判定**：任务可以带验收合约，交付后由脚本跑检查，结果分 verified / refuted / unverified；Agent 自己说「做完了」不算。
- **工作者可以提异议**：觉得指令不对可以提出来，协调者必须回应，来回 2 轮谈不拢交用户仲裁，裁决记进决策记录。
- **先看别人走过的路**：开工指令自动附上相关任务留下的结论和踩过的坑，工作者开工前还要自己查一遍。
- **要你拍板的事一眼能答**：一次一个问题，附背景、选项、推荐项，在手机上回个选项就行。
- **每次运行都有账**：launch 记下模型、CLI 版本、起止时间、退出码和结果；可以后台跑，结束自动给协调者写信。

## 安装

1. 把本包里的 `.collab/` 复制到项目根目录（或在已有项目里运行 `python .collab/scripts/collab.py init <项目路径>`）。
2. 把 `root-snippets/` 里的 `AGENTS.md`、`CLAUDE.md`、`GEMINI.md` 放到项目根目录（已有同名文件就把那一句话追加进去）。这样 Codex、Claude Code、Antigravity / Gemini 新开会话时会自动读规则。
3. 指定协调者，填 `.collab/COORDINATOR.md` 顶部表格。
4. 协调者填 `.collab/PROJECT.md`：目标、**共同约束**（如密钥目录不得读取、对外沟通规则）、Agent 名册（每个 Agent 的 ID、平台、启动方式、能用的资源）。
5. 实测每个平台能否非交互启动，把命令填进名册的「启动方式」列（参考下表）。

## 日常使用

| 想做的事 | 怎么做 |
| --- | --- |
| 看全局 | `python .collab/scripts/collab.py status` |
| 派一个任务 | 协调者在 `TASKS.md` 加一行，然后 `python .collab/scripts/collab.py launch T-001 codex --platform codex` 自动拉起，或 `python .collab/scripts/collab.py prompt T-001 codex` 生成开工指令给用户粘贴 |
| 后台派活，结束自动来信 | `launch ... --background`，结束时 `inbox/coordinator/` 会收到「完成 / 失败 / 超时 / 没拉起来」通知 |
| 定验收标准并检查 | 协调者写 `checks/<任务ID>.json`，派活加 `--verify` 或事后 `python .collab/scripts/collab.py verify T-001` |
| 看跑过什么 | `python .collab/scripts/collab.py runs --since 24h` |
| 超时后续跑 | `python .collab/scripts/collab.py retry <运行ID>`：有新进度发「继续」，没进度才整段重发；额度用完到重置前、已续跑过、同任务正在跑时拒绝 |
| 并行改同一个仓库 | `launch ... --worktree`，每个会话一个独立分支和目录；只读任务加 `--readonly` 不占锁 |
| 占用共享环境 | `python .collab/scripts/collab.py lock <资源> --agent <ID> --task <任务> --hours 2`，用完 `unlock` |
| 工作者觉得指令不对 | 工作者 `collab.py dispute open <任务> --agent <ID> --kind ... --text "理由"`；协调者 `dispute reply <异议ID> --action adopt\|revise\|rebut`；谈不拢自动写 `inbox/user/` 请你仲裁，协调者用 `dispute rule` 记下你的裁决 |
| 任务有先后 | `TASKS.md` 的「前置」写 `T-001、T-002`、状态写「待派」；前置都「已交付」后巡检提醒协调者派下一个。`collab.py deps --ready` 看哪些可以派了 |
| 做完了又有新要求 | `collab.py followup T-001 "新要求" --background`，接着那个 Agent 原来的会话做 |
| 让协调者有信就自动起来处理 | 说「打开唤醒」，它跑 `collab.py wake on`；会花额度，默认关着。`collab.py wake off` 关掉 |
| 回答要你拍板的事 | 收到「需要你决定 Q-001」的消息，回「Q-001 A」就行；`collab.py ask list` 看还有哪些在等你 |
| 在客户端里直接让 Agent 干活（没派活单） | 客户端按根目录 AGENTS.md / CLAUDE.md / GEMINI.md 的规则自己先跑 `collab.py adhoc "<描述>" --id manual-<客户端>` 登记成临时任务 `M-YYYYMMDD-NN`，你不用指定 ID；`status` 看板单列显示，协调者可 `adhoc promote` 转正 |
| 让 Codex 自己叫 Claude（或任意一家叫另一家）帮忙 | 直接在客户端里说「开发交给 Claude」。它按规则用 `collab.py delegate` 派子任务、等结果、验收后再汇报，不用换协调者 |
| 查重、找可参考的任务 | `python .collab/scripts/collab.py related T-001` 或 `related --text "任务描述"` |
| 给某个 Agent 留言 | 在 `inbox/<ID>/` 新建一个文件，模板见 `templates/MESSAGE.md` |
| 做到一半换个客户端接着做 | 在新客户端里说「接手某某正在做的事」，它会跑 `collab.py adhoc handover <编号> --to manual-<客户端>`，从断点接着做 |
| 换人接手任务 | 协调者改 `TASKS.md` 负责人；新负责人沿用任务 ID，在自己进度里写「接自 X」 |
| 换协调者 | 在任意一个客户端里说「这段时间你当协调者」。它自己跑 `collab.py coord take`，原来的同时卸任，你会收到一条通知；`collab.py coord` 看现在是谁 |

## 验收、账本、后台运行、续跑、并行写（v3）

这五个机制借鉴自 [claw-orchestrator](https://github.com/Enderfga/claw-orchestrator)、[agentrove](https://github.com/Mng-dev-ai/agentrove) 和 [claude_codex_bridge](https://github.com/SeemSeam/claude_codex_bridge)，仍然只用文件和 `collab.py`，不需要常驻服务。

1. **验收合约**：协调者在 `.collab/checks/<任务ID>.json` 写检查（命令、HTTP、文件内容、git 改动范围、受保护文件），写法见 `.collab/checks/README.md`。`verify` 执行后结果写到 `results/<任务ID>/verify/`，看板显示。合约只来自协调者，执行 Agent 改了合约或受保护的测试会被判 `refuted`。最终是否接受仍由用户拍板。
2. **运行账本**：每次 launch / retry / verify 追加到 `.collab/runs/YYYY-MM-DD.jsonl`，平台输出存 `runs/logs/`。`runs` 子命令按任务、时间筛选。
3. **后台运行和完成通知**：`--background` 让 launch 立即返回，由一个脱离终端的监督进程跑平台命令，结束时自动写 `inbox/coordinator/` 并记账。协调者派完就可以结束本轮，不用轮询。
4. **超时先检查再续跑**：超时记为「未完成，待检查」，不算失败。`retry <运行ID>` 先看负责人进度文件：上次运行后有新进度就发「继续」，launchers 配了续接参数且取到会话 ID 时续接原会话；没有进度才整段重发。拉不起来会立刻记为「没拉起来」。没正常结束时按日志尾部区分额度/限流、登录失效、网络错误：额度/限流用完立即停止、不重试，记账（含重置时间）并给协调者和用户各写一封信，重置前对同一平台 retry 会被拒绝；retry 还会查账本，同一次运行只续一次，不会两次续跑同时干同一件事。
5. **工作区锁和 worktree**：可写的 launch 自动给工作目录拿锁，结束释放，同一目录同一时间只有一个可写会话；`--readonly` 不拿锁，`--wait-lock` 排队，`--worktree` 在独立 git worktree 里并行改。

### v3.1：借鉴 codex-commander

参考 [codex-commander](https://github.com/Gen-X-Data/codex-commander) 补了这些（详见 `.collab/COORDINATOR.md`「后台运行、验收、续跑、并行写」和「交互模式和托管模式」）：

1. **Codex 续接会话**：launchers 的 codex 配了 `codex exec resume`，retry 和 `launch --session auto` 续接同任务同 Agent 同平台的上一个会话，不再每次冷启动。
2. **按无输出判卡死**：`idle_timeout_seconds` / `--idle-timeout`，连续没输出就停（结果「疑似卡死」，可 retry），总超时只做兜底；看板显示运行中任务的空闲时长和疑似循环。
3. **人工中止**：`collab.py abort <运行ID> --reason ...` 杀进程树、释放锁、记账、通知，之后不自动续跑。
4. **Codex `--json` 事件**：翻成人能读的日志，原始事件存 `.jsonl`；从事件里取会话 ID、错误原文（额度识别更准）和 token 用量、缓存命中率。
5. **指令走 stdin**：`prompt_stdin`，避开 Windows 命令行长度上限和引号问题。
6. **版本核对**：`collab.py version --check <文件或目录>` 比对各份 collab.py 的版本和哈希。
7. **多账号和托管模式**：`extends` + `env`（Codex 用 `CODEX_HOME`）把一个 CLI 的多个账号写成多个平台，顶层 `accounts` 编组；`--platform <组名>` 选可用账号，托管模式加 `--failover` 额度用完自动换账号续跑。默认仍是额度用完就停下报告。
8. **速度档**：`--speed` / `{speed}` 占位符（Codex `fast` → `-c service_tier=fast`）。

### v3.1.1 / v3.1.2

1. **3.1.1**：Windows 上 collab.py 拉起的所有子进程（agy、codex、git 等）加 `CREATE_NO_WINDOW`，后台运行不再弹出控制台窗口。
2. **3.1.2**：launchers 的平台可配 `kill_note`。collab.py 因 abort、超时、疑似卡死杀掉 CLI 后，把它打印出来并写进结束通知。示例里给 opencode 配了：它的 CLI 只是桌面端后台服务的客户端，杀掉 CLI 不会停掉后台会话。

### v3.2：异议与用户仲裁，参考相关任务

1. **工作者可以提异议**：以前工作者只能照做，最多标「阻塞」写封信。现在觉得指令有错、和约束或决定冲突、有更好的做法、和别的任务重复、风险大或指令不清时，用 `collab.py dispute open` 提异议，进度状态标「有异议」，有争议的部分先停。
2. **协调者必须回应**：采纳（adopt）、修改指令（revise）或坚持并讲理由（rebut）。回应通过下一次开工指令自动带给工作者，工作者 accept 或 object。
3. **谈不拢交用户仲裁**：默认来回 2 轮，第 3 次反对自动写信到 `inbox/user/`，附双方最新立场；涉及红线或不可撤销操作的可以直接 `--escalate`。用户拍板后协调者用 `dispute rule` 记下原话，脚本写进 DECISIONS.md 并通知工作者。
4. **和运行、续跑联动**：运行中提了异议的，账本结果记为「提出异议」（退出码 3），不跑验收；「待协调者回应」「待用户仲裁」时 launch、retry 拒绝把原指令再派给同一个人（`--force` 跳过）。看板新增「异议」一节。
5. **参考相关任务**：开工指令自动列出最相关的几个任务（按标题、目标、范围的字面相似度），并摘出它们进度里的「已完成」「验证与待验证」「踩过的坑」「阻塞或依赖」。AGENTS.md「开工前」要求工作者自己再查一遍，在进度「参考了」一栏写明借鉴了什么；进度模板新增「参考了」「踩过的坑」两栏。`collab.py related` 供协调者拆任务前查重。

### v3.3：后台看门狗

`launch ... --background --watch`：后台监督进程跑完一次后不退出，判断任务做完没有（看进度里本任务的状态）。意外中断（超时、卡死、网络错误、进程退出但还是「进行中」、进度长时间不动）就按 retry 的规则自动续跑，有进度发「继续」并续接会话；额度用完先按 `--failover` 换号，否则等到重置时间（解析不出就退避）再续；连续 K 次（`--max-retries`，默认 3）续跑都没有新进度就写信到 `inbox/user/` 并停下。等人的情况（阻塞、有异议、人工中止、登录失效）不续。每次中断和续跑都记账本并通知协调者；同一任务一个看门狗，看门狗在管时手动 launch / retry 会被拒，`watch stop` 交还给协调者，重启后看门狗失联用 `watch adopt` 接手（先停掉孤儿平台进程）。细则见 `.collab/COORDINATOR.md`。

`runs/` 和 `dispatch/` 里有开工指令全文，项目要发给别人时不要带上这两个目录；`collab.py init` 装新项目时不会复制它们。

### v3.4：客户端手动提问自动登记

以前只有协调者派的活（`launch` / `prompt`）进账本；用户直接在 Codex、Claude、opencode、Antigravity 里提的事，协调者和别的 Agent 都看不到。现在根目录三个片段里多了一条规则：没有开工指令的手动请求（纯问答除外），客户端先用自己的常驻 ID 跑

```
python .collab/scripts/collab.py adhoc "<一句话描述>" --id manual-codex --prompt "<用户原话>" --scope "<要动的文件>"
```

- 常驻 ID：`manual-codex`、`manual-claude`、`manual-opencode`、`manual-agy`，写在 PROJECT.md 名册里（老项目跑一次 `adhoc setup` 补上）。
- 脚本加文件锁分配编号 `M-YYYYMMDD-NN`，追加到 `.collab/TASKS-adhoc.md`（TASKS.md 仍只归协调者），提示词和用户原话存 `dispatch/M-...-<ID>.md`（同一模板），进度段落写进 `progress/<常驻ID>.md`，产物目录 `results/M-.../<ID>/`。几个客户端同时登记、同一客户端开几个窗口都不会冲突或丢条目。
- 遵守锁：项目目录有派活会话的工作区锁、或 `--lock` 要的资源被占时不登记（退出码 4），只读加 `--readonly`；`--lock` 拿的锁 `adhoc done` 时释放。`launch` 派可写任务时会提示同目录里正在手动做的事。
- 进展 `adhoc note`，收尾 `adhoc done`，查看 `adhoc list`；`status` 看板单列「临时任务」，4 小时没动的会提醒。协调者用 `adhoc promote <编号> [--owner X]` 转成 TASKS.md 的正式任务。

### v3.5：定时巡检和插话信箱

起因（ds 项目）：协调者在云端，看不到本机的收件箱、进度和运行，T-017 被杀、RC 会话掉线、Agent 写给协调者的信都要用户发现后转告；后台派出的 CLI 是一次性命令，运行中补充的要求只能等下一轮或杀掉重跑；而用纯脚本预检、只在需要时唤醒模型，token 明显省。所以：脚本盯，模型做。

**定时巡检**：`python .collab/scripts/collab.py watch`（等同 `watch scan`）。纯脚本，不调模型，空跑几十毫秒，没异常什么都不输出。查这些：

- `inbox/coordinator/`、`inbox/user/` 有新信；
- 运行失败、超时，或进程已死但账本还是「运行中」（替它补记「被中断」、释放工作区锁；平台进程还活着的只报消息不动），以及超时仍没结束的；
- 「进行中」任务的进度超过 N 分钟没更新（默认 60，每任务可配；按「更新时间」和段落内容两样判断）；
- 过期没释放的锁、失联的看门狗、超时没确认的插话。

有新异常才通知，同一事件只报一次（`runs/watchdog/state.json`）：写一份汇总到 `inbox/user/<时间>-watchdog-<n>条.md`，配了外部命令就再调一次（例如 lark-cli 发飞书），命令失败下次补发。没有内置任何账号凭据。`status` 看板多了「定时巡检」一节：最近一次运行时间和未处理消息，巡检停了会提醒。`watch alerts` 看消息，`watch ack <编号|all>` 确认；信移到 `done/`、锁释放、进度更新这类条件消失的会自动关。`--dry-run` 只看不动。

配置写在 `.collab/watchdog.json`（模板 `watchdog.example.json`，没有就按默认值）：外部通知命令和占位符、每任务的 `stale_minutes` / `steer_ack_minutes`、可选的自动续跑 `retry: {cooldown_minutes, max}`。自动续跑复用 3.3.0 看门狗的判断（做完、等人、人工中止、登录失效、有未结异议的不续，额度用完等重置时间）和 `retry`（有进度发「继续」并续接会话），转后台跑，同一条续跑链有上限。`launch --watch` 的单任务看门狗照旧：巡检不碰它在管的运行，它失联时提醒 `watch adopt`。

**设成 Windows 计划任务**（每 5 分钟一次，用 `pythonw.exe` 跑，不弹黑窗）：

```
python .collab\scripts\collab.py watch schedule              # 先打印要执行的 schtasks 命令看一眼
python .collab\scripts\collab.py watch schedule --install    # 直接创建，任务名 collab-watch-<项目目录名>
schtasks /Query /TN collab-watch-ds /V /FO LIST              # 查看；上次运行结果 0 是正常
python .collab\scripts\collab.py watch schedule --remove --install   # 删除
```

它执行的就是：

```
schtasks /Create /F /SC MINUTE /MO 5 /TN collab-watch-ds /TR "\"C:\...\pythonw.exe\" \"D:\ds\.collab\scripts\collab.py\" --collab \"D:\ds\.collab\" watch --quiet"
```

- 默认「只在用户登录时运行」，跑在你的桌面会话里，lark-cli 之类用的是你自己的登录状态。电脑睡眠时不跑，醒来接着跑；看板会提示巡检多久没跑了。
- `/TR` 超过 261 个字符时 schtasks 会拒绝（Python 或项目路径太长），改用 PowerShell：

  ```
  $a = New-ScheduledTaskAction -Execute 'C:\...\pythonw.exe' -Argument '"D:\ds\.collab\scripts\collab.py" --collab "D:\ds\.collab" watch --quiet'
  $t = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
  Register-ScheduledTask -TaskName collab-watch-ds -Action $a -Trigger $t -Settings (New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable)
  ```

- Linux / macOS 用 cron：`watch schedule` 会打印一行 `*/5 * * * * ...`，`crontab -e` 加上。
- 两次巡检重叠时后一次直接跳过（文件锁），不会重复通知。

**插话信箱**：每个运行一个 `.collab/steer/<运行ID>.md`。`collab.py steer <运行ID或任务ID> "补充要求" [--from 协调者ID]` 追加一条（带时间、发送人、编号 `steer#n`），用户和协调者都能用。`launch` 拉起的会话，开工指令末尾会写上自己的信箱和命令；AGENTS.md 新规则：长任务、循环任务每完成一步跑 `steer check <运行ID>`（退出码 10 = 有未读），照做后在进度里写「已收到 steer#n，处理方式…」并 `steer ack`。超过 N 分钟（默认 30）没确认，巡检消息；运行结束时没处理的插话，下次 launch / retry 同任务同 Agent 自动带进指令。gate 类循环脚本每轮跑一次 `steer check --quiet`，退出码 10 就立刻唤醒模型，不等下一轮。短任务不强制检查。细则见 `.collab/steer/README.md`。

### v3.6：唤醒协调者，通知渠道可选

起因：3.5 的巡检只发现和通知，协调者不在线就没人处理；而用这套工具的人，协调者不一定是云端的 Claude，可能是本机的 Claude Code、Codex、opencode，或用户自己。所以把「叫醒协调者」也做成通用的、可选的配置：脚本盯，有事才叫模型。

**两种接法**（按协调者在哪选，细则见 COORDINATOR.md「被唤醒的协调者」）：

- **巡检唤醒**（3.13.0 起用 `wake on` 打开，默认跟着现任协调者走，见 v3.13；下面是写死平台的写法）：`watchdog.json` 加 `wake_coordinator`：

  ```json
  "wake_coordinator": {
    "enabled": true,
    "platform": "claude",
    "agent": "coord-claude",
    "cooldown_minutes": 30, "daily_max": 12, "timeout_minutes": 30,
    "reply_instructions": "我会在飞书里回复机器人（或写信到 inbox/coordinator/）",
    "extra_instructions": "验收通过的直接改 TASKS.md；涉及合并、删除的一律先问"
  }
  ```

  `platform` 是 launchers.json 里的平台或账号组（和 launch 同一套参数、账本、日志、超时、abort；不拿工作区锁）；不用 launchers 就写 `command`（参数列表，占位符 `{prompt_file}` `{prompt}` `{collab}` `{root}` `{project}` `{run_id}` `{agent}`，`prompt_stdin: true` 走 stdin）。巡检有该协调者处理的新消息（`inbox/coordinator/` 新信、运行失败或已死、进度停滞、锁过期、插话没确认等；给用户的信和纯通知不算，`kinds`、`inbox_boxes` 可收窄）时在后台拉起一次性会话，指令由脚本生成：对账、逐条处理、信移到 done/、消息 `watch ack`、要拍板的用 `notify --kind question` 问用户、最后 `notify --kind report` 汇报。冷却期间的事件攒到下一次；上一次还在跑不重叠；每日有上限，用完消息一次；唤醒失败（登录、额度、被杀）通知用户，没处理成的冷却后再交一次。唤醒的运行不写结束通知，被唤醒的会话里再跑巡检也不会再唤醒（`COLLAB_WAKE=1`），不会自己叫醒自己。没有新事件时不调模型。

  **给唤醒用的平台单独配权限**：被唤醒的协调者要能跑命令（`python .collab/scripts/collab.py ...`，以及通知渠道里的命令，后者往往要联网）。`claude -p --permission-mode acceptEdits` 会拒绝 Bash，Codex 的 `workspace-write` 沙箱默认不联网，所以别直接用给工作者派活的那个平台：在 launchers.json 里另加一个（如 `claude-coord`，`extends: "claude"` 再写一份自己的 `args`，加上 `--allowedTools "Bash(python:*)" Read Edit Write` 之类；Codex 加 `-c sandbox_workspace_write.network_access=true`），先用 `collab.py wake now --force --dry-run` 看命令，再 `wake now --force` 实跑一次确认它能移信、能 `notify`。

- **协调者自己的定时任务**：Claude 项目、Claude Code、Codex 等自带定时任务的，让定时任务在本机跑 `python .collab/scripts/collab.py wake prompt --if-pending`：退出码 3 表示没事，直接结束；否则照打印出的指令做。`enabled` 保持 false，可以只写 `agent`、`reply_instructions`、`extra_instructions`。

命令：`collab.py wake`（状态：配置、今天几次、正在跑的、上次结果；看板「定时巡检」一节也有），`wake now [--force] [--dry-run]`（立刻唤醒一次，`--dry-run` 只打印指令），`wake prompt [--if-pending]`，`watch --no-wake`（这次巡检不唤醒）。唤醒的运行在 `runs` 里显示为「唤醒协调者」，任务 `WAKE`，指令存在 `runs/watchdog/wakes/<运行ID>.md`。

**通知渠道（可选）**：巡检消息和 `collab.py notify "内容" [--kind question|report] [--title 标题]` 都走 `watchdog.json` 的 `notify`：

- 什么都不配：只写 `inbox/user/` 的文件（你自己看，或让常驻协调者转告）；
- `notify.command`：一个你自己的命令（飞书 lark-cli、企业微信、邮件、ntfy / Bark 手机推送、自己的脚本……collab.py 不内置任何一家、不存凭据）；
- `notify.channels`：多个渠道 `[{"name": "飞书", "command": [...]}, {"name": "邮件", "command": [...], "enabled": false}]`，每个渠道单独记失败、单独补发。

`notify` 推送成功时存档为 `inbox/user/<时间>-notify-<标题>.md`（巡检不再当新信报）；没配渠道就写成普通的信，巡检照常报。3.5 的单个 `notify.command` 写法和没补发完的消息原样沿用。

**3.6.1：汇总不截断**。收件箱消息的详情里带上信的摘要（首行超长就放整段首行，首行是标题就放正文第一段，跳过 `>` 说明行），汇总 `{body}` 里每条详情最多 800 字（`SCAN_DETAIL_MAX`），唤醒协调者的指令也一样；看板列表照旧简短。推送建议发 `{body}`：支持 Markdown 的渠道用它的 markdown 参数（示例改成 lark-cli `--markdown {body}`），`{text}` 是压成一行的短版，标题会截断，只适合短信、手机推送这类。用语也统一了：巡检报给你的东西叫「消息」（原来叫「告警」），推送标题是「collab 巡检：n 条新消息」；命令名 `watch alerts`、`watch ack` 和状态文件里的字段名不变。

**用户怎么回**：被唤醒的协调者不一定读得到你在 IM 里的回复。在 `reply_instructions` 里写清楚（例如「在飞书里回复机器人，用 lark-cli 读单聊」「写信到 inbox/coordinator/」「在 Claude 项目里回」），它每次被唤醒先看有没有答复。

### v3.7：群聊讨论

起因：想让几个 Agent 像在一个群里一样一起讨论方案，而不是协调者在几个会话之间来回转述。平台 CLI 都是一次性命令，跑完就退出、不会自己醒来看新消息，所以「群聊」由 collab.py 当群主轮流点名：

```
collab.py discuss new "缓存层怎么改" --members codex@codex,claude@claude,agy@antigravity --file 背景.md \
      --effort codex=xhigh --model claude=opus --run      # --model / --effort / --access 按成员指定，不写用 launchers 的默认（发言默认只读）
collab.py discuss show DSC-001          # 看群聊记录 .collab/discuss/DSC-001/chat.md
collab.py discuss say DSC-001 "别忘了考虑回滚" --from 用户
collab.py discuss rule DSC-001 --text "用户原话"   # 用户确认或拍板后记下，写 DECISIONS.md
```

- **第 1 轮背靠背**：每人只看议题，独立出方案，别人的第 1 轮发言等这一轮发完才公开（防止后发言的跟着第一个人走）。按顺序叫人时，每人一发完，脚本就把他的运行日志和 `results/<讨论ID>/<AgentID>/` 挪到项目外的系统临时目录（`collab-discuss-hold/`）暂存，这一轮结束再挪回，后发言的人在项目里搜不到、也读不到（只读模式挡不住读文件，光靠指令说「别看」不够）。**第 2 轮起轮流**：读记录、评别人的方案、改自己的，最后写「立场：同意 / 补充 / 反对」。发言用 `<<<发言` … `发言>>>` 包起来，脚本从输出里取，不依赖各 CLI 不同的输出格式；没按格式就取输出末尾并标出来。
- **停**：某一轮全员同意 → 已有结论；反对的人两轮说的基本一样 → 不再空转，待用户仲裁；到轮数上限（默认 3）有人反对 → 待用户仲裁，没人反对 → 已有结论；整场超过 4 小时暂停。总结人写 `summary.md`（结论、理由、被否掉的方案、分歧、要用户拍板的事、建议的下一步），同时写信到 `inbox/user/`，巡检会推送。结论不自动写 DECISIONS.md、不自动派活。
- **复用现有机制**：每次发言是一次 `--readonly` 运行（账本 `kind: discuss`，续接各自的会话，第 2 轮起只读新发言；不拿工作区锁，能和正在干活的任务并行）；额度用完记为缺席并计入账号额度判断，`--failover` 换同组账号；失败重试一次再缺席，一轮成功发言不到 2 人就暂停，`discuss run` 从断点续上；`discuss stop` 中止正在发言的运行；主持进程没了，巡检报「讨论停在半路」、看板提醒；讨论里的 Agent 带 `COLLAB_DISCUSS`，不能派活、开讨论或改共享状态，防止递归。
- **成本**：最多约「人数 × 轮数 + 1」次调用（3 人 3 轮约 10 次），token 大约是一个 Agent 单独出方案的 3 到 5 倍，按顺序跑 20 到 60 分钟。适合选错代价大的决定，小事不用。
- 第一版不做：同一轮并行发言、主持人合稿后逐条投票、按 token 的预算、结论自动转任务。

### v3.8.1：agy 也默认能读

默认所有 Agent 都能读项目。codex、claude、opencode 的只读档本来就能读；agy 在 headless（`-p`）下跑命令要批准，批不了就直接拒掉（退出码仍是 0，常常整次没产出），以前模板没给它白名单，只读派活和讨论发言经常空跑。

- kit 带一份通用的 `.collab/agy-permissions.json`（`tools/build_agy_permissions.py` 生成，不含本机路径）。放行：只读的列目录、读文件、搜索（`Get-ChildItem` / `Get-Content` / `Select-String` / `Test-Path` / `Get-Item` 等和常用别名，可接 `Select-Object` / `Where-Object` / `Sort-Object` 等过滤管道、用 `;` 串联）、只读 git（status / log / diff / show / blame / grep / branch 列表等）、`collab.py status / runs / related / access / verify / version / discuss show|list`。拒绝：读写项目的 `secrets`、读 `~/.gemini` `~/.ssh`、写 `checks` / `scripts` / `launchers.json` / 白名单本身；命令里带 secrets / token / credential 等字样或 `env:` 这类 PowerShell 驱动器的一律拒；git 的 `-c` 配置注入、`--output`、外部 diff 程序拒。不放行 curl 等联网命令，要的项目自己加。
- `launchers.example.json` 的 antigravity 加了 `--settings {collab}/agy-permissions.json`（只对本次会话生效，不写 agy 自己的 settings.json）。
- agy 规则里的相对路径按工作区根目录算，`~` 不展开：`init` 安装时把 `~/` 换成本机用户目录的绝对路径；手动复制 `.collab/` 的自己换。`launch` 发现白名单文件不在、或还有 `~/` 规则时会警告。
- 2026-12-21 在 Windows 上用 agy 1.5.32（`--mode plan`）实测：带管道的 `Get-ChildItem … | Select-Object`、`git log`、`collab.py status`、`Get-Content … | Select-String` 都照跑；读文件工具读 `secrets/` 被 deny 规则拒（相对路径生效）。没放行的命令（如 `New-Item`）仍会让 headless 整次没输出就结束，所以只读派活的指令别让它跑写命令。
- 其他平台的只读档：codex `--sandbox read-only` 能读文件、跑只读命令，写被沙箱拒（同日实测）；claude `--permission-mode plan` 能用 Read / Grep / Glob，opencode `--agent plan` 能用 read / grep / glob / list（按各自文档，本次没实测）。

### v3.9：任务依赖、@ 点名、统一拍板格式、完工后追加

看了 [Orca](https://github.com/stablyai/orca) 的编排和群聊以后，挑了四个能用「脚本 + 文件」做的点。

- **任务依赖**：`TASKS.md` 多一栏「前置」。前置都验收通过（总表里「已交付」，只由协调者改）、任务还没开工时，巡检报一条「前置已通过」，唤醒协调者的也会叫醒它；只提醒，不自动派活。没通过时 `launch` 拒绝（`--force` 跳过）；编号写错、互相等会报「前置写错」。开工指令自动附上前置任务的产物位置。老表没有这一栏也不用改，在备注里写「前置：T-001」一样认。
- **讨论里 @ 点名**：第 2 轮起，发言或插话里 `@成员ID` 谁，谁下一个先回应。只改顺序，每人每轮还是一条，轮数上限和第 1 轮背靠背不变。
- **要你拍板的事统一格式**：协调者追问（新命令 `collab.py ask`，编号 `Q-001`）、异议仲裁、讨论的确认和仲裁，都是「一个问题 + 背景 + 选项 + 推荐项」的卡片，巡检每件单独推一条，回「Q-001 A」就行。推荐项写明是谁推荐的。协调者用 `ask answer <编号> <选项> --text "原话"` 记进 DECISIONS.md；问过的问题存在 `asks/`，被唤醒的一次性会话也看得到，不会重复问。`notify --kind question` 照旧能用，给不了选项的问题才用它。
- **完工后追加**：`collab.py followup <任务ID或运行ID> "新要求" [--background]` 接着原来的会话再跑一轮，只发追加的部分；平台、模型、权限沿用上次，账本里记「追加自」。追加的运行断了，`retry`、自动续跑带的也是追加要求，不会退回去重做原任务。运行中的仍用 `steer`。

2026-12-22 在 Windows 上用真实 Codex 试过：`followup` 续上了原会话（输入缓存命中 97%，记得上一条回复）；三个 Codex 成员讨论两轮，第 2 轮互相 @ 提问、被问的人先回应，总结人写出了能直接解析的拍板卡片。其他平台本次没有实跑。

升级：替换 `collab.py`，把 `asks/README.md` 拷过去；TASKS.md 想用「前置」一栏就在表头和每行加一列。3.8 留下的待仲裁异议和待确认讨论，`ask list` 照样能列、能答。agy 的白名单多放行了 `collab.py deps` 和 `ask list|show`。

### v3.11：负责人自己派子任务

以前只有协调者能正式派活。负责人想找帮手只能直接调对方的命令行：没有账本、没有通知，对方读不到项目，也常常没权限跑测试。现在任务的负责人（包括你直接在客户端里找的那个 Agent）可以自己派：

```
python .collab/scripts/collab.py delegate T-003 --as codex --to claude "写导出接口" --brief 说明.md --read docs/api.md --scope src/export
python .collab/scripts/collab.py delegate wait T-003-S1        # 分几次等；退出码 0 做完、1 没做完、8 还在跑、3 有异议
python .collab/scripts/collab.py delegate done T-003-S1 --summary "测试过了"
```

1. **子任务**：`T-` 和 `M-` 任务都能派，编号 `T-003-S1`，记在 `TASKS-sub.md`，不动 TASKS.md。只有负责人和协调者能派；被派来的可以再往下派一层。默认同时最多 4 个，数量和层数都能在 launchers.json 顶层 `delegate` 里改。
2. **开工说明**：带上父任务目标、说明文件、用户原话、必读文件、可改范围，路径都是绝对路径。说明里没写「只做哪一块」或「怎样算做完」就不派。
3. **权限**：默认 `work`（能改文件、能跑项目命令），只看用 `readonly`，`full` 要带用户原话。子任务的权限不能高于派活人；查不到派活人的权限时（你自己开的窗口）最高 `work`。
4. **锁**：子任务借用派活人那次运行的工作区锁，不再报冲突；一个目录包含另一个也算冲突，`launch` 同样适用。
5. **结果**：写信到派活人的信箱，列出改动的文件和范围外的改动。派活人已经结束的，加了 `--resume-parent` 就自动接回它的会话，否则通知你去客户端说「继续」。
6. **续跑和追加**：`retry`、`followup`、`steer`、`abort`、`verify` 都认子任务编号，权限沿用派出时的。Claude 的会话 ID 由脚本先定好，agy 和 opencode 从第一条事件里取，中途被杀也能接回原会话。
7. **禁止访问的路径**：launchers.json 顶层 `deny_paths`，任何档位都生效。Claude 和 agy 会硬拦，Codex 和 opencode 只靠规则约束，派出前会提示。
8. **换主负责人**：做到一半想换人，在新客户端里说「接手 Codex 正在做的那件事」就行，它会跑 `collab.py adhoc handover M-20260101-01 --to manual-claude`，原话、进度、没收尾的子任务和锁一起转过去。`T-` 正式任务由协调者改负责人。
9. **派活人在沙箱里**：见 COORDINATOR.md「负责人自己派的子任务」，代为拉起默认关闭。

从旧版本升级：换 `collab.py`、`agy-permissions.json`，加 `templates/DISPATCH-SUB.md`、`templates/BRIEF.md`；AGENTS.md、COORDINATOR.md、根目录三个文件只插入新段落；launchers.json 照 `launchers.example.json` 的 `_v3.11.0` 补 `new_session`、`events`、`deny_paths`。

### v3.12：协调者是一个位置

用户是唯一的最终仲裁者，协调者只是用户委托来统筹一段时间的 Agent。以前换协调者要手工走五步，还要旧协调者写交接信；现在在哪个客户端里说一句「这段时间你当协调者」，哪个就上任。

1. **`collab.py coord take --id <ID> --prompt "用户原话"`**：留总表快照、改 COORDINATOR.md、记进 `COORDINATOR-LOG.md`、转交没结的异议和子任务、通知旧协调者和用户，再打印接手清单（没结的任务、等拍板的事、在跑的运行、锁、信箱）。不用旧协调者配合。
2. **只能由用户委托**：没有用户原话就拒绝；被拉起来干活的会话不能上任。脚本核实不了原话真假，所以每次换人都通知用户。
3. **没有默认期限**：一直到用户再换人。用户说了时限才加 `--hours`，到点自动交回前一任；`coord back` 主动交回。
4. **不在任就改不了**：`task new|set --as <ID>` 加锁写总表，`launch --as <ID>` 派活，都先核对谁在任；换过协调者的项目，`launch` 必须报 ID。直接改文件拦不住，靠规则和快照。
5. **不能裁自己**：协调者自己做的任务要用户验收才能标「已交付」，自己提的异议直接交用户。
6. **共同约束**：优先于所有 Agent；和用户当面说的冲突时先指出来，以用户确认的为准。

同一个客户端的几个窗口共用一个 ID，脚本分不出是哪个窗口，规则写明只有收到委托的那个窗口算。

### v3.13：唤醒跟着现任协调者走

协调者的窗口不会自己醒来看信。3.6 就有巡检唤醒，但平台和 ID 是写死的，换了协调者还会去叫原来那个。现在：

```
python .collab/scripts/collab.py wake on --prompt "用户原话" --fallback claude   # 用户说了才开
python .collab/scripts/collab.py wake                                            # 看状态：会用哪个平台、为什么先不唤醒
python .collab/scripts/collab.py wake off
```

1. **跟着人走**：`wake_coordinator.platform` 写 `auto`，每次唤醒时看谁在任，用他那家的命令行、以他的 ID 拉起。`manual-codex` 用 codex，`manual-agy` 用 antigravity；要换平台，`coord take --platform` 或配置里的 `platforms`。
2. **每次新会话**：读文件接手，处理完就退出，不反复接回同一个会话，所以不会越来越长，也不会和你开着的窗口抢。
3. **不和窗口撞车**：协调者 15 分钟内刚用自己的 ID 动过总表或派过活，先不唤醒，事件留到下次。被唤醒期间用户换了人，它再改总表、派活会被拒绝。
4. **顶替**：现任协调者在云端、本机拉不起来，或额度用完时，用 `fallback_platform`；没写就不唤醒，只通知用户。
5. **控制花费**：默认关着；只有新来的事才触发，一次最多处理 20 封信，仍有冷却（30 分钟）和每日上限（12 次）。

原来写死平台的配置照旧能用，想改成跟着走就 `wake on --follow --prompt "用户原话"`。

### v3.14：临时任务归档，看得出是哪个窗口在做

手动请求登记得多了，`TASKS-adhoc.md` 和常驻 ID 的进度文件只增不减，`status` 也跟着变长，每个 Agent 开工都要读一遍。现在：

```
python .collab/scripts/collab.py adhoc archive --dry-run    # 看会归档哪些
python .collab/scripts/collab.py adhoc archive              # 归档结束超过 3 天的，--days 改天数
```

1. **归档**：结束超过 3 天、子任务也收尾了的临时任务，从总表和进度文件挪到 `archive/TASKS-adhoc-YYYYMM.md`、`archive/progress-<常驻ID>-YYYYMM.md`。产物和提示词不动，编号不回收，`adhoc list --all` 仍能列出。「已转正」的不归档。中途断了再跑一次，不会丢也不会重复。
2. **提醒**：能归档的攒到 20 条，`status` 提醒一次；不自动归档。
3. **会话**：登记和 `adhoc note` 时记下当前窗口的会话 ID 前 8 位（Claude Code 的 `CLAUDE_CODE_SESSION_ID`、Codex 的 `CODEX_THREAD_ID`，也可以自己设 `COLLAB_SESSION_ID`），`status` 和 `adhoc list` 会显示，并标出「本窗口」。客户端没给会话 ID 就不显示。
4. **看板变短**：`status` 的「各 Agent 进度」里，结束了的临时任务只报条数。
5. **锁不会被改短**：`adhoc note` 顺带续期时，原来的有效期更长就不动，给了 `--hours` 才按给的改。以前记一句进展会把长锁改回 2 小时。
6. **少读一份**：COORDINATOR.md 只有在任的协调者要读，执行 Agent 开工前不用再读。

## 平台启动方式参考

以各自版本的 `--help` 为准，装好后先实测一次。把 `.collab/launchers.example.json` 复制为 `.collab/launchers.json`，改好 exe 路径，然后：

```
python .collab/scripts/collab.py launch T-001 codex --platform codex [--model X] [--effort low] [--preset 组名] [--write | --readonly | --access <档位>] [--background] [--verify] [--worktree] [--dry-run]
```

`launch` 复用 `prompt` 生成开工指令，按 launchers.json 拼命令并在项目根目录运行；`--preset <组名>` 一次选好 launchers.json `presets` 里各平台的模型和强度（`collab.py presets` 列出有哪些，discuss new 也能用）；没给 `--model` / `--effort` 时对应参数不出现。先用 `--dry-run` 看命令。`--write` 只对配置里写了 `write` 条件的平台生效（示例里是 Antigravity CLI，从只读的 plan 模式切到 accept-edits），其他平台忽略并提示。`--access <档位>`（3.8.0）按平台本来能选的权限模式跑：原生模式名（codex `read-only` / `workspace-write` / `danger-full-access` / `bypass`，claude `plan` / `acceptEdits` / `auto` / `dontAsk` / `bypassPermissions`，agy `plan` / `accept-edits` / `auto` / `skip`，opencode `plan` / `build` / `auto`），或通用写法 `readonly` / `write` / `full`；`collab.py access` 列出本机各平台的档位，档位表内置，launchers.json 不用改。

**默认持久化**：正式派活的会话会保存，能续接（客户端里能不能看到因平台而异，见「会话可见性」）。只有「只回复 OK」这类探测测试才加 `--ephemeral`：Codex 加 `--ephemeral`，opencode 映射为 `--archived`（仍保存，只是不进列表），Claude Code 加 `--no-session-persistence`；平台没有对应参数时忽略并提示。

**会话可见性**（Windows 实测）：

| 平台 | 命令行拉起的会话在桌面客户端里 | 怎么找 |
| --- | --- | --- |
| opencode | 直接显示 | 客户端会话列表 |
| Codex | 存进本机 Codex 的 SQLite 状态库 | 让 Codex 只读查询状态库，筛出本项目目录下来源为 codex exec 的会话，列出创建时间、标题、归档状态和桌面直达链接 |
| Claude Code | 能显示 | 桌面端会话列表，本机会话可直接点开 |
| Antigravity（agy） | 不显示。桌面端只读 `%USERPROFILE%\.gemini\antigravity\`，agy 用独立的 `%USERPROFILE%\.gemini\antigravity-cli\` | `agy conversations list`，`-r <ID>` 续接；只能在 CLI 里从桌面端单向导入（`/resume` 按 Tab 切到 Other），不能导回桌面端 |

| 平台 | 非交互启动 | 模型参数 | 强度参数 | 注意事项 |
| --- | --- | --- | --- | --- |
| Codex CLI | `codex exec "<开工指令>"` | `-m <模型>` | `-c model_reasoning_effort=<low…>` | `--sandbox read-only` 挡不住 MCP 工具（如 node_repl 能读写文件），只读任务要在指令里写明禁止写并事后核对；`-o <文件>` 存最终回复；Windows Store 版 exe 在 WindowsApps 包内且路径带版本号，launchers 里用 `appx:` 解析 |
| opencode | `opencode run "<开工指令>"` | `-m provider/model`（`opencode models` 列表） | 没有单独参数，写成 variant：`-m provider/model#<variant>` | 默认 `build` agent 能改文件，只读用 `--agent plan`，慎用 `--auto`；桌面版自带的 CLI 是桌面端后台服务的客户端，不需要 `--standalone`，但要能写 opencode 的 log 目录（沙箱里会 EPERM）；`opencode models` 不接受 provider 参数，只能全量列出再过滤。**杀掉 CLI 不会停掉后台会话**：abort 或超时后到桌面端手动停，结果从桌面端或 `opencode.db` 捞回（示例 launchers 配了 `kill_note` 会提醒） |
| Claude Code | `claude -p "<开工指令>"` | `--model <别名或完整名>` | `--effort low\|medium\|high\|xhigh\|max` | `-p` 下需授权的工具会被拒，按需设 `--permission-mode`；也可由 claude.ai 云端会话通过 Remote Control 在用户电脑上启动 |
| Antigravity CLI | `agy -p "<开工指令>"` | `--model <ID>`（`agy models` 列表，也认显示名） | `--effort low\|medium\|high\|xhigh\|max` | 示例配置默认 `--mode plan` 只读（plan 不写工作区文件，只写计划等批准），带 `--settings .collab/agy-permissions.json` 放行只读命令（3.8.1），要写进度或改代码的派活加 `--write` 切到 `--mode accept-edits`；没有临时会话参数，`--ephemeral` 被忽略，会话总会保存（`agy conversations list`，`-r <ID>` 续接）。条款红线：agy 凭证只给 agy 用，不交给其他工具、不在 opencode 等工具里当模型、不共享账号；项目根目录放 `GEMINI.md` / `AGENTS.md` 让它读规则 |
| 其他 IDE 型 Agent | 通常没有 | — | — | 走手动粘贴（launchers 里写 `auto: false`，`launch` 会提示改用 `prompt`） |

## 当成 skill 用：让 Agent 自己当协调者、自己建目录

`skills/collab-coordinator/` 是一个自带全部文件的 skill，结构如下：

| 文件 | 内容 |
| --- | --- |
| `SKILL.md` | skill 说明 |
| `scripts/bootstrap.py` | 安装脚本 |
| `kit/` | 本包的 `.collab` 和 `root-snippets` |

把整个 `collab-coordinator` 文件夹复制到对应 Agent 的 skill 目录：

| Agent | 个人级（所有项目可用） | 项目级 | 怎么触发 |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/skills/collab-coordinator/` | `<项目>/.claude/skills/collab-coordinator/` | 说「你来当协调者」，或输入 `/collab-coordinator` |
| Codex | `~/.agents/skills/collab-coordinator/` | `<仓库>/.agents/skills/collab-coordinator/` | 说「你来当协调者」，或输入 `$collab-coordinator`（`/skills` 可查看） |
| 其他 Agent | 以各自文档为准 | 很多支持 `.agents/skills/` 或 `.claude/skills/` | 不支持 skill 的，直接说「读 <路径>/SKILL.md 并照做」 |

装好后对 Agent 说一句「你来当这个项目的协调者」。它会做这些事：

- 运行 `bootstrap.py`：装好 `.collab`，在项目根目录的 AGENTS.md / CLAUDE.md / GEMINI.md 里加规则指引，生成 `launchers.json`
- 问你目标和红线
- 核对各平台路径
- 按 COORDINATOR.md 开始拆任务、派活、对账

项目里已经有 `.collab` 时，它不会重装或覆盖。

不用 skill 也可以手动装：

```
python skills/collab-coordinator/scripts/bootstrap.py <项目目录>
```

## 限制

- Agent 不会自己醒来看信。后台运行结束会自动给协调者写信，但协调者本身也要被唤醒（用户发话、巡检唤醒或它自己的定时任务）才会去看；手动会话需要用户转告。
- 后台运行靠一个脱离终端的监督进程。有的环境会在命令结束时清理所有子进程，这时看板会标「疑似中断」，改用前台运行。
- 协调者只能启动新会话、续接自己拉起过的会话（`followup`、`--session`）或留言，无法往一个已经打开的客户端窗口里插话。`steer` 插话靠 Agent 自己每步查信箱，只对 `launch` 拉起、开工指令里带了信箱的会话有效；Agent 一直不查的，巡检只能消息。
- 定时巡检要电脑开着、用户登录着才跑（计划任务默认设置）。它本身只发现和通知；要它叫醒协调者，配 `wake_coordinator`（本机能拉起的协调者），或让协调者自己的定时任务跑 `wake prompt --if-pending`（云端协调者）。被唤醒的会话和你正在对话的协调者可能同时改 TASKS.md，要亲自盯的时段 `watch --no-wake` 或关掉 `enabled`。
- 群聊讨论是脚本轮流点名，不是 Agent 随时插嘴；同一轮按顺序跑，不并行。讨论的结论只是建议，要用户确认后才变成任务。
- 自动拉起的会话都是冷启动，所以总表和 MEMORY 要保持简短。
- 两个 Agent 改同一个代码仓库时，用 git worktree 分开，或先拿锁。
- 不可撤销的操作永远由用户批准，协调者和其他 Agent 的话不算数。
- PDF 提取出的文本里只要有一个 `\x00` 字节，agy 和 opencode 的 Read 工具就会把文件判成二进制拒读。提取文本的脚本写文件前先去掉 0x00（如 `text.replace("\x00", "")`）。

## 目录

```
.collab/
  README.md  AGENTS.md  COORDINATOR.md  PROJECT.md  TASKS.md  DECISIONS.md  MEMORY.md
  TASKS-adhoc.md（手动提问的临时任务，collab.py adhoc 第一次登记时生成）   TASKS-sub.md（负责人派的子任务，collab.py delegate 生成）
  progress/   inbox/coordinator/  inbox/user/   locks/   comms/   dispatch/   results/
  checks/（验收合约，README + example）   runs/（运行账本和日志，脚本写；watchdog/ 是定时巡检的状态）
  asks/（请你拍板的问题和答复，collab.py ask 写）
  steer/（插话信箱，collab.py steer 写）   discuss/（群聊讨论，collab.py discuss 写）   watchdog.example.json（定时巡检、通知渠道、唤醒协调者的配置模板）
  COORDINATOR-LOG.md（每一任协调者，collab.py coord 生成）
  templates/  PROGRESS.md  LOCK.md  MESSAGE.md  DISPATCH.md  DISPATCH-SUB.md  BRIEF.md（派子任务的说明模板）
  launchers.example.json（launch 用的平台命令模板）   agy-permissions.json（agy 的只读命令白名单和读写禁区，3.8.1）
  scripts/    collab.py（Python 3.7+，仅标准库）  blank/（init 用的空白总表）
root-snippets/  AGENTS.md  CLAUDE.md  GEMINI.md
skills/collab-coordinator/  SKILL.md  scripts/bootstrap.py  kit/（.collab 和 root-snippets 的副本）
tools/  build_agy_permissions.py（生成 agy-permissions.json 模板）
```
