"""찾은 사실을 임시 clone에서 반영해 PR로 연다. 기본은 dry-run, merge는 사람이다."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from product.radar.export import ExportRefused, GhPr
from roles import act_policy
from roles.ops import facts, record_facts

IMPLEMENTED_ACTIONS = {'record_fact'}
REPO = Path(__file__).resolve().parents[2]


def git(root, *args):
    p = subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', '-C', str(root), *args],
                       capture_output=True, text=True, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    if p.returncode:
        raise ValueError(f"git {args[0]} 실패: {p.stderr.strip()}")
    return p.stdout.strip()


def safe_branch(branch):
    return not branch.startswith(('main', 'HEAD', 'refs/', '-')) and subprocess.run(
        ['git', 'check-ref-format', '--branch', branch], capture_output=True).returncode == 0


def apply_records(clone, lookup_dir, week):
    return subprocess.run([sys.executable, '-m', 'roles.ops.record_facts', '--week', week,
                           '--adr', str(clone), '--lookup-dir', str(lookup_dir)], cwd=REPO).returncode


def pr_body(clone, props):
    import yaml
    doc = yaml.safe_load((clone / 'radar-facts.yaml').read_text(encoding='utf-8'))
    blocks = []
    for prop in props:
        entry = record_facts.find_same(doc, prop)
        blocks.append('\n'.join(f'{key}: {json.dumps(entry.get(key, ""), ensure_ascii=False)}'
                                for key in ('about', 'claim', 'source', 'quote', 'checked', 'validUntil', 'foundBy', 'lookup')))
    return '\n\n'.join(blocks) + '\n\nmerge가 승인이다. claim이 quote에 뒷받침되는지는 코드가 검사하지 않았다 — 사람이 본다.\n이 PR은 모델이 아니라 코드(`roles/ops/open_fact_pr.py`, HYO-306 3단계)가 열었다.\n'


def execute(a):
    p = act_policy.load(a.policy)
    if not facts.WEEK_RE.fullmatch(a.week):
        raise ValueError('주 형식이 아니다')
    branch = p['repo']['branch_prefix'] + a.week
    if not safe_branch(branch):
        raise ValueError('위험한 브랜치 이름')
    lookup_dir = Path(a.lookup_dir) if a.lookup_dir else Path(a.data_dir) / 'ops' / a.week / 'lookup'
    doc = json.loads((lookup_dir / 'fact-proposals.json').read_text(encoding='utf-8'))
    if not isinstance(doc, dict) or doc.get('week') != a.week or not isinstance(doc.get('proposals'), list):
        raise ValueError('제안 형식 또는 주가 다르다')
    if any(not isinstance(x, dict) for x in doc['proposals']):
        raise ValueError('제안은 매핑이어야 한다')
    props = [x for x in doc['proposals'] if x.get('d2') is not True]
    print(f"D2 제안 {len(doc['proposals']) - len(props)}건 제외")
    if len(props) > p['limits']['max_facts_per_pr']:
        print('PR당 사실 한도 초과 — 실행하지 않았다')
        return 2
    if not props:
        print('할 일 없음')
        return 0
    # 사용자 작업 사본에는 origin URL 읽기 명령 하나만 실행한다.
    origin = git(a.adr, 'remote', 'get-url', 'origin')
    act = Path(a.data_dir) / 'ops' / a.week / 'act'
    with tempfile.TemporaryDirectory(prefix='ops-fact-pr-') as td:
        clone, staged = Path(td) / 'repo', Path(td) / 'lookup'
        git(td, 'clone', '--no-local', '--no-checkout', '--', origin, str(clone))
        git(clone, 'checkout', '--detach', 'origin/main')
        if (clone / 'radar-facts.yaml').is_symlink():
            raise ValueError('사실 파일 심볼릭 링크는 쓰지 않는다')
        shutil.copytree(lookup_dir, staged)
        (staged / 'fact-proposals.json').write_text(json.dumps({'week': a.week, 'proposals': props}, ensure_ascii=False), encoding='utf-8')
        if apply_records(clone, staged, a.week) != 0:
            print('재검사 실패 — push하지 않았다')
            return 1
        changed = (set(git(clone, 'diff', '--name-only').splitlines())
                   | set(git(clone, 'diff', '--cached', '--name-only').splitlines())
                   | set(git(clone, 'ls-files', '--others', '--exclude-standard').splitlines()))
        if not changed <= set(p['repo']['allowed_paths']):
            raise ValueError(f'허용 밖 변경: {sorted(changed)}')
        if not changed:
            print('할 일 없음')
            return 0
        git(clone, 'add', '--', *sorted(changed))
        title = f'radar-facts: {a.week} 사실 {len(props)}건 (ops-lookup)'
        body = pr_body(clone, props)
        print(f'브랜치: {branch}\nPR 제목: {title}\nPR 본문:\n{body}\n{git(clone, "diff", "--cached")}')
        if not a.open:
            print('dry-run — push · gh 호출 없음')
            return 0
        if git(clone, 'ls-remote', '--heads', 'origin', f'refs/heads/{branch}'):
            message = '같은 주 브랜치가 이미 있다'
            try:
                lines = (act / 'attempts.jsonl').read_text(encoding='utf-8').splitlines()
                last = json.loads(next(line for line in reversed(lines) if line.strip()))
                if isinstance(last, dict) and last.get('status') == 'pr_create_failed':
                    message += ' — 지난 실행에서 push만 되고 PR 생성이 실패했다. 브랜치로 PR을 직접 열거나 브랜치를 지운 뒤 다시 실행한다'
            except (OSError, ValueError, StopIteration):
                pass
            print(message)
            return 2
        pr = GhPr.for_root(clone, gh=a.gh)
        if pr is None:
            # 로컬 bare remote 테스트도 gh의 --repo 인자를 명시적으로 넘긴다.
            if '://' in origin or '@' in origin or not Path(origin).is_absolute():
                raise ValueError('GitHub origin을 해석하지 못했다')
            pr = GhPr(origin, gh=a.gh)
        if json.loads(pr._run('pr', 'list', '--head', branch, '--state', 'open', '--json', 'number')):
            print('같은 주 PR이 이미 열려 있다')
            return 2
        attempts = act / 'attempts.jsonl'
        rows = [json.loads(line) for line in attempts.read_text(encoding='utf-8').splitlines() if line.strip()] if attempts.exists() else []
        if any(not isinstance(x, dict) for x in rows):
            raise ValueError('PR 시도 기록 형식 오류')
        if sum(bool(x.get('url')) for x in rows) >= p['limits']['max_prs_per_week']:
            print('주간 PR 한도 초과')
            return 2
        try:
            identity = [git(clone, 'config', '--get', key) for key in ('user.name', 'user.email')]
            if not all(identity):
                raise ValueError('빈 커밋 신원')
        except ValueError:
            raise ValueError('git user.name · user.email이 설정돼 있지 않다 — 커밋하지 않았다') from None
        git(clone, 'commit', '-m', title)
        git(clone, 'push', 'origin', f'HEAD:refs/heads/{branch}')
        try:
            result = {**pr.create(branch, 'main', title, body), 'week': a.week, 'facts': len(props)}
        except (ExportRefused, RuntimeError, OSError, ValueError, json.JSONDecodeError) as e:
            result = {'week': a.week, 'branch': branch, 'facts': len(props),
                      'status': 'pr_create_failed', 'error': str(e)[:300]}
        act.mkdir(parents=True, exist_ok=True)
        (act / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        with attempts.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(result, ensure_ascii=False) + '\n')
        if result.get('status') == 'pr_create_failed':
            print(f'push는 됐고 PR은 만들지 못했다 — 브랜치 {branch}가 origin에 남아 있다.')
            print(' '.join(result['error'].splitlines()))
            print(f'gh pr create --head {branch} --base main --title "{title}"')
            print('자동 재시도 · 삭제는 하지 않는다.')
            return 3
        print(result['url'])
        return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--week', required=True)
    ap.add_argument('--adr', required=True)
    ap.add_argument('--lookup-dir')
    ap.add_argument('--data-dir', default=str(Path.home() / '.decision-radar'))
    ap.add_argument('--policy', default=str(REPO / 'roles/ops-act.yaml'))
    ap.add_argument('--gh', default='gh')
    ap.add_argument('--open', action='store_true')
    a = ap.parse_args(argv)
    try:
        return execute(a)
    except (ValueError, OSError, RuntimeError, ExportRefused) as e:
        print(f'실행 거부: {e}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
