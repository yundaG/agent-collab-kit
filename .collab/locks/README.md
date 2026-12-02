# 资源锁

动共享资源（测试环境、服务、共享分支、配额有限的账号）之前拿锁，避免两个 Agent 同时操作。

## 拿锁

1. 看 `locks/<资源名>.md` 是否存在。资源名用短横线小写，例如 `test-env-db`、`branch-feature-x`。
2. 不存在：新建这个文件，内容按 [锁模板](../templates/LOCK.md)。脚本：`python .collab/scripts/collab.py lock <资源名> --agent <你的ID> --task <任务ID> --hours 2 --note "要做什么"`。
3. 已存在且未过期：不要动这个资源。给持有者写信，或在进度里写「阻塞：等 <资源名>」。
4. 已存在但过期：给持有者和 `inbox/coordinator/` 各写一条「接管 <资源名>」，再用 `--steal` 覆盖。

## 释放

用完立即删除锁文件：`python .collab/scripts/collab.py unlock <资源名> --agent <你的ID>`。不能删文件的环境，把文件里的状态改成「已释放」。

默认有效期 2 小时，干得久就续期（重新 lock 自己持有的锁会刷新到期时间）。

## 工作区锁（launch 自动拿）

`collab.py launch` 派可写任务时，自动给工作目录拿一把 `workspace-<目录名>-<哈希>` 锁，会话结束（含超时、失败）自动释放，有效期是超时再加 15 分钟。同一目录同一时间只有一个可写会话，避免两个 Agent 同时改同一批文件。

- 锁被占：launch 直接报出谁占着；加 `--wait-lock <分钟>` 就排队等。
- 只读任务加 `--readonly`，不拿锁，也不排队。
- 要并行改同一个 git 仓库，用 `--worktree`：每个会话在 `<仓库>-worktrees/<任务>-<ID>` 有自己的分支和目录，锁也各是各的。合并由协调者做（`git merge collab/<任务>-<ID>`）。
- 后台运行的监督进程如果被杀，锁会留到到期，看板会提示「疑似中断」；确认会话已停后用 `unlock <锁名> --agent <ID>` 释放。
