# 吃棋 AI 实验室 · M1 与 M2

当前版本请用 [M6 四档训练与对战](m6/README.md)，新训练默认 160 手、判死计分。下文是 M1 与 M2 的历史基准，保留 300 手经典规则。早期文档中链接到的 `training-runs` 报告只在保有原训练目录的电脑上可用。

最新 [Terra 专项训练](m5/M5-02.md) 和 [M5-02 报告](../training-runs/M5-02/report.html) 关注残局精确解与多步保气。M5 的 [Terra 扩容与 Luna 对照](m5/README.md) 和 [离线对照报告](../training-runs/M5-01/report.html) 记录了训练、同题评测和换色对局。Luna 的上轮记录见 [M4 劣势起步与搜索深度](m4/劣势续训.md) 和 [M4 训练报告](../training-runs/Luna-M4-05/report.html)。前两轮见 [执白中盘、多步保气与反击](m4/中盘反击.md) 和 [强强对局收官与历史对手池](m4/强强收官.md)。

本地 CPU 环境与竞技程序，共用双人版的 121 个点和 1281 个动作。已在本机 Node.js 26、Python 3.13、Windows 上验证。运行基准竞技只需要支持 node:sqlite 的 Node.js。M1 的 Python 接口只使用标准库。神经网络训练、断点续训和换色测试见 [M3 操作说明](m3/README.md)。

[复杂度分析](复杂度.md) 包含两批共 1,500 局的分支统计、连跳实例、盘面估算与 300 手棋谱数下界。

## 中断、关机与继续

1. 双击项目根目录的 [AI实验室.cmd](../AI实验室.cmd)。选「新建竞技」或「环境测试」，回车接受默认值。任务名用于标识存档，已有任务不会被覆盖。
2. 启动和恢复都默认不限时。工作线程默认最多 6 个。完成目标局数后任务自动结束，不会定时开机、重启或关闭电脑。单局仍按双停或手数上限结算。
3. 在运行窗口输入 **P 后回车**，或按 Ctrl+C 一次。也可以另开菜单选「暂停任务」。等原窗口显示「已暂停」，再关闭窗口或关机。任务很快完成时会显示「已完成」。
4. 下次双击启动，选「继续任务」，按序号选择原任务。可以改线程数。命令行还可调整写盘间隔和本次时长。不可在原任务中更换规则、选手、搜索预算或随机种子。实验条件改变时请新建任务。

每局完成即提交 SQLite 事务。进行中的局默认每隔约 3 秒在决策边界存一次，主动暂停会立即请求全部线程交回各自的动作前缀。每个动作通过种子、局号和决策序号获得独立随机序列。恢复时用已存动作重建提子、禁重复历史、停着次数和当前连跳，接着计算下一次决策。正在搜索的树不会写入磁盘。

异常退出后选择原任务续跑，未提交的少量进度可能重算，包括一次尚未结束的长搜索。已提交完局有唯一局号，不能被重复结算。同一任务独占运行锁，进程退出后锁自动释放。突发断电、磁盘损坏没有实机验证。迁移任务请先暂停，复制整个 ai-runs/任务名 目录和对应代码。不要在运行时只拷贝数据库主文件。

## 直接执行

下面的命令在项目根目录运行。新任务和续跑都是前台操作，暂停命令需要另开一个终端。

~~~powershell
node ai/cli.js run env01 --mode random --games 1000 --audit-every 32
node ai/cli.js run liga01 --mode arena --pairs 25 --simulations 32
node ai/cli.js status
node ai/cli.js pause liga01
node ai/cli.js resume liga01 --workers 6 --checkpoint 3
node ai/cli.js verify liga01
node ai/cli.js report liga01
node ai/cli.js export liga01 1
~~~

| 参数 | 含义 |
| --- | --- |
| --players | 竞技选手，用英文逗号分隔，如 heuristic,mcts |
| --pairs | 每两种选手共用多少对开局。5 种选手和 25 对开局共 500 局 |
| --opening | 首对为空盘，其余配对固定相同的前若干手，默认 4。填 0 则全为空盘 |
| --seed | 整数种子，命令行默认 42 |
| --max-turns | 对局手数上限，默认 300，范围 2 到 1000 |
| --simulations | UCT 和引导式 MCTS 每次决策的模拟次数，默认 32。续跳也会重新决策 |
| --rollout | UCT 叶节点随机推演的决策数，默认 6。填 full 推演到终局，用时会明显增加 |
| --audit-every | 每隔多少次决策对照原引擎的全部合法动作。随机默认 32，竞技默认 0 即关闭。填 1 逐次检查 |
| --hours | 默认不限时。仅手动指定时对本次启动生效，按自然时间计，支持大于 0 且不超过 168 的小数小时。下次恢复不继承 |
| --workers | 1 至 32 个 Node 工作线程，独立对局并行 |
| --checkpoint | 进行中对局的写盘间隔，单位秒，范围 0.05 到 60，默认 3 |

### 五种基准策略

| 名称 | 决策依据 |
| --- | --- |
| random | 在当前合法动作中均匀抽样 |
| greedy | 优先提子、解救只剩一气的棋群，再考虑落子 |
| heuristic | 比较提子、救子、压气、局部连接、自身安全和部署，不展开搜索树 |
| uct | 随机排序后逐步增加候选，按 UCT 探索与利用。短推演用局面估值收尾，full 模式只用真实终局奖励 |
| mcts | 人工策略先验指导 PUCT 搜索，非终局叶节点根据子数、气数、空位控制估值。按根动作访问次数选棋 |

每两种选手在相同开局换色两次，随机流按局号隔离。报告的得分率按胜一分、平半分、负零分计算。固定模拟次数不保证耗时相同。暂停时部分开局可能只完成半对，建议完赛后再比较。

### 输出与复盘

输出在 ai-runs/任务名 下，可设置环境变量 CHIQI_RUNS 更换根目录。run.sqlite 是存档，owner.sqlite 用于运行锁。正常暂停或完成后生成 report.html、summary.json、games.csv。网页可离线查看与下载棋谱。长任务网页最多内嵌前 5,000 局且动作文本约 8 MB，汇总和 CSV 覆盖全部已完成对局。CSV 局号从 1 开始，round 从 0 开始，winner 的 0、1、2 对应平局、黑胜、白胜。

verify 会校验 SQLite、开局和记录，重新执行棋谱，另按坐标距离重建邻接与直跳关系，独立扫描全盘棋群并核对终局、手数、提子、胜负和分数。它生成 audit.json，并更新报告。该流程检查走法和结果。要验证选手在某个种子上的决策一致性，还需要重新运行选手。

~~~powershell
node ai/cli.js export M2-arena-500 218 --turn 208
node ai/cli.js analyze ai-runs/M2-arena-500/game-218-turn-208.json --simulations 128
~~~

导入 [第 208 手后的棋谱](../ai-runs/M2-arena-500/game-218-turn-208.json)，轮黑方。在双人版点最上方 A1 可提 95 子。analyze 返回访问数与搜索估值，估值不能直接当成胜率。

## 给后续强化学习的接口

- [environment.js](environment.js) 提供快速合法动作、14 个单点特征平面、1281 维动作掩码和终局监督标签。所有落子与移动仍调用原引擎 play。容易发生提子、自杀的落点与续跳交还引擎检查。
- [symmetry.js](symmetry.js) 生成 6 次旋转及其镜像共 12 种映射。增强样本时同步变换棋位、合法掩码、策略分布和领地目标。PASS 和 STOP 编号固定。引擎状态保留完整历史，无法从单张观测恢复禁重复约束。
- [agents.js](agents.js) 的 search 返回根动作、访问次数、先验、根视角的平均价值、模拟数与树深。每次决策按实际行棋方传递价值。连跳期间保持原视角，换方后才反号。终局目标为胜负、分差和 121 点归属，不把提子数作为额外训练奖励。
- [bridge.js](bridge.js) 是常驻本机的标准输入输出接口。Python 通过 [client.py](client.py) 管理多个独立 slot，无需浏览器。batch 按顺序执行指令，每条独立返回 ok/result 或 ok/error，非法行动不修改局面。并行竞技由工作线程执行，单个 Python 桥进程内的批量请求依序处理。

~~~python
from ai.client import Chiqi

with Chiqi() as env:
    topology = env.call("topology")
    first = env.call("reset", maxTurns=300)
    decision = env.call("decide", agent="mcts", simulations=32)
    after = env.call("step", action=decision["action"])
    checkpoint = env.call("snapshot")
    env.call("restore", slot=1, record=checkpoint)
    other_views = env.batch([dict(op="observe", slot=1, symmetry=k) for k in range(12)])
~~~

step 返回的 reward 从刚行动一方视角计算，switched 指示是否换方。targets 在终局按 player 生成标签。snapshot 返回可导入双人版的动作序列，调用方需要自行保存。Python 直接调用不会启动竞技任务的自动存档服务。

### 神经网络档位

[model-tiers.json](model-tiers.json) 记录从小到大的四档网络。M3 首次训练采用 Luna，实测 357,330 个可训练参数。五种基准策略仍使用原名。

| 档位 | 残差块 | 通道 | 实际参数量 |
| --- | ---: | ---: | ---: |
| Luna | 6 | 64 | 357,330 |
| Terra | 8 | 96 | 1,055,922 |
| Sol | 12 | 128 | 2,790,290 |
| Astra | 16 | 192 | 8,329,554 |

四档网络均已构建并检查前向输出，只有 Luna 完成了本次自我对弈训练。

M3 也默认不限时。神经网络训练的存档保存在 training-runs，基准对局和环境测试仍保存在 ai-runs。两类任务可以从同一入口分别管理。

## 验证命令

~~~powershell
npm test
npm run test:ai
npm run bench:ai
node tests/report-browser.js M1-random-1000 M2-arena-500
~~~

前两项包含有意中断隔离子进程的测试。浏览器报告测试需要本机 Edge 或 Chrome、playwright-core 和对应报告。
