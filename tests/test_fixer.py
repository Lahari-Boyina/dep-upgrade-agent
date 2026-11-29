import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from dep_agent.fixer import AIFixer, FixError, is_test_path
from dep_agent.models import Candidate


def make_repo(tmp_path: Path) -> Path:
    g = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    g("init", "-q"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (tmp_path / "app.py").write_text("import lib\nX = lib.old()\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text("def test_x(): assert True\n")
    (tmp_path / "requirements.txt").write_text("lib==1.0\n")
    (tmp_path / "untracked.py").write_text("y = 1\n")
    g("add", "app.py", "tests", "requirements.txt"); g("commit", "-qm", "init")
    return tmp_path


def fixer(repo, replies=()):
    replies = list(replies)
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: SimpleNamespace(
        content=[SimpleNamespace(text=json.dumps(replies.pop(0)))])))
    return AIFixer(repo, client=client)


@pytest.mark.parametrize("path,expected", [
    ("tests/test_app.py", True), ("src/foo_test.py", True), ("web/a.spec.js", True),
    ("__tests__/x.js", True), ("conftest.py", True), ("app.py", False), ("src/latest.py", False)])
def test_is_test_path(path, expected):
    assert is_test_path(path) is expected


def test_editable_guardrails(tmp_path):
    repo = make_repo(tmp_path)
    f = fixer(repo)
    tracked = set(f._tracked())
    assert f.editable("app.py", tracked)
    assert f.editable("./app.py".lstrip("./"), tracked)
    for bad in ["tests/test_app.py", "requirements.txt", "untracked.py", "../etc/passwd", "/abs.py"]:
        assert not f.editable(bad, tracked), bad


def test_apply_edits_is_all_or_nothing(tmp_path):
    repo = make_repo(tmp_path)
    f = fixer(repo)
    tracked = set(f._tracked())
    with pytest.raises(FixError):
        f.apply_edits([{"path": "app.py", "old": "lib.old()", "new": "lib.new()"},
                       {"path": "tests/test_app.py", "old": "True", "new": "1"}], tracked)
    assert (repo / "app.py").read_text() == "import lib\nX = lib.old()\n"      # nothing written


def test_apply_edits_requires_unique_match(tmp_path):
    repo = make_repo(tmp_path)
    f = fixer(repo)
    with pytest.raises(FixError):
        f.apply_edits([{"path": "app.py", "old": "lib", "new": "x"}], set(f._tracked()))


def test_parse_tolerates_code_fences():
    assert AIFixer.parse('```json\n{"explanation": "e", "edits": []}\n```')["edits"] == []
    with pytest.raises(FixError):
        AIFixer.parse("no json here")


def test_try_fix_success_and_files_collected(tmp_path):
    repo = make_repo(tmp_path)
    f = fixer(repo, [{"explanation": "lib renamed old->new",
                      "edits": [{"path": "app.py", "old": "lib.old()", "new": "lib.new()"}]}])
    c = Candidate("lib", "1.0", "2.0", "pip", "major")
    out = f.try_fix(c, 'File "app.py", line 2\nAttributeError: old',
                    run_tests=lambda: ((repo / "app.py").read_text().count("new") == 1, ""))
    assert out.fixed and out.files == ["app.py"] and out.attempts == 1


def test_api_error_turns_ai_off_instead_of_crashing(tmp_path):
    repo = make_repo(tmp_path)

    class BillingError(Exception):
        body = {"type": "error", "error": {"type": "invalid_request_error",
                                           "message": "Your credit balance is too low"}}

    calls = []
    def create(**kw):
        calls.append(1)
        raise BillingError("400")
    f = AIFixer(repo, client=SimpleNamespace(messages=SimpleNamespace(create=create)))
    c = Candidate("lib", "1.0", "2.0", "pip", "major")
    out = f.try_fix(c, 'File "app.py", line 2', run_tests=lambda: (False, ""))
    assert not out.fixed and "credit balance" in out.explanation
    out2 = f.try_fix(c, 'File "app.py", line 2', run_tests=lambda: (False, ""))
    assert "skipped" in out2.explanation and len(calls) == 1      # no second API call


def test_ollama_client_round_trip_and_errors():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from dep_agent.ollama_client import OllamaClient, OllamaError
    seen = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.update(body)
            if body["model"] == "missing":
                self.send_response(404); self.end_headers()
                self.wfile.write(b'{"error": "model \'missing\' not found"}'); return
            self.send_response(200); self.end_headers()
            self.wfile.write(json.dumps({"message": {"content": '{"edits": []}'}}).encode())

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c = OllamaClient(host=f"127.0.0.1:{srv.server_port}")
    r = c.messages.create(model="m", max_tokens=100, system="SYS", messages=[{"role": "user", "content": "hi"}])
    assert r.content[0].text == '{"edits": []}'
    assert seen["format"] == "json" and seen["messages"][0] == {"role": "system", "content": "SYS"}
    with pytest.raises(OllamaError, match="ollama pull missing"):
        c.messages.create(model="missing", max_tokens=1, system="", messages=[])
    srv.shutdown()
    with pytest.raises(OllamaError, match="is the Ollama app running"):
        OllamaClient(host=f"127.0.0.1:{srv.server_port}", timeout=2).messages.create(
            model="m", max_tokens=1, system="", messages=[])


def test_whole_file_edit_and_attempt_log(tmp_path):
    repo = make_repo(tmp_path)
    f = fixer(repo, [
        {"explanation": "bad quote", "edits": [{"path": "app.py", "old": "nope", "new": "x"}]},
        {"explanation": "rewrite", "edits": [{"path": "app.py", "content": "import lib\nX = lib.new()"}]}])
    c = Candidate("lib", "1.0", "2.0", "pip", "major")
    out = f.try_fix(c, 'File "app.py"', run_tests=lambda: ("lib.new()" in (repo / "app.py").read_text(), ""))
    assert out.fixed and out.attempts == 2
    assert (repo / "app.py").read_text() == "import lib\nX = lib.new()\n"      # newline added
    assert "rejected" in out.log[0] and "+X = lib.new()" in out.log[1]


def test_whole_file_edit_still_respects_guardrails(tmp_path):
    repo = make_repo(tmp_path)
    f = fixer(repo)
    with pytest.raises(FixError):
        f.apply_edits([{"path": "tests/test_app.py", "content": "def test_x(): pass\n"}], set(f._tracked()))
    with pytest.raises(FixError):
        f.apply_edits([{"path": "app.py", "content": "   "}], set(f._tracked()))


def test_fuzzy_match_ignores_comments_and_spacing(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "app.py").write_text("import lib  # the lib\nX =  lib.old()\n")
    f = fixer(repo)
    changes = f.apply_edits([{"path": "app.py", "old": "import lib\nX = lib.old()",
                              "new": "import lib\nX = lib.new()"}], set(f._tracked()))
    assert (repo / "app.py").read_text() == "import lib\nX = lib.new()\n"
    assert "app.py" in changes


def test_ollama_prompt_requires_whole_file_and_includes_api(tmp_path):
    repo = make_repo(tmp_path)
    seen = {}
    def create(**kw):
        seen.update(kw)
        return SimpleNamespace(content=[SimpleNamespace(text='{"edits": []}')])
    f = AIFixer(repo, client=SimpleNamespace(messages=SimpleNamespace(create=create)), provider="ollama")
    f.api_hints = lambda c, files, changed=None: "<new_api>\nclass Version\n</new_api>\n\n"
    f.try_fix(Candidate("lib", "1.0", "2.0", "pip", "major"), 'File "app.py"', run_tests=lambda: (False, ""))
    assert "always use the whole-file form" in seen["system"]
    assert "{whole_file_rule}" not in seen["system"]
    assert "<new_api>" in seen["messages"][0]["content"]
