import subprocess
from pathlib import Path

from dep_agent.models import Candidate
from dep_agent.versions import bump_type, is_newer
from dep_agent.managers.pip_manager import PipManager
from dep_agent.git_ops import Git


def test_bump_type():
    assert bump_type("1.2.3", "1.2.9") == "patch"
    assert bump_type("1.2.3", "1.5.0") == "minor"
    assert bump_type("1.2.3", "2.0.0") == "major"
    assert is_newer("2.25.0", "2.31.0") and not is_newer("2.0", "1.9")


def test_priority_security_first_then_smallest_bump():
    a = Candidate("a", "1.0", "2.0", "pip", "major")
    b = Candidate("b", "1.0", "1.0.1", "pip", "patch")
    c = Candidate("c", "1.0", "3.0", "pip", "major", vulnerable=True)
    assert [x.name for x in sorted([a, b, c], key=lambda x: x.priority)] == ["c", "b", "a"]


def test_rewrite_pin_keeps_extras_and_markers(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text(
        "requests[socks]==2.25.0 ; python_version>'3'  # http\nsix==1.15.0\n")
    m = PipManager(tmp_path)
    m._rewrite("requests", "2.31.0")
    txt = (tmp_path / "requirements.txt").read_text()
    assert "requests[socks]==2.31.0 ; python_version>'3'  # http" in txt
    assert "six==1.15.0" in txt


def test_git_restore_discards_manifest_change(tmp_path: Path):
    g = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    g("init", "-q"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    f = tmp_path / "requirements.txt"; f.write_text("six==1.15.0\n")
    g("add", "."); g("commit", "-qm", "init")
    f.write_text("six==1.17.0\n")
    git = Git(tmp_path)
    assert git.changed(["requirements.txt"])
    git.restore(["requirements.txt"])
    assert f.read_text() == "six==1.15.0\n"


def test_parse_line_styles():
    from dep_agent.managers.pip_manager import parse_line
    assert parse_line("requests==2.25.0").kind == "pin"
    r = parse_line("openai>=1.40  # client")
    assert (r.kind, r.version, str(r.upper)) == ("min", "1.40", "")
    r = parse_line("Django>=4.2,<5")
    assert (r.name, r.kind, r.version, str(r.upper)) == ("django", "min", "4.2", "<5")
    for skip in ["requests", "numpy~=1.26", "-r other.txt", "# comment", "",
                 "pkg @ https://x/y.whl", "lib==1.*"]:
        assert parse_line(skip) is None, skip


def test_rewrite_raises_minimum_and_keeps_upper_bound(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text(
        "openai>=1.40\nDjango >= 4.2, <5  # web\npytest==8.0.0\nsix\n")
    m = PipManager(tmp_path)
    m._rewrite("openai", "2.3.0")
    m._rewrite("django", "4.2.16")
    m._rewrite("pytest", "9.2.0")
    assert (tmp_path / "requirements.txt").read_text() == (
        "openai>=2.3.0\nDjango >=4.2.16, <5  # web\npytest==9.2.0\nsix\n")
