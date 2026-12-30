# What did RCL change in simulation?

[README](../README.md) · [Protocol](../benchmarks/PROTOCOL.md) · [Reproduction commands](SIMULATION.md#reproduce-the-tables) · [简体中文概览](../README.zh-CN.md)

Can an operator specify a physical effect once and let a local controller do the fast work? We measured **task outcome, control accuracy and communication cost separately**. All 2,900 rows are complete, scripted [HumanoidBench](https://humanoid-bench.github.io/) episodes with access to simulator measurements. We used its original [tasks, scoring and weights](https://github.com/carlosferrazza/humanoid-bench/tree/cb1189039151c8aadaaa987b442da54383c87fab). The [paper](https://arxiv.org/abs/2403.10506) describes the benchmark. These results characterize these particular controllers and planners. They cannot establish visual reasoning, LLM throughput, physical safety or real-world success.

The controller advances every 20 ms. Simulation time pauses between requests. The planner only replans at batch boundaries. Counts include failed and interrupted batches and waits. A task passes when cumulative reward reaches the upstream bar. A motion passes when measurements satisfy its own tolerances. They can disagree. A terminal episode may interrupt a successful push before the hand reaches its final waypoint.

## 1. Control and language changes

[1,800 episodes](../results/holdout/summary.csv) · seeds 100–199 · 100 episodes per cell. Use each column as a separate paired comparison. H1Hand adds articulated hands to H1. The bar is 800 for Stand, 12,000 for Reach and 700 for Push.

| Task and progression | H1Hand passes | H1 passes | Interpretation |
| --- | --- | --- | --- |
| Stand · fixed targets → ankle feedback → hand motions | 0 → 100 → 100 | 0 → 100 → 100 | Balance needed a feedback controller. Hand commands retained the success rate. |
| Reach · one axis at a time → scene target → local correction | 39 → 99 → 99 | 53 → 100 → 99 | A named target cut mean batches from 20 to 2. Local correction improved tracking time on both robots. |
| Push · direct → staged → bounded replanning | 25 → 36 → 54 | 16 → 25 → 30 | A staged approach and feedback helped. The hand geometry still mattered. |

On H1Hand, correction increased time within 5 cm from 64.16% to 88.86%. Only 93 of the 99 passing corrected episodes ended within 5 cm. H1 lost one pass. To check for trivial starts on Push, exclude starts already in the target and require sampled hand or forearm contact. Replanning then passed 51/97 on H1Hand and 28/98 on H1. Contact sampled at 50 Hz can miss a brief event.

These comparisons change planning or control alongside the language. They do not isolate syntax. This motivated a second experiment on submission count.

## 2. Can the operator send an entire route?

[600 episodes](../results/paths/summary.csv) · fresh seeds 300–399 · each row uses the same 100 seeds per robot. `path` distinguishes intermediate `via` points from a terminal `to` goal. It stops when intermediate deviation exceeds 18 cm. The endpoint tolerance is 5 cm.

| Robot | Planner | Passes | Mean batches | Mean source bytes | Drops |
| --- | --- | ---: | ---: | ---: | ---: |
| H1Hand | Per waypoint | 68 | 7.94 | 618 | 2 |
| H1Hand | Packed paths | 68 | 3.07 | 397 | 1 |
| H1Hand | Guarded recovery | 67 | 2.98 | 371 | 0 |
| H1 | Per waypoint | 29 | 11.81 | 912 | 8 |
| H1 | Packed paths | 29 | 4.05 | 563 | 4 |
| H1 | Guarded recovery | 28 | 3.90 | 522 | 1 |

H1Hand needed 61.3% fewer batches with paths. Its pass/fail decisions matched seed by seed, though scores differed. The stricter contact check gave 65/98 for both methods. Guarding reduced drops at the cost of a pass. A drop means a measured box center below 0.85 m. Comparing 54 in experiment 1 with 68 here would confound the seed change with the method.

## 3. Does the same source transfer?

Use seeds 500–599 for each configuration. The [portable program](../examples/sim/portable.rcl) issues a standing command and ten translations. Each robot passed every motion and the task bar in 100/100 episodes. Mean / P95 endpoint errors in mm were 0.765 / 1.851 for H1, 4.300 / 5.376 for H1Hand and 1.198 / 1.767 for G1. G1 uses torque control. The others use position control. [300 episodes](../results/portable/summary.csv) · [video](../media/transfer.mp4).

The [finger program](../examples/sim/fingers.rcl) also passed all 100 runs on each supported robot. For 800 closure measurements per robot the P95 errors were 0.913 and 1.005 percentage points respectively on H1Hand and G1. H1 lacks individual fingers and rejects the program before dispatch. [200 episodes](../results/fingers/summary.csv).

All robots come from one vendor. G1 currently implements Stand only. Perfect results on these seeds and routines leave room for failures in new settings. The summary CSVs include 95% Wilson intervals. A row with 100 passes out of 100 still has a lower bound of 96.3%.

## Verification and independent operation

Each results directory contains the experiment manifest, a compressed JSONL archive with submitted programs and receipts, and derived tables. Run `python3 -m benchmarks.audit` to reconstruct the tables, check coverage and verify paired outcomes. With the [physics environment](SIMULATION.md), `python -m benchmarks.audit --physics --workers 7` resets the simulator for each episode and checks the full replay. Source, score and measurements are available even for failures.

The [manual MCP session](../results/manual/push-805.jsonl) is a separate interactive example. Its four batches took 244 ticks and passed the task bar on first entry into the target region. This run does not measure sustained placement. The [ROS 2 bag](../results/ros/push-102/) records a different replay, seed 102. See [topics and playback](SIMULATION.md#ros-2-telemetry-and-video).
