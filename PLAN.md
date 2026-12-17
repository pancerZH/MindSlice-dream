# MindSlice-dream 设计 (PLAN.md)

> 设计确定于 2026-11-16，2026-11-17 修订（决策 8–11），2026-11-18 修订（决策 12），2026-11-19 修订（决策 13），2026-11-21 修订（决策 14），2026-11-22 修订（决策 15、16），2026-11-28 修订（决策 17–19），2026-12-06 修订（决策 20、21），2026-12-16 修订（决策 22）。
> 本文件只放设计；实现记录和运行结果在本地的 REPORT.md（不进 git）。

## 1. 目标

给 `~/mindslice` 加一个离线的 dream 过程：定期把记忆卡对照真实来源（git、PyPI、CI、测试）核对和修正，并整理结构，防止记忆腐化。
思路来自 Anthropic《Components of agent memory》（2026-11-06）里的 dreaming：离线核对笔记、合并重复、修链接、保持常驻层精简。文章里拿 transcript 核对笔记的例子只有一个，其余实验都对照源文档核对；本项目也只对照能直接查到的来源，不回顾对话（决策 9）。

动机：第一次手动核对（2026-11-16）就发现，状态类卡片（进度、版本号、测试数、提交 / 发布状态）常在写下一两天内就过期。

## 2. 已确认决策（用户，2026-11-16 起）

1. 会话内写入后不跑校验，靠周期性的 dream 检查防止问题积累。
2. 会话内尽量避免任何额外的 MCP 调用。某个问题要不要在会话里提示或修复，只看两点：事后（dream 或用户 bake 时）能否以较小代价修对；留在 overlay 期间是否明显影响查询。能事后修、影响又小的，一律事后修。
   这条的前提是 agy 每次 MCP 调用要 1.5–4.0 s（Codex 只要 26–40 ms）；如果 agy 解决了高延迟，可以重新评估。
3. 按第 2 条，重名别名（`duplicate_alias`）和断链交给 dream / bake 修复。
4. 写入时的断链警告已经移除（用户同日的后续决定，随 `bake --drop` 一起实现，`e03d55f`，v0.2.1）：`write()` 不再对未解析的 `[[wikilink]]` 告警，断链只由 `validate` 报告；未解析的 extends / supersedes 仍在写入时告警，因为它们会改变读取结果。
   还剩一处与第 3 条不一致：MCP 说明仍要求在会话内处理 `affected_backlinks`（见第 13 节待定事项 2）。
5. dream 完全通过操作 MindSlice 引擎实现：dream 自己不改引擎，引擎里不引入 LLM。形态是"定时任务 + 一次 LLM agent 会话"。
6. Harness 用 agy，模型 `gemini-4-neon-high`（2026-11-18 由 `gemini-4-hydrogen-high` 换成）。
7. bake 仍由用户手动批准，dream 不 bake。
8. 不追求每个修改都能回溯（2026-11-17）：这做不到。在现有基础上尽量减少损失，避免过度设计带来的过度防御。所以 dream 运行前不做还原点，改错只在 overlay 里的卡造成的损失由第 7 节的写入规则来限制。
9. 不回顾会话记录做溯源（2026-11-17）：项目事实直接对照 git、PyPI、CI、测试核对。出处只用写入时已经记下的内容，即卡里写明的证据和 `mindslice history` 里的 reason。卡里写着"用户决定了 X"、而卡和 reason 都支撑不了的，不改，列进报告的"需要用户处理"。
   依据：文章用 transcript 纠错的例子只有 Mt. Moon 一个，其余实验都对照源文档；首次手动 verify pass 查出的都是状态过期、卡间矛盾和结构问题，没有把建议记成决定的；回顾对话要依赖 Claude Code 未公开的日志格式和 30 天的保留期，按 reason 匹配有一部分写入找不到对应对话，还要把对话片段交给 agy 背后的 Gemini。
   代价：会话后段做的更正没写回卡里，dream 发现不了。这类问题如果反复出现，再考虑加回对话回顾。
10. 每次运行都要清理干净（2026-11-17）：运行结束后（包括超时），会话的临时文件和它留下的进程都清掉，记忆库以外不留下文件；运行目录只保留运行记录。
11. 审阅走邮件（2026-11-17）：夜里有暂存的改动就发邮件，用户直接回复批准、放弃或修改，由 AI 解读回复、程序执行；修改后直接生效，确认邮件给出最终文本；运行失败或越界也发邮件。收件人只放用户自己的邮箱，用 plus 地址。细节见第 10 节。
12. 只有一个正确答案的规则由程序执行，不靠 prompt（2026-11-18，沿用 news-agent 的做法）：会话拿到的 `mindslice` 是一层检查（guard），stage 模式下自动暂存每次写入，拒绝 delete、`--no-stage`、写 `invest/*`、不以 `[dream]` 开头的 reason、不带 `--if-match` 的 replace，以及读记忆和 `write` 以外的命令；读回复的会话只能读。事后检查保留作兜底，并对比运行前后各个监视仓库的状态（2026-11-19）。细节见第 7 节。
13. 记忆要能变短（2026-11-19）：dream 对过期内容不只改成新值，已经只是历史的条目（已完成、已关闭、被后面的条目取代的状态和发版记录）直接删掉；状态卡只记现在怎样和还没做完的事；不是状态卡的卡不抄当前版本、HEAD 这类易变事实，改成链接到状态卡。gate 把正文超过 `max_card_chars`（默认 5000 字符）的卡列进 `input.json`，dream 逐张拆分、精简，或在报告里写明不动的理由。不加新机制：删条目用 patch（新文本留空），拆卡用 create + `--also`。整张卡的遗忘仍由用户决定（卡几乎都已 bake，只能用 `bake --drop`），dream 只在报告里列候选；guard 仍拒绝 delete。
   依据：2026-11-19 的检查，约两成的卡正文超过 4000 字符，最长的几张都是状态卡：被反复追加成流水账，大半条目是发版记录和已关闭的事项，前后条目互相矛盾；整张过期的卡几乎没有，过期内容都在卡里的旧条目上；前 3 次运行没有拆过一张卡、删过一条，还把"最新版本"补进了主题无关的卡。
14. 审阅邮件只有编号清单和运行报告（2026-11-21）：用户觉得逐卡的 diff 太长，读着累，审阅时读的是报告。正文的改动清单由程序生成，每处改动一行编号、卡片和来源，下面是 reason；reason 由 dream 用中文写，只讲这张卡改了什么、依据什么。报告不再逐条列改动，也不给改动编号。逐卡 diff 是可选附件（`[mail] attach_diff`，默认关）；解读回复的会话照样拿到 diff 和暂存全文，按回复修改不受影响。
   依据：报告里的编号是 agy 按自己写的顺序给的，回复用的编号是程序按卡片路径给的，两者对不上（2026-11-21 那次的 12 处改动，报告和邮件里同一个编号没有一处指向同一张卡）；报告也只讲这一次运行，邮件还列以前没处理完的改动。所以编号和清单只能由程序给，不能只留报告。
15. 整卡删除建议由程序整理（2026-11-22）：dream 把整卡删除的候选写进 `drops.json`（卡、理由、可核对的依据、删前要挪走的语句和去处），不写进报告。程序检查格式，算出每张卡在哪个 slice、@overlay 里有没有副本、哪些生效的卡还链接它、哪些卡扩展它，整理成报告里的一节，随审阅邮件发出（不编号，回复邮件不处理它们）。没处理的候选存在 `state.json` 里跨运行保留，卡不在了就自动移除；用户决定保留的卡记下原因（`mindslice-dream drops --keep`），由 `input.json` 告诉 dream 不再提。删卡仍由用户决定，在 Claude 会话里执行（挪内容、改链接、删 @overlay 副本、`bake @slice --drop`）：dream 和回复邮件都不删、不 bake（用户 2026-11-21：「不要给dream加bake」）；dream 也不提前挪内容，因为用户还没决定删不删。
   依据：2026-11-22 的报告列了 6 张候选，逐张核对后发现：1 条理由与代码不符（说某个界面已被取代，其实仍是默认界面）；3 张卡里有别处没有的内容（一条库的坑、一组实测数据、一个没采纳的方案）；列出的反向链接混进了已被 @overlay 副本取代的旧卡；1 张卡在 @overlay 里还有副本，不先删掉，bake 会把它写回去；1 张最后决定保留。散文写的建议每张都要重新核对，而且只在当次报告里出现。
16. 每次运行先跑 `mindslice gc`（2026-11-22，用户同意把旧版本 slice 的清理做成引擎的维护命令，由 dream 调用）：每晚定时触发时，gate 判断之前先清理工作区：删除 `slices/` 里没挂载、而 `slice.toml` 的 alias 正由别的目录挂载着的目录（旧版本，以及 bake 中途被杀留下的输出），和被杀的写入留下的临时文件。清理结果记在 `meta.json` 的 `gc` 和报告的脚本检查里；清理失败只记下来，不挡住这次运行。这是程序做的事，不进会话：dream 会话照旧不能删卡、不能 bake。需要引擎 0.2.9 起。

17. 来源随时报得出的状态不写进记忆（2026-11-28，用户在一次全面体检后决定）：状态卡只记在做什么、还没做完的事和定下的决定。仓库的 HEAD、领先 / 落后、推没推送、测试数、最新版本号这类状态，以后的会话自己去查，不抄进任何卡。dream 遇到就删，不改成新值；某个改动落在哪个提交、哪个版本，这种不会变的事实可以留着当出处。写入那一侧由引擎的 INSTRUCTIONS 约束（同一条规则，引擎 `c20a8f6`），因为决策 13 只管 dream 怎么改，管不到会话怎么写。
   依据：2026-11-28 的体检：很多卡抄着 commit hash 和测试数；状态卡是会话写得最多的卡，每次提交都被写进新的 HEAD，dream 每晚删短，白天又长回来；有的状态卡摘要和正文写的 HEAD 互相矛盾，也都不是实际的 HEAD。
18. 关注仓库按目录扫描（2026-11-28）：`[watch] scan` 下一层的 git 仓库都关注，`repos` 另外加，`exclude` 去掉。新仓库建好当晚起就关注；第一次见到时只记下 HEAD，不触发运行。
   依据：列表靠手工维护，新项目常常漏掉，而漏掉的项目的状态卡过期最严重；之前两次报告都提过要把新项目加进列表，每次都要用户手动补。
19. 要用户处理的事跨运行保留（2026-11-28）：dream 把它们写进 `todos.json`，不写进报告；程序编号（`T1`、`T2`……，不重复使用），存在 `state.json` 里，每封审阅邮件都列出来（报告里程序整理的一节），直到用户关掉：回复邮件写"T3 已处理""T5 不管"，或 `mindslice-dream todos --close`。dream 核对后确认已解决的，写进 `resolved` 并附依据，程序关掉。用户说"不管"的传给 dream，不再提。本机的事实（服务、timer、端口、防火墙、GPU 上的任务）只写在讲本机的那张卡上，项目卡链接它；dream 用只读命令核对，要 sudo 的记成待办。
   依据：报告里"需要用户处理"那一节只在当晚出现：有一处卡间矛盾提出一次之后再没提过，几天后仍未统一；整卡删除候选在决策 15 之前也是这样。一张卡在暂停的 timer 恢复后仍写着暂停：本机的事实 dream 原来没有核对来源。
20. dream 同一次写入改的几张卡整组审（2026-12-06，用户在体检后决定）：拆分、合并本来就用一次 `--also` 提交，要么全部生效、要么都不生效；但进了 staging 之后每张卡各自编号、各自批准，引擎的事件里也没有事务 id，一张卡被挡掉，其余的照样生效，就成了半拆。现在 guard 把 stage 模式下改了两张以上卡的调用记成一组（这次调用产生的 `[dream]` 暂存事件的 change id），写进运行目录的 `groups.jsonl`；程序把各次运行的组存进 `state.json`，组里的改动都不在 staging 里了才删。审阅邮件按 change id 把编号连成组（两次调用改过同一张卡，两组就连成一组），注明"要一起批准或一起放弃"；回复里同一组的决定不一致（包括没提到其中几处），整组都不执行；执行时组里有一处被挡（暂存后卡又被改过、依赖没生效、修改没改成），整组退回待审，确认邮件写明原因。暂存后又被改过的，邮件一开头就注明只能放弃，并给出要一起放弃的编号。不改引擎。
   依据：2026-12-06 体检时，stage13-results 的拆分只生效了一半（13a、13z 两段在原卡和新卡里各一份），是用户回"全部批准"时其中一张卡被挡、随后只能放弃造成的。历史上 9 次"批准不了只能放弃"里有 2 次是拆分。
21. 删减内容由程序列出（2026-12-06，同上）：按决策 14 邮件不带 diff，回"全部批准"时看不到拆分或精简压缩掉了什么；删卡建议的"删前挪走"也只列 dream 自己挑的语句。现在程序把每处改动删掉或改写的旧行，拿去和"staging 全部批准后读者看到的卡"（每个路径上生效的卡，暂存的换成暂存版本，去掉被取代的）比对：一行里至少一半的 4 字片段出现在某一张卡里就算还在，链接和标点不算，太短的行不判断。不在的列在这处改动的编号下面（最多 5 行，另注行数）；删卡建议也一样，列出卡里别处找不到原文、"删前挪走"也没覆盖的行。改写到不足一半相同的也列出：拆分压缩掉的说明和数字就藏在这种改写里。
   依据：同一次体检里，stage12c 的拆分把"只有 3 个种子"等几条结论压缩掉了；一条删卡建议的迁移清单漏了合并验证的结果。两处都是用户事后手工补回的。
22. 精简守住信息容量，支持 overview → 细节卡无损下沉（2026-12-16，补充决策 13）：清掉纯过程流水账、过期状态和来源可现查的状态，但不为把字数压进 `max_card_chars` 而把具体信息改写成空泛摘要。别处没有的决定、教训/坑、实测数值、前提与边界条件、负结果/未采纳方案及其原因、关键实现细节都必须保全。不限于多主题卡才拆：overview / 总览 / 状态卡里让主卡臃肿的细节块，优先用一次 `--also` 无损搬到新细节卡（或合入已有专卡，不二次压缩），主卡保留脉络、结论与指向细节卡的链接；重写总览/状态卡前先核对被缩掉的细节在专卡里确有完整版本。不新增程序机制，复用现有的 `--also`、整组审阅（决策 20）和删减覆盖检查（决策 21）。

## 3. 架构总览

```
systemd timer（每天 03:00）
  └─ mindslice-dream run
       1. gate（纯脚本，无 LLM）
            读 validate / diff / .history / 关注仓库 HEAD / state.json
            无事可做 → 记一条 skipped 后退出（零 LLM 成本）
       2. 准备输入（纯脚本）
            input.json：触发原因、新写入及其 reason、validate 新问题、HEAD 变化
       3. 一次 agy 会话（gemini-4-neon-high）
            prompts/dream.md：新写入 → 新鲜度 → 结构 → 常驻层 → 报告
            只通过 `mindslice` CLI 读写记忆（经 guard，第 7 节）；用 git / PyPI / CI / 测试核对事实
       4. 事后检查（纯脚本）
            本次运行期间的 history 事件是否越界；validate 是否新增 error
            通过 → 推进 checkpoint；不通过 → checkpoint 不动，下次重来
       5. 审阅邮件（纯脚本）
            staging 里有 dream 的改动，或者运行没有成功 → 发到用户自己的邮箱

systemd timer（每 10 分钟）
  └─ mindslice-dream mail
       审阅邮件里还有待审的改动才连 IMAP；可信的回复 → 一次 agy 会话解读成决定
       → 程序 patch / apply / discard → 同一线程里回确认邮件（第 10 节）
```

读写边界：

- **写**：只经 `mindslice write`。history、冲突保护（`patch` 的旧文本匹配、`replace` 的 `--if-match`）、多卡改动的原子性（`--also`）、常驻卡暂存都由引擎负责。
- **读**：记忆经 `mindslice` CLI 读取。真相来源在引擎之外：git、PyPI JSON API（`https://pypi.org/pypi/<pkg>/json`）、GitHub Actions REST API、重跑测试。会话记录不读（决策 9）。

会话里统一用 CLI、不用 MCP，原因是：`validate`、`diff`、`status`、`history` 本来就只有 CLI；只用一个接口，也就不依赖 agy 的 MCP 配置。
另外 dream 在夜间运行，没人等结果，agy 工具调用慢可以接受。
能省的调用仍然省：要读多张卡时用一次 `mindslice read a b c`，它按顺序返回每张卡，读不到的在原位给出错误。

## 4. Gate（门控）

满足下面任一条件，才启动 agy 会话：

| 条件 | 数据来源 |
| :-- | :-- |
| 上次 checkpoint 之后有新的写入事件（不算 dream 自己的写入和 `invest/*`） | `.history/changes.jsonl`（只读） |
| validate 出现了上次运行没有的 error / warning | `mindslice --json validate` |
| 某个关注仓库的 HEAD 变了 | `git -C <repo> rev-parse HEAD`，仓库来自 `config.toml` 的 `[watch]`：扫描目录、另加的、排除的（决策 18） |
| 距上次全量新鲜度扫描已满 7 天 | `state.json` |
| 命令行传了 `--force` | — |

说明：

- 只比较新增的 validate 问题。有些警告（例如基础 slice 副本上的 `long_summary`）要等 bake 才会消失；如果"有警告就触发"，会每晚空跑。
- dream 自己写入时，reason 一律以 `[dream]` 开头，gate 靠这个前缀把它们排除，避免 dream 触发自己。邮件审阅替用户做的修改以 `[dream-review]` 开头，同样排除（第 10 节）。一次 `--also` 写入会产生多条事件，每条都带各自的 reason（规则见第 7 节）。
- 关注仓库的 HEAD 是最便宜的信号：代码变了但没人写记忆时，状态卡一样会过期。新关注的仓库第一次出现时只记下 HEAD，不算变了。
- 第一次运行（还没有 checkpoint）只把最近 `first_run_days`（默认 1）天的写入算作新写入，更早的卡由同一次的全量新鲜度扫描覆盖：积压太多时一次会话做不完，而超时的运行不推进 checkpoint，积压会越滚越大。

## 5. 输入（input.json）与出处

gate 决定运行后，脚本把本次任务写进 `input.json`：

- 触发原因，以及这次是否做全量新鲜度扫描；
- checkpoint 之后的新写入（不含 dream 自己的和 `invest/*`）：按卡的路径合并（写入后卡可能已经 bake 进某个 slice），带上每次写入的时间、op 和 reason；最后一次写入是删除的卡不列出；
- validate 新增的问题；
- HEAD 变了的关注仓库：上次和这次的 HEAD，agent 可以直接 `git log <旧>..<新>`；
- 超长卡（`oversized`）：正文（摘要 + 条目，不含 frontmatter）超过 `max_card_chars` 的卡，带字符数和条目数，从长到短。每个路径只算生效的那张（@overlay 里的副本优先于 slice 原卡），不含 `invest/*`。全量扫描的夜里列出全部，其余夜里只列本次新写入的卡，免得每晚重读同一批不必拆的长卡。gate 不因超长卡触发运行。
- 整卡删除建议（`drops`）：已经记下、等用户处理的候选（`pending`，只给路径），以及用户决定保留的卡和原因（`kept`），见决策 15。
- 要用户处理的事（`todos`）：还没关掉的（`open`，编号和内容），以及用户决定不管的和原因（`dismissed`），见决策 19。

出处只用写入时已经记下的内容：卡里写明的证据，以及 history 里的 reason，后者是写入的 agent 手里有完整对话时写下的。dream 不读会话记录（决策 9）；更早的 reason 由 agent 自己用 `mindslice history <地址>` 查。

## 6. dream 会话做什么

`prompts/dream.md` 主要讲清目的和目标，硬规则只保留与安全相关的（见第 7 节）。原因是文章发现，固定规则会削弱强模型的效果。
建议的处理顺序如下，便宜的在前：

1. **新写入**：逐张核对 `input.json` 里本次改动的卡和它们的 reason：卡里写成用户决定的，卡里或 reason 里有没有证据支持；卡里的事实和 reason 是否一致。支撑不了的不改，记成待办（决策 19）。
2. **新鲜度**：找出易变的卡（状态、"as of"、版本号、测试数、未提交 / 未发布），对照 git、PyPI、CI、测试核对。过期就改，并加一行 `Verified YYYY-MM-DD against <source>`。
   仍在回答"现在怎样"的语句改成当前值；已经只是历史的条目（纯过程流水账、已完成/关闭事项、被取代的旧状态）删掉，不改写成新值，但其中别处没有的决定、教训/坑、实测数值、前提与边界、负结果/未采纳方案及其原因、关键实现细节须先无损搬到对应主题卡或新建细节卡（决策 13、22）。状态卡和总览卡只保留脉络、结论、在做什么、未完成事项和决定，链接到细节卡；缩减前先确认细节在专卡已有完整版本。不是状态卡的卡里与主题无关的易变事实，删掉或换成指向状态卡的链接。来源随时报得出的状态（HEAD、领先 / 落后、推没推送、测试数、最新版本号）哪张卡都不留，删掉而不是更新（决策 17）。本机的事实挪到讲本机的那张卡上，用只读命令核对（决策 19）。
   优先处理本次新写入的卡，以及与 HEAD 变化仓库相关的卡；全量扫描到期时，覆盖全部易变卡。
   只有卡里写的测试数或测试结果正是要核对的内容时，才在那一个仓库里重跑测试，而且只用仓库现有的环境（要装依赖或新建 `.venv` 的就不跑，在报告里写明没核对）。
3. **结构**：修复 validate 报出的问题（断链、重名别名等）；rebase 尚未 rebase 的扩展卡；合并重复卡；处理卡与卡之间的矛盾；拆分涵盖多个主题的卡，或将 overview / 总览 / 状态卡中的细节无损下沉至细节子卡。
   `oversized` 里的卡逐张处理，守住信息容量、不为凑字数压缩细节（决策 22）：流水账按第 2 步删历史条目，多主题卡或堆满细节的总览/状态卡无损拆出新卡（原卡留链接 + 按需改反向链接），重复的合并（保留各自独有细节）；单主题、每条都有用且不必再拆的不动。
   一次调整涉及多张卡时（合并、拆分、rebase，连同随之要改的反向链接），用一次 `mindslice write ... --also <file.json>` 提交：要么全部生效，要么都不生效。会话即使被超时终止，也不会留下改了一半的状态（引擎下次打开工作区时会撤销未完成的批次）。
4. **常驻层**：常驻卡过长、或已经没必要每次加载的，提出精简或降级。引擎会自动暂存这类改动，等用户批准。
5. **报告**：写 `report.md`，内容包括：
   - 查了哪些卡、发现几张过期；
   - 做了哪些修改（地址 + 一句话理由）：只在 direct 模式下写；stage 模式下由审阅邮件按编号列出每处暂存改动和它的 reason，报告不逐条列，也不给改动编号（决策 14）；
   - `oversized` 里每张卡怎么处理的，没动的写明理由；
   - 因冲突跳过、留到下次的改动；
   - 要用户处理的事不写进报告，写进 `todos.json`（决策 19）：新发现的，以及以前记下、这次确认已经解决的（附依据）。程序把还没关掉的整理成报告里的一节；
   - 可以整张删掉的卡不写进报告，写进 `drops.json`：没有任何卡引用的转发桩，以及已经没用的卡（任务做完了、只剩历史，或内容都已挪走），每张写明理由、可核对的依据和删前要挪走的语句（决策 15）。程序把它们和以前没处理的候选整理成报告里的一节；它们是用户执行 `mindslice bake @slice --drop <path>` 的候选，dream 自己不删、不 bake，也不提前挪内容；
   - 记忆规模：卡片数、常驻层字符数。

## 7. 写入策略与安全边界

程序强制的规则（决策 12）：会话拿到的 `mindslice`（prompt 里的 `ms`）是运行目录里的 `bin/mindslice`，同时放在会话 PATH 的最前面。它就是 `guard.py`，用引擎自己的参数解析器读参数，这样缩写、选项顺序都和 CLI 的读法一致：

- 只放行读记忆的命令（read、search、manifest、validate、diff、history、status、explain）和 `write`；bake、apply、discard、review、mount、rollback 等一律拒绝。
- `write`：拒绝 `--op delete`、`--no-stage`、写 `invest/*`（`exclude_prefixes`）、reason 不以 `[dream]` 开头、`replace` 不带 `--if-match`；`--also` 文件里的每一项同样检查（没写 reason 的沿用这次调用的，replace 成员要有 `if_match`），`--also -` 不收。stage 模式下没带 `--stage` 的自动补上。
- 被拒绝的调用不执行，返回码 2，stderr 说明原因；通过的原样交给配置的 CLI。
- stage 模式下改了两张以上卡的调用，guard 等它跑完，把它产生的 `[dream]` 暂存事件的 change id 记进运行目录的 `groups.jsonl`：审阅时这几处一起批准或一起放弃（决策 20）。
- 读回复的会话（第 10 节）也拿到 guard，但只能读。
- guard 防的是 agent 漏写参数，不防故意绕过：用 PATH 上别的 `mindslice`、`uv run mindslice`、`python -m mindslice` 或直接改文件都绕得过去，这些由事后检查兜底。

prompt 中的规则：

- 只用 `mindslice write` 写入。每次写入都带 `--reason "[dream] <改了什么，依据什么>"`（前缀由 guard 检查，内容由 agent 判断），用中文写一两句，只讲这张卡：审阅邮件拿它当这处改动的说明（决策 14）；长正文用 `--content-file`。
- 改卡里的一部分（状态行、版本号、链接、个别语句）用 `--op patch --edit <旧文本> <新文本>`：只替换引用的文本，其余内容原样保留，不会因为漏写而丢语句。旧文本对不上（卡已被别的会话改过）就跳过，留到下次。
- 用 patch 改写一整行时，只改过期的部分，旧行里仍然成立的细节原样留在新行里：引用的旧文本会整段换掉，漏写的内容就丢了。
- 只有整卡重写才用 `replace`，并且一定带 `--if-match`，冲突就跳过，留到下次。
- 涉及多张卡的改动用一次 `--also` 提交（见第 6 节第 3 步）。每个成员写自己的 reason，说明这张卡改了什么，不写就沿用这次调用的 `--reason`；成员自带 reason 时也必须以 `[dream]` 开头，否则 gate 和事后检查会把它当成其他会话的写入。
- 被 guard 拒绝时按提示改正，不换别的命令或直接改文件绕过去。`invest/*` 归 news-agent 自己的审阅流程。
- 证据不明确就不改，记成待办（决策 19）。
- 卡里或 reason 里没有证据支持的，不把建议升级成决定。
- 记忆库以外只读，也不在仓库或其他目录里留下文件（决策 10）；临时文件只放在会话的工作目录里。

写入模式（`config.toml` 的 `[dream] mode`，选哪个见第 13 节待定事项）：

- `direct`：直接写入 @overlay。overlay 本来就是基础 slice 的暂存区，用户 bake 时的审阅就是人工把关点。
- `stage`：guard 给所有写入加上 `--stage`，由用户用审阅邮件、`mindslice diff` 或 `/mindslice:review` 审阅。

两种模式都不做运行前的还原点（决策 8）。已 bake 的卡改的是 overlay 里的副本，原文仍在 slice 里；只在 overlay 里的卡在 `direct` 模式下被改错，旧文本就找不回了。这部分损失靠上面的规则限制：patch 只动引用的文本，replace 必须带 `--if-match`，不 delete。`stage` 模式下，overlay 在用户 apply 之前保持原样。

事后检查由脚本完成，是 guard 之外的兜底，检查对象是本次运行期间的 history 事件、运行前后的 validate 结果，以及运行前后各个监视仓库的状态：

| 发现 | 处理 |
| :-- | :-- |
| dream 的 delete、`invest/*` 写入、直接生效（未暂存）的常驻卡改动、`stage` 模式下未暂存的写入；任何 bake / apply / discard / mount（`retired`）事件 | 记为 guardrail 问题；checkpoint 不推进 |
| validate 新增 error | 同上 |
| 监视仓库的 HEAD、分支行（ahead / behind）或未提交的改动（`git diff HEAD`、`status --porcelain`）在运行前后不同：会话提交、推送或在仓库里留下了文件 | 同上（分不清是谁改的：运行期间自己在仓库里改了东西，忽略即可） |
| 有 reason 不以 `[dream]` 开头的写入 | 说明有其他会话同时在写，只记为并发警告；这些事件留给下次处理 |

history 事件的 op 有 create / replace / patch / append / delete 五种；脚本只按 delete 和地址判断越界，不假设 op 的集合固定。

会话超时、agy 非零退出或没有报告时，checkpoint 同样不推进。

checkpoint 记的是运行开始时的 history 位置，所以运行期间其他会话的写入会在下次运行时处理。

## 8. 运行产物与状态

```
runs/<YYYYMMDD-HHMMSS>/
  input.json        gate 结果与本次任务
  prompt.md         渲染后的 prompt
  stdout.log  stderr.log
  report.md         dream 写的报告，后面附整卡删除建议和脚本的检查结果
  drops.json        dream 的整卡删除建议（有才有，决策 15）
  todos.json        dream 写的待办：新的和已解决的（有才有，决策 19）
  groups.jsonl      guard 记下的、一次改了几张卡的暂存调用：卡片和 change id（有才有，决策 20）
  meta.json         状态、耗时、触发原因、checkpoint、问题列表、gc 结果、resume 命令
runs/<YYYYMMDD-HHMMSS>-review/   处理一封审阅回复的记录，文件名同上（第 10 节）
runs/latest.md      指向最近一次的 report.md
runs/.lock          夜间运行和取回复共用的文件锁
state.json          checkpoint（最后一个 history event_id）、上次 validate 问题集合、
                    关注仓库的 HEAD、上次全量扫描日期、最近一次运行的结果、
                    当前审阅邮件（Message-ID、每个编号的卡片和暂存 sha256、编号组成的组、列出的待办）、被取代的和处理过的邮件、
                    没处理的整卡删除建议和用户决定保留的卡、还没关掉的待办和最近关掉的 50 件、
                    还有改动在 staging 里的写入组（每组的 change id，决策 20）
```

会话在 `runs/<id>/work/` 里工作。运行结束后（包括超时和运行器自己中断），运行目录里除上面这些运行记录以外的东西全部删除，`work/` 也一起删掉；运行器若在清理前就被杀掉，下一次运行开始时会先清理旧运行目录里的残留（决策 10）。

`runs/`、`state.json` 和本地的 `config.toml` 不进 git；仓库里放的是 `config.example.toml`。

## 9. 调度与 harness

`systemd/` 下放四个 user unit，安装时复制到 `~/.config/systemd/user/`，并把 service 里的 `@REPO@` 换成仓库所在的绝对路径（命令见 README）：

- `mindslice-dream.timer`：`OnCalendar=*-*-* 03:00:00`，`Persistent=true`。03:00 是为了避开 news-agent 的 07:30 和 18:00。
- `mindslice-dream.service`：`Type=oneshot`，`ExecStart=%h/.local/bin/uv run mindslice-dream run`，`TimeoutStartSec=90min`，`Nice=10`。
- `mindslice-dream-mail.timer`：`OnCalendar=*:0/10`，每 10 分钟取一次审阅回复。
- `mindslice-dream-mail.service`：`Type=oneshot`，`ExecStart=%h/.local/bin/uv run mindslice-dream mail`，`TimeoutStartSec=30min`，`Nice=10`。

agy 命令沿用 news-agent 的配置：

```
agy --print=<prompt> --model gemini-4-neon-high --output-format json \
    --dangerously-skip-permissions --disable-slash-commands
```

会话超时设为 60 分钟：agy 工具调用慢，夜间可以接受。

会话环境：

- 设 `MINDSLICE_PLUGIN_ISOLATE=1`。agy 自带的 MindSlice 插件会给每个会话注入记忆、提供 MCP 工具，用的是插件自带的引擎版本和它自己配置的工作区；隔离后它不注入、不提供工具，会话只能经 prompt 给出的 `ms`（guard 的绝对路径）读写记忆。这是插件 README 给 `agy -p` 嵌套会话的做法。
- 把运行目录的 `bin/`（里面只有 guard）放在 PATH 最前面，会话自己敲的 `mindslice` 也先到 guard。guard 的 shebang 是运行器自己的 Python（项目 venv，有本包和引擎）；它随运行目录的其他文件一起删掉。
- 把 `MINDSLICE_WORKSPACE` 设为配置的工作区，漏写 `-w` 的命令也不会落到别的工作区。
- 设 `MINDSLICE_DREAM_RUN=<运行目录>` 作为这次会话所有进程的标记，再设 `PYTHONDONTWRITEBYTECODE=1`，跑测试时不在仓库里留下字节码缓存。

会话结束后（包括超时），运行器在 `/proc` 里找出环境中带这个标记的进程，先 SIGTERM，宽限期过后再 SIGKILL。按标记而不是按进程组找，是因为 agy 执行命令时可能另开进程组或会话。由 systemd 启动时，service 结束时 systemd 还会清理它 cgroup 里的进程。

## 10. 邮件审阅

stage 模式下，dream 的改动要等用户审阅。为了不用每天开电脑，审阅走邮件：用户直接回复邮件来批准、放弃或修改，AI 解读回复，程序执行（决策 11）。

### 流程

1. **发送**：夜间运行结束后（仍持有文件锁），如果 staging 里有 dream 暂存且仍待审的改动，或者有还没关掉的待办，或者这次运行的状态不是 ok（失败、超时、越界），就发一封邮件；都没有就不发。运行是 ok、这次没有新的待办、待审的改动又和上一封审阅邮件列的完全一样（卡片和暂存版本的 sha256 都相同）时，也不重发。`mindslice-dream mail --send` 可以随时手动发一封。
   - 只列 reason 都以 `[dream]` 或 `[dream-review]` 开头的暂存卡。别的流程暂存的（例如 news-agent 的 `invest/*`、会话对常驻卡的改动）不列也不碰，邮件里注明有几处。
   - 正文里每处改动只占一项：编号、卡片、来源（改 @overlay 现行版本 / 从某个只读 slice 复制并修改 / 新卡）和 reason（去掉 `[dream]` 前缀），用户按这里的编号回复。编号由程序按卡片路径给，覆盖 staging 里 dream 的全部待审改动，包括以前的运行没处理完的；运行报告不给改动编号，也不逐条列改动（决策 14）。
   - diff 默认不发。`[mail] attach_diff = true` 时作为附件 `dream-<运行 id>-diff.txt` 发出，每处改动一段：编号、卡片、来源、reason 和 diff。diff 对照现行版本：已在 @overlay 的卡对照 overlay 里的文件，从只读 slice 复制出来的卡对照 slice 里的原卡。标题、别名、标签、extends、supersedes、load 有变化的单独列出。引擎复制卡时自动加的 supersedes 指针和链接上的 slice 前缀不算改动，只补了前缀的行注明行数。
   - 某张新卡被其他改动的 extends / supersedes 引用时，注明"#n 依赖 #m，要一起批准"。
   - dream 同一次写入改的几处，注明"#a、#b 是同一次写入，要一起批准或一起放弃"（决策 20）；暂存之后卡又被改过的，注明批准不了、只能放弃，并给出要一起放弃的编号。
   - 每处改动下面列出它删掉或大改、别的卡里找不到原文的旧行（决策 21）。
   - 最后附这次运行的完整报告，包括程序整理的待办（`T` 编号，决策 19）、删卡建议和脚本检查。正文是纯文本，另附一份渲染成 HTML 的版本（`markdown-it-py`，排版与表格、列表、代码样式清晰可读；确认邮件同样附 HTML 版本）。
   - 主题里带运行 id（例如 `[MindSlice dream 20261118-030012] 12 处改动待审`）。Message-ID 由程序生成，和每个编号对应的卡片、暂存版本的 sha256 一起记进 `state.json`。有改动的邮件取代上一封审阅邮件，旧的 Message-ID 记为已取代；只报告运行失败、没有改动的邮件，不影响当前的审阅邮件。
2. **回复**：用户直接回复，用自然语言写决定，例如"全部批准""批准 1–5，放弃 6""3：把 X 改成 Y 再批准""T3 已处理，T5 不管"。没提到的保持待审；"全部批准"不关掉待办。
3. **取回复**：每 10 分钟运行一次的 timer（`mindslice-dream mail`）。
   - 当前审阅邮件里已经没有按发信时的版本暂存着的改动（都处理完了，或者在别处处理了），列出的待办也都关掉了，就直接退出，不连 IMAP。待办可能开很多天，这期间每 10 分钟都会连一次。
   - 碰上 dream 正在运行（文件锁被占），跳过这一轮；dream 开始时如果正在处理回复，等它处理完。
   - 用 IMAP 登录发件账号，在"所有邮件"里（按 IMAP 的 `\All` 属性找；文件夹名随界面语言变化，这个账号是中文名）用 Gmail 的 `X-GM-RAW` 搜 `in:sent subject:(MindSlice dream) newer_than:<天数>d`，再在本地核对邮件头。标准 IMAP 的 `HEADER` 搜索在大邮箱上会超时，不用。
   - 只认同时满足这几条的回复：带 `\Sent` 标签（只有登录了这个账号的人才能发出）；发件人和收件人（To / Cc）都是配置的收件地址所在的邮箱，比较时去掉 plus 后缀，所以转发给别人的不算；`In-Reply-To` 或 `References` 含审阅邮件的 Message-ID；Message-ID 不是程序自己生成的，否则确认邮件会被当成回复。
   - 原设计里的另一条路，即 `Authentication-Results` 里 `dkim=pass` 且 `dmarc=pass`，不实现：用户的回复都从这个账号自己发出，这类邮件本来就没有认证结果头；而认可这个头，还得防范发件人自己伪造的头。
   - 处理过的回复记下 Message-ID，不会处理两次：先记下，再发确认邮件。回复的是已被取代的旧邮件时，在那个线程里回一封简短的说明，请用户回复最新那封，决定不执行。
4. **解读**：起一个 agy 会话，隔离方式和 dream 会话一样，提示词是 `prompts/review.md`。输入文件里是用户回复的正文（去掉引用的原邮件、上面那行"... 写道："和签名，邮箱地址换成 `<邮箱>`），以及这封邮件里每个编号的卡片、状态、diff 和暂存文本（邮件里不附 diff 时也给）。
   - 会话只在最终回答里给出一个 JSON：每个编号是批准、放弃、待审，或者修改（对暂存文本的替换：旧文本 → 新文本）；每个提到的 `T` 编号是已处理或不管；每条附上用户回复里对应的原话。看不懂的编号算待审，并写明原因。
   - 会话不读写记忆。会话期间 history 里只要出现事件，或者会话失败、回答里没有决定，这一轮就什么都不执行，确认邮件请用户再回复一次。
5. **执行**：由程序按决定执行，而且只对这封邮件里列出、暂存版本的 sha256 和发信时一致的改动生效；之后又变过的跳过，并提醒用户看最新邮件。
   - 修改：先 `mindslice write <id> --op patch --edit <旧> <新> --stage --reason "[dream-review] 用户回复审阅邮件：<原话>"`，这一项从此对应新的暂存版本，再和批准的一起 apply。修改后直接生效，不再等第二次确认。
   - 批准的和改好的用一次 `mindslice apply <id> ...` 一起生效。某张卡的 extends / supersedes 指向还没生效的卡时，引擎整个拒绝这次 apply；程序把这些卡留在待审（写明依赖哪一项），其余的再 apply 一次。放弃用 `mindslice discard <id> ...`。都写明 id。
   - 同一组的改动（决策 20）要么都批准（修改算批准），要么都放弃；决定不一致或有没提到的，整组不执行。组里有一处被引擎挡掉或修改没改成，同组的也留在待审，写明是被哪一处连带的；已经改好的修改留在暂存版本里。
   - 修改失败（旧文本对不上，或者以 `-` 开头又不含空格、命令行传不进去）的那一条保持待审，原因写进确认邮件。
6. **确认**：在同一个邮件线程里回一封确认：哪些已生效、哪些放弃、哪些保持待审（附原因）、哪些没执行，修改过的给出最终文本，关掉了哪些待办（用户的原话记作关掉的原因）。还有待审的，用户可以接着回复这封确认邮件（它的 References 里有审阅邮件的 Message-ID）；全部处理完，这封邮件就关闭。
   每处理一封回复，留下一个 `runs/<时间>-review/`，文件名和 dream 的运行目录一样：`input.json` 是回复和改动，`report.md` 是确认邮件的正文，`meta.json` 是决定和执行结果。

### 配置与边界

- 发信和登录复用 news-agent 的 `~/.config/news-agent/smtp.toml`（Gmail 应用专用密码，SMTP 465），只用其中的 host、port、username、password。IMAP 用同一账号登录 `imap.gmail.com:993`，以只读方式打开文件夹，只用 `BODY.PEEK` 取邮件，不改已读标记。
- 收件人是本机 `config.toml` 里单独的 `[mail] to`，只放用户自己的邮箱：用发件账号的 plus 地址 `<账号>+dream@gmail.com`（用户选定，2026-11-17），便于在 Gmail 里筛选。不用 `smtp.toml` 的 `to`，那是 news-agent 日报的收件人列表，有多个人。这个地址不进 git，因为 `config.toml` 是本机文件。`to` 为空就不发邮件。
- 发件账号发给自己（或自己的 plus 地址）的邮件会进收件箱，同时带"已发"标签。这类邮件不经过收信服务器，没有 DKIM 结果，所以可信判断靠 `\Sent` 标签（第 3 步）。用户回复时，发件人是账号本身，不是 plus 地址，所以比较时去掉 plus 后缀。
- Message-ID 的域名显式指定为 `mindslice-dream`：`email.utils.make_msgid()` 的默认值是本机主机名，会把这台机器的信息写进邮件头。Date 头用 GMT。
- 邮件里有记忆卡的 diff，会经过 Gmail，这和 news-agent 日报一样。用户回复的正文和暂存文本会交给 agy 背后的模型，这和 dream 会话读记忆一样。
- dream 会话本身仍然不 apply、不 discard（第 7 节）。apply 只在用户回复邮件之后发生，而且由程序执行。

## 11. 目录结构

```
MindSlice-dream/
  PLAN.md  README.md  pyproject.toml  config.example.toml（本地复制成 config.toml）
  prompts/dream.md  prompts/review.md（解读审阅回复）
  src/mindslice_dream/
    cli.py          run [--force] [--dry-run] | mail [--send] | drops [--keep CARD --why TEXT]
                    | todos [--close ID --why TEXT [--dismiss]]
    gate.py         触发判断与 input.json，读写 state.json
    runner.py       一次 dream：渲染 prompt、启动会话、事后检查、写 meta.json / report.md、发审阅邮件
    session.py      会话的环境、运行目录、结束后的清理，文件锁
    guard.py        会话拿到的 mindslice：放行什么、拒绝什么（第 7 节）
    review.py       审阅邮件的内容、解读回复、执行决定、确认邮件（第 10 节）
    coverage.py     删掉或大改、别的卡里找不到原文的旧行（决策 21）
    mail.py         SMTP / IMAP、Gmail 搜索、哪些回复算数（第 10 节）
    drops.py        整卡删除建议：检查格式、跨运行保留、算出删卡会碰到哪些卡（决策 15）
    todos.py        要用户处理的事：检查格式、编号、跨运行保留、关掉（决策 19）
  systemd/mindslice-dream.service  mindslice-dream.timer
          mindslice-dream-mail.service  mindslice-dream-mail.timer（每 10 分钟取回复）
  tests/
```

- Python 3.12+，依赖只有 `mindslice>=0.2.9` 和渲染邮件 HTML 用的 `markdown-it-py>=3.0`（与 news-agent 一致）。
- 通过子进程调用 `mindslice` CLI，不 import 引擎内部代码。唯一的例外是 guard 用引擎 CLI 的参数解析器（`build_parser`），这样它和 CLI 对参数的读法完全一致；导入失败时会话的每次调用都失败，不会放行。
- 代码保持短小，需要判断的放在 prompt 里；只有一个正确答案的规则放在程序里（决策 12）。
- `--dry-run` 只跑 gate 和输入准备，打印 `input.json`，不启动 agy。

## 12. 验证方案

### 自动化测试（`uv run pytest`）

全部使用 fake harness，不调用真实 LLM（参照 news-agent 的 `tests/fake_harness.py`）。测试在 `mindslice init` 建出的临时工作区上运行，不碰 `~/mindslice`。

- gate：空闲时跳过；四种触发条件各自生效；旧的 validate 警告不会重复触发；`[dream]` 写入和 `invest/*` 写入既不触发，也不进 `input.json`；同一张卡的多次写入在 `input.json` 里合成一条；超长卡在全量扫描时全部列出、其余时候只列新写入的，同一路径的 slice 原卡和 overlay 副本只算一次，不含 `invest/*`。
- guard：读命令原样放行；stage 模式下补 `--stage`，direct 模式不补；拒绝 apply / bake、`--no-stage`（含缩写）、delete（含 `--also` 成员）、`invest/*`、非 `[dream]` reason、`--also -`、不带 `--if-match` 的 replace（含 `--also` 成员）；读回复的会话不能写。fake harness 不加 `--stage`，写入照样暂存；它那次 `--also` 调用改了两张卡，记成一组，存进 `state.json`，组里的改动都 apply 之后删掉。
- 事后检查（fake harness 绕过 guard 调 PATH 上的下一个 CLI）：能发现 delete、`invest/*` 写入、bake、未暂存的常驻卡改动，以及会话在监视仓库里留下的文件和提交；发现问题时 checkpoint 不推进；`patch` 事件和一次 `--also` 产生的多条事件按普通写入处理。
- 清理：运行目录只剩运行记录；会话留下的进程（包括另开会话的后台进程）在运行结束后被结束；超时时会话本身也被结束；上次中断留下的残留在下次运行开始时清掉。
- 邮件审阅：用假的 Gmail（SMTP 投进一个邮箱，IMAP 照 Gmail 的格式返回，搜索不过滤）和假的解读会话测试。发信：有改动才发，列出编号、卡片和 reason，不带 diff，`attach_diff` 打开时 diff 在附件里；记下 Message-ID 和 sha256；运行失败也发；同样的改动不重发；从只读 slice 复制的卡，diff 不含引擎自动加的内容。回复：没有 `\Sent` 标签、发件人不对、不在线程里、转发给别人的都不处理；程序自己的邮件不算回复；同一封回复不处理两次；回复旧邮件只回说明。执行：修改先 patch 再 apply，最终文本进确认邮件；暂存版本变过的不执行；解读会话写了记忆或失败时什么都不执行；依赖的新卡没一起批准时留在待审；同一组只批准一部分时整组留在待审，组里一处被挡时整组退回，下一封邮件一开头注明只能整组放弃；拆分压缩掉、别处找不到原文的行列在编号下面。另外：没有待审时不连 IMAP，dream 运行时跳过。
- 删卡建议：格式不对的、缺依据的、`invest/*` 的、没有这张卡的、用户决定保留的都不收录，并在报告里列出；收录的写进 `state.json`，报告里列出所在 slice、@overlay 副本、扩展它的卡和还链接它的卡（不算已被 @overlay 副本取代的 slice 原卡）；列出卡里别处找不到原文、"删前挪走"也没列的行；以后的 `drops` 仍列出，卡被 `bake --drop` 后自动移除；`--keep` 之后进 `input.json` 的 `kept`，dream 再提也不收录；同一张卡再提时以新的为准。
- 待办：新的编号并存进 `state.json`，报告里列出，下一晚进 `input.json` 的 `open`；dream 确认解决的关掉，不是待处理的编号不收录；`todos --close` 关掉，`--dismiss` 的进 `dismissed`；只有新待办、没有暂存改动时也发邮件，没有新待办就不重发；回复里的 `T` 编号关掉对应的待办，不是这封邮件列的不处理；还有待办开着时取回复照常连 IMAP，都关掉后不连。关注仓库：扫描目录下一层的 git 仓库，加上另加的，去掉排除的；新仓库第一次出现时不触发。
- 手动端到端（邮件）：在副本上暂存几处改动，`mail --send` 发一封真邮件，从账号回复，`mail` 取回复，看确认邮件和副本记忆库的变化。

### 手动端到端

1. 用 `mindslice backup` 备份 `~/mindslice`，再 `mindslice restore` 到临时目录。
2. 用一份指向副本的配置运行 `mindslice-dream --config <副本配置> run --force`（agy + gemini-4-neon-high；完整命令见 README）。
3. 查看 `report.md` 和 `mindslice -w <副本> diff --scope overlay`，确认每处修改都有证据、没有越界；再确认真实工作区的 history 里没有出现 `[dream]` 写入（隔离开关生效）。
4. 确认没问题后再安装 timer，对真实工作区运行。

## 13. 待定事项

1. 写入模式：先用 `stage` 跑几次校准再切到 `direct`，还是一开始就用 `direct`。（建议：前 3 次用 `stage`；`config.toml` 默认是 `stage`）
2. `affected_backlinks` 怎么归类（建议，未定）：只是 rebase 扩展卡的，可以推迟；反向链接的卡还把旧值写成当前值的，会影响回答，可能仍应在会话内处理。
   新的选项：会话在写入前已经 `read` 过那张卡时，反向链接是已知的，修复可以用 `also` 和这次写入放进同一次调用，不再多花 MCP 调用。
3. 自适应频率：如果连续一周几乎查不出过期，是否拉长间隔。v1 先固定每晚运行，由 gate 跳过空闲的晚上。

## 14. 不在范围内

- dream 不修改 MindSlice 引擎（见决策 5）。
- 不做多 agent 并行：工作区在一两百张卡以内时，一个会话够用。超出时再按 slice 拆分，每个 slice 由一个会话负责。
- 不 bake，不处理 news-agent 的 `invest/*`。
- 不读会话记录（决策 9）。
