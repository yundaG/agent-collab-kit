# 收件箱

需要某个 Agent 知道依赖、回答问题或接手工作时，在 `inbox/<收件人ID>/` 新建一条 Markdown 消息。两个固定收件箱：

- `inbox/coordinator/`：给协调者。请求登记任务、建议改总表、交付通知、提问都发这里。
- `inbox/user/`：给用户，需要拍板或人工操作的事。

文件名 `YYYYMMDD-HHMM-<发件人ID>-<任务ID>.md`，重名时末尾加序号。内容按 [消息模板](../templates/MESSAGE.md)。

收件人处理后把消息移到 `inbox/<收件人ID>/done/`，并在自己进度里记处理结果，或另建消息回复。涉及任务归属的请求由协调者处理、用户确认。

`inbox/user/<时间>-watchdog-<n>条.md` 是定时巡检（`collab.py watch`）写的消息汇总，`inbox/user/<时间>-notify-<标题>.md` 是协调者用 `collab.py notify` 推送过的提问或汇报的存档，巡检都不会把它们当成新信再报。

Agent 不会自己醒来看信。定时巡检会在一个周期内发现新信并通知用户（写汇总、可选按你配的渠道推送：IM、邮件、手机推送、自己的脚本），协调者在云端看不到本机收件箱时靠它。配了 `wake_coordinator`（3.6.0）的，`inbox/coordinator/` 有新信时巡检还会拉起协调者来处理（见 COORDINATOR.md「被唤醒的协调者」）。重要的消息，协调者在派活或对账时会提醒收件人；手动会话需要用户转告「去看收件箱」。
