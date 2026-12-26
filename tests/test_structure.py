# -*- coding: utf-8 -*-
"""Architecture / repository hygiene invariant tests."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'src' / 'yunzhi_workbench'
WEB = PKG / 'webui'
CANON = ['studio.html', 'studio.css', 'studio.js', 'index.html',
         'map_adapter.js', 'mapdata.js', 'presets.js']


def test_canonical_web_files_exist():
    for name in CANON:
        assert (WEB / name).is_file(), name


def test_no_legacy_root_frontend_copies():
    for name in CANON + ['shot.sh', 'shot_android.sh']:
        assert not (ROOT / name).exists(), 'legacy root copy still exists: ' + name
    # old delivery archive layout must not be carried into the public repo
    assert not (ROOT / 'deliverable').exists()
    assert not (ROOT / '_droid').exists()


def test_studio_html_is_structure_only():
    html = (WEB / 'studio.html').read_text(encoding='utf-8')
    assert re.search(r'<link[^>]+href="studio\.css"', html)
    assert re.search(r'<script[^>]+src="studio\.js"', html)
    assert '<style' not in html.lower()
    inline = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>', html, re.I)
    assert inline == [], 'inline script blocks found: %r' % inline


def test_hfut_target_preset_and_quick_page():
    html = (WEB / 'studio.html').read_text(encoding='utf-8')
    assert 'http://210.45.246.53:8088/m-api/' in html
    assert 'https://sports.aiyyd.com:9011/api/' in html
    quick = (WEB / 'quick.html').read_text(encoding='utf-8')
    assert 'quick.css' in quick and 'quick.js' in quick
    assert '210.45.246.53:8088' in quick


def test_no_personal_device_identifiers_in_package():
    """Author's device id/model, real record ids and tokens must not be shipped."""
    scan_suffixes = {'.py', '.js', '.html', '.json', '.md', '.txt', '.yml', '.yaml'}
    for f in (PKG.rglob('*')):
        if f.is_file() and f.suffix.lower() in scan_suffixes:
            text = f.read_text(encoding='utf-8', errors='ignore')
            # only the neutral placeholder Honor model is allowed in the package
            assert not re.search(r'HONOR\((?!XXX-AN10\))[A-Z0-9-]+\)', text), 'personal device model left in %s' % f.relative_to(PKG)
            for tok in re.findall(r'\b[0-9a-f]{64}\b', text):
                assert set(tok) == {'0'}, 'non-placeholder device fingerprint in %s' % f.relative_to(PKG)
    import json
    d = json.loads((PKG / 'assets' / 'data' / 'real_runs.json').read_text(encoding='utf-8'))
    assert all(str(r.get('id', '')).startswith('RUN_') for r in d['runs'])
    assert all(r.get('deviceName') == 'HONOR(XXX-AN10)' for r in d['runs'])


def test_package_exports_and_resource_paths():
    from yunzhi_workbench import paths
    from yunzhi_workbench.server import (create_server, handle_generate, handle_ping,
                                         handle_prod_push, handle_prod_status,
                                         handle_sandbox_check, handle_rules_query,
                                         handle_history_query, StudioHandler)
    assert Path(paths.WEBUI_DIR).resolve() == WEB.resolve()
    assert (paths.ASSETS_DIR / 'osm_big.xml').is_file()
    assert (paths.JARS_DIR / 'YzCrypto.class').is_file()
    assert (paths.DATA_DIR / 'real_runs.json').is_file()
    assert callable(create_server) and callable(handle_generate) and callable(handle_ping)
    assert handle_prod_push and handle_prod_status and handle_sandbox_check
    assert handle_rules_query and handle_history_query and StudioHandler


def test_server_modules_exist():
    for mod in ('server', 'generation', 'sandbox', 'prod', 'capture', 'state', 'utils', 'config'):
        assert (PKG / 'server' / (mod + '.py')).is_file(), mod
    for mod in ('crypto', 'route', 'session', 'push', 'osm', 'mock_server', 'adaptive',
                'query', 'cleanup', 'validator'):
        assert (PKG / 'core' / (mod + '.py')).is_file(), mod


def test_default_targets_configuration():
    from yunzhi_workbench.core import session
    from yunzhi_workbench.core import push
    # per project requirement: HFUT endpoint is kept as the default UI / CLI target
    assert session.DEFAULT_BASE == 'http://210.45.246.53:8088/m-api/'
    assert session.HFUT_BASE == session.DEFAULT_BASE
    assert 'sports.aiyyd.com:9011' in session.APP_LAYER_BASE
    # push module's own default test target stays loopback
    assert push.DEFAULT_TEST_BASE.startswith('http://127.0.0.1:')
    assert session.DEFAULT_DEVICE_ID == '0' * 64


def test_project_health_files_exist():
    for rel in ('README.md', 'LICENSE', 'CHANGELOG.md', 'CONTRIBUTING.md', 'SECURITY.md',
                'CODE_OF_CONDUCT.md', 'pyproject.toml', 'MANIFEST.in',
                'docs/architecture.md', 'docs/usage.md', 'docs/development.md',
                '.github/workflows/ci.yml', '.github/PULL_REQUEST_TEMPLATE.md',
                '.github/ISSUE_TEMPLATE/bug_report.yml',
                '.github/ISSUE_TEMPLATE/feature_request.yml'):
        assert (ROOT / rel).is_file(), rel
