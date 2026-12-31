# Connecting RUA to a robot

**English** · [简体中文](AGENT.zh-CN.md) · [Compact syntax](COMPACT.md) · [Implement a device](ADAPTER.md) · [Visual operator](VISION.md)

Give RUA an observation, a task and a list of actions it can take **now**. RUA supplies the source. The client owns the session, snapshot, request IDs, attempt budget and decision to dispatch. The robot owns its control loop and reports what it measured. A task evaluator can still fail a perfect movement if RUA reached the wrong object.

## Try two kinds of retry

Run this from the repository root with Python 3.10+. It uses two in-memory drivers and two scripted drafts. It needs no model or simulator installation.

```bash
python3 -m examples.recovery
```

The request is “raise the tool 4 cm in 800 ms, then close halfway in 800 ms.” The initial draft ends the first line with `40,800)`. The device rejects it with `ARITY` at zero ticks. The last argument needs a time unit. Here is the corrected draft.

```rclc
tool.move_mm(up,40,800ms)
tool.gripper.curl_pct(50)
```

The [example](../examples/recovery.py) checks the new draft against an independent reference. Then it deliberately loses the execution reply and repeats the **same** request in the **same** session. Both the millimetre and encoder drivers return the following measurements.

| Driver response | Measured rise | Final closure | Elapsed | Extra ticks from retry |
| --- | ---: | ---: | ---: | ---: |
| Full travel | 40 mm | 50% | 1,600 ms | 0 |
| 80% of travel | 32 mm | 0% | 800 ms | 0 |

The second driver stopped at `OUT_OF_TOLERANCE` before closing. Its 32 mm of travel remain in effect. A repeated relative move under a new ID could raise the tool too far. Recovering the failed receipt is a successful transport recovery.

## One decision over MCP

Use [one server session](ADAPTER.md#3-connect-rua) for all calls. The [compact MCP client](../examples/compact.py) runs a checked example. The [visual client](../examples/vision.py) asks a local model for its draft. The following steps apply to both.

1. Read `rcl_observe()` and `rcl_catalog()`. Require the same snapshot and the advertised `compact/0.4` syntax. Inspect enabled node paths, units, frames, ranges, locks, clock and measured state. For visual decisions read `rcl://camera/{snapshot}` if available. Discard inconsistent views.
2. Show RUA the instruction, relevant readings, last receipt and complete callable paths. Ask for one bounded batch. Reserve `parallel(...)` for explicitly simultaneous actions on disjoint resources. End a batch wherever a new measurement can change the next action.
3. Send `rcl_check(snapshot,source,syntax="compact/0.4",preview=true)`. Inspect the expanded effects and timing. With an independent expectation, use `rcl_compare` as well. A mismatch needs review. A valid preview reserves no resources.
4. If execution is authorized, retain the exact request and call `rcl_run(request_id,snapshot,source,syntax="compact/0.4")`. For a new dispatch allocate a fresh ID. Serialize calls. Record the response and read a new observation. Match the request ID, before and after snapshots, reports, elapsed time and remaining budget.
5. Evaluate the task independently. When gripping, check the named load, obstruction, lift and release separately. When driving, check the route, contacts and time at the destination. Keep hidden scoring data out of the model's prompt.

| What happened | How the client responds |
| --- | --- |
| A local form or `rcl_check` was rejected before dispatch | Inspect the error and instruction. A new draft must pass all checks on the current observation. An unchanged invalid draft buys no motion. |
| `rcl_run` returned `rejected` | Record the refusal under that ID. Check why. A corrected request needs a new ID. Refresh stale observations. |
| The response to `rcl_run` is unknown | Only retry the exact ID, snapshot, syntax and source in the same surviving session. This can execute the command if it never arrived. Do not authorize further work while identity or state is uncertain. A reset or replacement server cannot recover an in-memory receipt. |
| A receipt says `failed` or `interrupted` | Keep measured effects. Discard any unexecuted tail. Observe before replanning. On an ambiguous device fault defer to the device owner. |
| A user changes the task | Discard old drafts and recheck the prefix already completed. An explicit owner [withdrawal](ADAPTER.md#withdrawing-control) blocks new groups. It cannot interrupt an admitted group. |

## Which language does the receiver understand?

| RUA output | Receiver | What goes to the device |
| --- | --- | --- |
| `left.hand.move_mm(up,40)` | Compact host | One checked displacement |
| `@other.hand.index.move_mm(up,6)` | [Peer selector](#the-same-hand-or-the-other-hand) | One offered compact motion on the explicitly paired side |
| `wait_remaining()` | Compact host when explicitly enabled | Final hold for the measured time left in the task |
| `body.visit(@red,@blue)` | Optional [visit client](../rcl/visit.py) | One `body.go(id)` at a time, with fresh sign bindings |
| `tool.transfer(a,spare,b,home_a,a,home_b)` | Optional [transfer client](../rcl/transfer.py) | Six separately checked picks and releases |
| `tool.apply(transfer,@blue,@red,p,q)` | Optional [pattern client](../rcl/macro.py) | Resolve cubes and pads by role, then check and dispatch each pick and release |
| `tool.resume(stack)` | Optional [continuation client](../rcl/resume.py) | After verified release, pick the other cube and place it on the first |
| `tool.expect_pickups()` | Optional [planning check](CONTACT.md#require-an-exact-pickup-order) | Refuse any proposed pickup. An explicit wait is still a separate call. |
| `scan(2,left,right,red,1000,blue,400)` | Optional [scan client](../examples/scan_client.py) | One press series per panel, with a fresh reading after release |

Offer only the forms you implement. Expand client calls before sending them to a compact host. In the `apply` example, [two different spellings](RSI.md#accepting-equivalent-names-on-a-fresh-table) may name the same action on one observation and different actions on another. Bind every argument against the current tree. Never infer a missing action from a rejection. Read the [contact and mobility contracts](CONTACT.md) for binding, measurement and error rules.

## The same hand or the other hand

An optional [peer selector](../rcl/peers.py) gives a client two names in a single decision. `@same` is the root established by prior evidence. `@other` is its unique counterpart in a pair chosen by the application. The paths must be present, disjoint and have the same role. Pick any two compatible roots, such as two hands, two grippers or two sides. Keep the original offer with the request and give RUA only the description. If a movement had several participants or the pairing is ambiguous, ask for an explicit target.

```python
from rcl import MockRobot, peers
from rcl.compact import COMPACT
from rcl.receipt import verify_success

robot = MockRobot()
first = robot.observe()
source = "left.hand.index.move_mm(up,6)"
receipt = robot.run("first", first["snapshot"], source, syntax=COMPACT)
current = robot.observe()
verify_success(first, source, receipt, current, request_id="first", syntax=COMPACT)
origin = receipt["reports"][0]["action"]["target"].split(".")[0]
counterpart = {"left": "right", "right": "left"}[origin]
options = peers.offer(current, origin, counterpart, [
    "left.hand.index.move_mm(up,6)",
    "right.hand.index.move_mm(up,6)",
    "wait_ms(800)",
])
print(options.describe())
answer = "@other.hand.index.move_mm(up,6)"
bound = options.bind(answer, robot.observe())
assert bound == "right.hand.index.move_mm(up,6)"
print(robot.check(current["snapshot"], bound, syntax=COMPACT))
```

Here the example supplies the second answer and stops at preflight. In an agent, take the answer from RUA and send the bound compact call with the original snapshot and a fresh request ID. The [tests](../tests/test_peers.py) exercise both humanoid and dual-arm trees. A customer adapter needs only its usual observation, capability checks, dispatch and measured receipt.

The client accepts 1 to 128 literal options, each a single compact motion rooted in the pair or a `wait_ms`. It validates those options on the current tree. Settlement of a prior movement does not grant future permission. A changed observation, even with a reused token, invalidates the offer. Never substitute these names inside arguments. Direction and distance are explicit for each option. For example, on a device with anatomical directions, the two sides can map the same named direction to different axes. Preserve the chosen option and recheck it at the device.

## A short prompt for a compact writer

The client supplies a validated catalog for this turn. For the default `rcl` syntax, use the [Core profile header](../SPEC.md) instead. The [same goal selection code](../examples/rua.py) works on an arm or a humanoid.

```text
Read the current measurements and remaining time. Choose only enabled paths in this catalog.
Copy the full name including side and part. Use the unit in the call name.
Separate sequential actions with a newline. Use parallel(...) only for simultaneous starts.
Stop the batch where a new measurement could change the next decision.
If rejected, check the error and original request before writing a new draft.
Leave request IDs, retries and dispatch to the client.
```

## Legacy humanoid example

For the [0.1 mock](MOCK.md), a hand and its index finger share resources. Raise the hand before curling the finger.

```rcl
rcl("humanoid/0.1")
  .left.hand.move(up, 8cm, body, 700ms)
  .left.hand.index.curl(50%, 300ms)
```

On `dex` this takes 1,000 ms. On `grip` the individual index finger is missing. Preflight rejects the entire program with `NO_TARGET` before the hand moves. Closing the entire hand would satisfy a different request.

```python
from rcl import MockRobot

robot = MockRobot("dex")
tree = robot.observe()
source = 'rcl("humanoid/0.1").left.hand.move(up, 8cm, body, 700ms)'
preview = robot.check(tree["snapshot"], source)
if preview["status"] == "valid":
    result = robot.run("lift-1", tree["snapshot"], source)
    latest = robot.observe()
    print(result["status"], result["reports"], latest["snapshot"])
```

The [feedback example](../examples/feedback.py) recomputes a bounded correction from the measured height.
