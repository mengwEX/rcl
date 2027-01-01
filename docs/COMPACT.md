# Compact RCL 0.4

**English** · [简体中文](COMPACT.zh-CN.md) · [Core](../SPEC.md) · [Device implementation](ADAPTER.md) · [Measurements](../integrations/rua/README.md)

**Status** · Optional source syntax `compact/0.4` for RUA. Select it explicitly on the request. The default `rcl` continues to require a profile header, explicit quantities and timing. The robot still advertises its own profile, such as `humanoid/0.2`. Both syntaxes compile to the same [program](../schemas/program.schema.json) and use the same driver and [receipt](../schemas/receipt.schema.json).

Dual-arm clients can offer an optional [gripper target for a tool chain](DUAL-ARM.md#repeating-a-gripper-target). Bind the answer before ordinary compact parsing.

## A first program

Stand for two seconds, raise both hands 100 mm together and then close the left index finger to 70% of calibrated travel.

```rclc
body.stand(2000ms)
parallel(left.hand.move_mm(up,100),right.hand.move_mm(up,100))
left.hand.index.curl_pct(70)
```

The [same file](../examples/sim/gesture.rclc) runs in 3,600 ms on H1Hand and 4,800 ms on G1. The two hands share one 800 ms group. G1 advertises a 2,000 ms minimum for finger control. A fingerless H1 rejects the whole batch before standing. The driver must publish the limits and minimum durations that make sense for its controller.

```bash
.venv/bin/python -m rcl.sim catalog --task stand --robot g1
.venv/bin/python -m rcl.sim check examples/sim/gesture.rclc --task stand --robot g1 --syntax compact/0.4 --preview
.venv/bin/python -m rcl.sim run examples/sim/gesture.rclc --task stand --robot h1hand --syntax compact/0.4
```

## Syntax

Use UTF-8 with the suggested suffix `.rclc`. Source selection never depends on a file extension. The identifiers, comments, maximum sizes and error behavior of [Core](../SPEC.md) apply. A call must include its target, even if only one arm is present. No profile header or leading dot is allowed.

```ebnf
program   = group, { separator, group } ;
separator = "." | line_break ;
group     = call | "wait_ms", "(", integer, ")" | "wait_remaining", "(", ")"
          | "parallel", "(", call, ",", call, { ",", call }, ")" ;
call      = target, ".", verb, "(", [ values, [ ",", duration ] | duration ], ")" ;
target    = name, { ".", name } ;
values    = literal, { ",", literal } ;
literal   = name | decimal | quoted_name ;
quoted_name = '"', name, '"' ;
duration  = integer, "ms" ;
integer   = 1..6 ASCII digits ;
decimal   = [ "-" ], integer, [ ".", integer ] ;
name      = [a-z][a-z0-9_]* ;
```

- A dot, LF, CR or CRLF **between complete outer groups** means sequential execution. Whitespace and `//` comments may surround a dot. Newlines inside argument lists count as whitespace and never replace a comma. A space alone, juxtaposition, semicolon and trailing dot are invalid separators.
- Only `parallel` starts actions together. It requires 2–4 calls with disjoint locks, supports no nesting and cannot contain waits. Hold shorter members until group end. Every wait or ordinary action costs one of 32 items. Count each expanded path point separately. The whole batch must fit 10,000 ms and the remaining scene window. Both source and expansion must fit 16,384 UTF-8 bytes.
- Numbers are literals. No plus sign, exponent, arithmetic, variables, loops or implicit conversion. Only a final duration carries a suffix. Write `move_mm(up,50,400ms)` on a fully qualified target. Reject `50mm` in this argument. `wait_ms(400)` has one bare integer argument. Its interval and all durations are positive integer multiples of the tick.
- `wait_remaining()` is opt-in. Require `"wait_remaining": true` in the tree and catalog, with a finite scene deadline. Use it alone or as the last sequential group. It expands to a positive wait for the observed time left after the planned prefix, counting parallel groups by their longest member. The entire clock must fit one batch of at most 10000 ms. An exhausted, absent or longer clock cannot be truncated or split. Check the full batch against the same snapshot before dispatch. A failed earlier group stops the wait. The [transfer client](CONTACT.md) has its own explicit wait shorthand across requests.
- `quoted_name` is opt-in. Only where both observation and catalog include `"quoted_names": true` may a point ID, direction or axis have ASCII double quotes. `tool.sweep("block","goal")` then compiles identically to `tool.sweep(block,goal)`. No string expressions, escaped contents, arbitrary text, quoted numbers, quoted paths or alternative units are accepted. Existing devices keep the original spelling.
- Use [canonical RCL](../SPEC.md) for an explicit trajectory mode or a multi-waypoint `path`. A missing compact spelling never implies a missing capability.

## Review a proposed sequence one group at a time

Use `rcl.compact.group_plan(source, tree)` if an Agent writes several steps together and the driver needs to observe between them. It checks the entire proposal against the opening snapshot before returning anything. `plan.canonical` holds the full expansion. `plan.groups` is an immutable tuple of compact source strings. A `parallel(...)` call stays together. Dots in a part name, comments between groups and line breaks inside a call are handled by the parser.

```python
from rcl.compact import group_plan

plan = group_plan("left.hand.move_mm(up,60,700ms).wait_ms(320)", tree)
assert plan.groups == ("left.hand.move_mm(up,60,700ms)", "wait_ms(320)")
```

Preflight the whole batch with the driver. For stepped execution, obtain a new observation after each confirmed group, review what remains and validate each next source against its current snapshot. A prior expansion cannot grant access to an old point, preserve a duration after the deadline changes or authorize dispatch. Stop on an unknown outcome or changed instruction and reconcile before continuing. This helper does not send a command, create a receipt or imply task success.

## Motion duration or pause

To move one tool over 640 ms, put `640ms` **inside** its call. To pause for another 320 ms, append a new group.

```text
left.tool.move_mm(up,36,640ms)
wait_ms(320)
```

The two groups take 960 ms. Omitting the final duration uses the device default. A later wait leaves that motion's duration unchanged.

Read `rcl_durations(window_ms=160)` over MCP or call `rcl.usage.durations(tree, window_ms=160)` locally. Omit `window_ms` for the device tick alone. The optional window is an integer from 1 to 10,000 ms. Use the same `snapshot`, `profile` and `syntax` as the catalog. The names and units match its calls.

Try `python3 -m rcl durations --window-ms 160` or `.venv/bin/python -m rcl.sim durations --task stand --fingertips --window-ms 160`. With `rcl.sim serve`, send `{"method":"durations","window_ms":160}` on its own line. Recheck the [response](ADAPTER.md#show-the-duration-argument) after a change of snapshot.

- `step_ms` is the least common multiple of the device tick and the requested window. For a 40 ms tick and four-step dispatches it is 160 ms.
- In each `calls` template replace `Nms` with an integer and the literal suffix `ms`. Valid individual durations go from `first_ms` through `last_ms` inclusive in increments of `step_ms`. `default_ms` stays unchanged. Use an explicit time when `default_fits` is false. Reject a requested time outside this grid.
- `wait` uses `wait_ms(N)` with a bare integer or is null when there is no time left for one window. `omitted` lists calls with fixed times, separate hold rules or no fitting duration. The ordinary catalog describes those calls.

The range applies to a single call from this snapshot. Check the complete program with the driver for deadlines, balance, reachability and resource conflicts. [Run the client](../examples/durations.py) with `.venv/bin/python -m examples.durations --model h1hand`, `counts` or `mm`. It compares a 1,200 ms move with an 800 ms move followed by a 400 ms wait, then runs the first plan. The humanoid stands for two seconds before the comparison.

## Plan the timing before the actions

A planner can decide which actions start together before choosing their device calls. The optional [timeline helper](../rcl/timeline.py) takes a single line of group widths and explicit waits. With `tree = robot.observe()` from the stand simulator, the following plan asks for one action, a simultaneous pair, a pause of 320 ms, then one more action.

```python
from rcl import compile_rcl, timeline
from rcl.compact import COMPACT, expand

timing = "1 2 wait_ms(320) 1"
rows = """body.stand(2000ms)
left.hand.move_mm(up,100)
right.hand.move_mm(up,100)
left.hand.index.curl_pct(70)"""
source = timeline.bind(timing, rows, tree)
timeline.check(timing, compile_rcl(expand(source, tree)))
preview = robot.check(tree["snapshot"], source, syntax=COMPACT, preview=True)
```

Each width is a single digit from 1 to 4. Separate entries with spaces or tabs. Use positive integer milliseconds without leading zeros. Fill action slots in order, one uncommented compact call per line. Each row must expand to exactly one action. Put waits in the timing line only. A plan made entirely of waits takes an empty string for `rows`. The same 32-item and 10,000 ms limits apply to the expanded program.

`bind` checks every row and then the complete batch against this observation. A conflict, unsupported finger or wrong row count rejects the entire proposal before dispatch. The code above emits ordinary compact source for `check`. In MuJoCo the gesture took 3,920 ms on H1Hand and 5,120 ms on G1. H1 rejected the missing finger at binding time.

To audit an independently written program, `timeline.pattern(ir)` shows its group widths and waits. `timeline.check(timing, ir)` raises `TIMING` at the first differing group, indexed from zero. These functions take validated IR. They do not compare targets, movement durations or measured outcomes. Use the full [program comparison](../rcl/preview.py) and [receipt checks](ADAPTER.md) for those. Keep the timeline at the client. The device sees only the expanded compact program and still requires its normal preflight, authorization and snapshot.

### Check when each action ends

A request to move for 1,120 ms and a request to move for 800 ms then wait for 320 ms use the same total time. The second motion must finish earlier. To check this before dispatch, give `timeline.check_clock` a schedule from Planning and the canonical program from a successful compact `rcl_check`.

```python
from rcl import compile_rcl, timeline

expected = [{"do_ms": {"left.tool": 800}}, {"wait_ms": 320}]
ir = compile_rcl(checked["canonical"])
timeline.check_clock(expected, ir)
```

Each row is one group. `do_ms` gives the total duration of each action by target. In `{"do_ms":{"left.tool":800,"right.gripper":320}}` both actions start together. The next group starts 800 ms later. The shorter action retains its 320 ms deadline. Target order within a group is immaterial. `wait_ms` occupies its own row. Times are positive integers in milliseconds. The same bounds on group width, items and total time apply. Reject duplicate keys when decoding external JSON.

`timeline.clock(ir)` extracts these rows from checked IR. Use an independent expectation. On disagreement `TIMING` identifies the first zero-based `step` and the `expected` and `actual` rows. A missing row is `null`. Withhold the batch on a mismatch. A match covers targets and nominal action times only. It cannot establish the correct verb, direction, path waypoint times, press hold interval, arrival under load or permission to move. See the [three-device example](../examples/durations.py).

### Check how many times each duration was specified

A planner can return one line per group. Write `part=800ms` for a movement, `+` between simultaneous movements and `wait_ms(320)` on its own line. Only integer milliseconds are accepted. This client-side notation produces clock data. It does not run a robot.

```python
from rcl import timeline

rows = timeline.read_rows("right.gripper=480ms + left.tool=800ms\nwait_ms(320)",
                          supplied_ms=[800, 480, 320])
assert rows == [{"do_ms": {"left.tool": 800, "right.gripper": 480}}, {"wait_ms": 320}]
```

For requests with one explicit time per operation, pass those integers separately as `supplied_ms` or call `timeline.check_durations(rows, times)` after reading a JSON clock. Include each wait once and each simultaneous part separately. Every occurrence must be used exactly once. For example, supplying only `[640]` rejects `right.tool=640ms` followed by `wait_ms(640)` as `TIMING`. If both durations were actually specified, supply `[640, 640]`. A lone `?` indicates an incomplete schedule and cannot be bound.

Omit this check when the request uses defaults, one duration for several actions or an overall deadline. The client supplies the values from an independent source. It should never derive them from the proposed schedule. Matching the values cannot establish their intended targets, order or grouping. Keep the independent `check_clock` comparison and ordinary preflight.

### Check target groups before binding

When the client already knows which parts should act together, call `timeline.check_groups(rows, groups)`. Supply the ordered groups independently, for example from an approved task plan. Each inner list names the parts that start together. Use `[]` for an explicit wait and repeat a name in separate groups for successive actions on that part.

```python
from rcl import timeline

groups = [["left.tool", "right.gripper"], [], ["right.gripper"]]
rows = timeline.read_rows("right.gripper=560ms + left.tool=1040ms\nwait_ms(240)\nright.gripper=400ms",
                          supplied_ms=[1040, 560, 240, 400])
timeline.check_groups(rows, groups)
```

Swapping the two names within the first group is allowed. Putting them on separate lines or replacing the final movement with `wait_ms(400)` fails even when every duration is accounted for. On `TIMING` the first differing `step` reports sorted `expected` and `actual` part lists, with `null` for an absent group. Discard the proposal on disagreement. This check cannot tell if the two durations were assigned to the wrong parts. Use `check_clock` for that comparison.

### Combine an explicit clock with untimed actions

One planner may supply the clock and another the movement. For a dual arm that advertises the call below, give `timeline.bind_clock` one plain catalog call per line, without a duration. With external JSON use `timeline.read_clock` first.

```python
from rcl import timeline

clock = [{"do_ms": {"left.tool": 800}}, {"wait_ms": 320}]
proposal = timeline.bind_clock(clock, "left.tool.move_mm(up,28)", tree, window_ms=160)
assert proposal == "left.tool.move_mm(up,28,800ms)\nwait_ms(320)"
```

Within a group the helper looks up durations by exact target name and retains the given action order. It rejects repeated, missing or unexpected targets, comments, waits in the action list, already timed calls, fixed paths, press holds and handling sequences. For a clock containing only pauses supply the empty string. If `window_ms` is given, every action and pause must fit whole windows as well as the device tick. A shorter member of a parallel group must also fit.

The result is a new proposal. Inspect the whole expansion and check both the actions and clock against the instruction before the normal device preflight. To inspect an existing program, use `check_clock` directly. Never strip waiting or duration instructions from one model's proposal just to make it pass another model's check.

## Offering the next wait

For a standalone wait, `rcl.compact.next_wait(tree, max_ms=10000)` returns one existing compact call. Use a checked observation with a finite clock and choose a positive integer limit within the batch budget. The helper rounds the limit down to whole ticks. It rejects a limit below one tick and an invalid or exhausted clock. It uses `wait_remaining()` only when advertised and the whole remaining interval fits. Otherwise it offers the shorter of the aligned limit and the remaining interval as `wait_ms(n)`.

For example, with 13,200 ms left and a 20 ms tick the first offer is `wait_ms(10000)`. After a successful receipt, read the clock and instructions again. If the remaining 3,200 ms should also be spent waiting, a new offer can be `wait_remaining()` or `wait_ms(3200)` depending on the device. Each dispatch still requires its own snapshot and authorization. The helper never rewrites an operator's program or schedules another wait.

## Optional client reply

An interactive controller can opt into `rcl.compact.read_reply(text, tree)` when it asks a model for either a compact program or a local request to finish. It returns `body`, checked `canonical` source and a Boolean `finish`. Use the original text for the audit trail. The transport limit covers the entire reply.

```text
parallel(left.gripper.curl_pct(35),right.gripper.curl_pct(62))
finish()
```

The marker occupies one separate final line. It consumes zero ticks and adds no actions. A single `finish()` by itself yields two null program fields. A batch with any invalid prefix, duplicate marker, embedded marker or conflicting locks fails as a whole. Standard `expand`, `check` and `run` still require an ordinary program without this marker.

The same check returns `reply.groups` for observation between steps. Each entry preserves one outer compact group. In the example above the two hands move together in a single group. A final request to stay still adds no group. If a timed pause is required, place `wait_ms(160)` on its own line before `finish()`. This example then has **two** groups and consumes an additional 160 ms. A standalone `finish()` returns an empty tuple. Never discard or synthesize a timed pause to match a requested duration.

Submit only the checked program through the existing snapshot and driver checks. Honor the finish request only after the last required observation confirms the motion. Discard the request on failure, interruption, missing feedback or a change of instruction. It can suppress another planning turn. It cannot stop motion in progress, hold a load, satisfy a timed wait, or prove success. Those require separate control and evidence.

## Call signatures and lowering

The catalog lists complete names, argument names, default milliseconds, locks and the applicable frame. A declaration may expose several compact spellings of a single capability. A reference still requires a matching, public `scene.objects` entry. The caller must inspect bounds and supported directions in `observe`. Never infer an action from the appearance of the robot.

| Suffix after the exact part path | Meaning before adding duration |
| --- | --- |
| `stand()` | Stabilize using the advertised humanoid routine |
| `move_mm(direction,distance)` | Positive distance along a permitted axis of the declared frame |
| `step_mm(direction,distance)` | Step with the named foot, subject to support and gait limits |
| `rotate_deg(axis,angle)` | Signed right-hand rotation about x, y or z in the advertised frame |
| `curl_pct(percent)` | Absolute closure between 0 and 100 within calibrated bounds |
| `reach(id)` | Resolve a named world point at the start of this group |
| `reach_mm(x,y,z)` | Reach a world point in millimetres |
| `offset_mm(id,dx,dy,dz)` | Add a world displacement in mm to the object's position in this **snapshot** and emit a literal point |
| `move_from_mm(id,direction,distance)` | Add a positive distance in a body direction to the named point in this **snapshot**. Requires `reach.move_from_mm=true` |
| `approach(id)` | Visit a world-Z standoff and descend to a snapshot point. Requires `path.approach` |
| `sweep(object,target)` | Four calibrated waypoints for a horizontal stroke. Requires `path.sweep` and runs alone |
| `press_ms(id,hold)` | Choose an integer from `holds_ms` for the switch activation. Add `overhead_ms` to get total duration. No duration override. A [pair](CONTACT.md#press-two-switches-together) accepts one hold per tool. For a repeated trailing hold see [max_presses](CONTACT.md#ordered-holds-on-one-switch). |
| `clamp()` | Close at the current position and measure a stable gap. Requires `contact_arm/0.2` |
| `pick(object)`, `place(target)` | Run one [handling sequence](CONTACT.md#pick-and-place) alone, then observe. The tool must advertise `handling` |
| `body.go(id)`, `body.go_mm(x,y)` | Move the base to a waypoint or world XY. Requires `mobile/0.2` |
| `pose_mm(x,y,z,qx,qy,qz,qw)` | World position in mm and unit quaternion, available on [dual_arm/0.3](DUAL-ARM.md) |

For calls with adjustable duration, append it as the last argument, e.g. `stand(2000ms)`. All point forms lower to `reach`. Use `track` when listed for `reach`, otherwise use `linear`. For each coordinate of `offset_mm` calculate `1000 × snapshot_m + delta_mm` in decimal, round half to even to six fractional digits of a millimetre and validate the resulting literal against the workspace. On any relevant change the host must invalidate the snapshot. Reobserve after a moving target changes. Offsets never follow a target implicitly.

### A displacement from a named point

`tool.move_mm(right,25)` moves relative to the tool's current position. `tool.move_from_mm(goal,right,25)` goes directly to a point 25 mm to the robot's right of `goal`. The latter uses **one reach** from the current pose. It never visits `goal` first. For a return without any offset, use `tool.reach(goal)`. Only use the names in this observation.

The catalog declares `op="reach"`, `frame="world"` and `direction_frame="body"`. Choose the unit vector along forward (+X), left (+Y), up (+Z), back (−X), right (−Y) or down (−Z). Rotate it about world Z by `scene.body_yaw_rad` at the snapshot. Multiply by the positive distance in millimetres. Apply the `offset_mm` rule above to the resulting world vector. The offset measures distance from the named point. The actual tool displacement can be longer. Preflight the full reach, including its trajectory and physical limits.

The [two encoder fixtures](ADAPTER.md#named-points-and-body-directions) face world +X, so right is −Y. The [X5 experiment](../integrations/robodojo/README.md) faces world +Y, so right is +X. A profile that omits the opt-in continues to reject this spelling.

For `timing="by_hold"`, `ms` reports the total at the default hold. RUA must explicitly select a hold. For `timing="fixed"`, omit the duration or use exactly the listed segment sum. Otherwise use `default_ms` when declared, within the action range and aligned to the device clock. See [contact and mobility](CONTACT.md) for the expansions.

With neither override, let `q` be the tick in ms (1 for a legacy tree without a clock). Choose `min(floor(max_ms/q) × q, ceil(max(800,min_ms)/q) × q)`. Reject an unusable grid. Never silently stretch an explicit time, shorten a requested batch to fit a deadline, change a side, clip a point or invent a gripper.

When a translation advertises `min_m`, its catalog entry includes `directions`, `min_mm`, `max_mm` and `tolerance_mm` together. The last three are the tree's metre values multiplied by 1,000. On [H1Hand Stand](SIMULATION.md#index-pad-motion) with `--fingertips`, `left.hand.index.move_mm(up,10)` expands to `.left.hand.index.move(up,10mm,hand,800ms)`. Check the frame on that exact action. `left.hand.move_mm(up,10)` uses the body frame and moves a different point.

### Above a point with one optional change of view

A request to move **above** a marker uses world +Z for either hand. Keep the marker, height and duration together. This [client helper](../rcl/locate.py) returns one existing compact command at a time. A driver needs a world reach and a clock. An optional look also needs body-frame translation and measured endpoints.

```text
left.tool.above_or_wait_mm(red_ring,220,800ms).look_once(back,60,640ms)
```

The host offers only complete calls within the current grant. Omit the suffix unless the viewpoint change is authorized. Use a single `Request` for a given instruction. Supply only unique, current target centers in `scene.objects`. Withhold a point if the views disagree. `calibrated` and `exposure` come from the sensing adapter. Neither is model output.

| Observation | Single returned command |
| --- | --- |
| Calibrated, named target present | `left.tool.offset_mm(red_ring,0,0,220,800ms)` |
| Calibrated, no point, first view, authorized suffix | `left.tool.move_mm(back,60,640ms)` |
| Missing calibration, no authorized look or second miss | `wait_ms(800)` |

```python
from rcl.locate import Request

line = "left.tool.above_or_wait_mm(red_ring,220,800ms).look_once(back,60,640ms)"
task = Request(tree, [line], request_id="look_1", exposure=frame_id, calibrated=ready)
step = task.select(answer, tree, exposure=frame_id, calibrated=ready)
```

Only `step.source` may go to normal preflight. If `step.kind == "look"`, use the original request ID for that move. Wait for the measured result and a **new** exposure. Call `task.after_look(current, exposure=next_id, calibrated=ready_now, receipt=result)`. It checks the move receipt and the actual positions. It returns one reach or a wait. Dispatch that next command under a different ID. A stale frame, changed instruction, failed motion or unknown outcome does not authorize a retry.

A streaming host can instead use `after_tracking` with a list of its own verified windows. Each record contains `request_id`, `before` (the opening snapshot), `source` (the compact look command), `start_ms` relative to the look, `ms` and `result="tracked"`. The host must authenticate and correlate the measurements before calling this interface. The helper rechecks the contiguous interval against the scene clock and checks the measured endpoint. Keep the request and the verified windows outside model control. Persist the dispatch in the host journal before sending it. The in-memory selection lock covers one object only. If a process loses that object, reconcile the prior dispatch before allowing new motion.

The [tests](../tests/test_locate.py) exercise simultaneous selection, changed receipts and a second missing position. With HumanoidBench installed, run `.venv/bin/python -m unittest tests.test_locate`. On Reach seed 106 with compensation, H1 and H1Hand tracked a point 60 mm above the goal in 9800 ms with endpoint errors of 12.4 and 16.7 mm. Both adapters advertised 50 mm tolerance. Disabling registration on the same openings produced two timed waits. These are scripted adapter checks.

#### Showing the available point requests

Use `task.describe()` to present the original grant. For example, a complete menu with two tools, eight marks, five heights and three durations uses two templates and three lists to represent 240 choices. The tool names and any optional look are literal. A camera name cannot replace a tool. Complete one template using only the entries for `TARGET`, `HEIGHT_MM` and `TIME`. The time entries already include `ms`. Pass the complete line to `task.select`.

```json
{"templates":["left.tool.above_or_wait_mm(TARGET,HEIGHT_MM,TIME)"],"TARGET":["blue_patch","red_ring"],"HEIGHT_MM":[180,220],"TIME":["800ms","1120ms"]}
```

Every combination shown must be authorized. For example, if only one of two marks allows a second look, the description returns `{"calls":[...]}` with the exact calls instead. Changing the description cannot change the original grant. Discovery is independent of the current visibility of a mark.

Hosts can explicitly accept a length written with its unit. For example, `task.match_mm("left.tool.above_or_wait_mm(red_ring,220mm,800ms)")` returns the offered line with `220`. The same option accepts `60mm` in the distance field of a granted `look_once`. Log the original answer, then pass the result to `task.select` with the current observation. Matching alone never reserves a step. The exact grant, duration suffix, freshness checks and motion limits still apply. No other units, conversions, whitespace within arguments or additional actions are accepted. The default `select` interface is unchanged.

#### Explain the selected branch

Keep the exact `step` returned by the host's `Request`. Call `task.explain(step)` to see which observation led to its command. In this example, a timed wait was part of the selected instruction.

```json
{"target":"red_ring","observation":"uncalibrated","after_look":false,"branch":"wait","command":"wait_ms(800)"}
```

`located` leads to `above`. `unlocated` can lead to one permitted `look` or the fallback `wait`. `uncalibrated` always selects `wait`. Resolving the new exposure sets `after_look` to true and replaces the earlier explanation. A step from another request, a copy or an old step cannot retrieve this decision.

The explanation describes the decision only. Compare the chosen target and timing with the instruction, then verify the actual command, measured duration and outcome using separate execution receipts. An incorrect target can still cause a well-tracked wait.

### Repeat a hand move or return to a point

A tool starts at 300 mm. A 25 mm forward request takes it to 324 mm. Moving back 25 mm now targets **299 mm**. Returning to the start targets **300 mm**. Run `python3 -m examples.repeat_motion` to see both commands on two in-memory arms with different encoders.

The optional client helper `rcl.move_reference.from_move(before, source, receipt, after, request_id=key)` accepts a single completed body-axis `move_mm` on a hand or tool. The requested length must exceed the device's tolerance. It verifies measured displacement against the same physical site in two world observations. It keeps the first point as well as the requested motion.

Planning passes an ordered subset of authorized calls to `movement.offer(after, calls)`. The operator receives `menu.describe()` and returns one listed label. Resolve it with `menu.bind(answer, latest_tree)` before ordinary preflight. The result is the original compact string. These labels have no meaning in the RCL parser.

| Reply | Eligible call on the same site |
| --- | --- |
| `select(repeat)` | Same requested direction, distance and duration in the **current** body axes |
| `select(opposite)` | Opposite direction with the same requested distance and duration |
| `select(start_position)` | `reach_mm` to the opening **world** position with the same duration |
| `select(wait)` | One explicitly offered `wait_ms` |

Check each candidate against the actual device before displaying the menu. For example, a 32 mm downward move from 1,038 mm can succeed but repeating it can cross a 980 mm floor.

```python
menu, refused = movement.offer(after, authorized).preflight(host)
label = choose(menu.describe(), refused)
source = menu.bind(label, host.observe())
```

`refused` maps original calls to geometry errors. A sole refused call yields `NO_CHOICE`. A stale or inconsistent check invalidates the entire menu. When a request cannot be fulfilled, the client can decline locally without sending a command. It must never substitute a wait or reverse direction. Always check the final selection again at dispatch.

For a label-only response, `menu.context(host.observe(), refused)` supplies the same measurements and available labels, plus refusal reasons such as `"unavailable": {"repeat": "LIMIT"}`. Give it the refusal map from that very preflight. The helper checks the snapshot and rejects overlapping or ambiguous labels. It cannot authenticate a device or a caller's refusal map. This form avoids putting an old line of executable code beside a list of labels. It adds no choices. A refused label still fails to bind.

For instance, a standing hand with relative moves alone cannot promise a return to a world position. A point return specifies neither orientation nor a reverse trajectory. An explicit `movement.after_wait(before, source, receipt, after, request_id=key)` can carry the reference across one verified wait. Build a new menu on that observation. A changed observation invalidates every previous binding.

#### Show the duration and tell the operator how to decline

The optional control view replaces `select(wait)` with the exact offered wait, such as `wait_ms(800)`. All other admitted moves retain their selectors. `reply_by_intent` shows each offered intent and each refusal returned by the same preflight. An unavailable repeat, for example, maps to `decline()`. No move is substituted. The mapping is identical for every task presented against that observation and menu.

```python
controls = menu.controls(host.observe(), refused)
view = controls.describe(host.observe())
# Present view to the operator. Check its answer against a current observation.
line = controls.bind(answer, host.observe())
```

Only an explicit `decline()` returns `None`. Record the refusal locally and dispatch nothing. An invalid answer or stale observation raises an RCL error. A valid nonempty result still needs permission, a matching snapshot and normal dispatch checks. A display cannot establish that an admitted motion matches a human request. Decide which actions to authorize independently.

#### Ask what the user meant before choosing a runnable action

Run `python3 -m examples.blocked_motion`. Two [in-memory arms](../examples/blocked_motion.py) each moved from 400 to 520 mm. Repeating the 120 mm rise would exceed their 550 mm limit. Both arms stayed at 520 mm for `intent(repeat)`. Only `intent(opposite)` sent them back down.

Keep the full, ordered set of authorized candidates on the host. An optional client view lets an operator name a request even when the device cannot perform it. Present only the request and this view to the operator. Keep the result of preflight with the host.

```python
from rcl.compact import COMPACT

full = movement.offer(after, authorized)
allowed, refused = full.preflight(host)
reply = choose_intent(request, full.intents(host.observe()))
latest = host.observe()
result = full.resolve_intent(reply, latest, allowed, refused)
if result.status == "selected":
    receipt = host.run(key, latest["snapshot"], result.source, syntax=COMPACT)
```

The candidate names are `intent(repeat)`, `intent(opposite)`, `intent(start_position)` and `intent(wait)` only where originally offered. They are client replies. Ordinary RCL programs cannot use them. A selected reply carries the original compact call. Check that call at dispatch and verify its receipt. A blocked reply carries its intent and geometry reason with no source. A voluntary `decline()` also has no source. Record either without a dispatch. Stop on stale state, invalid syntax or a mismatched preflight partition. If preflight refuses the entire set, stop on `NO_CHOICE`.

The host must keep its own authorized set and genuine preflight result. A caller cannot prove its permissions by returning these objects. The reader can still misunderstand the request and name a different, permitted action. Test that error separately.

##### Show the reference frame of each goal

`full.intents(tree, effects=True)` adds an `effects` mapping keyed by the exact offered replies. A repeat and an opposite move use the **current body frame** and the original commanded distance. The optional return refers to the recorded **world point** in `start_world_m`. A wait uses its own duration. A small tracking error or a change in heading can make these goals diverge. A move of 24 mm followed by an actual displacement of 23 mm illustrates the difference. Reversing the command still asks for 24 mm. Returning asks for the original point.

The mapping describes goals, including any the device will later block. It supplies no positioning authority or executable code. It never includes an entry for voluntary decline. Implementations must bind only the displayed intent, revalidate the observation and run the original preflight and receipt checks. No change to an actuator driver is required.

### Move only when a tag is present

For a request like “Raise the hand on the red side if you see red”, the operator can return `if_seen(red).move_mm(up,20,640ms)`. This optional client selector refers to the **current observation**. It never waits for a future event.

Use `rcl.cues.observe(tree, paths, vocabulary, exposure=id, readings=labels)` with a fixed set of eligible nodes. Show `view.describe()` to the operator. Before dispatch, call `view.resolve(reply, current_tree, exposure=current_id, readings=current_labels)`. Run `python3 -m examples.conditional_move` for [five outcomes](../examples/conditional_move.py).

| Current observation | Result |
| --- | --- |
| Exactly one hand has the tag | `matched` with the original method on that hand, e.g. `right.hand.move_mm(up,20,640ms)` |
| All hands observed and none has the tag | `skipped` with no source, no dispatch and no elapsed robot time |
| Any reading unknown, including when another node matches | `UNOBSERVED` |
| Several matches | `AMBIGUOUS` |
| Changed tree, exposure or valid reading | `STALE` |

If a request names **red**, a green tag in the image must not let the operator switch to `if_seen(green)`. Set `required_tag="red"` on **both** `observe` and `resolve`. Take the value from the request before reading the scene. A different tag in the reply gives `SCOPE`, even if red is absent. Omitting or changing this setting on resolution gives `STALE`. A tag outside the vocabulary gives `NO_REFERENCE`. With neither call scoped, any tag in the vocabulary remains a valid condition.

Use one compact method directly on the selected node. No chained calls, nested selectors, relative subpaths or completion markers. Check the selected command against its capabilities. If absent, require a valid call on every eligible node before reporting a skip. A misspelled tag is an error. Only use this form when skipping the action is acceptable. To handle an obligatory action, ask for more evidence when no node matches.

Only the resulting compact line can go through normal authorization, preflight and execution. A skip settles the condition alone. It supplies no hold, wait, motion receipt or task verdict. See [connecting sensors](ADAPTER.md#link-sensor-readings-to-peer-nodes).

### Select a condition before looking at the readings

For optional actions, a planner can see the instruction and `menu.choices()` before it sees the tags. The client checks one complete reply and keeps that choice. The observer supplies readings after selection. Resolve the original plan against the current tree and sample. The example uses fixed readings and a fixed operator reply. A live client must obtain and recheck its own sample.

```python
from rcl import MockRobot, cues

robot = MockRobot()
tree = robot.observe()
hands = ("left.hand", "right.hand")
words = ("red", "blue")
scope = {"required_tag": "red"}
menu = cues.offer(tree, hands, words, ["move_mm(up,20,640ms)"], **scope)
options = menu.choices()
plan = menu.select("if_seen(red).move_mm(up,20,640ms)", tree)

sample = dict(exposure="camera.42", readings={"left.hand": [], "right.hand": ["red"]})
view = cues.observe(tree, hands, words, **scope, **sample)
result = plan.resolve(view, robot.observe(), **scope, **sample)
assert result.source == "right.hand.move_mm(up,20,640ms)"
```

A menu contains the same choices for every reading, including absence. It checks all specified methods on every eligible part and offers up to 64 combinations of tag and method. Pass a list of target-free calls. The optional `required_tag` limits what the client accepts without revealing an answer in the choices. Keep it fixed at all three calls or omit it at all three. Without an independent constraint the planner can still misread the instruction.

`select` accepts a single exact choice with optional outer whitespace. It never accepts a direct path, an altered argument or an extra action. A new snapshot, peer set or vocabulary requires a fresh selection. Unknown and duplicate matches keep their original errors. Do normal device preflight and check permissions on the resolved line. No call above moves the robot.

### Move every matching part together

For “raise **all** hands marked red at the same time”, use a menu with `selector="each_seen"`. The default `if_seen` still requires a unique match. A reply cannot change the selector. An ordinary `view.resolve` accepts only `if_seen`. Use the saved plan for `each_seen`.

```python
from rcl import MockRobot, cues

robot = MockRobot()
tree = robot.observe()
hands = ("left.hand", "right.hand")
scope = dict(required_tag="red")
menu = cues.offer(tree, hands, ["red", "blue"], ["move_mm(up,20,640ms)"],
                  selector="each_seen", **scope)
plan = menu.select("each_seen(red).move_mm(up,20,640ms)", tree)
sample = dict(exposure="camera.43", readings={k: ["red"] for k in hands})
view = cues.observe(tree, hands, menu.vocabulary, **sample, **scope)
result = plan.resolve(view, robot.observe(), **sample, **scope)
assert result.targets == hands
assert result.source == "parallel(left.hand.move_mm(up,20,640ms),right.hand.move_mm(up,20,640ms))"
```

Offer at most four eligible parts. Every method must be legal on each part and on the whole group together, even when fewer parts turn out to match. Resolve the current subset again in sorted path order. A `GroupResolution` with `status="matched"` contains all the matching `targets` and one ordinary line. One match gives a single call. Two or more give one `parallel(...)`. With no matches, `status="skipped"`, `targets=()` and `source=None`. An unknown reading prevents the whole selection. Never keep just the visible subset. Submit at most one checked request for the entire group. The example above only constructs the proposal.

### Choose a response before moving

For “after this movement, advance every hand that rose at least 12 mm”, choose the response before the first command runs. Freeze the line, the exact opening and the threshold. A host may take the chosen line from the planner. It must supply the opening request ID itself.

```python
from rcl import cues
from rcl.move_reference import HeightPlan

opening = "parallel(left.hand.move_mm(up,26,800ms),right.hand.move_mm(down,26,800ms))"
menu = cues.offer(before, ["left.hand", "right.hand"], ["rose", "fell"],
                  ["move_mm(forward,24,800ms)", "move_mm(back,24,800ms)"],
                  selector="each_seen")
choice = menu.select("each_seen(rose).move_mm(forward,24,800ms)", before)
follow = HeightPlan(choice, opening, request_id="first", threshold_mm=12)

# After independent approval and execution of the opening
result = follow.resolve(receipt, current)
```

With measured changes of +26 and −26 mm, `result.source` is `left.hand.move_mm(forward,24,800ms)`. Two matches produce one parallel command. No match gives `None`. If the menu requires a particular tag, pass it again as `required_tag` at resolution. Use `if_seen` for a unique match.

To let a planner propose both lines in one reply, use `HeightPlan.read` **before** approving the first move. Here the host lets the planner choose which hand to raise. The host sets the 12 mm threshold and controls the two menus.

```python
other = "parallel(left.hand.move_mm(down,26,800ms),right.hand.move_mm(up,26,800ms))"
reply = opening + "\neach_seen(rose).move_mm(forward,24,800ms)"
follow = HeightPlan.read(reply, before, menu=menu, openings=[opening, other],
                         request_id="first", threshold_mm=12)
```

Supply 1–64 different opening lines. The reply must contain one offered opening and one offered condition, separated by LF or CRLF. One final newline and surrounding spaces or tabs are optional. On any error discard the whole reply. If accepted, check `follow.opening` against the same observation before dispatch, then call `follow.resolve(receipt, current)` as above. The reader never executes either line.

The opening must move every eligible part in one body-frame group for the full interval, with each distance above its adapter tolerance. Use the signed difference between the two world heights. Both boundaries are inclusive. The receipt must confirm the same endpoint displacement for every part. A changed instruction, stale observation or newly invalid menu stops the response. Only this checked transition bridges two snapshots. Ordinary selections remain bound to one. Always preflight and authorize the resulting command separately.

The optional host argument `delta_error_mm` on `HeightPlan` and `HeightPlan.read` defaults to 0, which compares the readings as reported. With a 12 mm threshold and `delta_error_mm=0.2`, a reported rise of 12.2 mm qualifies, 11.7 mm does not, and any reading from 11.8 mm up to but excluding 12.2 mm is uncertain. One uncertain part makes the whole response fail with `UNOBSERVED`. This differs from a confirmed skip. The rule applies symmetrically to falls.

[Adapter requirements](ADAPTER.md#carry-a-selected-call-across-a-measured-height-change) · [Tests](../tests/test_height.py)

### Ask for one step

After `body.stand()` succeeds, **observe again**. Look for `left.foot.step_mm` and `right.foot.step_mm` in that catalog. On the [G1 example](SIMULATION.md#stepping-on-g1), `left.foot.step_mm(forward,60)` moves the left ankle 60 mm along the initial body heading in 5,000 ms. It reserves `body`. A second line runs after landing. Always preflight the pair, even if each call is legal on its own.

An optional `landing` entry gives `min_swing_ms`, `settle_ms`, `min_lift_mm` and `max_drift_mm`. These are device guarantees checked on completion. The full tree and receipt use metres. A runtime can offer other forms of `step` without this extra evidence.

### A direction relative to the finger

A hand-frame `move` on a `finger` node with `min_m` MAY advertise a nonempty `direction_names` object. The same object appears on that finger's `move_mm` catalog entry. Each key maps to one member of the action's `directions`. These are the only keys.

| Key | Meaning |
| --- | --- |
| `toward_palm` | Toward the palmar side |
| `toward_back` | Toward the back of the hand |
| `away_from_middle` | Across the hand away from the middle finger |

If present together, the first two axes must be opposite. The third must be perpendicular to either of the others when present. Omit uncalibrated directions. The client must resolve each name against the chosen finger and snapshot before canonical validation. Unlisted names fail. Raw axes still work. Canonical `move` accepts raw axes only. The name changes no distance, timing, state check or lock.

For example, on the [H1Hand adapter](SIMULATION.md#index-pad-motion) with both pad options enabled, this line expands to two simultaneous moves on opposite hand axes.

```text
parallel(left.hand.index.move_mm(away_from_middle,6),right.hand.index.move_mm(away_from_middle,6))
```

## Bindings and checks

1. Read `rcl_observe()`. Call `rcl_catalog()` for the compact view. Verify `snapshot` and `profile` are the same. The catalog includes `syntax`, `tick_ms` and `calls` keyed by full name. A signature such as `left.tool.move_mm(direction,distance)` is a template. Replace only its arguments with literals.
2. Call `rcl_check(snapshot,source,syntax="compact/0.4",preview=true)`. A valid compact reply includes `planned_ms` and the exact canonical source the host checked. Optional `preview` lists groups with `start_ms`, `duration_ms` and `actions`. Effects use explicit fields such as `delta_mm` with its frame, `xyz_mm`, `closed_pct`, `degrees`, `xyzw` or `at_group_start`. Timing is nominal. A preview has no sensor readings.
3. Optionally call `rcl_compare(snapshot,source,reference,syntax,reference_syntax)`. Both plans are preflighted without motion. The reference inherits the source syntax unless specified. `match` requires identical compiled groups, targets, actions, modes, durations and values, ignoring order **inside** parallel groups. The check compares unrounded IR fields. A named reference differs from a literal even if their current positions agree. `different` reports the first zero-based step and changed fields. `rejected` names the failing side. This is a structural check, with no authorization or automatic rewrite. Two plans can agree on a mistake.
4. Dispatch the original source with `rcl_run(request_id,snapshot,source,syntax)`. Retry a timed-out request with the **exact same** ID, snapshot, syntax and source. A changed input under that ID returns `ID_CONFLICT`. A fresh ID on a stale observation returns `STALE`. Observe again after execution, including a failed or interrupted batch. Assess the actual task independently of the motion receipt.

The Python `Session` methods drop the `rcl_` prefix and take optional arguments by keyword. The JSON Lines service uses `method` and the same field names. Errors include `SYNTAX_VERSION` for an unknown dialect, `ARITY` for missing or extra arguments, `UNIT` for an incorrectly typed number and Core capability errors. There is no fallback parser.

### Rejected previews

On rejection `preview=true` may add `diagnostic` alongside the original `error`. A singleton `parallel` group still fails the entire batch with `SYNTAX`. The reference host reports `rule="PARALLEL_WIDTH"`, `actual=1`, `minimum=2`, `maximum=4` and a message. Read the instruction to determine whether to write a single call directly or restore an omitted simultaneous action. Never guess, remove a wrapper automatically, or dispatch a partial batch. Recheck the whole revised program. Plain checks, comparisons and run receipts keep the original error. Source locations use one-based lines and columns. CR, LF and CRLF each count as one line ending.

## Implement once

Hosts can use [`expand(source, tree)`](../rcl/compact.py) to produce type-checked canonical source. An offline expansion only checks the public tree. A live host must also check freshness, call the driver's preflight and recheck at dispatch. Backends implementing [`Adapter`](../rcl/adapter.py) already inherit this behavior. Keep controllers independent of the model's token rate.

```rclc
tool.offset_mm(goal,5,-20,15)
tool.gripper.curl_pct(60)
```

For the arm fixture the target starts at (400, 50, 300) mm. The first call resolves to (405, 30, 315) mm. The two sequential groups require 1,600 ms. The [MCP client](../examples/compact.py) checks the program against an independently supplied point, reads the two measurements, then verifies a retry causes zero additional motion.

```bash
python3 -m examples.arm tree --model counts > arm-tree.json
python3 -m rcl.conformance arm-tree.json --emit-catalog arm-catalog.json
python3 -m rcl.conformance arm-tree.json examples/arm.rclc --syntax compact/0.4 --catalog arm-catalog.json
python3 -m examples.arm check examples/arm.rclc --syntax compact/0.4 --preview
.venv/bin/python -m examples.compact --model counts
.venv/bin/python -m examples.compact --model mm
```

The last two commands require the [simulation setup](SIMULATION.md) for MCP. See [syntax tests](../tests/test_compact.py), [review tests](../tests/test_preview.py) and the [operator study](../integrations/rua/PROTOCOL.md).

## Test a third-party catalog

Use `--emit-catalog` to create a reference result in a new file. For an independent implementation, pass its actual `rcl_catalog` response to `--catalog` along with the matching `rcl_observe` result from the **same session and snapshot**. Separate CLI processes start fresh sessions. Add `--schema` for the [JSON Schema](../schemas/catalog.schema.json) checks. The offline checker never dispatches motion.

The `calls` map must have exactly one entry for each applicable compact spelling of every enabled tree action. Omit disabled and unavailable actions. Omit standalone `wait_ms` and raw `path`. A calibrated path can expose `approach` or `sweep`. Both require `timing="fixed"`, and `sweep` also requires `batch="alone"`. Include the Core `op`, ordered `args` without duration, complete `signature` without spaces, default integer `ms`, set of `locks` without duplicates, and `frame` if the capability declares one. Copy `profile` and `snapshot` exactly and include `syntax` and `tick_ms`. See [catalog tests](../tests/test_catalog.py) for missing names, altered units, incorrect timing and stale observations.

## Generate examples for this device

A client can turn the public tree into [checked call examples](../rcl/usage.py) without loading a driver. Run the following after saving `arm-tree.json` above.

```bash
python3 -m rcl.conformance arm-tree.json --emit-examples arm-examples.json
```

`rcl.usage.examples(tree)` returns `syntax`, `profile`, `snapshot` and a map named `examples`. Each key is a full catalog path. For instance, `tool.offset_mm` can map to `tool.offset_mm(goal,5,-20,15,800ms)`. Each value is an **individual illustration** that passes public expansion and validation for that snapshot. The helper never dispatches motion, calls driver preflight or receives a user instruction. Keep it separate from the normative catalog.

An implementation may choose different example values. The reference uses an advertised direction and limit, an observed object ID or site when available, and an explicit default duration on the device time grid. Only samples passing all public checks appear. An empty scene omits point-name examples. A tight clock may remove a sample even when the capability is available for a shorter, explicitly timed request. Missing examples do not disable capabilities. Recompute after observing a new snapshot. The operator must choose the actual arguments from the request, preflight the **whole** program and keep any required independent comparison. Never concatenate the examples and execute them.

The [visual operator](VISION.md) accepts `--guide examples` for Reach and Push. Its optional `--retry-examples` asks for one new draft on a rejected call. This is distinct from retrying a transport timeout, which requires an identical request.
