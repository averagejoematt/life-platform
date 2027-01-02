"""monitoring_audit_entry.py — how the QA smoke function enters audit mode (#6747).

`audit_mode` decorates the QA smoke handler. An event whose `mode` is the monitoring audit's
runs ONLY the audit (report-only, no model call) and returns; every other event — the nightly
sweep, a deploy-triggered invoke — reaches the decorated handler exactly as before.

This module owns the audit's AWS clients and its clock, so monitoring_audit.py itself stays
free of both: it is given a CloudWatch client, an S3 client and `now`.
"""

from __future__ import annotations

import functools
import os
from datetime import datetime, timezone

from common.send_guard import is_dry_run

from operational import monitoring_audit


def audit_mode(handler):
    @functools.wraps(handler)
    def entry(event, context):
        if not monitoring_audit.is_audit_event(event):
            return handler(event, context)
        import boto3

        region = os.environ.get("AWS_REGION", "us-west-2")
        return monitoring_audit.run(
            event,
            cloudwatch=boto3.client("cloudwatch", region_name=region),
            s3=boto3.client("s3", region_name=region),
            bucket=os.environ["S3_BUCKET"],
            now=datetime.now(timezone.utc),
            dry_run=is_dry_run(event),
        )

    return entry
