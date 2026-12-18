import argparse
import json
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from r6f_common import TEAM_REPO, REPO_ROOT, fixture_path, load_dotenv, member_pw_path

parser = argparse.ArgumentParser(description="Create e2e R6 member/team fixtures.")
parser.add_argument("--prefix", default=os.environ.get("R6_MEMBER_PREFIX", "e2e-r6f"))
parser.add_argument("--fixture", default=str(fixture_path()))
parser.add_argument("--pw-file", default=str(member_pw_path()))
parser.add_argument("--webui-repo", default=str(REPO_ROOT))
parser.add_argument("--team-repo", default=str(TEAM_REPO))
args = parser.parse_args()

sys.path.insert(0, args.webui_repo)
sys.path.insert(0, args.team_repo)
load_dotenv(Path(args.webui_repo) / ".env")

from api.members import _store, load_members_config
from agent.teams import TeamDB

out_path = Path(args.fixture)
pw_path = Path(args.pw_file)
prefix = args.prefix
if out_path.exists() and pw_path.exists():
    data = json.loads(out_path.read_text(encoding="utf-8"))
    print("fixtures already exist", data["members"])
    raise SystemExit(0)

store = _store()
config = load_members_config()
password = secrets.token_urlsafe(18)
fixture = {"members": {}, "teams": {}}
for label in ("alpha", "beta"):
    login = f"{prefix}-{label}"
    mid = store.create_member(
        display_name=login,
        login_name=login,
        email=f"{login}@example.local",
        platform="local",
    )
    if not mid:
        raise RuntimeError("create_member returned None")
    if not store.set_member_password(mid, password):
        raise RuntimeError("set_member_password failed")
    tdb2 = TeamDB(config=config)
    slug = f"{prefix}-team-{label}"
    tid = tdb2.get_team_by_slug(slug)
    tid = tid["id"] if tid else tdb2.create_team(slug, f"E2E R6F Team {label}", created_by=mid)
    tdb2.add_team_member(tid, mid, role="admin")
    fixture["members"][label] = {"id": mid, "login": login}
    fixture["teams"][label] = {"id": tid, "slug": slug}

pw_path.write_text(password, encoding="utf-8")
os.chmod(pw_path, 0o600)
out_path.write_text(json.dumps(fixture, indent=2), encoding="utf-8")
os.chmod(out_path, 0o600)
print("created", json.dumps(fixture))
