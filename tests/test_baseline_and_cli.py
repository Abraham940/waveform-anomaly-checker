import json
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from wavecheck.baseline import compare, load_baseline, make_baseline, write_baseline
from wavecheck.cli import main
from wavecheck.report import _gh_escape

from helpers import clocked, run

SIGS = {"valid": 1, "ready": 1}
HS = {"type": "handshake", "name": "hs", "valid": "valid", "ready": "ready"}
CONFIG = """\
[clock]
signal = "clk"
[reset]
signal = "rst_n"
active = 0
[[rules]]
type = "handshake"
name = "hs"
valid = "valid"
ready = "ready"
"""


def drops(n: int) -> list[dict]:
    """n separate valid_dropped bugs, 3 cycles apart."""
    rows = []
    for _ in range(n):
        rows += [{"valid": 1}, {"valid": 0}, {}]
    return rows


@pytest.mark.parametrize("mode", ["exact", "count"])
def test_baseline_roundtrip_passes(tmp_path, mode):
    res = run(clocked(SIGS, drops(2)), [HS])
    path = tmp_path / "b.json"
    write_baseline(res, path, mode)
    cmp = compare(res, load_baseline(path))
    assert cmp.passed and len(cmp.known) == 2 and not cmp.fixed


def test_exact_baseline_flags_new_and_fixed(tmp_path):
    old = run(clocked(SIGS, drops(2)), [HS])
    base = load_baseline_from(make_baseline(old, "exact"), tmp_path)
    new = run(clocked(SIGS, drops(3)), [HS])
    cmp = compare(new, base)
    assert len(cmp.new) == 1 and not cmp.passed

    fewer = run(clocked(SIGS, drops(1)), [HS])
    cmp = compare(fewer, base)
    assert cmp.passed and len(cmp.fixed) == 1


def test_count_baseline_tolerates_shift_but_not_growth(tmp_path):
    old = run(clocked(SIGS, drops(2)), [HS])
    base = load_baseline_from(make_baseline(old, "count"), tmp_path)
    shifted = run(clocked(SIGS, [{}] + drops(2)), [HS])   # same bugs, one cycle later
    assert compare(shifted, base).passed
    exact = load_baseline_from(make_baseline(old, "exact"), tmp_path)
    assert not compare(shifted, exact).passed
    assert not compare(run(clocked(SIGS, drops(3)), [HS]), base).passed


def load_baseline_from(data, tmp: Path):
    p = tmp / "baseline.json"
    p.write_text(json.dumps(data))
    return load_baseline(p)


def test_no_baseline_means_everything_is_new():
    res = run(clocked(SIGS, drops(2)), [HS])
    assert len(compare(res, None).new) == 2


# ---------------------------------------------------------------------- CLI

@pytest.fixture
def files(tmp_path):
    cfg = tmp_path / "rules.toml"
    cfg.write_text(CONFIG)
    bad = tmp_path / "bad.vcd"
    bad.write_text("\n".join(clocked(SIGS, drops(2))) + "\n")
    good = tmp_path / "good.vcd"
    good.write_text("\n".join(clocked(SIGS, [{"valid": 1, "ready": 1}, {"valid": 0, "ready": 0}])) + "\n")
    return tmp_path, cfg, good, bad


def test_cli_exit_codes(files, capsys):
    tmp, cfg, good, bad = files
    assert main(["check", str(good), "-c", str(cfg)]) == 0
    assert main(["check", str(bad), "-c", str(cfg)]) == 1
    assert "FAIL: 2 new violation(s)" in capsys.readouterr().out
    assert main(["check", str(tmp / "missing.vcd"), "-c", str(cfg)]) == 2


def test_cli_baseline_then_check_passes(files):
    tmp, cfg, _, bad = files
    b = tmp / "baseline.json"
    assert main(["baseline", str(bad), "-c", str(cfg), "-o", str(b)]) == 0
    assert main(["check", str(bad), "-c", str(cfg), "-b", str(b), "-q"]) == 0


def test_cli_json_and_junit(files):
    tmp, cfg, _, bad = files
    j, x = tmp / "r.json", tmp / "r.xml"
    main(["check", str(bad), "-c", str(cfg), "-q", "--json", str(j), "--junit", str(x)])
    data = json.loads(j.read_text())
    assert data["passed"] is False and data["summary"]["new"] == 2
    assert all(v["new"] for v in data["violations"])
    suite = ET.parse(x).getroot()
    assert suite.get("failures") == "1"
    assert suite.find("testcase/failure") is not None


def test_cli_creates_missing_report_directories(files, capsys):
    # A fresh CI checkout has no reports/ folder. A clean design must still pass.
    tmp, cfg, good, bad = files
    j, x = tmp / "reports/json/r.json", tmp / "reports/junit/r.xml"
    args = ["-c", str(cfg), "-q", "--json", str(j), "--junit", str(x)]
    assert main(["check", str(good), *args]) == 0, capsys.readouterr().err
    assert json.loads(j.read_text())["passed"] is True
    assert ET.parse(x).getroot().get("failures") == "0"
    # Writing reports must not hide a real failure either.
    assert main(["check", str(bad), *args]) == 1
    assert json.loads(j.read_text())["passed"] is False


def test_cli_baseline_creates_missing_directory(files):
    tmp, cfg, _, bad = files
    b = tmp / "verif/baselines/b.json"
    assert main(["baseline", str(bad), "-c", str(cfg), "-o", str(b)]) == 0
    assert main(["check", str(bad), "-c", str(cfg), "-b", str(b), "-q"]) == 0


def test_cli_unwritable_report_path_is_an_error(files, capsys):
    tmp, cfg, good, _ = files
    (tmp / "blocker").write_text("a file, not a folder")
    target = tmp / "blocker/r.json"
    assert main(["check", str(good), "-c", str(cfg), "-q", "--json", str(target)]) == 2
    assert "blocker" in capsys.readouterr().err


def test_cli_github_annotations_and_summary(files, capsys, monkeypatch):
    tmp, cfg, _, bad = files
    summary = tmp / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    main(["check", str(bad), "-c", str(cfg), "-q", "--github"])
    out = capsys.readouterr().out
    assert out.count("::error title=wavecheck hs%3A handshake.valid_dropped::") == 2
    assert "| hs | handshake | 2 | 2 :x: |" in summary.read_text()


def test_cli_config_error_message(files, capsys):
    tmp, _, good, _ = files
    cfg = tmp / "broken.toml"
    cfg.write_text(CONFIG.replace('valid = "valid"', 'valid = "nope"'))
    assert main(["check", str(good), "-c", str(cfg)]) == 2
    assert "nope" in capsys.readouterr().err


def test_cli_signals_and_rules(files, capsys):
    _, _, good, _ = files
    assert main(["signals", str(good), "--grep", "val"]) == 0
    assert "tb.valid" in capsys.readouterr().out
    assert main(["rules"]) == 0
    assert "handshake" in capsys.readouterr().out


def test_gh_escape():
    assert _gh_escape("a%b\nc") == "a%25b%0Ac"
    assert _gh_escape("x: y, z", prop=True) == "x%3A y%2C z"


# --------------------------------------------------------------- end to end

@pytest.mark.skipif(not shutil.which("iverilog"), reason="needs Icarus Verilog")
def test_demo_bug_injection_regression(tmp_path):
    root = Path(__file__).parents[1]
    proc = subprocess.run(
        [sys.executable, str(root / "examples/pipeline/regress.py"),
         "--build", str(tmp_path), "--cycles", "2000"],
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "all cases behaved as expected" in proc.stdout
