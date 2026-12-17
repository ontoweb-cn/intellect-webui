import json, os, secrets, sys
from pathlib import Path
sys.path.insert(0, '/Users/simon/workspace/intellect-webui')
sys.path.insert(0, '/Users/simon/workspace/intellect-team')

from api.members import _store, load_members_config
from agent.teams import TeamDB

out_path = Path('/tmp/r6f_fixture.json')
pw_path = Path('/tmp/r6f_member_pw')
if out_path.exists() and pw_path.exists():
    data = json.loads(out_path.read_text())
    print('fixtures already exist', data['members'])
    raise SystemExit(0)

store = _store()
config = load_members_config()
tdb = TeamDB(config=config)
password = secrets.token_urlsafe(18)
fixture = {'members': {}, 'teams': {}}
for label in ('alpha', 'beta'):
    login = f'e2e-r6f-{label}'
    mid = store.create_member(
        display_name=f'e2e-r6f-{label}',
        login_name=login,
        email=f'{login}@example.local',
        platform='local',
    )
    if not mid:
        raise RuntimeError('create_member returned None')
    if not store.set_member_password(mid, password):
        raise RuntimeError('set_member_password failed')
    tdb2 = TeamDB(config=config)
    slug = f'e2e-r6f-team-{label}'
    tid = tdb2.get_team_by_slug(slug)
    tid = tid['id'] if tid else tdb2.create_team(slug, f'E2E R6F Team {label}', created_by=mid)
    tdb2.add_team_member(tid, mid, role='admin')
    fixture['members'][label] = {'id': mid, 'login': login}
    fixture['teams'][label] = {'id': tid, 'slug': slug}

pw_path.write_text(password)
os.chmod(pw_path, 0o600)
out_path.write_text(json.dumps(fixture, indent=2))
os.chmod(out_path, 0o600)
print('created', json.dumps(fixture))
