"""SR26-40: names and templates are not secrets, while real-looking values still are.

The privacy release check (scripts/ci/check_privacy.py) and the masking of tool outputs share this detector: a
false positive makes a release fail on a key name, a missed value leaks a secret. Both directions are pinned here.
"""

import pytest

from engine.coding.verification.security.secret_scan import mask_secrets, scan_secrets

NOT_SECRETS = [
    'password = "secret1234-test-passphrase"',                         # the test suite's passwords (SR26-02 suffix)
    'const TOKEN_KEY = "carlegid.sessionToken";',                     # a storage key name, dotted camelCase
    'session_token = "carlegid.session-token.v"',
    '{"name": "CARLEGID_CONNECTOR_S3_AWS", "token_var": "CARLEGID_CONNECTOR_S3_MINIO"}',
    'api_token = "CARLEGID_WAVE2_API_TOKEN"',                          # an env-variable name
    'data = {"token_endpoint": f"{self.auth}/token"}',                # an f-string template
    'secret_path = "{base_dir}/{user[name]}/secret.json"',
    'token = f"{time.time_ns()}-{os.getpid()}"',
]
STILL_SECRETS = [
    ('api_key = "Xk9vQ2mL7pR4tW8zB3nH"', "generic_secret"),  # carlegid: allow-secret
    ('auth_token = "a8F3kQ9zL2mP7xR4vN6b"', "generic_secret"),  # carlegid: allow-secret
    ('client_secret = "q8.Lx3Zp.Wm7Rt2Kd9Fv"', "generic_secret"),     # dots, but random segments  # carlegid: allow-secret
    ('password = "Tr0ub4dor&3xK"', "generic_secret"),  # carlegid: allow-secret
    ('SECRET_TOKEN = "QWERTY_A9_ZX81_KLM7"', "generic_secret"),          # upper-case, but in a value  # carlegid: allow-secret
    ('github = "ghp_9fK2mQ7xL4pR8tW3zB6nH1vC5yJ0dS2aE7gU"', "github_token"),  # carlegid: allow-secret
]


@pytest.mark.parametrize("line", NOT_SECRETS)
def test_names_and_templates_are_not_secrets(line):
    assert scan_secrets(line, "src/settings.py", allow_fixtures=False) == []
    assert mask_secrets(line) == (line, [])


@pytest.mark.parametrize(("line", "rule"), STILL_SECRETS)
def test_real_looking_values_are_still_found_and_masked(line, rule):
    hits = scan_secrets(line, "src/settings.py", allow_fixtures=False)
    assert [hit.rule for hit in hits] == [rule]
    masked, found = mask_secrets(line)
    assert found and "secret masked" in masked
