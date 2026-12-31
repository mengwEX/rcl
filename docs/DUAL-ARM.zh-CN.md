# 双臂规格 0.3

[English](DUAL-ARM.md) · [通用规范](../SPEC.zh-CN.md) · [适配指南](ADAPTER.zh-CN.md) · [示例程序](../examples/dual.rcl)

`dual_arm/0.3` 适用于标定到同一世界坐标系的两条机械臂。它沿用 Core 0.2 的会话、时间、资源锁、测量与错误语义，新增 `pose` 元动作。旧版必须拒绝这个新动词。原有 `reach` 仍然只约束位置。

## 部位和控制点

`body` 表示已按重力对齐的工作台原点。`left` 和 `right` 从机器人视角区分安装位置。每侧可以声明具有位置与朝向的 `tool`，以及独立的同级节点 `gripper`。适配方必须说明工具坐标系的物理位置。X5 示例采用 link6 的原点和坐标轴，指尖与该原点有一段偏移。

- `scene.sites["left.tool"].position_m` 与工具状态中的位置都用世界坐标。`state.orientation_xyzw` 为工具坐标到世界坐标的单位四元数。原生接口若使用 `wxyz`，输入和输出都要调整顺序。
- 夹爪全开对应闭合度 0，全闭对应 1。若设备返回归一化开度 `g`，RCL 闭合度为 `1 - g`。只有指令开度时，应在应用中明确标为指令值。签发实测回执需要传感器反馈。
- 工具和夹爪只有支持同步控制才能单独加锁。共用驱动时应锁住共同的上级节点。两臂抓住同一刚体时还可能受额外运动学约束，驱动应在 `preflight` 中检查。

## 语法

`pose` 接收世界坐标中的位置、朝向和持续时间。

```ebnf
pose = 'pose', '(', xyz, ',', 'xyzw', '(', decimal, ',', decimal, ',', decimal, ',', decimal, ')', ',', 'world', ',', duration, ')' ;
```

四元数分量用不带单位的十进制数，最多六位小数。范数与 1 的差超过 0.000002 时拒绝，其余在编译时归一化。编译结果包含 `op`、`target`、`frame`、`position_m`、`orientation_xyzw` 与 `ms`。

```rcl
rcl("dual_arm/0.3")
  .parallel(
    left.tool.pose(-20cm,0m,1m,xyzw(0,0,0.707107,0.707107),world,800ms),
    left.gripper.curl(60%,800ms),
    right.tool.pose(20cm,0m,1m,xyzw(0,0,-0.707107,0.707107),world,800ms),
    right.gripper.curl(60%,800ms)
  )
```

除共用字段外，能力项应有 `frame="world"`、含端点的 `low_m` 与 `high_m`、`tolerance_m` 和 `tolerance_rad`。工作空间包围盒只用于初筛，逆运动学、运动限制、碰撞检查、局部反馈和中断仍由适配方负责。

## 执行与反馈

位置按直线均匀插值，旋转沿最短弧做球面线性插值。四元数点积为负时，先把终点四元数取反。点积恰好为零时保留输入符号。夹爪闭合度线性插值。短动作结束后维持到本组结束，在请求时长的最后一个控制周期采样终点。每组最多 4 个动作、每批最多 32 个动作，因此一次可表达 8 个同步路点。

使用 `Adapter` 执行时，每组从实测状态开始。实测位姿用 `position_m` 与 `orientation_xyzw` 字典表示。回执中 `unit="pose"`，`error` 和 `tolerance` 均为含 `m`、`rad` 两项的字典。位置误差为欧氏距离，角误差为 `2 × acos(clamp(abs(dot(q_actual, q_goal)), 0, 1))`。两项均在容差内才通过。无效反馈会停止下发。

部分仿真器要求在下次观测前返回整段控制目标。[`rcl.dual.plan`](../rcl/dual.py) 会完整校验并采样参考轨迹，第一组从观测快照开始，后续组从上一组的指令终点开始。参考目标本身不能证明真机或仿真器已执行成功。逐组执行并采集反馈请用 [`Adapter`](../rcl/adapter.py)。运行 `python3 -m unittest tests.test_dual` 可验证两种行为。

底层 `sample_group` 接收 `pose`、`curl`、`wait`。[`cartesian_group`](../rcl/dual.py) 和 `plan` 还支持已声明的 `reach`、机身坐标系下的 `move` 与 `rotate`。参考控制器选择在平移时保持朝向。它按声明的机身偏航角旋转坐标轴，再绕当前工具原点旋转。X5 桥接器的机身朝世界 +Y，因此机身左侧对应世界 −X。实际执行要在各组开始时重新解析目标。名义采样假设场景静止。额外模式的轨迹和检查由适配器实现。

接入新设备前应验证分量顺序、左右侧、工具偏移、时间粒度、夹爪标定、关节限位和工作空间。[简写语法](COMPACT.zh-CN.md) 可直接展开到此规格。

## 移动时重复夹爪闭合目标

驱动逐组读取实际状态。夹住物体时，闭合目标即使是 60%，实测也可能只有 55%。下一组如果直接用测得的开度做目标，工具位姿跟踪准确时物体也可能滑落。

核对抓取结果后，客户端可为选中的手臂提供 [`with_curl_pct`](../rcl/grip.py)。它在有限的一串工具动作中逐段重复指定的闭合目标。绑定回答和常规预检应使用同一份观测。

```python
from rcl import grip
from rcl.compact import expand

form = grip.offer(tree, "left")
options = form.public()
reply = "with_curl_pct(60,left.tool.move_mm(up,60).left.tool.move_mm(forward,90,640ms))"
source = form.bind(reply, tree)
canonical = expand(source, tree)
```

如果工具动作默认用时 800 毫秒，展开后有两组。

```text
parallel(left.tool.move_mm(up,60),left.gripper.curl_pct(60,800ms))
parallel(left.tool.move_mm(forward,90,640ms),left.gripper.curl_pct(60,640ms))
```

- 仅提供选定手臂上已启用、资源锁独立、时长范围有交集的动作。`default_ms` 为空时，为该动作显式指定时长。
- 用点连接每段动作。整个写法独占一批，每段占两个动作名额。仍需检查时间粒度、工作空间、速率和剩余时间。禁止嵌套分组或中途换臂。结束时不会自动松手，也不会给以后批次设置默认状态。
- 只将展开后的程序交给常规驱动。每段从实测闭合度插值到指定值，用时与配对移动相同。这是位置目标。它没有给出力控制命令，也无法证明抓取成功。松手前要重新观测，松手后要等物体稳定再验收。

运行 `python3 -m unittest tests.test_grip` 验证等价展开、锁冲突、过期观测和各项限制。
