"""Spot-check teams/projects admin UI strings across non-en/zh locales."""

from pathlib import Path
import re

REPO = Path(__file__).resolve().parent.parent


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def extract_locale_block(src: str, locale_key: str) -> str:
    start_match = re.search(rf"\b{re.escape(locale_key)}\s*:\s*\{{", src)
    assert start_match, f"{locale_key} locale block not found"

    start = start_match.end() - 1
    depth = 0
    in_single = in_double = in_backtick = escape = False

    for i in range(start, len(src)):
        ch = src[i]
        if escape:
            escape = False
            continue
        if in_single:
            if ch == "\\":
                escape = True
            elif ch == "'":
                in_single = False
            continue
        if in_double:
            if ch == "\\":
                escape = True
            elif ch == '"':
                in_double = False
            continue
        if in_backtick:
            if ch == "\\":
                escape = True
            elif ch == "`":
                in_backtick = False
            continue
        if ch == "'":
            in_single = True
            continue
        if ch == '"':
            in_double = True
            continue
        if ch == "`":
            in_backtick = True
            continue
        if ch == "{":
            depth += 1
            continue
        if ch == "}":
            depth -= 1
            if depth == 0:
                return src[start + 1 : i]

    raise AssertionError(f"{locale_key} locale block braces are not balanced")


TEAMS_PROJECT_KEYS = [
    "teams_panel_desc",
    "teams_remove_member",
    "teams_member_removed",
    "projects_soul_edit",
    "projects_link_team",
    "projects_no_linked_teams",
    "projects_load_failed",
    "profile_save_username",
    "unlink",
    "revoke",
]

LOCALE_SAMPLES = {
    "ja": {
        "teams_panel_desc": "チームに参加し、アクティブチームを選択し、リクエストを承認します。",
        "projects_soul_edit": "プロジェクト SOUL",
        "projects_load_failed": "プロジェクトパネルを読み込めませんでした。",
    },
    "ko": {
        "teams_panel_desc": "팀에 가입하고 활성 팀을 선택하며 요청을 승인합니다.",
        "projects_soul_edit": "프로젝트 SOUL",
        "projects_load_failed": "프로젝트 패널을 불러올 수 없습니다.",
    },
    "es": {
        "teams_panel_desc": "Únete a equipos, elige uno activo y aprueba solicitudes.",
        "projects_soul_edit": "SOUL del proyecto",
    },
    "ru": {
        "teams_panel_desc": "Присоединяйтесь к командам, выбирайте активную и одобряйте запросы.",
        "projects_link_team": "Связать команду",
    },
    "tr": {
        "teams_remove_member": "Kaldır",
        "projects_no_linked_teams": "Bağlı takım yok.",
    },
    "de": {
        "teams_panel_desc": "Teams beitreten, aktives Team wählen und Anfragen genehmigen.",
        "projects_soul_save": "SOUL speichern",
    },
    "it": {
        "teams_panel_desc": "Unisciti ai team, scegli quello attivo e approva le richieste.",
        "projects_team_linked": "Team collegato",
    },
    "pt": {
        "teams_panel_desc": "Entre em equipes, escolha uma ativa e aprove solicitações.",
        "projects_remove_member": "Remover",
    },
    "fr": {
        "teams_panel_desc": "Rejoignez des équipes, choisissez une équipe active et approuvez les demandes.",
        "projects_unlink_team": "Dissocier",
    },
}


def test_teams_projects_keys_present_in_all_locales():
    src = read(REPO / "static" / "i18n.js")
    key_re = re.compile(r"^\s{2}([a-zA-Z0-9_]+):", re.MULTILINE)

    for locale in LOCALE_SAMPLES:
        keys = set(key_re.findall(extract_locale_block(src, locale)))
        missing = sorted(set(TEAMS_PROJECT_KEYS) - keys)
        assert not missing, f"{locale} missing teams/projects keys: {missing}"


def test_teams_projects_representative_translations():
    src = read(REPO / "static" / "i18n.js")

    for locale, samples in LOCALE_SAMPLES.items():
        block = extract_locale_block(src, locale)
        for key, expected in samples.items():
            needle = f"{key}: '{expected}'"
            assert needle in block, f"{locale}: expected {needle!r}"
