# 吃棋 · 本地双人版

双击 [吃棋.html](吃棋.html) 即可开始。两个人共用一台设备，黑方先行。游戏可以离线运行，分享时只需复制这一个 HTML 文件。浏览器需要启用 JavaScript。

## AI 实验室

双击 [AI实验室.cmd](AI实验室.cmd) 可运行无界面测试和五种基准策略的换色竞技。新任务和续跑默认不限时，达到目标局数或手动暂停时结束。输入 P 回车保存并暂停，看到「已暂停」即可关机。下次打开选「继续任务」。直接关闭窗口后也可从最近一次存档恢复，未保存的部分会重算。

双击 [AI训练.cmd](AI训练.cmd) 或在实验室选 7，进入神经网络训练。最新实验分支 **Terra-M5-03** 已完成 2,496 步，保留 Luna-M5-01 和 Terra-M5-02 作为对照，本轮未晋级。查看 [即时防守、执白与翻盘复盘](training-runs/M5-03/report.html)、[续训记录和 Sol 可行性](ai/m5/M5-03.md)、[上一轮残局专项](training-runs/M5-02/report.html) 和 [初始规模对照](training-runs/M5-01/report.html)。按 P 保存暂停，下次选 1 继续，已完成的任务选 8 追加。M4 的[在任 Luna](training-runs/Luna-M4-05/report.html) 单独保留，选 10 只用于 M4 选拔。

参阅 [M4 训练与选拔说明](ai/m4/README.md)、[第二轮混合训练](ai/m4/混合训练.md) 和 [第一轮实测](ai/m4/验收记录.md)。

Luna 和 Terra 使用独立 Python 环境和共用规则引擎。原任务 [M3 神经网络训练](ai/m3/README.md) 与 [首轮报告](training-runs/Luna-M3-01/report.html) 仍保留。双人版仍然离线运行，尚未接入人机对战。

另见 [M1 / M2 操作与接口](ai/README.md)、[本机验收记录](ai/验收记录.md)、[1,000 局环境测试](ai-runs/M1-random-1000/report.html)、[500 局基准赛](ai-runs/M2-arena-500/report.html) 和 [吃棋的搜索复杂度](ai/复杂度.md)。神经网络档位从小到大为 [Luna、Terra、Sol、Astra](ai/model-tiers.json)。

## 第一局

1. 点空位放一枚新子。点己方棋子后，实心点表示走一步，空心圈表示跳跃。再次点选中的棋子或按 Esc 取消选择。
2. 每次跳跃必须沿一条直线越过相邻的单枚棋子，可以借己方或对方的子。每跳落地后都可以转向。途中点「结束连跳」可主动交手。若提了子或没有合法续跳，游戏自动换方。
3. 点棋子可看整组的子数和气数。点对方棋子时，棋盘还会标出该组的气。右上角「坐标」显示棋位名，从上到下为 A 到 Q 行，每行从左向右从 1 开始。
4. 「停一手」会换方。连续两手停着或达到手数上限，游戏自动结算。默认 300 手，可以在「新对局」中设为 2 到 1000 手。一次连跳算一手，停着也算一手。
5. 点击棋谱中的任意一手，或使用底部箭头回看。回看期间棋盘只读，点「返回对局」继续。双方同意后可悔棋，撤销一整手。若还在连跳中，只撤销这段未完成的连跳。

游戏尝试在当前浏览器保存最新一局，包括未结束的连跳。更换浏览器、移动 HTML 文件或清理浏览器数据可能导致自动记录不可用。棋谱右上方的向下箭头可导出 JSON 文件，向上箭头可导入。当前对局若需保留，请在导入另一局或开始新局之前导出。

## 试走三种局面

打开坐标显示，用棋谱区的向上箭头导入下列任意一份。三个局面都轮到黑方。

| 棋谱 | 尝试的走法 | 预期结果 |
| --- | --- | --- |
| [转向连跳](示例棋谱/01-转向连跳.json) | 选 I5，跳到 I7，再跳到 G9 | 先越过白子 I6，再越过黑子 H8。也能在 I7 停跳。 |
| [吃子停跳](示例棋谱/02-吃子停跳.json) | 选 F9，跳到 D4，再跳到 B2 | 提走 A1 的白子。即使 C2 有子可借，也立即轮到白方。 |
| [先提后判气](示例棋谱/03-先提后判气.json) | 在 A1 落黑子 | 先提走 B1、B2 的两枚白子，黑子得到两口气。 |

## 规则细节

- 121 个点、312 条双向连线。所有连线同时用于计气、同色连接、一步移动、直跳和空区划分。彩色星角只用于定位，双方都能使用。内部 73 点各有六邻位，六处凹角各有五邻位，36 个直边点各有四邻位，六个星尖各有两邻位。
- 棋子不限量，每手在落子、一步移动、跳跃和停着中选一种。跳过棋子本身不提子。连跳全程使用同一枚棋子，禁止回到起点和本手经过的落点。
- 同色相邻成群，共享不重复的相邻空位。每次落子、走子和每一跳都先移除所有无气敌群，再判断落点所属己群是否无气。自杀非法。
- 每次落地提子后的盘面都要与开局及历史已完成手比较。只比较棋子分布，不看谁行棋。连跳的中间盘面不写入跨手历史。停着允许重复。
- 计分按盘上存子加独占空位。空区只接触一种颜色时归该方，接触双方或都不接触时中立。只认盘上实际存子，不额外移除死子。历史提子数不计分，零贴目，同分平局。

## 代码与运行

| 路径 | 用途 |
| --- | --- |
| [engine/board.js](engine/board.js) | 坐标、邻接表、直跳路线和固定动作编号 |
| [engine/game.js](engine/game.js) | 纯函数规则、合法性、状态转移与面积计分 |
| [engine/training.js](engine/training.js) | 当前行棋方视角的观测、合法动作掩码和终局奖励 |
| [engine/record.js](engine/record.js) | 可选的整局时间线、悔棋和序列化。导入时逐动作重新验证 |
| [web/](web/) | 棋盘绘制、动画、音效、界面状态与浏览器本地保存 |
| [scripts/build.js](scripts/build.js) | 将页面、样式和脚本打包成单文件 |
| [tests/](tests/) | 规则测试、独立全盘判定对照、浏览器交互测试 |

引擎只依赖 JavaScript 标准库，浏览器界面通过 [engine/index.js](engine/index.js) 调用它。开发时在项目目录使用 Node.js 和 npm。已在 Windows 的 Node.js 26 和 Edge 上验证。

~~~powershell
npm ci
npm test
npm run build
npm run test:ui
npm run simulate -- 8 42
~~~

构建使用 esbuild，浏览器测试使用 playwright-core 和本机 Edge 或 Chrome。若未找到浏览器，可以将环境变量 CHIQI_BROWSER 指向可执行文件。界面测试会重新构建，并在 test-output 生成截屏。修改源码后运行 npm run build 更新可玩文件。只运行引擎时可以直接执行 node scripts/simulate.js 8 42，两个参数依次代表局数和随机种子。

## 强化学习接口

直接从 Node.js 的 ES 模块导入，无需启动页面或服务器。下面的例子从标准开局走到可转向续跳的局面。

~~~js
import {
  createGame, play, observe, score, reward, legalActions,
  pointId, moveId, STOP, BLACK
} from './engine/index.js'

let state = createGame({ maxTurns: 300 })
for (const name of ['I5', 'I6', 'H8', 'Q1']) {
  state = play(state, pointId(name))
}
const middle = play(state, moveId(pointId('I5'), pointId('I7')))
console.log(middle.toPlay === BLACK, observe(middle).jumpFrom)
console.log(legalActions(middle))

// 两种走法从同一局面分支，之前的状态保持不变。
const short = play(middle, STOP)
const long = play(middle, moveId(pointId('I7'), pointId('G9')))
console.log(short.last.path, long.last.path)
if (long.terminal) console.log(score(long.board), reward(long, BLACK))
~~~

- 引擎返回冻结的状态，调用 play 时需要接收返回值。传入非法动作会抛出 RangeError。illegalReason 可先检查，返回 null 表示合法。createPosition 可用于构造无死子的独立初始局面。
- 动作空间固定为 1281。落子编号为 0–120，走一步为 121–744，单跳为 745–1278，停着 PASS 为 1279，结束连跳 STOP 为 1280。ACTIONS 存放动作类型、起点、终点和被跳过的点。实际使用时优先使用常量和 moveId，编号顺序属于 chiqi/1 棋谱格式。
- observe 返回 121 个位置的 cells，当前方为 1、对手为 -1、空位为 0。visited 标出本手已到过的位置，jumpFrom 为续跳位置或 -1。另有 toPlay、passStreak、turnsLeft、terminal 和长度 1281 的二值 mask。
- **一次动作不一定换手。** 逐跳搜索时，只有 toPlay 发生变化才应切换价值视角。保留整个状态进行分支模拟。历史禁重复依赖 history，单看棋子分布不能恢复完整合法性。搜索缓存也要区分连跳、停着次数、剩余手数和历史。
- reward 按指定一方返回胜 1、负 -1、平 0，非终局为 0。score 返回双方存子、空地、总分、胜者、分差及空位归属。随机对弈脚本仅用于流程验证。神经网络训练入口见 [M3 说明](ai/m3/README.md)。
