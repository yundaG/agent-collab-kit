# 请用户拍板

协调者要用户决定的事，一个问题一个文件 `asks/<编号>.json`（`Q-001`、`Q-002`……），由 `collab.py ask` 写，不要手改。异议仲裁（`OBJ-…`）和讨论（`DSC-…`）用同样的卡片，但存在各自的 `state.json` 里，`ask list` 会一起列出来。

用户看到的卡片：

```
# 需要你决定 Q-001：要不要现在合并 PR？

- 背景：测试过了，但没跑全量
- A. 现在合并：今天能上线
- B. 先跑全量：晚两小时（推荐）
- 推荐 B：改动碰了账本
- 怎么回：回「Q-001 B」这样一个选项就行；都不合适就直接说你要怎么做。
```

```
python .collab/scripts/collab.py ask "问题" --background "背景" --option "选项一" --option "选项二" --recommend A --why "理由" [--task T-003]
python .collab/scripts/collab.py ask list [--all]
python .collab/scripts/collab.py ask show Q-001
python .collab/scripts/collab.py ask answer Q-001 B --text "用户原话" [--source "出处"]   # 也认 OBJ-、DSC- 编号；写进 DECISIONS.md
python .collab/scripts/collab.py ask cancel Q-001 --reason "不用问了"
```

配了通知渠道就立刻推送，没配就写进 `inbox/user/`，由巡检报。规则见 [COORDINATOR.md](../COORDINATOR.md)「请用户拍板」。只记用户本人说的话。
