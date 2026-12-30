# 吃棋 M3 · 用 Luna 自我对弈

后续任务 **Luna-M4-01** 见 [收官训练与模型选拔](../m4/README.md)。本页记录 M3 原始流程。

打开 [AI训练.cmd](../../AI训练.cmd)，也可以在 [AI实验室.cmd](../../AI实验室.cmd) 选 7。首轮任务为 **Luna-M3-01**。训练和双人版共用 121 点六气规则，不使用外部 AI 服务。

## 日常操作

| 想做的事 | 操作 |
| --- | --- |
| 看当前进度 | 打开训练菜单，选 5 查看最近一次保存的状态 |
| 暂停、关机 | 原训练窗口按 P 或 Ctrl+C 一次，也可以另开菜单选 3。等显示「已暂停」后关机 |
| 继续上次任务 | 选 1，选原任务序号。意外中断的任务同样操作 |
| 训练到目标后继续 | 选 8，选择已完成的任务和要增加的局数。保留该模型、经验和优化器 |
| 从头开始新任务 | 选 2，指定档位和新任务名。默认 Luna，1,056 局 |
| 导出一局复盘 | 选 4，输入从 1 开始的局号，在 [吃棋.html](../../吃棋.html) 导入 |
| 看曲线和批次统计 | 选 6 生成离线报告。报告是生成时的快照 |
| 冻结权重换色测棋力 | 选 7。默认 all 包含全部五种基准对手，每种 10 对开局 |

训练默认不限时，不设每日上限，不会自动关机或开机。一个目标批次中的对局全部结束、通过独立核验后，才会一起计入「已入库」。期间的进度看「当前批次」决策数。**即使暂时显示 0 局入库，进行中的棋局也有断点。**

直接关闭窗口或进程意外结束时，可从上次成功提交的检查点继续。默认约每 5 秒在一轮并行决策或一次梯度更新结束后保存。长搜索、批量提交和写盘期间可能超过这个间隔。未提交的计算会重做。需要最少重算时，请走正常暂停流程。没有进行真实断电或磁盘故障试验。

## 首轮输出

- [训练报告](../../training-runs/Luna-M3-01/report.html) 包含各批误差、走法比例、基准换色赛和可以下载的棋谱。测试结果请按相同开局、对手和搜索次数比较。
- [首轮验收记录](验收记录.md) 给出固定步数的测试结果、指标解释和断点恢复验证方法。
- [模型权重](../../training-runs/Luna-M3-01/Luna.pt) 包含档位、已更新步数与推理参数。每批更新结束、主动暂停时刷新。换色测试会保留测试时的权重副本。
- [任务数据库](../../training-runs/Luna-M3-01/run.sqlite) 保存完整续训状态。备份时先暂停或等任务结束，再复制整个任务目录及匹配的源码。单独的 pt 文件只能恢复网络参数。
- [summary.json](../../training-runs/Luna-M3-01/summary.json) 是可供程序读取的统计，[audit.json](../../training-runs/Luna-M3-01/audit.json) 是最近一次完整复核结果。换色测试文件名依次写明训练步数、选手、每次模拟数和开局对数。

## 命令行

以下为 PowerShell 示例，均在项目根目录运行。第一条新建独立任务。已创建的任务直接用 resume。对正在进行的任务，可在另一窗口用 pause。

~~~powershell
.\AI训练.cmd run Luna-next --tier Luna --games 1056 --actors 96 --workers 6 --device cuda
.\AI训练.cmd status
.\AI训练.cmd pause Luna-next
.\AI训练.cmd resume Luna-next --checkpoint 5
.\AI训练.cmd resume Luna-next --add-games 96
.\AI训练.cmd arena Luna-next --opponent all --pairs 20 --simulations 16 --workers 10
.\AI训练.cmd arena Luna-next --opponent random --pairs 20 --initial
.\AI训练.cmd analyze Luna-M3-01 ai-runs\M2-arena-500\game-218-turn-208.json --step 4256 --simulations 16
.\AI训练.cmd analyze Luna-M3-01 training-runs\Luna-M3-01\pass-22-before.json --step 4256 --win-pass
.\AI训练.cmd report Luna-next
.\AI训练.cmd verify Luna-next
.\AI训练.cmd export Luna-next 1
~~~

| 参数 | 默认值 | 含义 |
| --- | ---: | --- |
| --tier | Luna | Luna / Terra / Sol / Astra，规格见 [model-tiers.json](../model-tiers.json) |
| --actors | 96 | 一批并行的自我对弈数。每批使用同一份权重 |
| --simulations | 16 | 每个决策的 PUCT 模拟次数，首次评估根节点另计 |
| --max-turns | 300 | 单局手数上限，2 到 1,000。每次跳跃单独决策，整段算一手 |
| --batch | 128 | 一次梯度更新抽取的决策数 |
| --window | 192 | 可抽样的最近对局数。已完成的历史棋谱仍保留在磁盘上 |
| --reuse | 1.5 | 每批更新次数约为当批决策数乘该值再除以 batch |
| --lr | 0.0005 | AdamW 初始学习率，每 2,000 次有效更新乘 0.75 |
| --seed | 20261229 | 控制初始化、抽样、根节点噪声和对弈采样 |
| --workers | 6 | 本机规则进程数，1 到 16。一次测试全部对手至少需要 5 个进程 |
| --checkpoint | 5 | 自动保存的目标秒数，0.1 到 600 |
| --device | auto | CUDA 可用时优先使用，或明确选 cuda / cpu |

已启动的训练只能调整规则进程数、设备和保存频率。换设备或改变批量运算顺序后，浮点舍入可能导致后续结果有差异。改变网络、规则、训练参数或策略请用新任务。命令行可设置 CHIQI_TRAINING 更换存档根目录。大模型需要另测显存，必要时在新任务下调 actors 和 batch。

arena 和 analyze 默认冻结最近一次已保存的网络。可用 --initial 回到初始随机权重，或用 --step 选择已经单独保存过的步数。analyze 接受一个或多个非终局棋谱，返回下一次决策、单步提子、网络先验前五和行棋方的原始价值估计。估计值在 -1 到 1 之间，不能直接视作胜率。处于连跳时只分析一个跳跃决策。换色赛和单局分析可以重新执行，只有训练任务提供持久化的中断恢复。

分析时可选 --win-pass，由规则引擎检查跟停能否直接获胜。只有确认立即获胜时才跳过网络搜索，平局和败局仍然正常搜索。verify 复核换色赛中的此类机会，之后运行 report 更新报告的「错失即胜」列。原始得分不变。

## 模型如何学习

1. [网络](model.py) 对 121 个棋位按自身及六方向邻居共享权重，缺失邻居补零。Luna 使用 14 路输入、6 个残差块、64 通道，共 357,330 个可训练参数。每个起点输出落子、六种相邻移动和六种跳跃，按引擎编号筛去越界方向。全局头另外预测停一手、结束连跳、胜负与分差。
2. [搜索](search.js) 只在引擎给出的合法动作上归一化，使用网络先验和价值引导 PUCT。自我对弈时根节点混入 25% Dirichlet 噪声，并根据访问数抽样。连跳未换方时保留价值符号。终局使用真实胜负。训练棋局不调用人工基准策略选择走法。
3. [规则进程](actor.js) 负责走子、生成特征和校验棋谱。[批量接口](pool.py) 把不同对局的叶节点合并上卡推理。自我对弈结束后以实际行棋方视角生成标签，更新时随机使用 12 种棋盘对称变换，同步变换落点、起点、动作、掩码和终局归属。
4. [学习器](learner.py) 用搜索访问分布训练策略。总损失为策略交叉熵加胜负均方误差，再加各 0.25 倍的归一化分差误差和归属误差。提子不另加奖励。CUDA 训练使用混合精度和梯度缩放。
5. [存档](store.py) 使用 SQLite WAL 和 FULL 同步。模型、优化器、调度器、缩放器、随机状态、更新进度、活动棋谱与逐步访问数按同一检查点提交。恢复时从数据库加载最近一段经验，按动作前缀重建禁重复历史、连跳和停着。每次决策有独立随机数流，检查点之间的搜索树无需保存。
6. [竞技](evaluate.py) 冻结评测时的策略，关闭根噪声，按访问次数选动作。首对为空盘，随后为固定种子生成的相同开局并换色。每组的测试开局可复用。数据与自我对弈经验分开。多次用相同对手和开局调参可能高估泛化能力。

## 环境与验收

本机在项目的 .venv-m3 里使用独立的 Python 3.13 环境，已安装 PyTorch 2.11.0+cu128 和 NumPy 2.5.4。系统 Python 仍是 CPU 版。规则进程使用本机 Node.js 26。若在另一台相同配置的 Windows 机器上重建环境，可在项目根目录执行以下命令。

~~~powershell
python -m venv .venv-m3
.\.venv-m3\Scripts\python.exe -m pip install numpy==2.5.4
.\.venv-m3\Scripts\python.exe -m pip install torch==2.11.0 --index-url https://download.pytorch.org/whl/cu128
.\.venv-m3\Scripts\python.exe -m pip check
~~~

开发复核命令如下。中断测试使用隔离的临时目录。子进程在保存活动棋局后直接退出，重启后又在第 3 步更新暂停。对比连续运行时的棋谱、搜索标签、误差序列、最终权重、再加载后的下一批样本和更新结果。

~~~powershell
npm test
.\.venv-m3\Scripts\python.exe -X utf8 tests/m3_test.py -v
$env:CHIQI_TEST_DEVICE='cuda'
.\.venv-m3\Scripts\python.exe -X utf8 tests/m3_test.py -v
node tests/m3-browser.js Luna-M3-01
~~~
