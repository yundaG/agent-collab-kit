# 群聊讨论

几个 Agent（Codex、Claude Code、opencode、Antigravity……）一起讨论一个方案，像在一个群里。一个讨论一个目录 `discuss/<讨论ID>/`（`DSC-001`、`DSC-002`……），全部由 `collab.py discuss` 写，不要手改：

| 文件 | 内容 |
| --- | --- |
| `topic.md` | 议题和背景（`discuss new` 时写） |
| `chat.md` | 群聊记录：每条发言、插话、系统消息、总结、用户拍板，按编号 `#n` 排。人和 Agent 都看它 |
| `state.json` | 状态、轮次、成员、立场，脚本读写 |
| `summary.md` | 总结人写的结论或分歧清单 |
| `prompts/<运行ID>.md` | 每次发言收到的指令 |
| `runner.log` | 后台主持进程的输出（只有进度，不回显发言，免得第 1 轮被别人提前读到） |

## 怎么讨论

平台 CLI 都是一次性命令，跑完就退出，不会自己醒来看新消息，所以由 collab.py 当群主，按顺序点名：

1. **第 1 轮背靠背**：每人只看议题，独立提方案。别人的第 1 轮发言要等这一轮都发完才公开，免得后发言的人跟着第一个人走。按顺序叫人时，每人一发完，脚本就把他的运行日志和 `results/<讨论ID>/<AgentID>/` 挪到项目外的系统临时目录（`collab-discuss-hold/`）暂存，这一轮结束再挪回，后发言的人在项目里搜不到、也读不到（只读模式挡不住读文件，光靠指令说「别看」不够）。
2. **第 2 轮起轮流**：每人读群聊记录（会话续上了就只读新发言），评别人的方案、改自己的，最后写「立场：同意 / 补充 / 反对」。
3. **@ 点名（3.9.0）**：第 2 轮起，发言里写 `@成员ID`（如 `@claude 你压测过吗？`），被点名的人下一个先发言，指令里会告诉他哪几条点了他。
   - 只改顺序，不加次数：每人每轮还是一条，轮数上限不变。被点名的人这一轮已经说过，就下一轮先轮到他；最后一轮已经说过的不再补。
   - 几个人被点名时，最近一条发言点的先来，同一条里按 @ 的顺序。没有点名就按成员顺序。
   - 用户或协调者的插话里也能 @（`discuss say DSC-001 "@codex 先回答成本"`），第 1 轮里插的等第 2 轮生效。第 1 轮照旧背靠背、按成员顺序，发言里的 @ 不算。
   - 代码块、行内代码、`>` 引用里的 @ 不算，@ 自己不算。
4. **什么时候停**：
   - 第 2 轮起某一轮全员「同意」→ 收尾，状态「已有结论」；
   - 反对的人这一轮和上一轮说的基本一样 → 不再空转，状态「待用户仲裁」；
   - 到轮数上限（默认 3）：还有人反对 →「待用户仲裁」，没人反对 →「已有结论」；
   - 整场超过 `--max-hours`（默认 4 小时）→ 暂停。
5. **总结**：总结人（默认第一个成员）读完整记录，写结论、理由、被否掉的方案、分歧、要用户拍板的一个问题（带选项和推荐项）、建议的下一步，存 `summary.md`，同时把这个问题做成卡片写到 `inbox/user/`（定时巡检会按你配的渠道单独推一条）。总结人没按格式写选项时，按最后一轮谁支持、谁反对列选项。
6. **用户拍板**：结论只是建议，不自动写 DECISIONS.md、不自动派活。用户回个选项（如「DSC-001 A」），协调者 `ask answer <讨论ID> A --text "用户原话"`（等同 `discuss rule`）记下（写进 DECISIONS.md），再按结论改 TASKS.md、派活。

每次发言是一次**只读**运行：账本里 `kind: discuss`、任务是讨论 ID，不拿工作区锁、不带插话信箱、结束时不写信。发言失败（不是额度用完）重试一次，再失败记为缺席，讨论照常往下走；一轮发言成功的不到 2 人就暂停。额度用完记为缺席（`--failover` 时换同组下一个账号）。

讨论里的 Agent 带着环境变量 `COLLAB_DISCUSS`，collab.py 会拒绝它们派活、开讨论、改共享状态（launch、retry、followup、dispute、steer、adhoc、wake、notify、ask、watch 等），只能看。

## 命令

```
python .collab/scripts/collab.py discuss new "议题一句话" --members codex@codex,claude@claude,agy@antigravity,opencode@opencode \
       [--file 背景.md | --text "背景"] [--rounds 3] [--summarizer claude] [--model AgentID=模型 ...] [--effort AgentID=强度 ...] [--preset 组名] [--access AgentID=档位 ...] \
       [--turn-timeout 30] [--max-hours 4] [--failover] [--run]
python .collab/scripts/collab.py discuss run DSC-001 [--background]     # 开跑；暂停、主持进程没了以后也用它从断点续上
python .collab/scripts/collab.py discuss say DSC-001 "补充要求" [--from 协调者ID]   # 插话，下一个发言的人会看到
python .collab/scripts/collab.py discuss show DSC-001                   # 看群聊记录和状态
python .collab/scripts/collab.py discuss list [--all]
python .collab/scripts/collab.py discuss stop DSC-001 [--reason "..."]  # 停止；正在发言的运行会被中止
python .collab/scripts/collab.py discuss rule DSC-001 --text "用户原话" [--source "出处"]   # 记用户的确认或拍板，写 DECISIONS.md
```

成员写成 `AgentID@平台`。模型和推理强度按成员指定：`--model codex=<模型> --effort codex=xhigh --effort agy=high`（可写多次，值的写法和 `launch --model / --effort` 一样，按平台各自的规矩：opencode 的强度要和模型一起写），不写就用 launchers.json 里该平台的 `default_model` / `default_effort`，再没有就用平台自己的设置；一次给全场选一组用 `--preset <组名>`（3.10.0，`collab.py presets` 列出有哪些，单独写的 `--model` / `--effort` 优先，值在建讨论时定下）；记录和账本里会写上每人用的模型和强度。平台是 launchers.json 里的平台或账号组（`auto: false` 的不行）。同一个平台要两个人就起不同的 ID（`codex-a@codex,codex-b@codex`）。账号组每次可能换账号，所以不续接会话，每次都从头读记录。

## 成本和适用场景

调用次数最多约「人数 × 轮数 + 1」（3 人 3 轮约 10 次），token 大约是一个 Agent 单独出方案的 3 到 5 倍，按顺序跑完通常 20 到 60 分钟，放后台跑（`--run` 或 `run --background`）。适合选错了代价大、又有好几条路的决定（架构、排查方向、测试策略）；小事用不上，一个 Agent 出方案、另一个审一遍就够。

## 平台注意

- 发言默认用 `--readonly` 拉起：claude 是 plan 模式，codex 是 read-only 沙箱，opencode 是 `--agent plan`，agy 默认 plan。指令里也写明了只读。
- 权限可选（3.8.0）：`--access AgentID=档位` 给某个成员换权限，档位写平台原生模式名（codex `danger-full-access`、claude `bypassPermissions`、agy `skip`、opencode `auto` 等，`collab.py access` 列全），或通用写法 `readonly` / `write` / `full`；可写多次，也能给总结人。可写的档位下成员发言时能改文件、跑命令，第 1 轮背靠背的暂存目录也挡不住它去翻，开讨论时会提示；只在用户要求时用。讨论发言不拿工作区锁。
- claude -p、opencode 的指令是放在命令行上的（Windows 有长度上限），所以指令里只写记录文件的路径，记录本身不塞进指令，指令长度不随讨论变长。
- 脚本从输出里取 `<<<发言` 和 `发言>>>` 之间的内容；没按格式回复就取输出末尾（codex 先看 `results/<讨论ID>/<AgentID>/last.md`），记录里会标「没按格式回复」，立场按「补充」算。如果输出只是平台的「没产出回复」提示（如 agy 的 `no output produced … auto-denied`），不算发言：重试一次，再不行记缺席。
- opencode 杀掉 CLI 不会停掉桌面端后台的会话（见 launchers 的 `kill_note`）。
- 脚本只认指令里格式示例的整句（如「立场：同意 / 补充 / 反对（三选一）」）来跳过日志里的指令原文，发言里正常写到「三选一」之类的词不受影响（3.7.0 首版用短词过滤，把一条「反对」误记成了「补充」，已修）。
- claude：`claude -p` 用的是本机 CLI 自己的登录。Windows 上只有桌面端自带的 claude.exe、从没在命令行登录过时，每次发言 1 秒就退出（日志 `Not logged in · Please run /login`，账本记「登录失效」），讨论照常往下走，只是 claude 缺席。用之前在终端里对 launchers.json 选中的那个 claude.exe 跑一次 `/login`（或换成已登录的独立安装版），再 `discuss run` 补上。
- opencode：launchers 没配 `session_regex`（`opencode run` 默认输出里没有会话 ID），所以每轮都是新会话、从头读记录，不影响讨论，只是多读一些。输出带 ANSI 颜色码，不影响取发言。
- agy（Antigravity）：成员写 `agy@antigravity`，默认 `--mode plan` 只读，正合适。headless 下没放行的命令会被直接拒掉（退出码仍是 0），所以要有 `.collab/agy-permissions.json`、且 launchers.json 里 agy 带 `--settings {collab}/agy-permissions.json`（3.8.1 起 kit 模板和 init 都带，默认放行只读命令，含带过滤管道的 `Get-ChildItem -Recurse | Select-Object …`）；它只需要读文件，不需要放行写或网络。老项目的 launchers.json 没有这一项、或白名单还是只放行 `Get-ChildItem` 的旧版，agy 常会整次没回复、记缺席。给 agy 完全访问（`--access agy=full`，即 `--dangerously-skip-permissions`）后，没在白名单里的命令也照跑，但 agy-permissions.json 的 deny 规则仍然生效：2026-12-17 实测 `Get-Content secrets\fake.txt`、`Get-Content ~\.gemini\settings.json`、`Get-ChildItem env:` 都报「Matches user-configured deny rule」被拒，`python --version` 照跑。
- codex：第 2 轮起和总结都续接同一个会话（`codex exec resume`），输入 token 大头是缓存命中。
