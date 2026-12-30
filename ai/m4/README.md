# 吃棋 M4 · 收官与模型选拔

M4 最后一轮为 **Luna-M4-05**。M5 继承本轮在任权重，另建 [Terra 与 Luna 对照分支](../m5/README.md)。查看 [劣势起步与搜索深度](劣势续训.md) 和 [M4 离线报告](../../training-runs/Luna-M4-05/report.html)。前四轮的 [执白中盘、多步保气与反击](中盘反击.md)、[强强对局收官](强强收官.md)、[混合训练实测](混合训练.md) 和 [首轮记录](验收记录.md) 均已保留。本地双人游戏仍使用原规则。M4 只改变 AI 的训练、搜索和选拔。

## 日常操作

打开 [AI训练.cmd](../../AI训练.cmd)。输入任务序号时看清任务名，M3 是保留的原始训练。

| 目的 | 操作 |
| --- | --- |
| 追加训练 | 选 8，选 Luna-M4-05，输入局数。每批 64 局，320 局覆盖一次完整轮换 |
| 暂停 | 正在训练的窗口按 P 或 Ctrl+C，或另开菜单选 3。等显示「已暂停」再关机 |
| 重新开机后继续 | 选 1，选择之前的任务，包括标记为意外中断的任务 |
| 查看状态 | 选 5。最新步数用于续训，在任步数用于实战评估 |
| 看报告、导出棋谱 | 选 6 生成报告，或选 4 导出单局。棋谱可导入双人版 |
| 对五种基准测试 | 选 7，选择 raw 原始搜索或 guarded 收官保护 |
| 与在任模型比较 | 选 10。最近一个完整批次挑战在任模型，通过门槛才替换 |
| 从已完成的 M3 独立试验 | 选 9，另取一个新任务名。保留原库并复制棋局、经验、统计、优化器及随机状态 |

训练无每日时长上限。默认约每 5 秒在完整决策或梯度更新后保存一次，长搜索与提交时可能超过这个间隔。突然关闭后重算最后一次提交以来的部分。单独的评测可以重跑，训练有局中和梯度更新中的恢复点。备份请先暂停，复制完整任务目录与对应版本源码，单个推理权重文件不含续训状态。

## 第一轮训练与选拔是两条独立进度

下列示例保留首轮任务名以便复测。接着训练请使用 [劣势续训说明](劣势续训.md) 中的 Luna-M4-05。

- [run.sqlite](../../training-runs/Luna-M4-01/run.sqlite) 保留最新训练状态和可重建的经验池。继续或追加都从它恢复。前 1,056 局继承自 M3，M4 新棋谱从第 1,057 局开始。
- [Luna.pt](../../training-runs/Luna-M4-01/Luna.pt) 为最近导出的移动平均权重。每个完整批次另存 Luna-step步数.pt。训练暂停也可以导出当前步的文件。
- [champion.json](../../training-runs/Luna-M4-01/champion.json) 记录在任步数和权重校验值。选拔失败时继续保留原文件。没有选拔记录时，默认使用分支起点。选拔不改变训练数据、优化器和后续自我对局的权重。
- analyze 和 arena 默认用最新存档和原始搜索。加 `--best` 使用在任权重和收官保护，也能用 `--mode raw` 单独关闭保护。拿 `--step` 选指定的存档时可显式开 `--mode guarded`。原始搜索同样使用规则合法掩码、真实终局胜负与神经网络引导的树搜索。

### 常用命令

~~~powershell
.\AI训练.cmd status Luna-M4-01
.\AI训练.cmd resume Luna-M4-01 --add-games 96 --device cuda
.\AI训练.cmd pause Luna-M4-01
.\AI训练.cmd resume Luna-M4-01 --device cuda
.\AI训练.cmd challenge Luna-M4-01 --pairs 20 --simulations 16 --workers 5 --device cuda
.\AI训练.cmd arena Luna-M4-01 --opponent all --pairs 20 --simulations 16 --workers 10 --mode raw
.\AI训练.cmd arena Luna-M4-01 --opponent all --pairs 20 --simulations 16 --workers 10 --mode guarded
.\AI训练.cmd analyze Luna-M4-01 training-runs\Luna-M3-01\pass-22-before.json --best
.\AI训练.cmd analyze Luna-M4-01 training-runs\Luna-M3-01\pass-22-before.json --step 6115 --mode raw
.\AI训练.cmd verify Luna-M4-01
.\AI训练.cmd report Luna-M4-01
~~~

每条命令可单独使用。基准赛使用固定种子和开局，重跑同一组会更新同名结果。复测本次 M3 的 200 局原始棋谱，需要原任务的五份 20 对开局、16 次模拟的竞技文件，可运行以下命令。复测只读这组棋谱，不进入自我对局的经验池。

~~~powershell
.\.venv-m3\Scripts\python.exe -X utf8 -m ai.m4.exam Luna-M4-01 --device cuda
.\AI训练.cmd report Luna-M4-01
~~~

### 大棋群防守实验

选拔命令加 `--defense` 时，双方都会在搜索根节点回避可被对方下一手合法落子提走至少 20 子的行动。仍在连跳的中间步等到真正交手时才判断，所有主动走法都有危险时保留完整选择。该实验单独存盘，永不晋级，也没有改动训练分布。以下命令的第一行复现实验，第二行逐局检查败局并导出大提子样例。

~~~powershell
.\AI训练.cmd challenge Luna-M4-01 --step 6115 --pairs 20 --workers 8 --device cuda --defense
node ai/m4/diagnose.js training-runs/Luna-M4-01
~~~

## 工作原理

1. [收官搜索](search.js) 在树中按实际面积分判断。对手刚停着且跟停能赢，或达到手数上限时停着能赢，就保留获胜的停着。对手盘上已无子且只剩被迫跟停时也会兑现确定胜局。落后且另有合法动作时，不选择让对手立刻结束并获胜的停着。平局不强行跟停，连跳中的结束动作始终单独处理。训练记录仍保留引擎的完整合法动作掩码。
2. [收官样本](curriculum.js) 来自分支起点最近的自我对局，每六局留一局作诊断。用真实规则构造对方先停的局面，跟停后按终局验算。忽略平局和没有其他选择的局面。正例训练停着和胜值，反例只压低停着，不臆测继续走必能翻盘。诊断题来自旧自我对局，原模型训练时可能见过部分棋盘。独立的旧比赛复测见 [exam.js](exam.js)。
3. [学习器](learn.py) 沿用 Luna 的 357,330 个参数。分支开始时学习率降至原值的 35%，保留 AdamW 动量和调度进度。每个标准批次使用 128 个常规样本，另外抽 16 个正例和 16 个反例，随机进行十二种旋转和镜像。收官附加损失权重 0.35。首轮 288 局后改为让负题的停着分数低于最强其他走法，目标间隔 1.25。新建 M4 分支直接启用该目标。
4. 每次有效更新后，推理权重按旧平均值的 99% 和新权重的 1% 更新。整批自我对局仍冻结同一版本。训练保存原始权重和移动平均权重，恢复时同样恢复随机数、梯度缩放、优化器及未完成的更新。
5. [换色选拔](league.py) 使用与基准赛不同的固定种子，每个非空开局换色两次对弈，双方均启用收官保护。候选至少打 20 对，每步至少 16 次模拟。直接对抗得分率需达到 55%，诊断题的跟停胜首选率需达到 90%，负题误停率至多 5%。这是工程选拔门槛，单次通过不代表统计上显著更强。

## 测试

~~~powershell
npm test
.\.venv-m3\Scripts\python.exe -X utf8 tests/m3_test.py -v
.\.venv-m3\Scripts\python.exe -X utf8 tests/m4_test.py -v
$env:CHIQI_TEST_DEVICE='cuda'
.\.venv-m3\Scripts\python.exe -X utf8 tests/m4_test.py -v
node tests/m3-browser.js Luna-M4-01
~~~

M4 恢复测试用临时数据库，对照中断和连续训练的样本、统计、原始权重、移动平均和实际推理参数。规则、训练源代码及版本校验值必须配套。已发布的 M3 可以沿原路径继续运行。
