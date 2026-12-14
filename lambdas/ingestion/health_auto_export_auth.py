"""The HAE webhook's bearer-token lookup — a cohesive sibling of `health_auto_export_lambda.py`.

#5513 (c): the internet-facing webhook used to read its token out of the shared bundle
`life-platform/ingestion-keys`, which also holds the notion, todoist, habitify and dropbox
keys, so a leaked webhook role could read five services' credentials. The token lives in its
own Secrets Manager secret, life-platform/hae-webhook, JSON
`{"health_auto_export_api_key": "<token>"}`. The id is a constant, not an environment default:
a generic `SECRET_NAME` variable is what the bundle readers use, and the webhook must not be
pointable back at the bundle by configuration.

The cutover (#6098, deployed 2026-11-16) read the dedicated secret first and fell back to the
bundle. The soak saw no fallback read at all, so the fallback is gone: this module reads ONE
secret, and `role_policies_ingestion.ingestion_hae` grants only that one. Removed with it: the
retry window for a missing dedicated secret, and every reference to the bundle.

Failure handling is the handler's existing contract: an unreadable or unparseable secret raises,
which `lambda_handler` answers with 500; a secret without the field returns None, which it
answers with 403. Neither path admits a request. The one log line carries a fixed label
(`hae_auth_key_source source=dedicated`), never a secret id or anything read from a secret.
Kept out of the webhook module because that file is at its #1665 size ceiling.
"""

import json
import logging
import os

import boto3
from common.secret_cache import get_secret

try:
    from common.platform_logger import get_logger

    logger = get_logger("health-auto-export")
except ImportError:
    logger = logging.getLogger("health-auto-export")
    logger.setLevel(logging.INFO)

REGION = os.environ.get("AWS_DEFAULT_REGION", "us-west-2")
# The webhook's own secret: owner-provisioned (#5513), granted by role_policies_ingestion.ingestion_hae.
SECRET_NAME = "life-platform/hae-webhook"  # noqa: S105 — a secret NAME, not a credential
KEY_FIELD = "health_auto_export_api_key"

secrets_client = boto3.client("secretsmanager", region_name=REGION)


def get_api_key():
    """The expected bearer token, from the webhook's own secret and nowhere else.

    Raises when the read or the JSON parse fails (the handler answers 500); returns None when
    the field is absent (the handler answers 403).
    """
    key = json.loads(get_secret(SECRET_NAME, secrets_client)).get(KEY_FIELD)
    if key:
        logger.info("hae_auth_key_source source=dedicated")
    return key
