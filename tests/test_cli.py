import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


def cli(tmp_path, *args, env=None):
    run_env = dict(os.environ)
    run_env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1] / 'src')
    run_env['PYTHONUTF8'] = '1'
    for key in list(run_env):
        if key.startswith(('QQ_BOT_', 'QQ_ARCHIVE_')):
            del run_env[key]
    run_env.update(env or {})
    return subprocess.run([sys.executable, '-m', 'qq_link_archive', '--db', str(tmp_path / 'cli.sqlite'), *args], env=run_env, text=True, encoding='utf-8', capture_output=True, timeout=15, cwd=tmp_path)


def test_offline_cli_add_search_and_export(tmp_path):
    result = cli(tmp_path, 'add', 'https://example.com/a', '--note', '课程材料', '--owner', 'local')
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['items'][0]['url'] == 'https://example.com/a'
    found = cli(tmp_path, 'search', '课程', '--owner', 'local')
    assert found.returncode == 0, found.stderr
    assert len(json.loads(found.stdout)) == 1
    exported = cli(tmp_path, 'export', '--owner', 'local')
    assert exported.returncode == 0
    assert json.loads(exported.stdout)['notes'] == ['课程材料']
    assert cli(tmp_path, 'list', '--owner', 'other').stdout.strip() == '[]'


def test_missing_bot_settings_fail_without_creating_database_or_leaking_secret(tmp_path):
    result = cli(tmp_path, 'run', env={'QQ_BOT_APP_SECRET': 'never-print-this'})
    assert result.returncode == 2
    assert 'QQ_BOT_APP_ID' in result.stderr
    assert 'never-print-this' not in result.stderr + result.stdout
    assert not (tmp_path / 'cli.sqlite').exists()


def test_doctor_is_readonly_and_reports_only_presence(tmp_path):
    result = cli(tmp_path, 'doctor', env={'QQ_BOT_APP_ID': 'appid', 'QQ_BOT_APP_SECRET': 'never-print-this'})
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report['app_secret_configured'] is True
    assert not (tmp_path / 'cli.sqlite').exists()
    assert 'never-print-this' not in result.stdout + result.stderr


def test_settings_and_partial_ai_configuration_do_not_leak_keys():
    from qq_link_archive.config import Settings
    with pytest.raises(ValueError):
        Settings.from_env({'QQ_ARCHIVE_AI_KEY': 'private', 'QQ_ARCHIVE_AI_MODEL': 'm'})
    settings = Settings.from_env({'QQ_BOT_APP_SECRET': 'private'})
    assert 'private' not in repr(settings)


def test_single_instance_lock_rejects_second_runner(tmp_path):
    from qq_link_archive.cli import instance_lock
    with instance_lock(tmp_path / 'run.lock'):
        with pytest.raises(RuntimeError, match='运行'):
            with instance_lock(tmp_path / 'run.lock'):
                pass


@pytest.mark.skipif(os.name != 'nt', reason='Windows launcher')
def test_windows_launcher_doctor_runs_in_windows_powershell_without_prompts():
    script = Path(__file__).resolve().parents[1] / 'start.ps1'
    env = dict(os.environ, PYTHONUTF8='1')
    result = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script), '-Python', sys.executable, '-Doctor'], env=env, text=True, encoding='utf-8', capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert 'app_secret_configured' in json.loads(result.stdout)
