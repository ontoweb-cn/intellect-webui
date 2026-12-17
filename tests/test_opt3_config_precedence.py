"""OPT-3: explicit INSTANCE settings precedence tests."""

import yaml


def test_opt3_precedence_constant_matches_documented_order():
    from api.profiles import RUNTIME_ENV_PRECEDENCE

    assert RUNTIME_ENV_PRECEDENCE == (
        "instance_config",
        "process_env",
        "profile_config",
        "profile_dotenv",
    )


def test_opt3_merge_layers_instance_config_env_profile_binding():
    from api.profiles import merge_runtime_env_layers

    merged = merge_runtime_env_layers(
        instance_config_env={
            "TERMINAL_ENV": "local",
            "TERMINAL_CWD": "/instance",
            "MODEL": "instance-model",
        },
        process_env={
            "TERMINAL_CWD": "/process-env",
            "MODEL": "env-model",
            "INTELLECT_HOME": "/srv/env-home",
        },
        profile_config_env={
            "TERMINAL_ENV": "docker",
            "MODEL": "profile-config-model",
        },
        profile_dotenv_env={
            "TERMINAL_ENV": "ssh",
            "OPENAI_API_KEY": "sk-test",
        },
    )
    # Instance config is lowest; process env overrides config; the request-level
    # profile binding overrides both; profile .env is the final override.
    assert merged["TERMINAL_CWD"] == "/process-env"
    assert merged["INTELLECT_HOME"] == "/srv/env-home"
    assert merged["MODEL"] == "profile-config-model"
    assert merged["TERMINAL_ENV"] == "ssh"
    assert merged["OPENAI_API_KEY"] == "sk-test"


def test_opt3_profile_runtime_env_keeps_profile_dotenv_over_config(tmp_path):
    from api.profiles import get_profile_runtime_env

    home = tmp_path / "profiles" / "demo"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(
        yaml.safe_dump(
            {"terminal": {"backend": "ssh", "cwd": "/cfg/cwd", "timeout": 180}},
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (home / ".env").write_text("TERMINAL_TIMEOUT=60\nTERMINAL_CWD=/env/cwd\n", encoding="utf-8")

    env = get_profile_runtime_env(home)
    assert env["TERMINAL_ENV"] == "ssh"
    assert env["TERMINAL_TIMEOUT"] == "60"
    assert env["TERMINAL_CWD"] == "/env/cwd"
