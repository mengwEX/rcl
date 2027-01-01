# Run RCL in simulation

[README](../README.md) · [简体中文](SIMULATION.zh-CN.md) · [Adapter guide](ADAPTER.md) · [Evaluation](EVALUATION.md)

The backend uses [MuJoCo](https://mujoco.readthedocs.io/en/stable/overview.html) through an unmodified [HumanoidBench checkout](https://github.com/carlosferrazza/humanoid-bench/tree/cb1189039151c8aadaaa987b442da54383c87fab). It calls Gymnasium's reset and step methods. One control tick advances ten 2 ms physics steps. The 50 Hz controller keeps running through waits. The benchmark clock pauses between calls, so elapsed simulation time excludes RUA reasoning and transport latency.

## Installation

Tested on Linux x86_64 in WSL with CPython 3.12 and CPU inference. Git, Bash and uv are recommended. Without uv use Python 3.12 with venv and pip available. Run commands from the repository root.

```bash
bash scripts/setup-sim.sh
source .venv/bin/activate
python -m unittest discover -v
```

The script installs dependencies in `.venv` and fetches the exact upstream commit into `.external/humanoid-bench`. To reuse a checkout, export `RCL_HB_PATH` as an absolute path before setup and keep it set while running the simulator. The version must match the script. These directories are omitted from the repository. See [dependency versions](../requirements-sim.txt) and the [initial manifest](../results/holdout/manifest.json). Core and bench-arm examples use only the standard library. Optional tests skip if their dependencies are missing.

## Interactive operation

Each CLI invocation creates a new session. Use `serve`, the MCP service or one Python object to keep a session alive. Seeds are unsigned 32-bit integers. The initial pose and task sampler use separate random generators, both seeded by the adapter.

```bash
python -m rcl.sim tree --task stand --robot g1 --json > g1-tree.json
python -m rcl.conformance g1-tree.json examples/sim/fingers.rcl
python -m rcl.sim check examples/sim/fingers.rcl --task stand --robot g1
python -m rcl.sim run examples/sim/balance.rcl --task stand --robot h1
python -m rcl.sim run examples/sim/gesture.rcl --task stand --robot h1hand
python -m rcl.sim run examples/sim/reach.rcl --task reach --seed 106 --compensate
python -m rcl.sim serve --task push --seed 805
```

In `serve`, send one JSON object per line. Start with `{"method":"observe"}`, then send `{"method":"check","snapshot":"…","source":"…"}`. Change the method to `run` and add a unique `request_id` to dispatch. `{"method":"scene"}` returns only sensor data. Use the literal snapshot from the same running process. CLI exit codes are 0 for success, 2 for rejection, 3 for failed motion and 4 for interruption. A terminal task score is independent of that code.

```python
from rcl.sim import Humanoid

with Humanoid("reach", "h1hand", seed=106, compensate=True) as robot:
    for i in range(2):
        tree = robot.observe()
        source = 'rcl("humanoid/0.2").left.hand.reach(goal,10000ms)'
        assert robot.check(tree["snapshot"], source)["status"] == "valid"
        result = robot.run(f"batch-{i}", tree["snapshot"], source)
        print(result["status"], result["episode"]["passed"])
        if result["episode"]["passed"] is not None:
            break
```

The standalone [MCP client](../examples/mcp_operator.py) records observe/check/run messages in a **new** log file. Use the [RUA example](../examples/rua.py) for automatic discovery or the [visual operator](VISION.md) to turn a sentence and a current camera frame into a program. The [adapter guide](ADAPTER.md#3-connect-rua) includes a client configuration.

```bash
python -m examples.mcp_operator --task push --seed 805 --log runs/operator.jsonl
python -m benchmarks.replay --manual results/manual/push-805.jsonl
python -m benchmarks.replay h1hand/push/recover/102
python -m benchmarks.replay --from-dir results/paths h1hand/push/packed/309
python -m benchmarks.replay --from-dir results/portable g1/stand/portable/500
```

The replayer executes archived source in order after a new reset. It checks the initial scene, each status, elapsed time, report, error and episode state. Snapshot tokens are regenerated. This comparison is exact. A different CPU math library, package version or upstream revision can lead to numerical divergence. Report the environment and first mismatching field if it does.

### Manual run on seed 805

Enter these four lines separately in the MCP client. They reproduce the [recorded operator session](../results/manual/push-805.jsonl). They are specific to this seed. Inspect the refreshed scene after each line.

```text
rcl("humanoid/0.2").left.hand.reach(36cm,-20cm,1.11m,world,500ms)
rcl("humanoid/0.2").left.hand.path(world,via(65cm,-20cm,1.06m,1000ms),to(69cm,16cm,1.06m,1300ms))
rcl("humanoid/0.2").left.hand.path(world,via(55cm,8cm,1.12m,240ms),via(54cm,33cm,1.12m,240ms),to(74cm,49cm,1.12m,240ms))
rcl("humanoid/0.2").left.hand.path(world,via(98cm,39cm,1.12m,400ms),via(104cm,33cm,1.03m,600ms),to(72cm,14cm,1.03m,1160ms))
```

Batch 1 moves into position. Batch 2 pushes past the goal and misses its hand endpoint. Batch 3 repositions around the measured box and also misses its intended endpoint. Batch 4 reaches the task goal while its hand path is in progress. The episode terminates after 244 ticks. This does not establish that the box would remain in the circle.

## Track both hands during a G1 wait

One hand can move while the other hand finishes a command. On balanced G1 Stand, `--hold-hands` (Python `hold_hands=True`) uses both measured hand positions at the beginning of a wait as controller targets. Adjacent waits keep the same reference. A later movement controls its arm again. Reset clears the reference. The simulator still integrates physics at every tick. Other modes and the default controller are unchanged.

```bash
printf '%s\n' 'body.stand(2000ms).right.hand.move_mm(down,24,800ms).wait_ms(800)' |
  .venv/bin/python -m rcl.sim run - --robot g1 --task stand --seed 65203 \
    --syntax compact/0.4 --hold-hands
.venv/bin/python -m unittest tests.test_wait
```

On seed 65203, during the final 800 ms, the left hand peaked 28.32 mm away from its starting point with ordinary waiting and 2.91 mm away with feedback. The right hand went from 3.06 to 2.79 mm. The test checks a split wait and a subsequent movement too. Use the [drift check](ADAPTER.md#check-for-motion-while-waiting) to decide whether a particular hold is acceptable.

Watch the [18-second replay](../media/hand-wait.mp4) of the two probes in the [measured condition study](VISION.md#keep-the-requested-condition-when-it-is-absent). The full-body camera shows ordinary waiting. Two close-ups compare the same hand with ordinary waiting and with position feedback. The ring marks its position at wait onset. The graphs use all 40 samples per wait and the upper numbers show the running peak. The camera projection can hide depth. The curves measure three-dimensional displacement. The probes are independent of the operator's choices.

```bash
MUJOCO_GL=egl .venv/bin/python -m integrations.rua.wait_video /tmp/g1-hand-wait.mp4
```

Choose a new output path. Add `--zh-font PATH` with a local Chinese font for Chinese labels, or use `--preview` and a new directory for eight frames.

### Check hand rotation too

Use `--hold-hand-poses` (Python `hold_hand_poses=True`) in place of `--hold-hands` for the G1 Stand exercise above. During each wait the controller uses the measured positions and orientations of both hand sites at the start of waiting. It balances the errors with a damped least-squares update on five arm joints. Rotation is a soft objective. The original per-update limits remain in force. The next non-wait group clears the orientation targets.

The [test plan](../benchmarks/PROTOCOL.md) uses four development starts and [96 separate runs](../results/motion/hand-wait) on each controller. Each row below counts an entire sequence, including the next movement. Both hands must stay within 15 mm and 3° of their respective references at every 20 ms sample. The robot must also stay upright with double support and sufficient head height. This is a local test of the adapter, with no language model in the loop.

| Controller | 800 ms | 2,400 ms | Total | Peak mm, median / max | Peak degrees, median / max |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordinary | 42/48 | 40/48 | 82/96 | 2.98 / 42.35 | 0.39 / 5.70 |
| Position | 45/48 | 43/48 | 88/96 | 0.95 / 3.61 | 0.33 / 5.44 |
| Position and orientation | 48/48 | 47/48 | 95/96 | 0.75 / 2.16 | 0.23 / 3.70 |

The pose option gained 13 cases over ordinary waiting and 7 over position feedback. It lost none. All three kept support and completed all following commands. At seed 65523 the right hand moved forward 16 mm over one second. During the 2,400 ms wait a hand rotated 3.70°, the remaining failure. The pose option met the criteria for this exercise. Ordinary waiting remains the default.

A smaller peak can still involve extra travel. The table shows the largest single 20 ms changes and the travel beyond straight endpoint separation or shortest rotation. For each quantity take the larger value across hands in each run.

| Controller | Largest step mm / ° | Extra mm, median / max | Extra degrees, median / max |
| --- | ---: | ---: | ---: |
| Ordinary | 1.025 / 0.154 | 1.64 / 58.02 | 0.25 / 8.44 |
| Position | 0.591 / 0.157 | 1.98 / 13.22 | 0.20 / 9.64 |
| Position and orientation | 0.584 / 0.125 | 1.90 / 9.48 | 0.30 / 6.77 |

Median extra angular travel increased with the pose option. `audit` computes these measures from recorded samples. `replay` also regenerates the measurements in MuJoCo. Add `--development` to either command for the four tuning starts.

```bash
python3 -m benchmarks.hand_wait audit
.venv/bin/python -m benchmarks.hand_wait replay
```

## Stepping on G1

The optional [G1Steps driver](../rcl/sim/walking.py) runs a placement exercise inside the unmodified G1 Stand environment. Use the usual simulator installation. The default Stand driver and upstream reward are unchanged.

```bash
python -m examples.walk
python -m benchmarks.walking audit
python -m benchmarks.walking replay
python -m benchmarks.walking run --out runs/steps.jsonl.gz
```

Stand for 1.2 s and refresh the catalog. Either foot can step 20–80 mm forward or back in 5 s on the flat floor. Check the whole proposed batch. This calibration accepts at most 110 mm fore-aft separation and 200–290 mm lateral separation. An instruction changed 2.4 s into the first swing sequence in [the example](../examples/walk.py) cancels the next step after the current foot lands. The controller finishes the remaining 2.6 s of that group. A planning update is unsuitable as an emergency stop.

The [controller](../rcl/sim/gait.py) bends the knees, transfers weight, lifts and advances one ankle, then restores double support. It tracks the mass centre, pelvis and both feet with joint torques, recomputing forces every 20 ms. Only `env.step` advances the unmodified simulator. Positions, contacts and leg limits are sampled after integration. A control interval contains ten physics steps. This exercise covers short placements on one simulated model. It does not test terrain, obstacles, running or real hardware.

In [48 new starts](../results/walking/g1.jsonl.gz) (63200–63247), each 20 s episode used three steps, then a 3.8 s hold. The first two steps were sent in a single batch. Three patterns were crossed with both starting feet, both directions and 20/40/60/80 mm. **144 of 144 steps** passed the [measured landing checks](../SPEC.md#measured-foot-placement). Peak endpoint error was 1.86 mm, peak stance drift 1.35 mm and the smallest peak lift 29.91 mm. Every landing held both feet in tolerance for at least 2.08 s. The largest normalized command was 0.551 or less. Minimum sampled leg joint margin was only 0.00235 rad. These narrow margins are a reason to test other models separately.

`audit` recomputes the published step reports from the traces without a simulator. `replay` also re-executes the commands from their seeds and checks observations, contacts, bounds and measurements. These are scripted placements and carry no RoboDojo score.

### Refer to the last completed step

The optional [step reference](../rcl/step_reference.py) checks a completed step before naming the feet and directions for a follow-up. Keep the original compact program, request ID, receipt and observations from the same session. A new instruction may have cancelled an unstarted second step. A partial swing, a wait, multiple completed steps or missing contact evidence cannot supply this reference.

```python
from rcl.step_reference import from_landing

last = from_landing(before, source, receipt, after, request_id=request_id)
menu = last.offer(after, authorized_calls)
choices = menu.describe()
# If the left foot stepped back, @same means left.foot and opposite_way means forward.
next_source = menu.bind("@same.step_mm(opposite_way,50)", after)
```

The example requires an offered 50 mm forward step on that foot. Only displayed calls can be selected. An offered wait stays literal. To retain just steps with the previous requested length and any wait, set `same_distance=True` when the caller explicitly specifies that constraint. This uses the requested distance, not the measured displacement. The adapter still checks and executes the resolved compact command on the current observation.

Directions use the current body axes. Reversing a step is a new motion with its own tolerance and contact checks. It cannot guarantee return to the original world position.

## Index pad motion

Try `left.hand.index.move_mm(up,10)` after `body.stand(2000ms)` on H1Hand Stand with `--fingertips`. This optional adapter tracks a fixed vertex on each distal collision mesh and controls the finger's base joints every 20 ms. The measured site is a point on the simulated pad. The test involves no object contact.

The hand's forward axis points along the open fingers. In the local frame `up` points toward the back of the hand and `down` toward the palm. The opening palms face upward, so local `up` can move toward the floor. To spread the index away from its middle finger, use `right` on the left hand or `left` on the right. Read `directions` on each call. The adapter maps the palm body's +Z, +X and +Y axes to forward, left and up.

- The calibrated range is 4–12 mm per move in 600–1,600 ms. The default is 800 ms. The measured error limit is 1.5 mm. A finger move holds the whole hand lock. The [example](../examples/sim/index.rclc) moves the two index pads together, reverses both and spreads them.
- Allow 2 seconds to settle. At each group start the adapter checks standing posture, support from both feet, a released tendon, knuckle posture and projected joint limits. A curled index may return `UNREACHABLE`. Open it and observe again. A later group can fail after an earlier one completed.
- The receipt measures motion in the opening axes. The hand site is the benchmark's `left_hand` or `right_hand` point. Measure drift of that point separately. For an additional check subtract the finger's two local `position_m` readings, each relative to its own palm pose. These measurements can differ when the hand moves.

```bash
python -m rcl.sim catalog --task stand --fingertips
python -m rcl.sim run --task stand --fingertips --syntax compact/0.4 examples/sim/index.rclc
python -m examples.mcp_operator --task stand --seed 0 --fingertips --syntax compact/0.4 --program examples/sim/index.rclc --log index.jsonl
python -m benchmarks.replay --manual index.jsonl
python -m benchmarks.index_pad replay
python -m benchmarks.index_pad replay --rotation
```

### Two paired control tests

The [script](../benchmarks/index_pad.py) uses seeds 0–3 for development. Each new seed starts two sequences. Each contains three separate parallel requests covering opposite directions, recovery and spreading at 4 and 12 mm. Each request uses a new observation, even after an error. Both variants start at the same measured pose. A pair passes only if both pads meet tolerance. These are scripted movements on the unmodified simulator. They do not test language understanding or the full Stand task.

| Test | Passed pads | Both pads in range | All three requests | Median hand drift | 95th percentile endpoint error |
| --- | ---: | ---: | ---: | ---: | ---: |
| [62800–62823](../results/fingers/index.json), arm feedback off | 252/288 | 108/144 | 15/48 | 1.222 mm | 1.946 mm |
| Same starts, hold the hand site | 288/288 | 144/144 | 48/48 | 0.148 mm | 1.012 mm |
| [62824–62847](../results/fingers/rotation.json), hold the hand site | 288/288 | 144/144 | 48/48 | 0.154 mm | 1.042 mm |
| Same starts, also stabilize hand rotation | 288/288 | 144/144 | 48/48 | 0.193 mm | 1.013 mm |

Holding the hand site recovered 36 pairs with no losses. In 35 of its 288 moves the local displacement still missed by more than 1.5 mm. The second test added a virtual reference on the palm and gave 35% weight to a target following the moving hand. On those new starts simultaneous passes in both frames rose from 257 to 288. Peak local error fell from 2.280 to 1.127 mm. Median hand drift rose by 0.039 mm. This second controller is used with `--fingertips`. Each variant kept both feet in contact at all 6,240 sampled motion ticks per test.

To use anatomical directions, enable `--finger-names` together with `--fingertips`. In this configuration both index pads advertise `toward_palm` as `down` and `toward_back` as `up`. For `away_from_middle` the left index advertises `right` and the right index advertises `left`. The [same program](../examples/sim/finger-names.rclc) works over MCP with those two flags.

```bash
python -m rcl.sim run --task stand --robot h1hand --seed 63400 --fingertips --finger-names --syntax compact/0.4 examples/sim/finger-names.rclc
```

### Copy a measured finger movement after a delay

Run `.venv/bin/python -m examples.pad_copy`. The [example](../examples/pad_copy.py) verifies a single finger translation, carries the reference through ten 80 ms waits and offers two distances on the other finger plus a wait. The following answer selects the earlier anatomical direction and measured travel.

```python
from rcl.pad_reference import from_move

last = from_move(before, source, receipt, after, request_id="open")
# For each intervening wait, replace last with last.after_wait(...).
menu = last.offer(after, "right.hand.index", authorized_calls)
next_source = menu.bind("@other.move_by(same_way,measured)", after)
```

Use the observation at the end of the last verified wait, or the one immediately after the move. `@same` and `@other` name the two finger paths. `requested` copies the argument. `measured` copies displacement projected onto the original axis, rounded to 0.001 mm. The target finger supplies its own mapping for `same_way`. The two labels can select one command when distances coincide. `relative=False` shows literal direction names. `same_direction=True` removes other directions only when the caller imposes that restriction.

At seed 63601 the left index received 6 mm away from its middle finger and traveled 6.182 mm along that axis. The right index received 6.182 mm and traveled 6.269 mm. The local axes were `right` then `left`. Both passed the device tolerance. These are scripted choices in free space. The client returns one original offered command. The host still checks the current observation and posture before motion.

### Replacing a two-finger command

With `Humanoid("stand", "h1hand", fingertips=True, interrupt_pads=True)`, a new owner instruction can interrupt an equal-duration pair of pad translations between 20 ms references. During subsequent waits the controller targets the measured positions at interruption until a new action starts. The default policy completes the active group. See the [driver contract](ADAPTER.md#check-for-replacement-between-references) and the [protocol](../benchmarks/PROTOCOL.md#superseding-an-h1hand-index-movement).

We changed the request at six points in an 800 ms two-finger movement, then waited until the original program would have ended. A pair passes the drift check when **both** pads stay within 1.5 mm of their measured world positions at the change throughout the next 800 ms. We sampled at 50 Hz. The time column measures extra simulated time spent on the old request after the signal. Transport and language understanding are outside the test.

| [18 new starts](../results/fingers/revision-test.json.gz) | Within limit | Median / max drift | Median / max extra time |
| --- | ---: | ---: | ---: |
| Finish current group | 13/108 | 2.942 / 10.742 mm | 400 / 780 ms |
| Check every tick and hold on interruption | 92/108 | 0.729 / 2.286 mm | 0 / 0 ms |

All 90 early changes met the limit with per-tick checks. The largest excursion was 1.138 mm. At 800 ms the movement was already complete, so both controllers used the ordinary wait. Only 2/18 then stayed within the limit. The follow-up curl never started in any changed case. No pair lost double support. Both policies preserved every control trajectory without a change. On [six development starts](../results/fingers/revision-development.json.gz) the counts were 5/36 and 31/36. These are repeated simulator measurements on the same starts.

```bash
python3 -m benchmarks.index_revision audit
.venv/bin/python -m benchmarks.index_revision replay --development
.venv/bin/python -m benchmarks.index_revision replay
```

### Keep the last measured position during a wait

The previous test exposed a second problem at exactly 800 ms. Both fingers completed the move, so the interruption controller had nothing to hold. Set `hold_pads=True` with `fingertips=True` on H1Hand Stand to capture both measured positions when an equal-duration pad group ends. Subsequent waits keep tracking those world positions until another action begins. The controller does not resume the old movement or substitute its intended endpoint.

On [18 different starts](../results/fingers/hold-test.json.gz) we crossed three direction pairs with 600, 800 and 1,600 ms movements. We changed the instruction on the **last** tick, waited 200 ms, observed, then waited 1,400 ms more. The limit is 1.5 mm for both pads throughout the stated interval. All 162 pairs had identical measurements through the change. No foot lost support. A separately requested curl passed every time. The 54 controls with an immediate curl also matched throughout.

| Wait after completion | Ordinary wait | Track measured pads | Median / max drift with tracking |
| --- | ---: | ---: | ---: |
| First 800 ms | 57/162 | 162/162 | 0.396 / 0.683 mm |
| Full 1,600 ms | 10/162 | 162/162 | 0.416 / 0.683 mm |

These trials share starts. They only measure the calibrated index pads in double support. See the [development traces](../results/fingers/hold-development.json.gz) and the [separate protocol](../benchmarks/PROTOCOL.md#holding-a-completed-pad-movement).

```bash
python3 -m benchmarks.index_hold audit
.venv/bin/python -m benchmarks.index_hold replay --development
.venv/bin/python -m benchmarks.index_hold replay
```

## Reproduce the tables

```bash
python3 -m benchmarks.audit
python -m benchmarks.audit --physics --workers 7
python -m benchmarks.run --start 100 --count 100 --workers 7 --out runs/initial
python -m benchmarks.run --suite paths --start 300 --count 100 --workers 7 --out runs/paths
python -m benchmarks.run --suite portable --start 500 --count 100 --workers 7 --out runs/portable
python -m benchmarks.run --suite fingers --start 500 --count 100 --workers 7 --out runs/fingers
for suite in initial paths portable fingers; do
    python -m benchmarks.analyze "runs/$suite"
done
```

The audit reads the four published archives without modifying them. The run commands generate fresh plans in separate directories. Set `--workers 1` on memory-constrained machines. For a quick smoke test use `--count 1 --robots h1hand --tasks reach` with the initial suite. Add `--resume` to reuse matching completed local chunks. Never merge duplicate attempts by choosing the best score.

## ROS 2 telemetry and video

```bash
mkdir -p runs
python -m benchmarks.replay h1hand/push/recover/102 --bag runs/push-102
python -m benchmarks.replay --manual results/manual/push-805.jsonl --video runs/manual.mp4
python -m benchmarks.transfer_video --out runs/transfer.mp4
python -m benchmarks.render h1hand/push/recover/102 h1hand/stand/motions/100 h1hand/reach/corrected/106 --seconds 10 --out runs/tasks.mp4
```

Use a fresh bag directory. [rosbags](https://ternaris.gitlab.io/rosbags/topics/rosbag2.html) writes a ROS 2 Jazzy-compatible SQLite3 recording and reads it back. The [supplied bag](../results/ros/push-102/) has 189 ticks × 6 telemetry streams and eight source/receipt pairs, totaling 1,150 messages. Timestamps start at simulation time zero. With a compatible ROS 2 installation, inspect it using `ros2 bag info results/ros/push-102`. Recording and validation need no ROS daemon or robot.

| Topic under `/rcl_sim/` | Type | Contents |
| --- | --- | --- |
| `joint_states` | `sensor_msgs/msg/JointState` | Robot hinge positions and velocities extracted by joint address |
| `pelvis` | `geometry_msgs/msg/PoseStamped` | Floating base pose, quaternion converted to xyzw |
| `left_hand`, `right_hand`, `goal`, `box` | `geometry_msgs/msg/PointStamped` | World points when present |
| `source`, `receipt` | `std_msgs/msg/String` | RCL before dispatch and the JSON receipt at return |

Video rendering uses EGL, a local H.264 encoder from imageio-ffmpeg and DejaVu fonts. Headless runs and ROS export require no renderer. Colored markers and the hand trail are visual annotations. No physics parameter or reward is altered for the recordings. Each clip in the multi-task video shows up to ten seconds. The transfer video compares only the identical first motion batch.

### Adapter limits

The current physical adapter offers Stand on H1, H1Hand and G1, and Reach/Push on H1 and H1Hand. The upstream Stand environment sets global height constants on G1 construction. RCL refuses overlapping G1 and H1 Stand sessions in one process and restores the previous constants after closing G1. Use context managers or close sessions explicitly. Use separate processes for parallel simulations. The [benchmark runner](../benchmarks/run.py) does this automatically.
