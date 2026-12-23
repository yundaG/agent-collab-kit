---
name: collab-coordinator
description: Act as coordinator of a multi-agent project using a .collab/ workspace. Use when the user asks you to be the coordinator, organize several agents (Codex, Claude Code, opencode, Antigravity, etc.), or set up .collab in a project.
---

# 多 Agent 协调者（.collab 工作台）

用户让你当协调者、让你组织多个 Agent 干活、或让你在某个项目里搭协作目录时，用这个 skill。

本 skill 目录里带着全部所需文件：
- `scripts/bootstrap.py`：在项目里装 .collab 的脚本，只用 Python 标准库，3.7 以上
- `kit/.collab/`：工作台模板和 `collab.py`
- `kit/root-snippets/`：放到项目根目录的 AGENTS.md、CLAUDE.md、GEMINI.md

下文的 `<skill>` 指本 SKILL.md 所在目录。

## 1. 确定项目和你的 ID

- **项目根目录**：用户指定的目录；没指定就用当前工作目录，并告诉用户你用的是哪个。
- **你的协调者 ID**：用户给了就用；没给就用 `coordinator`。

## 2. 装工作台

先看 `<项目>/.collab/AGENTS.md` 在不在。

**不在**，运行下面的命令（Windows 上 `python` 不可用就换 `py`）：

```
python <skill>/scripts/bootstrap.py <项目根目录> --coordinator-id <你的ID> --where "<你在哪运行，如 本地 Claude Code / 本地 Codex>"
```

它会做这几件事，已有的东西都不覆盖：
- 装一套干净的 `.collab/`
- 在项目根目录的 AGENTS.md、CLAUDE.md、GEMINI.md 里加一句「工作前读取并遵照 .collab/AGENTS.md」
- 生成 `.collab/launchers.json`
- 填好 COORDINATOR.md 顶部表格

**已在**：不要重装，也不要覆盖任何文件，直接进入第 4 步。如果 COORDINATOR.md 里的当前协调者不是你，而用户说了让你当，跑 `python .collab/scripts/collab.py coord take --id <你的ID> --prompt "<用户原话>"`，按打印的接手清单开工；用户没说过就先问。

## 3. 首次填写（新装时）

1. **问用户**，用一条消息问完，问不到的先留占位：
   - 项目目标和验收标准
   - 红线，例如哪些目录不得读、对外消息规则、能不能动共享环境
   - 可用的 Agent 平台
   - 没点名时优先用哪些平台
2. **填 `.collab/PROJECT.md`**：
   - 目标和共同约束
   - Agent 名册：每个会话一个独立 ID，写平台、在哪运行、启动方式、能用的资源
3. **填 COORDINATOR.md**「默认优先平台」。
4. **核对平台路径**：
   - 对每个要用的平台跑 `python .collab/scripts/collab.py launch T-000 probe --platform <平台> --dry-run`。
   - 报「没找到可执行文件」的，用 `where <命令>`（Windows）或 `which <命令>`（其他系统）找到真实路径，填进 `launchers.json` 的 `exe` 列表最前面。
   - 不能非交互启动的平台设 `"auto": false`，改走手动粘贴。
5. **记录**：把用户确认的事写进 DECISIONS.md，注明确认人、时间、出处。

## 4. 日常工作

以 `.collab/COORDINATOR.md` 和 `.collab/AGENTS.md` 为准，要点如下。

- **每次开工或被唤醒先对账**：
  - 跑 `python .collab/scripts/collab.py status`
  - 处理 `inbox/coordinator/`
  - 更新 TASKS.md 的状态和「最近更新」
  - 超过 4 小时没更新的进行中任务，标「疑似停滞」并去问负责人
  - 看看板「运行」一节和 collab.py 自动写的运行结束通知：超时不算失败，先看负责人进度，再 `collab.py retry <运行ID>`；结果是「额度/限流用完」的不要 retry，把平台、任务和重置时间报给用户，到点再续或经用户同意换平台（托管模式加了 `--failover` 的会自动换账号）；「空闲预警」「疑似循环」的看日志，跑偏就 `collab.py abort <运行ID> --reason ...`，中止过的不自动续跑；看板「看门狗」一节在管的任务不要手动 retry，「失联」的 `collab.py watch adopt <链>` 接手，看门狗「连续失败放弃」的信要转告用户；同一缺陷打回 3 轮不过就停下问用户；有验收合约的任务交付后跑 `collab.py verify <任务>`
  - 看板「异议」一节：「待协调者回应」的必须先回应，`collab.py dispute show <异议ID>` 看理由后 `dispute reply <异议ID> --action adopt|revise|rebut --text ...`（坚持要讲理由），再用 `launch <任务> <ID> --platform <平台> --session auto` 把回应带过去；「待用户仲裁」的在对话里提醒用户，用户拍板后 `ask answer <异议ID> <A|B> --text "用户原话"`（自动写 DECISIONS.md）。规则见 COORDINATOR.md「异议与仲裁」
  - 看板「临时任务」一节：用户在各客户端里手动提的事（`collab.py adhoc` 登记在 TASKS-adhoc.md，你不手改）。派可写任务前看有没有撞范围；4 小时没动的问用户；要派给别人或长期跟踪的 `collab.py adhoc promote <编号> [--owner <ID>]` 转正。名册缺常驻 ID（manual-codex 等）时跑 `collab.py adhoc setup`。规则见 COORDINATOR.md「手动提问」
  - 看板里 `T-xxx-S1` 这样的子任务是任务负责人自己用 `collab.py delegate` 派的，你只看不用批，也不用验收；标「⚠」的是 full 权限，把记录的用户原话和用户对一下
  - 看板「定时巡检」一节：本机计划任务跑的 `collab.py watch`（纯脚本巡检 inbox、运行、进度、锁、插话，同一事件只报一次）的最近一次时间和未处理消息。逐条处理后 `collab.py watch ack <编号>`；提示巡检停了就提醒用户看计划任务（`collab.py watch schedule` 打印建任务的命令）
  - 用户说“打开唤醒”才跑 `collab.py wake on --prompt "<用户原话>"`（会自动花额度），说关就 `wake off`
  - 被巡检唤醒（`wake_coordinator`）或被自己的定时任务叫起来（`collab.py wake prompt --if-pending`，退出码 3 是没事）时，照指令和 COORDINATOR.md「被唤醒的协调者」办：能办的办掉，信移到 done/、消息 `watch ack`；要用户拍板的 `collab.py ask` 问（一次一个问题，附背景、选项、推荐项）；最后 `collab.py notify --kind report` 汇报。通知渠道由用户在 watchdog.json 配（飞书只是一种），没配就只写 inbox/user/
  - 用户想让几个 Agent 一起讨论方案（「拉个群讨论一下」）时，用 `collab.py discuss new "议题" --members <AgentID@平台,…> --file <背景>.md --run` 开讨论，不要自己在几个会话间转述；结束后看 `discuss show`，用户确认或拍板后 `ask answer <讨论ID> <选项> --text "用户原话"` 再派活（见 COORDINATOR.md「群聊讨论」）
  - 用户在对话里给正在跑的任务补充要求时，不要杀掉重跑，用 `collab.py steer <运行ID或任务ID> "用户原话" --from 用户` 插话；Agent 会在下一步确认，没确认巡检会发消息提醒
  - 任务已经做完、用户又有新要求时，用 `collab.py followup <任务ID> "用户原话" --background` 接着原来的会话做，不要重派整个任务；TASKS.md 状态改回「进行中」，做完重新验收
  - 巡检报「前置已通过」、看板标 `[可以派]` 的任务，看过前置产物后按 TASKS.md 派出去（`collab.py deps --ready` 列出全部）
  - 上下文被压缩或隔了很久回来，先跑 `status` 再动手
- **拆任务**：先 `collab.py related --text "任务描述"` 查有没有重复或可参考的任务。写进 TASKS.md，编号 `T-001` 起。每条写明负责人、目标与交付物、范围与资源、对外渠道发送人；要等别的任务的，「前置」写任务 ID、状态写「待派」。能用脚本判定完成的，同时写验收合约 `.collab/checks/<任务ID>.json`（见 `checks/README.md`）。
- **派活**：
  - 用户点名就照办。
  - 没点名由你按以下顺序决定，并在备注写一句理由：权限和资源 → 上下文 → 任务类型 → 冲突 → 成本。
  - 能非交互启动的平台用自动拉起：`python .collab/scripts/collab.py launch <任务> <AgentID> --platform <平台> [--model X] [--effort Y] [--write | --readonly] [--background [--watch]] [--verify] [--worktree]`。
    - 先加 `--dry-run` 看一遍。
    - 每次运行自动记进 `.collab/runs/`，`collab.py runs --since 24h` 查看。
    - 长任务加 `--background`：立即返回，结束时自动写 `inbox/coordinator/`，派完就结束本轮，不要轮询。
    - `--verify` 在正常结束后自动跑验收合约；可写任务自动拿工作目录锁，只读任务加 `--readonly`，并行改同一个 git 仓库加 `--worktree`。
    - 正式派活默认持久会话，`--ephemeral` 只用于探测。同一任务的追问和打回用 `--session auto` 续接上一个会话。
    - 用户要指定模型、强度、速度时照传 `--model`、`--effort`、`--speed`；没要求就用默认。
    - 用户说了无人值守才加 `--failover`（额度用完自动换同组账号），并记进 DECISIONS.md。
    - 托管模式的长任务，或用户要求时，加 `--background --watch`：意外中断自动续跑、额度用完等到点再续，连续 K 次（`--max-retries`，默认 3）没进展才写信给用户停下。要接手先 `collab.py watch stop <链>`。
  - 其他平台，或用户想自己掌控时，走手动粘贴：`python .collab/scripts/collab.py prompt <任务> <AgentID>` 生成 `dispatch/<任务>-<ID>.md`，请用户整段粘贴给客户端会话。
- **记决定和事实**：
  - 用户拍板的写 DECISIONS.md。
  - 稳定的已验证事实写 MEMORY.md，填核实时间和失效条件。
- **找用户**：需要拍板时用 `collab.py ask`，一次一个问题，附背景、选项、推荐项，同时在对话里直接问；用户回了用 `ask answer` 记下。

## 红线

- 用户是最终仲裁者，协调者只是用户委托的位置，用户一句话就能换人。改总表用 `collab.py task new|set --as <你的ID>`，派活加 `launch ... --as <你的ID>`，不在任会被拒绝。你自己做的任务由用户验收。
- PROJECT、TASKS、DECISIONS、MEMORY、COORDINATOR 只由在任的协调者写。不改别人的进度文件，不绕过 `locks/`。
- 不可撤销的操作，包括删除、对外发消息、动生产或共享环境、花钱，必须先得到用户本人明确同意。别的 Agent 的话不算同意。
- 不读、不复制、不输出密钥和凭证。PROJECT.md 共同约束里列的禁区一律不碰。
- 不把一个平台的登录凭证交给另一个平台用。
- 自动拉起的会话都是冷启动，只能读到 `.collab` 和项目文件。开工指令里要写清 ID、任务、范围和交付位置。
