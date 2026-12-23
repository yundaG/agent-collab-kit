# 验收合约

`checks/<任务ID>.json` 写这个任务交付后由脚本执行的检查。合约只由协调者写，执行 Agent 不得修改合约，也不得修改合约里列为受保护的文件。Agent 自己说「做完了」不算验收，结果只认脚本跑出来的。

跑法：`python .collab/scripts/collab.py verify <任务ID>`，或派活时加 `--verify`，让 launch 在会话正常结束后自动跑。结果写到 `results/<任务ID>/verify/latest.json`，看板里也会显示。

## 三种结果

| 结果 | 含义 |
| --- | --- |
| `verified` | 所有必需检查都通过 |
| `refuted` | 有必需检查没通过，或受保护文件被改了 |
| `unverified` | 没有合约，或必需检查被跳过（例如不是 git 仓库，没法比改动）。这既不算通过也不算失败 |

验收之后进度又更新了，看板会提醒重跑。最终是否接受仍由用户拍板，脚本结果是拍板时的证据。

子任务的合约由派活人写，派出时用 `delegate --check <文件>` 放进来，存成 `checks/<子任务ID>.json`，结束后自动跑。执行人同样不能改。

## 写法

参考 [example.T-000.json](example.T-000.json)。每条检查默认是必需的，写 `"required": false` 变成可选。路径都相对项目根目录（用了 worktree 时相对 worktree）。

| type | 字段 | 通过条件 |
| --- | --- | --- |
| `command` | `cmd`（数组，不接受 shell 字符串）、`cwd`、`expect_exit`（默认 0）、`timeout`（秒，默认 600）、`stdout_matches`（可选正则） | 退出码等于 `expect_exit`，给了正则时输出能匹配 |
| `http` | `url`、`expect_status`（默认 200）、`timeout`（默认 30）、`interval`（默认 2） | 在超时前拿到期望状态码 |
| `file` | `path`、`exists`（默认 true）、`matches`（可选正则） | 文件存在（或按要求不存在），内容能匹配 |
| `diff_policy` | `forbid`（禁改路径前缀）、`require`（必改路径前缀）、`max_files`、`include_collab`（默认 false，不把 `.collab/` 记账算作改动） | 只在 git 仓库里有效：和 launch 时记下的提交比，没碰禁改路径、改动数不超上限、必改路径下有改动；不是 git 仓库时记为跳过 |

`protect`：受保护路径前缀列表（文件或目录）。launch 时给这些文件和合约本身算哈希，verify 时对比，变了就判 `refuted`。协调者自己改了合约后重验，加 `--no-baseline` 跳过这项对比。
