"""판단 없는 코드 실행기의 A2 정책. LLM 정책 roles/policy.py와 별개다."""
from pathlib import PurePosixPath

import yaml

from roles.ops.actions import ACTIONS

KEYS = {'role', 'title', 'design', 'mode', 'actions', 'max_action', 'repo', 'limits', 'approver', 'checks'}
SUBKEYS = {'repo': {'allowed_paths', 'base_branch', 'branch_prefix'},
           'limits': {'max_prs_per_week', 'max_facts_per_pr'}}
CHECKS = {'recheck', 'facts_validate'}


def validate(p):
    if not isinstance(p, dict):
        return ['정책이 매핑이 아니다']
    errors = []
    def shape(value, keys, label):
        if not isinstance(value, dict):
            errors.append(f'{label}: 매핑이어야 한다')
            return {}
        if set(value) != keys:
            errors.append(f'{label}: 모르는 칸 또는 빠진 칸 {set(value) ^ keys}')
        return value
    shape(p, KEYS, '정책')
    for key in ('role', 'title', 'design', 'approver'):
        if not isinstance(p.get(key), str) or not p[key].strip():
            errors.append(f'{key}: 비어 있지 않은 글이어야 한다')
    for key, value in (('role', 'ops-act'), ('mode', 'code'), ('max_action', 'A2'), ('approver', 'repo-owner')):
        if p.get(key) != value:
            errors.append(f'{key}: {value}만 허용')
    actions = p.get('actions')
    if not isinstance(actions, dict):
        errors.append('actions: 매핑이어야 한다')
        actions = {}
    for name, risk in actions.items():
        if name not in ACTIONS or risk != ACTIONS[name]['risk'] or ACTIONS[name]['who'] == 'human':
            errors.append(f'actions: 허용하지 않은 행동 또는 위험도 {name}')
    from roles.ops.open_fact_pr import IMPLEMENTED_ACTIONS
    if set(actions) != IMPLEMENTED_ACTIONS:
        errors.append('actions: 실행기가 구현한 행동 표와 다르다')
    repo = shape(p.get('repo'), SUBKEYS['repo'], 'repo')
    paths = repo.get('allowed_paths')
    if not isinstance(paths, list) or not paths or any(
            not isinstance(x, str) or not x or PurePosixPath(x).is_absolute() or '..' in PurePosixPath(x).parts
            or any(c in x for c in '*?[]\\') for x in paths):
        errors.append('repo.allowed_paths: glob 없는 상대 경로만 허용')
    elif set(paths) != {'radar-facts.yaml'}:
        errors.append('repo.allowed_paths: radar-facts.yaml만 구현했다')
    if repo.get('base_branch') != 'main':
        errors.append('repo.base_branch: main만 허용')
    prefix = repo.get('branch_prefix')
    if not isinstance(prefix, str) or not prefix or prefix.startswith(('refs/', '-')):
        errors.append('repo.branch_prefix: 위험한 접두사')
    limits = shape(p.get('limits'), SUBKEYS['limits'], 'limits')
    for name in SUBKEYS['limits']:
        if type(limits.get(name)) is not int or limits[name] <= 0:
            errors.append(f'limits.{name}: 양의 정수만 허용')
    checks = p.get('checks')
    if not isinstance(checks, list) or any(not isinstance(x, str) or x not in CHECKS for x in checks) or set(checks) != CHECKS:
        errors.append('checks: recheck · facts_validate가 필요하다')
    return errors


def load(path):
    try:
        with open(path, encoding='utf-8') as stream:
            p = yaml.safe_load(stream)
    except yaml.YAMLError as e:
        raise ValueError(f'정책 YAML 형식 오류: {e}') from e
    errors = validate(p)
    if errors:
        raise ValueError('\n'.join(errors))
    return p
