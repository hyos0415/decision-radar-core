"""사실 PR 실행기 오프라인 회귀 — bare remote와 가짜 gh만 사용한다."""
import contextlib
import copy
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import traceback
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from roles.ops import open_fact_pr
from roles import act_policy, policy
from roles.ops.actions import ACTIONS
from roles.ops.test_record_facts import adr_dir, lookup_dir, run as record, WEEK

BASE = Path(__file__).resolve().parents[2]
POLICY = BASE / 'roles/ops-act.yaml'
IMPL = open_fact_pr


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True, stderr=subprocess.DEVNULL).strip()


class World:
    def __init__(self, td, existing=False, same=False):
        self.td = Path(td)
        self.adr = adr_dir(td)
        self.lookup = lookup_dir(td)
        git(self.adr, 'init', '-b', 'main')
        git(self.adr, 'config', 'user.name', '시험')
        git(self.adr, 'config', 'user.email', 'test@example.invalid')
        if existing:
            assert record(self.adr, self.lookup)[0] == 0
            if not same:
                path = self.adr / 'radar-facts.yaml'
                path.write_text(path.read_text().replace('ops-lookup ' + WEEK, 'ops-lookup 2026-W49'))
        git(self.adr, 'add', '.')
        git(self.adr, 'commit', '-m', '기준')
        self.remote = self.td / 'remote.git'
        git(self.td, 'clone', '--bare', str(self.adr), str(self.remote))
        git(self.adr, 'remote', 'add', 'origin', str(self.remote))
        git(self.adr, 'checkout', '-b', '다른-작업')
        (self.adr / 'radar-facts.yaml').write_text('사용자의 미추적 또는 수정 파일\n')
        (self.adr / 'untracked').write_text('보존\n')
        (self.adr / 'staged').write_text('index 보존\n')
        git(self.adr, 'add', 'staged')
        self.calls = self.td / 'gh-calls.jsonl'
        self.gh = self.td / 'fake-gh'
        self.gh.write_text('#!' + sys.executable + '\nimport json,sys\nfrom pathlib import Path\np=Path(' + repr(str(self.calls)) + ')\nwith p.open("a") as f: f.write(json.dumps(sys.argv[1:])+"\\n")\nprint("[]" if sys.argv[2]=="list" else "https://github.com/test/adr/pull/17")\n')
        self.gh.chmod(0o755)
        self.args = ['--week', WEEK, '--adr', str(self.adr), '--lookup-dir', str(self.lookup),
                     '--data-dir', str(self.td / 'data'), '--gh', str(self.gh)]
        self.commands = []
    def snapshot(self):
        return (git(self.adr, 'rev-parse', 'HEAD'), git(self.adr, 'symbolic-ref', 'HEAD'),
                hashlib.sha256((self.adr / '.git/index').read_bytes()).hexdigest(),
                git(self.adr, 'ls-files', '--stage'),
                {str(p.relative_to(self.adr)): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in self.adr.rglob('*') if p.is_file() and '.git' not in p.relative_to(self.adr).parts})
    def go(self, opened=True):
        buf = io.StringIO()
        original = subprocess.run
        def trace(cmd, *args, **kwargs):
            self.commands.append(cmd)
            return original(cmd, *args, **kwargs)
        with contextlib.redirect_stdout(buf), patch.object(subprocess, 'run', trace):
            rc = IMPL.main(self.args + (['--open'] if opened else []))
        return rc, buf.getvalue()
    def prs(self):
        return [x for x in self.gh_calls() if x[:2] == ['pr', 'create']]
    def gh_calls(self):
        return [json.loads(x) for x in self.calls.read_text().splitlines()] if self.calls.exists() else []
    def pushes(self):
        return [x for x in self.commands if 'push' in x]
    def refs(self):
        return git(self.remote, 'show-ref')


def test_open_new_and_refresh():
    for existing in (False, True):
        with tempfile.TemporaryDirectory() as td:
            w = World(td, existing)
            before = w.snapshot()
            rc, out = w.go()
            assert rc == 0, out
            assert w.snapshot() == before, '사용자 작업 사본이 바뀜'
            branch = 'refs/heads/ops/facts-' + WEEK
            assert git(w.remote, 'rev-list', '--count', 'main..' + branch) == '1'
            assert git(w.remote, 'diff', '--name-only', 'main', branch) == 'radar-facts.yaml'
            calls = w.prs()
            assert len(calls) == 1 and len(w.pushes()) == 1
            assert not any(x in ('-f', '--force', '--force-with-lease') or x.startswith('+') for x in w.pushes()[0])
            body = calls[0][calls[0].index('--body') + 1]
            for key in ('about:', 'claim:', 'source:', 'quote:', 'checked:', 'validUntil:', 'foundBy:', 'lookup:', 'merge가 승인', '사람이 본다', '코드(`roles/ops/open_fact_pr.py`'):
                assert key in body, key
            assert all(x not in body for x in ('evidence', 'diagnoses', '진단', 'D2', '비공개 증거'))
            assert (w.td / 'data/ops' / WEEK / 'act/result.json').is_file()


def test_dry_run():
    with tempfile.TemporaryDirectory() as td:
        w = World(td)
        before, refs = w.snapshot(), w.refs()
        assert w.go(False)[0] == 0
        assert not w.pushes() and not w.gh_calls() and w.refs() == refs and w.snapshot() == before


def test_existing_branch():
    with tempfile.TemporaryDirectory() as td:
        w = World(td)
        git(w.remote, 'branch', 'ops/facts-' + WEEK, 'main')
        assert w.go()[0] == 2
        assert not w.pushes() and not w.prs()


def test_open_pr():
    with tempfile.TemporaryDirectory() as td:
        w = World(td)
        w.gh.write_text(w.gh.read_text().replace('"[]"', '\'[ {"number": 4} ]\''))
        assert w.go()[0] == 2
        assert not w.pushes() and not w.prs()


def test_no_changes():
    with tempfile.TemporaryDirectory() as td:
        w = World(td, True, True)
        assert w.go()[0] == 0
        assert not w.pushes() and not w.gh_calls()


def test_limits():
    for limit in ('max_facts_per_pr', 'max_prs_per_week'):
        with tempfile.TemporaryDirectory() as td:
            w = World(td)
            if limit == 'max_facts_per_pr':
                p = act_policy.load(POLICY)
                p['limits'][limit] = 1
                path = Path(td) / 'policy.json'
                path.write_text(json.dumps(p))
                w.args += ['--policy', str(path)]
            else:
                path = Path(td) / 'data/ops' / WEEK / 'act/attempts.jsonl'
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({'url': 'https://github.com/test/adr/pull/1'}) + '\n')
            assert w.go()[0] == 2
            assert not w.pushes() and not w.prs()


def test_recheck():
    with tempfile.TemporaryDirectory() as td:
        w = World(td)
        path = w.lookup / 'fact-proposals.json'
        doc = json.loads(path.read_text())
        doc['proposals'][0]['quote'] = '手で改変した引用。原文には存在しない文です。'
        path.write_text(json.dumps(doc))
        assert w.go()[0] == 1
        assert not w.pushes() and not w.prs()
    # 반영 단계가 파일을 남긴 채 실패해도 반환 코드를 무시하면 안 된다.
    with tempfile.TemporaryDirectory() as td:
        w = World(td)
        original = IMPL.apply_records
        def failed(clone, lookup_dir, week):
            assert original(clone, lookup_dir, week) == 0
            return 1
        with patch.object(IMPL, 'apply_records', failed):
            assert w.go()[0] == 1
        assert not w.pushes() and not w.prs()


def test_d2():
    with tempfile.TemporaryDirectory() as td:
        w = World(td)
        path = w.lookup / 'fact-proposals.json'
        doc = json.loads(path.read_text())
        doc['proposals'][0]['d2'] = True
        path.write_text(json.dumps(doc))
        assert w.go()[0] == 0
        branch = 'ops/facts-' + WEEK
        assert 'Fable' not in git(w.remote, 'show', branch + ':radar-facts.yaml')
        assert len(w.prs()) == 1


def test_outside_path():
    with tempfile.TemporaryDirectory() as td:
        w = World(td)
        original = IMPL.apply_records
        def dirty(clone, lookup_dir, week):
            rc = original(clone, lookup_dir, week)
            (clone / 'outside.txt').write_text('허용 밖')
            return rc
        with patch.object(IMPL, 'apply_records', dirty):
            assert w.go()[0] == 1
        assert not w.pushes() and not w.prs()


def test_branch_names():
    for branch in ('main', 'HEAD', 'refs/x', '-x'):
        assert not IMPL.safe_branch(branch), branch
        with tempfile.TemporaryDirectory() as td:
            w = World(td)
            p = act_policy.load(POLICY)
            p['repo']['branch_prefix'] = branch
            with patch.object(act_policy, 'load', return_value=p):
                assert w.go()[0] == 1
            assert not w.pushes() and not w.prs()


def test_policy():
    good = act_policy.load(POLICY)
    bad = []
    for key in good:
        p = copy.deepcopy(good); del p[key]; bad.append(p)
    p = copy.deepcopy(good); p['extra'] = 1; bad.append(p)
    for key, values in {'mode': ['llm', None], 'max_action': ['A1', 'A3'], 'actions': [{'missing': 'A2'}, {'record_fact': 'A1'}, {'reject_draft': 'A2'}, {'retire_source': 'A2'}, {}], 'checks': [['missing'], []]}.items():
        for value in values:
            p = copy.deepcopy(good); p[key] = value; bad.append(p)
    for key, values in {'allowed_paths': [[], ['/tmp/x'], ['../x'], ['x/../y'], ['*.yaml'], ['x?'], ['[x]'], ['other']], 'base_branch': ['other'], 'branch_prefix': ['refs/x', '-x', '']}.items():
        for value in values:
            p = copy.deepcopy(good); p['repo'][key] = value; bad.append(p)
    for key in good['limits']:
        for value in (0, -1, True, '1', 1.5):
            p = copy.deepcopy(good); p['limits'][key] = value; bad.append(p)
    for sub in ('repo', 'limits'):
        for key in good[sub]:
            p = copy.deepcopy(good); del p[sub][key]; bad.append(p)
        p = copy.deepcopy(good); p[sub]['extra'] = 1; bad.append(p)
    assert all(act_policy.validate(p) for p in bad)
    with patch.object(open_fact_pr, 'IMPLEMENTED_ACTIONS', {'record_fact', 'rerun_step'}):
        assert act_policy.validate(good)
    for name in ('ops.yaml', 'ops-diagnose.yaml', 'ops-lookup.yaml', 'legal.yaml'):
        path = BASE / 'roles' / name
        # main에 있던 정책과 loader 자체를 고치지 않았는지 확인한다.
        assert path.read_bytes() == subprocess.check_output(['git', 'show', 'main:roles/' + name], cwd=BASE)
        loaded = policy.load(path)
        if name.startswith('ops'):
            # 기존 A1 출력 행동은 실행 행동 표와 별개다. 얼린 파일은 그대로 둔다.
            expected = {'ops.yaml': 'report', 'ops-diagnose.yaml': 'proposals', 'ops-lookup.yaml': 'facts'}
            assert loaded['actions'] == {expected[name]: 'A1'}
    assert all(k in ACTIONS and ACTIONS[k]['risk'] == v for k, v in good['actions'].items())
    assert (BASE / 'roles/policy.py').read_bytes() == subprocess.check_output(['git', 'show', 'main:roles/policy.py'], cwd=BASE)


MUTATIONS = [
    ('dry-run 기본 제거', 'if not a.open:', 'if False:', test_dry_run),
    ('force push', "'push', 'origin',", "'push', '--force', 'origin',", test_open_new_and_refresh),
    ('기존 브랜치 검사 제거', "if git(clone, 'ls-remote',", "if False and git(clone, 'ls-remote',", test_existing_branch),
    ('재검사 무시', 'if apply_records(clone, staged, a.week) != 0:', 'if apply_records(clone, staged, a.week) != 0 and False:', test_recheck),
    ('허용 경로 검사 제거', "if not changed <= set(p['repo']['allowed_paths']):", 'if False:', test_outside_path),
    ('한도 검사 제거', "if len(props) > p['limits']['max_facts_per_pr']:", 'if False:', test_limits),
    ('주간 한도 검사 제거', "if sum(bool(x.get('url')) for x in rows) >= p['limits']['max_prs_per_week']:", 'if False:', test_limits),
    ('기존 PR 검사 제거', "if json.loads(pr._run('pr', 'list', '--head', branch, '--state', 'open', '--json', 'number')):", 'if False:', test_open_pr),
    ('D2 필터 제거', "if x.get('d2') is not True", 'if True', test_d2),
    ('작업 사본 변경', "origin = git(a.adr, 'remote', 'get-url', 'origin')", "origin = git(a.adr, 'remote', 'get-url', 'origin'); (Path(a.adr) / 'untracked').write_text('변경')", test_open_new_and_refresh),
    ('증거 유출', "body = pr_body(clone, props)", "body = pr_body(clone, props) + '비공개 증거 evidence'", test_open_new_and_refresh),
    ('브랜치 이름 검사 제거', 'if not safe_branch(branch):', 'if False:', test_branch_names),
]


def main():
    global IMPL
    tests = [f for n, f in globals().items() if n.startswith('test_') and callable(f)]
    failed = 0
    for test in tests:
        try:
            test(); print('ok ', test.__name__)
        except Exception:
            failed += 1; traceback.print_exc(); print('FAIL', test.__name__)
    print(f'{len(tests) - failed}/{len(tests)}')
    if '--mutations' in sys.argv and not failed:
        import types
        source = Path(open_fact_pr.__file__).read_text()
        caught = 0
        for name, old, new, test in MUTATIONS:
            assert old in source, name
            mod = types.ModuleType('roles.ops.open_fact_pr_mutant')
            mod.__file__ = open_fact_pr.__file__
            exec(compile(source.replace(old, new, 1), mod.__file__, 'exec'), mod.__dict__)
            IMPL = mod
            try:
                test()
            except AssertionError:
                caught += 1; print('검출', name)
            else:
                print('놓침', name)
            finally:
                IMPL = open_fact_pr
        print(f'{caught}/{len(MUTATIONS)} 검출')
        failed += caught != len(MUTATIONS)
    return bool(failed)

if __name__ == '__main__':
    sys.exit(main())
