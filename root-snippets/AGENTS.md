# 多 Agent 协作

工作前读取并遵照 `.collab/AGENTS.md`。你的 Agent ID、任务和范围以用户或协调者给你的开工指令为准；有开工指令但没给 ID 时先问，不要借用别人的 ID。

无派活单的手动请求（用户直接在客户端里提，不是 collab.py 生成的开工指令），先用本客户端常驻 ID 执行 adhoc 登记再开工；纯问答（不改文件、几句话答完）可跳过。常驻 ID：Codex 用 `manual-codex`，opencode 用 `manual-opencode`，其他客户端用 `manual-<客户端名>`。命令：`python .collab/scripts/collab.py adhoc "<一句话描述>" --id <常驻ID> --prompt "<用户原话>" --scope "<要动的文件>"`（原话长或带引号时写进 UTF-8 文件用 `--prompt-file`），之后照它的输出记进展、做完 `adhoc done`。细则见 `.collab/AGENTS.md`「手动请求」。

要让其他 agent 帮忙时，用 `python .collab/scripts/collab.py delegate` 派活，不要直接调用对方的命令行。细则见 `.collab/AGENTS.md`「调用其他 agent」。

用户说“你当协调者”“换你来协调”时，跑 `python .collab/scripts/collab.py coord take --id <常驻ID> --prompt "<用户原话>"`，按输出接手；用户没说过就不要跑。细则见 `.collab/AGENTS.md`「协调者是一个位置」。
