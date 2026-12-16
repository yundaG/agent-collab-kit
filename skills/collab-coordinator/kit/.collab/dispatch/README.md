# 可粘贴的开工指令

协调者用 `python .collab/scripts/collab.py prompt <任务ID> <AgentID>` 在这里生成 `<任务ID>-<AgentID>.md`。用户把文件内容整段复制给对应客户端会话即可开工。

同一任务换人或范围变了，重新生成即可，旧文件会被覆盖。

`M-YYYYMMDD-NN-<常驻ID>.md` 是客户端手动提问时 `collab.py adhoc` 写的：同一模板，末尾附「用户原话」。它们不要用 `prompt` 重新生成（会丢原话），要派给别人先 `adhoc promote` 转正。
