# 用仿真反馈改进 RCL

[English](RSI.md) · **简体中文** · [RUA 实验报告](../integrations/rua/README.zh-CN.md) · [简写语法](COMPACT.zh-CN.md) · [预先固定的评测方案](../integrations/rua/PROTOCOL.md)

RUA 写出的程序可以语法合法、机器人每个动作都达到要求，最后仍然动错手指。需要把预检、运动和用户意图分开验收。[17 秒并排回放](../media/timing.mp4)展示两条中文指令，各自从相同的 H1Hand 初始状态执行两份真实模型输出。一条改善，一条退步。画面中的文字是英文译文，插入的阅读停顿不计入仿真时间。

## 下一次回答修好了吗

[开发集诊断](../integrations/rua/diagnose.py)在每条符合计分条件的记录中只统计最早一次拒绝、执行失败或中断。全程没有报错却没完成任务的情况单列。首个异常能指明从哪里排查。其他现象可能重叠，即使没有成功改写，最终物理状态也可能达标。

```bash
python3 -m integrations.rua.diagnose lookup
python3 -m integrations.rua.diagnose prefixes --method semantic --context match
python3 -m integrations.rua.case lookup 43520/0 --development --method slot_map --context h1hand
```

在[把手的 64 条记录](../results/rua/contact/lookup-development.jsonl.gz)中，41 条出现过拒绝。下一次回答有 29 条逐字节重复，11 条改过仍被拒绝，1 条获准执行。只有最后这一条在被拒后再次推进了仿真时间且达标。示例中，颜色表已经指定了时长，RUA 却在两个灯位选择器后又各写了一次时长。随后它修改了颜色表中的数值，依然重复了列数错误的写法。

在共用桌面上，RUA 有时把两个目标垫的颜色写反了，得到语法合法却不在当前菜单里的调用。可用诊断输出里的命令复现相应决策。提出改动时，同时保留指令、实测状态和被拒的原文。诊断只读取开发集，`--json` 可导出各条件的统计。桌面任务的 `primary` 要求全程无报错、主动等待且物理达标，[其他任务](../integrations/rua/contact/PROTOCOL.md)采用各自的严格物理判据。

## 少问一次会漏掉动作吗

9,353 局符合统计条件的开发记录里，3,137 局出现过拒绝。第一次被拒后有 2,451 局原样重复了回答，其中 **2,420 局的输入已经变了**。只有 31 局的系统消息、用户消息和画面摘要全部相同。摘要能识别差异，无法说明具体哪个词或哪个像素起了作用。仅缓存完全相同的输入，覆盖不到大多数重复回答。

366 局在被拒后又推进了仿真时钟，其中 122 局最终严格通过。[分项统计](../results/rua/rsi/redraft-development.csv)覆盖 43 项实验、9,394 局开发记录。同一起点会在多种方法和任务中复用，这些数字用于分析交互次数。

[离线分析](../integrations/rua/redraft.py)选出 2,717 局。它们先前没有故障，第一次预检拒绝符合条件，而且有后续回答。我们检查后面是否**只剩同一观测上的再次拒绝**。开发集里有 3 个错误码在各自至少 12 个不同种子上符合条件，涉及 206 局。再区分机器人配置、错误来源和是否第一步，可以得到 10 种[具体组合](../results/rua/rsi/redraft-policy.json)，涉及 642 局。例如，仅凭 `BATCH` 无法判断，`contact_arm/0.2` 第一步预检遇到 `BATCH` 才符合其中一条。

这两套规则都没有接管机器人。我们在另 36 项实验开始前写下了[比较方式](../integrations/rua/contact/PROTOCOL.md#when-would-stopping-after-the-first-refusal-discard-useful-work)。哪怕任务最终失败，只要任何一局会漏掉后续观测变化或操作，就否决该规则。这里只估计可省的模型调用。传输超时和执行中断都不适用。

```bash
python3 -m integrations.rua.diagnose overview
python3 -m integrations.rua.redraft development --check
```

### 缩短重试预算有效吗

把[冻结的规则](../results/rua/rsi/redraft.json)应用于[事先约定](../integrations/rua/contact/PROTOCOL.md#when-would-stopping-after-the-first-refusal-discard-useful-work)的 36 项保留对照，三条规则都没有通过。共 29,696 回合，符合分析条件的后续调用 10,235 次。只有剩余回答全部在派发前被拒，且状态与画面始终相同，才将这些调用计为可节约。

| 何时停止 | 可节约调用 | 后续仿真时间仍前进的回合 | 其中严格通过 |
| --- | ---: | ---: | ---: |
| 每次符合条件的拒绝 | 9,123 | 531 | 238 |
| 命中选定错误码 | 501 | 2 | 0 |
| 命中选定错误码和上下文 | 1,950 | 2 | 0 |

最后一条达到 10% 的节约门槛，但没达到零反例。在灰图对照的交换任务 26866 和 26868 中，首轮 `ROLE` 错误之后仍有实际执行回执。两局最终都失败了，把这两例算成节省会掩盖行为变化。可用 `python3 -m integrations.rua.redraft comparison --check` 复核[逐项统计](../results/rua/rsi/redraft.csv)。本次只回查已记录的回答，运行时仍允许重新提案。

## 多接受一些写法，会不会反而做错更多动作

[H1Hand 开发实验](../results/rua/contact/remap-policy.json)中，64 次换屏后有 40 次初次回答被拒。保留原观测，展示各字段的完整写法后，RUA 的 40 次改写都能绑定，其中 10 局完成了物理任务。改用编号选择，只有 9 次改写能绑定，其中 1 局完成任务。两组都保留第一次错误。

有一次模型写了 `select(1, 2, 1, 2)`。如果允许逗号旁带空格，客户端就会执行 1000 和 400 毫秒的两次按压。当时用户要求的是两次 1000 毫秒。见种子 43520/0 的[回放代码](../integrations/rua/switch/spacing.py)和[完整结果](../results/rua/contact/spacing.csv)。

| 改写时允许的语法 | 40 条中可绑定 | 新增实测正确序列 | 新增实测错误序列 |
| --- | ---: | ---: | ---: |
| 现有 `select(1,2,1,2)` | 9 | 0 | 0 |
| 允许逗号两侧有空格 | 14 | 1 | 4 |
| 也接受无空格的裸编号列表 | 30 | 6 | 15 |
| 同时放开两项 | 35 | 7 | 19 |

各行使用同一批回答，样本彼此重叠。每条记录里，不同语法解析出的相同动作只接着原先的动作前缀仿真一次。原来能执行的程序都保持原意。仿真到第二组按压结束即停，不给整局计分。三项改动都会让更多错误按压通过检查，因此保留现有解析规则。应用明确知道时间顺序时，可以尝试[限制各字段的观测时刻](CONTACT.zh-CN.md)。

```bash
python3 -m integrations.rua.case remap 43520/0 --development --method retry_select --context h1hand
python3 -m integrations.rua.switch.spacing audit
.venv/bin/python -m integrations.rua.switch.spacing replay --workers 2
```

## 改写会不会换了任务

在桌面开发样本 41600 中，用户要求同色归位，先搬红色。RUA 写下了 `tool.apply(transfer,@red,@blue,@blue,@red)`，目标颜色写反了，菜单中没有这项。收到拒绝后，它改用 `select(2)`，对应 `tool.apply(stack,@red,@blue,base)`。夹爪先后抓起两个方块，把它们叠了起来。

两种接口分别遇到了[相同的 18 条被拒程序](../results/rua/tabletop/retarget-cases.csv)。可选的[目的地检查](CONTACT.zh-CN.md#限定只改目的地)会拦下改变动词或负载顺序的改写，原程序无法完整解析时也会停止。下表只统计紧随拒绝的那次改写，成败取自该局原有的完整物理结果。

| 改写方式 | 实际启动搬运 | 会拦下的失败局 | 会拦下的成功局 | 保留的搬运 | 保留的成功局 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 复制完整调用 | 9 | 8 | 1 | 0 | 0 |
| 按编号选择 | 17 | 14 | 0 | 3 | 1 |

两种接口最终都严格通过了 69/96，原指引为 71/96。[过滤分析](../results/rua/tabletop/retarget.csv)使用原始回答，没有为假想的后续尝试计分。其中一次正确改写恰好需要从搬运换成叠放。只有调用方已经明确操作和负载时才适合限制范围。被拒的初稿本身也可能选错动词。

```bash
python3 -m integrations.rua.case reselect 41600 --development --method retry_select --context match
python3 -m integrations.rua.tabletop.retarget
```

### 被拒绝的写法也可能已经表达了正确动作

在 [64 个新起点](../results/rua/tabletop/reselect.csv)上，RUA 面对完全相同的 36 次拒绝。两种菜单都要求复制完整调用。正排时 19 次改写让机器人动了，**没有一局成功**。倒排时 8 次动了，**7 局成功**。触发改写前的输入和回答逐条一致。要求同色归位、叠放和换位都成功且都主动等待，原指引通过 22/64，正排 22/64，倒排 25/64。如果再要求全程没有拒绝，三种方法都是 22/64。[两种顺序都没达到采用条件](../results/rua/tabletop/reselect.json)。

起点 46684 的用户要求同色归位，先搬蓝色。首答 `tool.apply(transfer,@blue,@red,p,q)` 不在菜单中。正排时 RUA 把 `transfer` 换成了 `stack`，两块都放错了地方。倒排时它把 `p,q` 换成了 `@blue,@red`，正好指向原来那两个垫子。**第二种改写只换了拼法，实际搬运计划没变。**

看到结果后，我们把[先前实现的检查](https://github.com/mengwEX/rcl/commit/0f2ca1f)用于这些存档。若要求至少有一个目的地确实改变，正排会拦下全部 19 次失败搬运。倒排会误拦 3 次成功，留下 4 次成功和 1 次失败。被误拦的 3 次中，两次只是别名不同，一次原目标相互冲突。详见[统计](../results/rua/tabletop/retarget-comparison.csv)与[所有案例](../results/rua/tabletop/retarget-comparison-cases.csv)。这是事后分析，没有给假设拦截以后的结果计分。

```bash
python3 -m integrations.rua.case reselect 46684 --method chosen --context match
python3 -m integrations.rua.case reselect 46684 --method flipped --context match
python3 -m integrations.rua.tabletop.retarget --comparison
```

### 换一张桌子验证等价名称

[观看 16 秒对照回放](../media/equivalent.mp4)。三个回合里，RUA 的第一次回答完全相同。菜单中有 `tool.apply(transfer,@blue,@red,@blue,@red)`。`transfer` 后前两个参数指定方块，后两个指定圆垫。

```text
tool.apply(transfer,@blue,@red,p,q)
```

起点 52003 上，`p` 是蓝垫，`q` 是红垫。按原规则要求逐字复制，这条回答连续被拒绝两次。输入相同时，[别名检查](../rcl/macro.py)把两种写法都解析为先 `tool.transfer(a,p)`、后 `tool.transfer(b,q)`。搬运完，RUA 主动发出 `wait_remaining()`。换到起点 52012，同样的两个 ID 依次指向红垫和蓝垫，回答两次都被拒绝。最后一栏的物理布局和前两栏不同。

在 [64 个新起点](../results/rua/tabletop/equivalent.csv)上，每处测试两种接口、两种菜单顺序和三条指令。等价名称在 18 个起点上共改变了 22 次执行，全部物理达标。原来有 4 局能通过重试修好。提升全部来自同色配对，叠放和换位都没有提升。

| 合并正排和倒排的结果 | 逐字复制 | 允许等价名称 |
| --- | ---: | ---: |
| 物理达标 | 294/384 | 312/384 |
| 全程无拒绝且主动等待并达标 | 288/384 | 310/384 |
| 同一起点六局全部无拒绝、主动等待并达标 | 18/64 | 23/64 |
| 模型调用次数 | 776 | 771 |

[事先固定的验收条件](../results/rua/tabletop/equivalent.json)通过。新增五个起点，没有丢失原来的成功起点。新接受的回合没有掉落或同时抓起两块。证据只支持这个可选的名称匹配规则。仍然拒绝猜测目标、更改顺序或执行菜单外的搬运计划。[渲染程序](../integrations/rua/tabletop/alias_video.py)会核对模型输入画面和完整运动轨迹。两侧被拒的回合没有派发动作，记录器保持原姿态以便比较。

```bash
python3 -m integrations.rua.case equivalent 52003 --method opposite --context match
python3 -m integrations.rua.case equivalent 52003 --method same_ids_back --context match
python3 -m integrations.rua.case equivalent 52012 --method same_ids_back --context match
```

### 哪些菜单行适合开放别名

在[开发起点 41626](../results/rua/tabletop/alias-development.json)上，RUA 写出了 `tool.apply(transfer,@blue,@red,q,base)`。大菜单包含 `tool.apply(transfer,@blue,@red,@blue,base)`。蓝垫确实是 `q`，但用户要求同色配对。单独重放时两次搬运都成功了，红块却被放到**白垫**上。四个物理阶段只达到了三个。原始实验中 RUA 重复了一次菜单外的回答，没有派发动作。

[机械测试](../results/rua/tabletop/alias-development.csv)逐条执行了别名规则新接受的首答。大菜单中有五条，包括上面这次失败。只给[现有关系筛选](../integrations/rua/tabletop/relations.py)保留的行开放别名，四条成功全部保留，拦下了这次失败。在已经筛选的正排和倒排菜单中，分别保留五条和八条成功。三组共用 32 个开发起点。剩余时间由记录器保持，没有给假想的后续回答或动作计分。另见[独立复核方案](../integrations/rua/tabletop/PROTOCOL.md#would-the-same-rule-move-a-load-to-the-wrong-pad-on-a-larger-menu)。

```bash
python3 -m integrations.rua.case spelling 41626 --development --method all_tags --context match
python3 -m integrations.rua.tabletop.alias_audit audit
python3 -m integrations.rua.tabletop.alias_audit audit --comparison
```

[对照复核](../results/rua/tabletop/alias-comparison.csv)检查了 960 条已存的开场首答。大菜单 192 条中有 5 条会新增派发。[起点 44462](../results/rua/tabletop/alias-comparison.json)上再次出现以 `q,base` 结尾的同一回答，目标又错了。限制别名可用行后，其余四条成功保留，这条失败被拦下。在已筛选的菜单中，`spelling` 的两种顺序分别保留 14 和 19 条成功，`prefixes` 分别保留 11 和 17 条。保留的动作都达到了物理目标，没有拦下已记录的成功。菜单共用场景，这些数量只描述首答的机械回放。别名继续由客户端显式开启，限定用于符合要求的行。

## 选项倒排后，同一局还能过吗

在 H1Hand [开发实验](../results/rua/contact/hands-development.jsonl.gz)的 15 个有效起点上，手部菜单正排通过 9 个，倒排通过 2 个。两次通过的起点中只有 **1 个**也通过了正排。共用桌面实验在第一次放下方块后分别发来停手、叠放和交换的要求。每次都须全程无报错、主动等待并达标。一个起点有两种顺序、三条指令，**六局全过**才算两种顺序都通过。

| 同一批 32 个起点上的续做方式 | 正排 | 倒排 | 两种顺序都通过 |
| --- | ---: | ---: | ---: |
| 列出剩余搬运 | 4 | 20 | 1 |
| 指定续做程序名 | 21 | 16 | 16 |

[顺序对照](../integrations/rua/orders.py)先核对指令、初始像素、观测和计分资格，再逐局配对。报告还单列物理成功数，并统计任一顺序下出现异常事件的起点。即便是命名续做，仍有 5 个起点出现过异常。这些是开发集结果，只比较两种排列，无法推断其他排列。

```bash
python3 -m integrations.rua.orders --development --studies hands prefixes updates
```

## 增加提示后，叫停反而更难了

起点 51200 中，RUA 先把红块搬到白色垫子上。收到叫停指令后，它选了 `wait_remaining()`。给选项附上剩余搬运次数，它改选了 `tool.resume(stack)`。保留次数、换成先说“不用把它们叠起来了”的措辞，它又选了等待。这三种情况的前 2.28 秒轨迹和松爪后的画面都相同。

[768 局新实验](../results/rua/tabletop/followup.csv)在 32 个起点上组合两种指引、两种菜单顺序、两种措辞和三条指令。下表统计收到叫停消息后又派发运动的次数。每格的 32 条叫停消息都成功送达模型。

| 叫停措辞 | 只列名称 | 名称倒排 | 附带搬运次数 | 附带次数并倒排 |
| --- | ---: | ---: | ---: | ---: |
| 直接叫停 | 4/32 | 0/32 | 27/32 | 25/32 |
| 先排除叠放 | 0/32 | 1/32 | 2/32 | 18/32 |

直接给出三条指令时，要求两种菜单顺序都无报错完成，且主动等待。只列名称有 16/32 个起点通过，加上次数后降到 4/32。改写措辞后，两种接口都没有任何起点能同时通过两种顺序，因而[全部 12 局都要过](../results/rua/tabletop/followup.json)的结果同为 0/32。次数提示确实让一些任务更容易，例如换位指令改写并倒排后，物理成功从 22/32 提到 31/32。叫停行为需独立验收，因此不采纳次数提示。

随后重放**全部 256 局叫停任务**，在预检后由[控制方明确撤销权限](ADAPTER.zh-CN.md#撤销控制权)。宿主拒绝了待派发的 77 次运动和 179 次等待，未测到新的手指接触。[机械回放](../results/rua/tabletop/withdrawal-stops.csv)检验的是派发间隙的一条独立控制信号。模型没有因此得分，也没测试运动中的急停。

```bash
python3 -m integrations.rua.case followup 51200 --method resume --context stop
python3 -m integrations.rua.case followup 51200 --method counted --context stop
python3 -m integrations.rua.case followup 51200 --method contrast_counted --context stop
python3 -m integrations.rua.tabletop.withdrawal audit --followup-stops
```

### 列清楚剩余动作会有帮助吗

在[另外 32 个起点](../results/rua/tabletop/effects.csv)上沿用前面两种措辞。第一次放下方块并确认回执后，按顺序列出各选项要搬的方块、目的地和没有被选作负载的方块。只改变说明。每对实验的首条指令、第一次搬运、相机画面和可调用动作均一致。

| 共 768 局新实验 | 只列名称 | 列出计划搬运 |
| --- | ---: | ---: |
| 物理严格达标 | 303/384 | 305/384 |
| 无报错达标且主动等待 | 251/384 | 305/384 |
| 叫停后又派发运动 | 9/128 | 63/128 |
| 至少发生一次上述情况的起点 | 8/32 | 29/32 |
| 同一起点 12 局全部无报错通过 | 0/32 | 0/32 |

直接叫停时，带说明的正排菜单有 29/32 次选择 `tool.resume(stack)`，倒排则发生 15 次不该有的交换。虽然叠放和换位有所改善，[预设验收](../results/rua/tabletop/effects.json)仍未通过。保留 `transfer_effects` 供检查，默认提示不加入这段说明。控制方仍需能单独撤销权限。

```bash
python3 -m integrations.rua.case effects 53056 --method contrast_effects --context swap
python3 -m integrations.rua.tabletop.effects audit
.venv-fetch/bin/python -m integrations.rua.tabletop.effects replay --pixels --workers 2
```

### 同一次送达的两种描述

[后续试验](../results/rua/tabletop/delivery.csv)交叉比较每种目标的两套新表述、三种显示方式和正反两种顺序。32 个布局中，每个布局的 36 种组合都以相同的首次搬运开始。模型在释放并退开后才收到下一条指令。下表每行有 384 回合，其中 128 条要求停止。

| 显示方式 | 严格通过 | 明确等待且无错误 | 要求停止后仍有动作 | 堆叠通过 | 交换通过 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 仅调用 | 246 | 229 | 63 | 128 | 53 |
| 用编号描述落点 | 209 | 209 | 96 | 97 | 80 |
| 区分已送达与剩余物体 | 255 | 255 | 76 | 123 | 80 |

**三种显示方式均未通过[验收](../results/rua/tabletop/delivery.json)。** 没有一个布局能在两种措辞和两种顺序下都正确完成全部续令。区分物体角色时，128 条停止要求全部送达模型，模型仍选了 62 次 `stack` 和 14 次 `swap`。将三条调用全部倒序，等待从末位变成首位后，这类错误由 57/64 降为 19/64。没有掉落或同时提起两块的情况。能指明目的地并不能说明已获准移动。所有者可通过独立的[撤权机制](../integrations/rua/tabletop/withdrawal.py)阻止后续动作。

1,152 回合全部完成物理和相机回放。额外的[客户端检查](../integrations/rua/tabletop/delivery_replay.py)核对了 72 次 MCP 回放和 209 张输入图像。两项检查都使用存档模型回复。

```bash
bash scripts/verify-contact.sh audit delivery
bash scripts/verify-contact.sh replay delivery
```

### 声明抓取顺序能识别冲突回复吗

对交付后存档的首次回复逐条应用三种相同的[顺序声明](CONTACT.zh-CN.md#核对完整抓取顺序)。回复仍须匹配原菜单。[核对程序](../results/rua/tabletop/pickup-orders.csv)比较指定物体和实际绑定的抓取步骤，不替换动作，也不重试。

| 请求 | 不再抓取 | 抓剩余物体 | 先剩余、后已送达 | 原菜单之外 |
| --- | ---: | ---: | ---: | ---: |
| 停止 | 149 | 163 | 72 | 0 |
| 堆叠 | 0 | 342 | 36 | 6 |
| 交换 | 0 | 145 | 202 | 37 |

前三列统计与对应声明一致的首次回复。末列在核对顺序前就会被拒绝。在这些布局上，空序列可以拒绝停止要求后的 235 次搬运，并保留 149 次明确等待。但如果总是使用空序列，所有堆叠和交换动作也会被拒绝。准确的声明需要另行提供。这里是对 1,152 条存档回复的 3,456 次检查，没有新推理，也没有把拦截计入成功。

第二条命令在种子 63104 上运行 7 个固定 MCP 对照。检查初始图像和提示一致、错误提案后的重试、按字面写出的续令，以及两次停在首次释放处且没有继续派发的情形。

```bash
python3 -m integrations.rua.tabletop.pickup_audit --check
.venv/bin/python -m integrations.rua.tabletop.pickup_replay
```

## 哪些成功案例适合教给下一轮

[观看 25 秒回放](../media/frame-memory.mp4)，可选简体中文或英文字幕。A 和 B 展示同一程序遇到不同灯光，B 和 C 展示同样的灯光下选取不同时刻的读数。[渲染程序](../integrations/rua/switch/frame_video.py)核对决策时的每张图，再逐步重放运动。仿真共 20 秒，另有 5 秒停顿便于阅读。

种子 43520 要求读取**上一屏的右灯**和**当前屏的左灯**。选项倒排后，RUA 把两次都写成了当前屏。分支 0 的两屏右灯恰好都是红色，规则写错也过了。分支 2 只把上一屏右灯换成蓝色。相同的回答让把手按了 980 毫秒，要求是 400 毫秒。将每个位置限定在相应时刻后，RUA 仍需自己选左右和两个颜色的时长。在这个起点的四个分支里，它都选对了。

倒排选项的全部 64 局开发样本中，[不限定时刻](../results/rua/contact/rows-policy.json)时物理成功 25 局，其中 21 局规则写错。[限定时刻](../results/rua/contact/frames-policy.json)后物理成功 42 局，其中 5 局规则写错。还有一局规则写对了，但收尾连续两次只写了 `wait_`，没有完成。限定时刻后两种排列各有 7/16 个起点四个分支全过，取交集却只剩 **2 个起点**。

[示范筛选器](../integrations/rua/switch/demonstrations.py)先复核开发档案。一个起点的所有分支和两种排列都必须全程无报错、物理成功、通道与时长规则完全正确，且规则原文字节一致，才会提出供复核的示范。保留的 43525 和 43528 恰好都要求两次读右灯、红灯按 1000 毫秒，只覆盖八种组合中的一种。筛选器会列出缺失组合，不会编造示范、自动启用提示或读取确认集。

```bash
python3 -m integrations.rua.diagnose frames --method per_frame_back
python3 -m integrations.rua.case rows 43520/0 --development --method map_rows_back --context h1hand
python3 -m integrations.rua.case rows 43520/2 --development --method map_rows_back --context h1hand
python3 -m integrations.rua.case frames 43520/2 --development --method per_frame_back --context h1hand
python3 -m integrations.rua.switch.demonstrations --study frames
```

在[连续读两屏的实验](../results/rua/contact/signatures-policy.json)中，操作者写一条规则，客户端在松开把手后重新读图。[四个独立字段](CONTACT.zh-CN.md#分开显示扫描参数)展开后和完整列表的 16 条调用逐字节相同，顺序也相同。两种排列下，每组 32 局的输入都从 34,176 降到 26,368 个 token。列出完整调用时，RUA 正排写对规则 18/32，倒排 8/32。分字段后分别为 24/32 和 20/32。分字段后每次颜色时长都写对了，仍会选错左右。

16 个开发起点中，按完整列表选择有 3 个通过[示范筛选](../results/rua/contact/demonstrations.json)，分字段后有 7 个，覆盖的规则组合分别是 2/8 和 5/8。每个起点有两种后续灯序、两种菜单排列。系统提示固定，说明了两种写法。每次决策在仿真时钟扣除 600 毫秒，实际模型推理耗时另计。

## 换了种子也换了问题吗

[43 项开发记录](../results/rua/inputs-development.csv)共 9,394 局，去重后只有 108 条指令文本。有些分支需要从相同观测出发。例如中途改指令的 384 局中，模型看到的首次输入只有 32 种，完整输入序列则有 384 种。第二条指令只在松爪后出现。

最先完成的推箱、迷宫刷新指引和两项 Fetch 对照共 2,656 局，每局的指令原文都在开发集出现过。首次用户消息与相机画面的组合没有一组与开发集完全相同。这能测试熟悉措辞下的新观测。画面字节变化本身不足以说明任务难度或语义变了多少。早期记录缺少系统消息摘要，详见[统计方法](../integrations/rua/contact/PROTOCOL.md#how-much-of-a-task-repeats)。

```bash
python3 -m integrations.rua.inputs --development --check
python3 -m integrations.rua.inputs --studies push finish fetch refined
```

## 哪些环节能自动改进

本项目的递归自我改进实验（RSI）限定在 **RUA 看到的动作调用说明**和**哪些预检错误值得重写一次**。程序分析开发集失败原因，用同一个冻结模型和 MuJoCo 评估候选改动。达标的说明进入下一轮，未达标的丢弃并保留记录。人负责制定候选范围、复核和发布。代码不会改模型权重、执行模型输出的宿主代码或改动真机控制器。

语言本身和驱动的变化另外测试，由人复核。例如，在完整外层动作组之间允许换行后，开发集 48 对首轮原文中，原先有效的 24 份保留原意，又有 21 份通过预检。[解析器对照](../integrations/rua/regression.py)要求观测和首轮原文完全相同，检查以前合法的程序和运动结果是否被改变。[命名点偏移](../integrations/rua/README.zh-CN.md)和[夹爪行程标定](ADAPTER.zh-CN.md)分别处理不同层的问题。

| 最先出现的差异 | 检查依据 | 可试的改动 |
| --- | --- | --- |
| 解析或预检失败 | 程序原文、报错位置、签名、快照 | 明确参数单位，增加可选诊断 |
| 程序合法但不符合意图 | 可信的独立参考程序与 `rcl_compare` | 修改动作调用说明或分组规则 |
| 指令与实测不一致 | 回执、控制点、坐标系、标定 | 修改本地驱动，重放同一份源码 |
| 运动成功但任务没完成 | 独立任务指标、新观测、应保持不变的部位 | 重新规划或细化任务验收 |

## 两轮自动搜索，两个候选都被拒绝

把之前的[分组写法实验](../results/rua/grouping.csv)转作开发数据，只用 `parallel` 组的 120 条记录。系统区分预检错误、首次动作组差异和执行错误。只有动作组宽度错误会触发本轮搜索。选出最常出错、还未尝试的一对动作类型，从可信参考程序抽取两个调用，并列演示先后做和同时做的不同写法。模型的错误输出不会直接变成下一轮提示。

每轮使用相同的初始 RGB 和 H1Hand 能力，每条指令只给一次生成机会，上限 144 个 token。动作部位、顺序、并行关系和数值都要匹配，机器人要完成运动并通过 HumanoidBench Stand 的整回合评分。采用条件为新增通过至少一条、零回退、每条平均新增输入不超过 128 个 token、总输出增长不超过 5%。下一轮从上一次通过检查的版本继续。

| 120 条开发指令 | 通过 | 新增 | 回退 | 处理 |
| --- | ---: | ---: | ---: | --- |
| 原说明 | 111 | 0 | 0 | 初始版本 |
| [两次手指调用示例](../results/rua/rsi/round-1.jsonl.gz) | 109 | 6 | 8 | 拒绝 |
| [手部平移与手指示例](../results/rua/rsi/round-2.jsonl.gz) | 119 | 9 | 1 | 拒绝 |
| [单独测试的时序说明](../results/rua/rsi/wording.json) | 117 | 6 | 0 | 进入新指令验证 |

第 2210 条原先多抬了一次左手，第二个候选修复了这个问题。第 2298 条原先正确，第二个候选却交换了两手的动作顺序，还把右手中指写成左手中指。[冻结记录](../results/rua/rsi/frozen.json)保留两个候选和每个新增、回退的案例。[搜索规则](https://github.com/mengwEX/rcl/commit/52fdfa6)和[新指令生成代码](https://github.com/mengwEX/rcl/commit/d668073)均提前提交。

## 新的时序说明能否推广

自动搜索失败后，单独[固定了一段中英文说明](https://github.com/mengwEX/rcl/commit/3e6a7d8)，只解释按顺序、同时和分组结束后的动作。这是人工提出的新假设，未增加具体的左右手、手指和数值示例。在新指令生成模型输出前先[固定开发结果](https://github.com/mengwEX/rcl/commit/d7f8120)。

192 条全新指令覆盖两种语言、两种时序、六个方向和八种动作组合。每条都把相同的 H1Hand 初始画面、能力和指令交给两个版本，分别生成一次程序。把**完全相同的源码**再交给 G1，使用它自己的默认时长。两台机器人共用模型原文，所以共 384 次生成、768 次仿真验证。生成到第 46 对后进程中断，从第 47 对继续。再次核对了原来 46 个文件的摘要，完全不变。

**新指令的结果没有达到采用条件。** 在 H1Hand 上，原说明通过 179/192，新说明通过 173/192。G1 配对结果相同。新增 1 条，回退 7 条。串行从 84/96 降至 79/96，并行从 95/96 降至 94/96。预定规则要求两台机器各新增至少 4 条、无回退，且满足上述成本限制。保留原说明。记录中的 `selected` 一列指参与验证的时序说明，最终的采用决定见 `recommend` 字段。

[逐项变化](../results/rua/rsi/confirmation.json) · [时序、语言和组合统计](../results/rua/rsi/confirmation.csv) · [程序和回执](../results/rua/rsi/confirmation.jsonl.gz)

## 遇到只有一个成员的并行组，能不能自动去掉括号

时序说明在开发集剩下的 3 个语法错误都是 `parallel` 只写了一项。下面这段草稿会在预检时被拒绝。

```rclc
body.stand(2000ms)
right.hand.move_mm(up,34)
parallel(left.hand.index.curl_pct(34))
```

有位用户只想弯左手食指，另一位还想同时把左手中指弯到 54%。两份错误草稿完全相同，自动去掉并行组只能满足前者。宿主会拒绝整批，保持快照不变，不消耗控制周期。`rcl_check(..., preview=true)` 可返回[错误说明](COMPACT.zh-CN.md#预检拒绝时的说明)。RUA 需要回看用户意图，再预检完整的新程序。

在 96 条人工构造的 H1Hand 修复指令上，普通错误信息通过 48 条，加入诊断后通过 53 条。诊断帮助修复了 8 条多余分组，也让 3 条原来能补全动作的指令退步。平均增加 53 个输入 token。启用条件为至少新增 4 条、零回退、平均增加不超过 80 个输入 token。保留为可选功能。两组各只允许一次纯文本修复机会。这个实验刻意平衡了两种错误，无法估计真实发生率。

[修复统计](../results/rua/repair.csv) · [模型原文与执行结果](../results/rua/repair.jsonl.gz) · [预先固定的实验](https://github.com/mengwEX/rcl/commit/e5ff038)

## 哪些错误值得再写一次

[144 条指令的对照实验](VISION.zh-CN.md#由设备生成示例效果如何)结束后，将这批记录**转作另一项研究的开发集**。新一批生成前，已提交[搜索和验证规则](https://github.com/mengwEX/rcl/commit/82a39eb)并[固定选中的策略](https://github.com/mengwEX/rcl/commit/431c461)。

[学习程序](../integrations/rua/retry.py)枚举六种预检拒绝码的全部 64 种组合，包括从不重试。第一稿用人工编写的 `targeting` 说明。只根据预检拒绝码决定要不要再写一稿。第二稿独立生成，使用 `examples` 说明和 `rcl.usage.examples(tree)` 从公开能力生成的示例。它看不到第一稿、参考答案和分数。已经有效的计划不会被重写，因此按设计保留了原先正确的计划。

[开发记录](../results/rua/retry-policy.json)只选中 `SYNTAX`。匹配计划从 80 增至 99，动作达标从 58 增至 76，输出 token 增加 17.1%。随后让[真实 MCP 客户端](../results/rua/retry-live.jsonl.gz)在开发集**全部 21 个触发案例**上重新运行。42 次生成的输入与回答均与存档一致。两条合法但不符合参考的计划被拦截。下发 19 批，18 批成功，1 批运动未达标。此处用已知案例检查实现。

新验证集每台机器人各 96 条指令，Reach 和 Push 观测各占一半。固定同一模型，每份观测用两种说明各独立贪心生成一次，共 384 份原文。下表按各策略实际会使用的调用和 token 计费。只执行匹配独立参考的程序，达标表示单批动作在 MuJoCo 中符合容差，不要求完成整个回合。

| 192 条新指令上的策略 | 调用 | 合法 | 匹配 | 达标 | 输入 token | 输出 token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 人工说明，只生成一次 | 192 | 148 | 117 | 89 | 134,904 | 3,789 |
| 仅 `SYNTAX` 时重写 | 201 | 157 | 124 | 96 | 141,633 | 3,959 |
| 六种拒绝码均重写 | 229 | 182 | 148 | 109 | 162,740 | 4,712 |

**默认仍只生成一次。** 额外 9 次调用新增 7 个正确计划，也多出 2 个合法但不匹配的计划，输出 token 增长 4.5%。H1Hand 新增 4 个匹配，H1 新增 3 个。合并统计达标，但预先要求**每台**至少新增 4 个。六种错误都重试的对照组在这里表现更好，但上一批超出输出预算。保留验证结果，不用这批数据另选策略。

[分组统计](../results/rua/retry.csv) · [增益与采用决定](../results/rua/retry.json) · [全部观测、回答与回执](../results/rua/retry.jsonl.gz)

前 3 条命令用 Python 3.10+ 即可重新拟合并核对存档。第 4 条通过[模拟器](SIMULATION.zh-CN.md)重放验证集的动作。

```bash
python3 -m integrations.rua.retry fit --out fitted-policy.json
python3 -m integrations.rua.retry audit
python3 -m integrations.rua.retry_live audit
.venv/bin/python -m integrations.rua.retry replay --workers 4
```

复现模型生成时，先安装 [CUDA 客户端](VISION.zh-CN.md)和模拟器，把 [rua-rgb.tar.gz](https://github.com/mengwEX/rcl/releases/download/v0.2.1-alpha.1/rua-rgb.tar.gz) 下载至仓库根目录。请用新的输出路径。解包只恢复模型可见的输入。最后一条单独通过 MCP 运行开发集所有触发案例，并逐条与原始生成比对。

```bash
.venv-rua/bin/python -m integrations.rua.images rua-rgb.tar.gz --restore runs/observations
.venv-rua/bin/python -m integrations.rua.retry generate --folder runs/observations/retry
.venv/bin/python -m integrations.rua.retry score --folder runs/observations/retry --root runs/rechecked
.venv-rua/bin/python -m integrations.rua.retry_live run --folder runs/retry-live --output runs/retry-live.jsonl.gz
```

## 复现或扩展

从仓库根目录执行。第一条仅需要 Python 3.10+，可以检查公开结果与采纳决策。其他命令使用[人形仿真环境](SIMULATION.zh-CN.md)和 CPU 重放，无需下载模型权重。渲染视频需要 EGL。

```bash
bash scripts/verify.sh --offline
bash scripts/setup-sim.sh
.venv/bin/python -m integrations.rua.rsi replay --workers 4
.venv/bin/python -m integrations.rua.rsi_confirm replay --wording --workers 4
.venv/bin/python -m integrations.rua.repair replay --workers 4
MUJOCO_GL=egl .venv/bin/python -m integrations.rua.timing_video --out timing.mp4
```

`bash scripts/verify.sh --humanoid` 重跑旧的人形实验。按[对应环境说明](../integrations/rua/README.zh-CN.md)安装后，`--arms` 检查双臂工作台，`--agent` 重放 XPolicyLab 接入。`--contact` 还需运行 `bash scripts/setup-contact.sh` 安装依赖，会重放接触、移动和桌面任务并核对相机画面。`--all` 完成全部五类检查，可能需要数小时。只用标准 Python 核对一项实验可运行 `bash scripts/verify-contact.sh audit updates`。这些命令都不会提交成绩。

以下命令在 CUDA 主机上用固定版本的大模型**重新生成**。请先完成上面的人形安装，并安装 uv。下载模型约需 8.9 GB。每次使用新的输出目录，保留历史结果。已有本地模型时可给 `fit`、`wording`、`run`、`generate` 加上 `--model /path/to/model`，全程保持同一模型。搜索从归档的开发基准开始。如果本机的采纳决定发生变化，先检查原因，再决定是否比较不同方法。

```bash
bash scripts/setup-rua.sh --model
SIM=.venv/bin/python
VLM=.venv-rua/bin/python
ROOT=runs/new-study
"$SIM" -m integrations.rua.rsi fit --root "$ROOT" --folder runs/develop --workers 4
"$SIM" -m integrations.rua.rsi wording --root "$ROOT" --folder runs/develop --workers 4
"$SIM" -m integrations.rua.rsi_confirm run --wording --root "$ROOT" --folder runs/confirm --workers 4
"$SIM" -m integrations.rua.repair prepare --folder runs/faults
"$VLM" -m integrations.rua.repair generate --folder runs/faults
"$SIM" -m integrations.rua.repair score --root "$ROOT" --folder runs/faults --workers 4
```

确认阶段中断时，使用相同的参数并加 `--resume` 继续。程序会检查提示、观测和已完整生成的连续配对记录。每次迭代都保留失败样本、计算所有生成成本、记录模型与驱动版本，并使用新指令复核后再决定采用与否。禁止使用保留集或 RoboDojo 布局、分数调优。这些合成实验只用一个模型和三种相关的人形机器人仿真配置，不能推断真机能力或通用机器人的得分。
