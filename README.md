# wavecheck

[![ci](https://github.com/Abraham940/waveform-anomaly-checker/actions/workflows/ci.yml/badge.svg)](https://github.com/Abraham940/waveform-anomaly-checker/actions/workflows/ci.yml)

A post-simulation checker for Verilog designs. It reads the VCD your
simulator already dumps and flags **timing violations**, **handshake
protocol errors**, **stalls/hangs**, and **X propagation**, then fails CI
when a change introduces a violation that was not there before.

```
$ wavecheck check build/BUG_ADDR_CHANGE.vcd -c examples/pipeline/rules.toml

  rule                 type        found    new
  imem_req             handshake     107    107  FAIL
  imem_resp_latency    latency         0      0  ok
  ...
New violations:
  [handshake] imem_req handshake.payload_changed @ cycle 65 (655 ns)
      tb.imem_addr changed 0xa -> 0xb while tb.imem_valid was waiting for tb.imem_ready
```

Pure Python 3.11+, no dependencies. Works with any simulator that writes
VCD (Icarus, Verilator, VCS, Questa, Xcelium).

## Why

Looking at waveforms in GTKWave finds the bug you are already looking for.
It does not find the handshake that broke three thousand cycles in, or the
response that came back one cycle late after an unrelated pipeline change.
Assertions (SVA) are the right tool when your simulator supports them, but
Icarus has limited SVA support, classroom and hobby projects often have no
assertions at all, and you sometimes only have a dump from someone else's
run.

wavecheck sits after the simulator: point it at a dump and a small TOML file
describing the protocol, and it checks every cycle.

## Quick start

```bash
pip install -e ".[test]"          # or: make install
sudo apt-get install iverilog     # only needed for the demo

make check                        # simulate the demo pipeline and check it
make check BUG=BUG_DROP_VALID     # same design with a protocol bug injected
make regress                      # clean build + all seven injected bugs
make test                         # unit tests
```

## Checks

| type | category | catches |
|---|---|---|
| `handshake` | handshake / stall | valid dropped before ready, payload changing while waiting, X on valid/ready/payload, waiting longer than `max_wait` |
| `latency` | timing | request (`start`) not answered by `end` within `[min_cycles, max_cycles]`, responses with no request, too many outstanding |
| `pulse` | timing | strobes held too long or too short |
| `glitch` | timing | more than one transition per clock period; with `aligned = true`, any change that is not on the clock edge |
| `stall` | stall | a stall/busy signal asserted longer than `max_cycles` |
| `progress` | stall | a value (PC, retire counter, pointer) that stops changing: hangs and deadlocks |
| `no_x` | x | X/Z after reset, optionally only while a qualifier such as `valid` is high |

`wavecheck rules` prints every parameter. Checks only run on cycles where
reset is released (plus an optional `holdoff`).

### Example rules file

```toml
[clock]
signal = "tb.clk"

[reset]
signal = "tb.rst_n"
active = 0
holdoff = 1

[[rules]]
type = "handshake"
name = "imem_req"
valid = "tb.imem_valid"
ready = "tb.imem_ready"
payload = ["tb.imem_addr"]
max_wait = 16

[[rules]]
type = "latency"
name = "imem_resp_latency"
start = ["tb.imem_valid", "tb.imem_ready"]   # AND: the cycle the request is accepted
end = "tb.imem_rvalid"
min_cycles = 2
max_cycles = 6
max_outstanding = 1

[[rules]]
type = "progress"
name = "pc_moves"
signal = "tb.pc"
max_cycles = 32
```

Signal names can be full paths or any unique suffix (`dut.pc`, or just `pc`
if only one signal ends that way). The same net seen through a port at two
levels of hierarchy is treated as one signal.

## CI: fail only on new violations

Real designs often carry a few known issues. Record them once, commit the
file, and CI fails only when something new appears:

```bash
wavecheck baseline sim.vcd -c rules.toml -o wavecheck-baseline.json
wavecheck check sim.vcd -c rules.toml --baseline wavecheck-baseline.json \
    --github --junit report.xml --json report.json
```

* `--github` writes `::error` annotations and a Markdown table to the job summary
* `--junit` gives one test case per rule, so the CI test tab shows which rule failed
* exit code 0 = pass, 1 = new violations, 2 = config or parse error

Baselines come in two modes. `exact` matches by rule, check, and cycle,
which is strict and right for deterministic sims. `count` matches by rule
and check only, so a known issue that moves by a cycle after a pipeline
change does not fail the build, but a new occurrence still does. When a
baselined violation disappears, wavecheck says so, so you can tighten the
baseline.

`integrations/nova26/` has the workflow and starting rules for running this
on my NOVA-26 CPU.

## Proving the checker works: bug injection

A checker that never reports anything also passes CI. So the demo design
(`examples/pipeline`, a fetch/execute/writeback pipeline talking to a memory
model with random backpressure and 2 to 5 cycle latency) has seven bugs that
can be compiled in with `-D`. The regression requires zero violations on the
clean build and the expected check on every buggy one:

```
case              violations  checks hit
clean                      0  -  [PASS]
BUG_DROP_VALID            46  handshake.valid_dropped  [PASS]
BUG_ADDR_CHANGE          107  handshake.payload_changed  [PASS]
BUG_SLOW_MEM              16  latency.timeout  [PASS]
BUG_DEADLOCK               4  handshake.stall, progress.no_progress, stall.stall  [PASS]
BUG_DOUBLE_WB            109  pulse.too_long  [PASS]
BUG_X_DATA              2531  handshake.payload_unknown, no_x.unknown, progress.no_progress  [PASS]
BUG_GLITCH                 6  glitch.glitch  [PASS]
```

`BUG_X_DATA` shows X propagation: one uninitialized ROM word turns the
branch decision into X, the PC goes X, and the core hangs, so the X check,
the handshake payload check, and the progress check all fire.

## Performance

The parser streams the file and only stores changes for signals the rules
reference. A 500,000-cycle dump of the demo (54 MB) checks in about 8 s
on a 2-core cloud VM. All checks are a single pass over the sampled cycles.

## Layout

```
wavecheck/
  vcd.py         streaming VCD parser
  waveform.py    signal storage, clock edges, sampling
  engine.py      reset masking, runs rules
  rules/         handshake, timing (latency/pulse/glitch), stall (stall/progress/no_x)
  baseline.py    exact and count baselines
  report.py      text, JSON, JUnit, GitHub annotations, Markdown summary
  cli.py
examples/pipeline/   demo RTL, memory model, testbench, rules, bug-injection regression
integrations/nova26/ CI workflow + starter rules for the NOVA-26 CPU
docs/DESIGN.md       how it works and why it is built this way
```

## Limitations

* Cycle-based. Checks sample at clock edges, so this is a functional and
  protocol checker, not static timing analysis. Setup/hold on real silicon
  belongs to STA.
* One clock domain per rules file. Run it once per domain for multi-clock designs.
* `latency` matches responses to requests in order (FIFO). Out-of-order
  protocols with IDs would need an ID-aware rule.

## License

MIT
