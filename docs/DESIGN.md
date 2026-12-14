# How wavecheck works

This walks through the tool from file to verdict, the decisions behind it,
and how each rule maps to the SystemVerilog assertion you would write for
the same property.

## 1. Data flow

```
sim.vcd ──► vcd.parse_vcd(keep=signals the rules use)
              │  header: scopes, $var lines, timescale
              │  body:   #time, value changes
              ▼
           Waveform { name -> Signal(times[], values[]) }
              │
              ├─► clock edges          Waveform.edges(clk, "posedge")
              ├─► reset mask           engine.active_mask()
              ▼
           Context { edges, active[], sample(name) cached }
              │
              ├─► rule.check(ctx) for every rule   ──► Violation(rule, check, cycle, time, msg)
              ▼
           baseline.compare()  ──► new / known / fixed
              ▼
           report: text | JSON | JUnit | GitHub annotations | job summary
```

Exit code is 1 if `new` is non-empty, which is what makes CI fail.

## 2. Parsing the VCD

A VCD has a header and a body.

```
$timescale 1ps $end
$scope module tb $end
$var wire 1 ! clk $end           <- type, width, id code, name
$var wire 12 " imem_addr [11:0] $end
$upscope $end
$enddefinitions $end
#0                                <- time
0!                                <- scalar: value then id, no space
b000000000101 "                   <- vector: 'b' value, space, id
```

Things the parser handles that are easy to get wrong:

* **Id codes are shared.** When `tb.imem_valid` is connected to
  `tb.dut.imem_valid`, both `$var` lines use the same id. Each id maps to a
  list of Signal objects, and lookup treats them as one net.
* **Vector extension.** `b101` on an 8-bit signal means `00000101`, but
  `bx1` on a 4-bit signal means `xxx1`. Padding uses 0 unless the leftmost
  given bit is x or z.
* **Repeated values.** `$dumpvars` and `$dumpall` re-emit current values.
  `Signal.append` drops anything equal to the previous value, so the change
  list holds real transitions only. That matters for the glitch check.
* **Streaming.** The file is tokenized line by line. Only signals listed in
  the rules store changes, so memory scales with what you check, not with
  the size of the design.

Values are stored as strings like `"0101"` or `"x0x1"` instead of ints so
X and Z survive. `to_int()` returns None when any bit is unknown.

## 3. The sampling rule (the important part)

Every check is "what did the design look like at clock edge k". The subtle
part is what value to read at an edge.

In RTL, registers update with non-blocking assignments at the clock edge,
so in the VCD the register's new value has the **same timestamp** as the
rising edge. If you read the value at time t, you get the value *after* the
flop updated, which is one cycle ahead of what the logic actually saw.

A real flip-flop samples its input just before the edge. So the tool uses
`Signal.value_before(t)`: the last change with time strictly less than t.

```
time:      0    5    10   15   20   25
clk:       0    1    0    1    0    1
valid:     0    1 (set by NBA at the t=5 edge)
```

At the edge at t=5, `value_before(5)` is 0 and `value_at(5)` is 1. The
design's logic at that edge saw 0, so 0 is correct. The edge at t=15 sees 1.

`Signal.sample(edges)` does this for every edge in one linear merge of two
sorted lists, O(changes + edges), and the Context caches the result so
several rules on the same signal pay once.

Clock edges follow Verilog semantics: anything into 1 from a non-1 value is
a posedge, except the very first assignment at time 0 (a clock that starts
high has not had an edge yet).

## 4. Reset handling

`active[k]` is False while reset is at its active level, while reset is X
(the testbench has not driven it yet), and for `holdoff` cycles after
release. Every rule skips inactive cycles and clears its state on them, so a
request that was in flight when reset hit is not reported as a timeout.

## 5. The rules, and their SVA equivalents

Cycle numbers in reports are edge indices from the start of the dump.

### handshake

State: `waiting` (valid high, ready low on the previous active cycle) and
`wait_start`.

| check | condition at cycle k | SVA |
|---|---|---|
| `valid_dropped` | waiting and valid[k] == 0 | `valid && !ready \|=> valid` |
| `payload_changed` | waiting and payload[k] != payload[k-1] | `valid && !ready \|=> $stable(addr)` |
| `payload_unknown` | valid and ready and payload has X | `valid && ready \|-> !$isunknown(addr)` |
| `valid_unknown` | valid is X | `!$isunknown(valid)` |
| `stall` | waited more than max_wait cycles, once per wait | `not (valid && !ready)[*max_wait+1]` |

`ready = X` while valid is high counts as not ready and is reported.

### latency

A FIFO of outstanding requests. Each cycle, in this order: an `end` pops
the oldest request and checks `min_cycles`; a `start` pushes; then any
request older than `max_cycles` is reported once as `timeout` and marked.
A marked request still absorbs its late response, so one late beat is one
violation, not a timeout plus an orphan.

`start`/`end` accept a list, meaning AND, so the start of a request can be
the accept cycle `valid && ready` without adding a wire to the RTL.

SVA: `valid && ready |-> ##[2:6] rvalid`. The FIFO matching is something SVA
does not do by default; with several outstanding requests the SVA version
can match a response to the wrong request.

### pulse, stall

Both turn the samples into a boolean list (asserted and active) and walk the
runs of consecutive True with `episodes()`. `pulse` checks run length
against min/max; `stall` reports runs longer than max_cycles and notes if
the run was still going when the sim ended. A pulse cut off by the end of
the dump is not reported as too short.

SVA: `$rose(wb_valid) |=> !wb_valid` for a one-cycle strobe.

### progress

Tracks the cycle where the watched value last changed. If it has not
changed for `max_cycles` active cycles (and `enable` is not low), report
`no_progress` once. Stuck PC or a frozen retire counter is how a deadlock
shows up in a waveform.

### glitch

The only rule that looks between edges. For each clock period
`[edge_k, edge_k+1)` it counts transitions with binary search. More than
`max_changes` is a glitch. With `aligned = true`, any change not exactly at
`edge_k` is reported, which is the right check for outputs that come
straight from flops. In zero-delay RTL sim a registered output always
changes on the edge timestamp, so anything else means a combinational path,
a testbench race, or a runt pulse.

### no_x

Reports each run of X/Z on a signal after reset, gated by an optional
qualifier. Gating matters: data buses are legitimately X when nothing is
being transferred.

## 6. Baselines

Every violation has a key `rule:check@cycle`.

* **exact** stores the keys. Strict: the same bug one cycle later is new.
* **count** stores how many of each `rule:check`. A known issue that shifts
  in time still matches; one extra occurrence is new.

Comparison is a multiset subtraction, so two identical keys need two
baseline entries. Leftover baseline entries are reported as fixed.

## 7. Proving the checker: bug injection

The demo pipeline has seven `ifdef` bugs, each a real mistake class:
withdrawing a request, changing the address under backpressure, a slow
memory, a deadlock, a double-length strobe, uninitialized memory, and a
runt pulse. `regress.py` requires:

1. zero violations on the clean build (no false positives), and
2. the expected check on each buggy build (no false negatives).

That is mutation testing applied to a checker. Without part 2, a rule with
an off-by-one that never fires would pass CI forever.

## 8. Something the long run found

With `max_wait = 12`, the 3,000-cycle regression was clean, but a
500,000-cycle run reported a 13-cycle wait for `ready` exactly once every
65,535 cycles. That interval is the period of the 16-bit LFSR driving
`ready`. A maximal-length 16-bit LFSR has a longest run of 15 zeros, and
`ready` is low while the bottom two bits are both 0, so it can legitimately
stay low for 14 cycles. The limit was wrong, not the design, and it is now
16 with the reason in the rules file. It is also a good argument for long
random runs: the short regression never reached that LFSR state.

## 9. Complexity

* Parse: O(file size), memory O(changes on kept signals)
* Sampling: O(changes + edges) per signal, cached
* Rules: O(edges) each; glitch is O(edges log changes)

## 10. What I would add next

* Multiple clock domains in one config, with each rule naming its clock
* An ID-aware latency rule for out-of-order protocols (AXI with IDs)
* FST input, since large Verilator runs usually dump FST
* A small expression language for qualifiers (`valid && !flush`) instead of AND-only lists
