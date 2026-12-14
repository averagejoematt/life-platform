# Disaster Recovery

> **Status:** canonical · **Owner:** Matthew · **Verified:** 2026-12-13 (both #1026 legs — memory AND datadrops — are automated in one daily job; the `BACKUP_DATADROPS` manual trigger described here never existed in the script, and the §3c no-FDA posture was resolved by relocating the repo to ~/dev)

**Last updated:** 2026-12-13 (#6652: `raw/` copy-back and export-import drills logged, `deploys/` 30-day expiry, NAS off-account assets, credential steps and GitHub settings re-checked live; prior: 2026-12-08 #6352: monthly export import drilled 2026-12-01, replication failure notice; prior: 2026-07-12 Scenario 2 swap-back, #936)

> What can go catastrophically wrong, and the recovery sequence for each. Not exhaustive — meant as a starter playbook.

---

## RTO / RPO summary

| Scenario | Recovery Time Objective | Recovery Point Objective |
|---|---|---|
| Single Lambda failure | 5 min (rollback) | Real-time |
| Lambda code corruption (all functions) | 1h (re-deploy from git HEAD) | Real-time |
| Single DDB item lost / overwritten | 5 min (PITR query) | 35 days |
| Full DDB table lost | ~15 min measured (PITR restore 4m32s + one-env-var fleet cutover ≈6 min — drilled 2026-07-12, #936) | 35 days |
| DDB table lost or corrupted **more than 35 days ago** | Hours (ImportTable from the monthly export into a new table, verify, fleet cutover) — **import drilled 2026-12-01** (export `01796122839246-e33d229d` → `life-platform-restore-test`: 54,770 imported, 0 errors; keys only, without the GSIs; the fleet cutover from an import is not drilled) | The first of the month the export ran: up to ~1 month of writes lost. Twelve monthly copies approved as a floor; the 400-day rule keeps 13–14 (#6352) |
| S3 bucket corruption (specific path) | 5 min (versioned restore) | Versioning enabled — every put |
| S3 bucket deletion (catastrophic) — **`raw/` zone** | Hours (re-create the bucket, copy back from `matthew-life-platform-raw-backup` in us-east-2 — DIL-027, 2026-08-24). **Copy-back drilled 2026-11-29**: 41,685 objects into an isolated bucket in 172 s, 0 errors, 0 checksum mismatches (drill log below); re-creating the primary bucket itself is not drilled | Replication lag (seconds–minutes; delete markers deliberately NOT replicated, so a source delete does not reach the replica) |
| S3 bucket deletion (catastrophic) — **everything except `raw/`** | Hours-days — recompute. `site/` + `generated/` rebuild from git + the generators; `deploys/` rebuild from `deploy/build_bundle.py`; `config/`, `uploads/`, `imports/` have NO replica | ⚠️ `config/` + `uploads/` + `imports/` are **not replicated** — versioning only |
| Account compromise | Hours (rotate all secrets + audit CloudTrail) | Depends on compromise window |
| Stolen / lost laptop | Hours (rotate device-resident creds + rebuild on a new machine) | Pushed git = last push; Claude memory AND `datadrops/` both ≤24h behind (#1026 daily backup is live and covers both legs) — but verify the `rc=` line in `~/Library/Logs/claude-backup/`, since the datadrops leg failed silently for 7 weeks — see Scenario 8 |
| us-west-2 region outage | Hours-days — no warm DR region; the platform still stops. What changed 2026-08-24 (DIL-027): the irreplaceable `raw/` captures remain **readable** in us-east-2 throughout, so an outage is downtime rather than a data horizon | `raw/`: replication lag. Everything else: unchanged (compute stops) |
| Anthropic API outage | Auto-degrade — see below | — |

---

## What IS protected

✅ **DynamoDB PITR** enabled (35-day point-in-time recovery)
✅ **Monthly DynamoDB table export** (#6352) — a full `ExportTableToPointInTime` on the first of each
   month to `backups/ddb-export/`, twelve kept. The only copy of the table older than 35 days. Same
   account as the table, but its own KMS key (`alias/life-platform-recovery-export`), so it survives the
   loss of the table's key — see "Monthly table export" below for what that does and does not cover
✅ **S3 versioning** enabled on `matthew-life-platform` — every PUT keeps prior version
✅ **Delete Deny covers versions** (#6352) — for the admin user and the SSO admin role,
   `ProtectDataFromDeployScripts` denies `s3:DeleteObject` AND `s3:DeleteObjectVersion` on `raw/`,
   `config/` and the other protected prefixes, so those credentials can no longer destroy a version
   permanently. Lifecycle expiry and replication are unaffected (see Scenario 3)
✅ **Cross-region replication of `raw/*`** → `matthew-life-platform-raw-backup` (us-east-2) —
   DIL-027/#3042, 2026-08-24. `raw/` is the only unrecomputable data on the platform. The
   replica is versioned, public-access-blocked, `RETAIN`, has its own delete-protection Deny,
   and does **not** replicate delete markers, so deleting on the source does not delete the
   backup. Asserted Mon/Wed/Fri by `deploy/sentinel_replication.py` (config parity + destination
   versioning + a wire-real object probe). **Who is told:** the Mon/Wed/Fri drift-sentinel
   workflow runs with `--fail-on raw_replication`, so a replication verdict that is not clean
   fails the run and GitHub's failed-run notice is the alert (#6352; see "Replication failure
   notice" below). **Same account** — see the NOT-protected list.
✅ **S3 lifecycle** — old versions expire (raw/* 7d, config/* 30d keep 3, uploads/* 30d; no Glacier tier is in use — `deploy/s3_lifecycle.json` is the list)
✅ **CloudTrail** management events + data events on `raw/*` and `uploads/*` (90-day S3 retention)
✅ **Git** — code in 2 places: local + GitHub. Multiple commits per session.
✅ **Lambda deploy artifacts** in S3: `deploys/<fn>/latest.zip` + `previous.zip` per Lambda — **for 30 days only.** The lifecycle rule `expire-lambda-deploy-artifacts` expires every object under `deploys/` 30 days after it is written, so after a month with no deploy of a function both of its zips are gone and `deploy/rollback_lambda.sh` has nothing to restore. The recovery is then a redeploy from a known-good git commit (Scenario 4)
✅ **CDK source-of-truth** — entire infrastructure reproducible from `cdk/` + `cdk deploy --all`
✅ **Secrets Manager** versioning — 30-day soft-delete recovery window on every secret
⚠️ **Off-account copies on the owner's NAS** (the Melwood estate) — **partial; read what is and is not there** (checked 2026-12-13, #6664):
   - **On the NAS:** the weekly pull of `raw/` and `datadrops-archive/` (the `melwood-lifeplatform-reader`
     IAM user can read those two prefixes and nothing else).
   - **NOT on the NAS yet: the weekly full DynamoDB table export.** The `melwood-weekly-export` EventBridge
     Scheduler schedule (role `melwood-export-scheduler`) exports the table to the `melwood-export/` prefix
     of the bucket every Sunday. The first good run was 2026-12-13 (the 12-06 run failed on KMS). The NAS
     pull job refuses that prefix by design, and the separate reader meant to fetch it has not been created.
     **Until that reader exists and a restore from the NAS copy is proven, the export is an in-account copy
     only** — so everything that lives only in DynamoDB (the Chronicle and its editions, coach narratives,
     predictions, the owner's own entries) has **no copy outside this AWS account**.
   - a **nightly git-bundle mirror** of this repository (`git bundle --all`; code and history only — issues
     and PR history are not in it; no installment text is in git).
   A restore from the NAS copies has not been drilled. **The `melwood-*` resources are intended** — the
   schedule, the `melwood-export-scheduler` role, the `melwood-lifeplatform-reader` IAM user and the
   `melwood-export/` prefix belong to this backup. Never clean them up.

## What is NOT protected (accepted risk per ADR-057)

❌ **Cross-region replication of anything except `raw/`** — `config/`, `uploads/`, `imports/`,
   `site/`, `generated/`, `deploys/` are single-region (versioning only). Everything but
   `config/`/`uploads/`/`imports/` is recomputable from `raw/` + git; those three are the
   honest residual gap
❌ **External secret backup** — if Secrets Manager region is wiped, OAuth tokens are gone (re-auth via setup scripts)
✅ **No Anthropic API key to back up** — inference is Bedrock/IAM (ADR-062); recovery needs the roles' `bedrock:InvokeModel` grant (CDK) and no vendor key. The legacy `life-platform/ai-keys` secret is retired (#6351; vendor key disabled 2026-12-13, secret in its deletion window, permanently removed 2027-01-01) and is NOT restored in a rebuild
❌ **Multi-region DDB** — Global Tables not enabled
❌ **Cross-account backups** — single AWS account (`aws organizations list-accounts` returns
   exactly one, verified 2026-08-24). The `raw/` replica above lives in the SAME account, so it
   survives regional failure and primary-bucket destruction but **not an account-level
   compromise**. The only off-account copies are the NAS ones listed above, and they do not yet include the table export. Dated priced acceptance + revisit triggers: `docs/reviews/DILIGENCE_2026-08-23_RESPONSE.md` (DIL-027)

---

## Scenario 1 — Single DDB item lost or overwritten

**Symptoms:** A user query returns wrong data; a record went missing after a buggy compute Lambda overwrite.

**Recovery:**
```bash
# 1. Identify the partition + sort key affected
PK="USER#matthew#SOURCE#whoop"; SK="DATE#2026-05-15"

# 2. Use PITR to query at a known-good timestamp
aws dynamodb restore-table-to-point-in-time \
    --source-table-name life-platform \
    --target-table-name life-platform-recovery \
    --restore-date-time 2026-05-19T08:00:00 \
    --region us-west-2

# 3. Query the recovery table for the lost item
aws dynamodb get-item \
    --table-name life-platform-recovery \
    --key "{\"pk\":{\"S\":\"$PK\"},\"sk\":{\"S\":\"$SK\"}}" \
    --region us-west-2

# 4. Copy back to main table (overwriting if needed)
aws dynamodb put-item --table-name life-platform --item <copied json> --region us-west-2

# 5. When done, delete the recovery table
aws dynamodb delete-table --table-name life-platform-recovery --region us-west-2
```

**Cost:** $0.02/GB/month for PITR; ~$3 for a brief recovery-table operation.

---

## Scenario 2 — Full DDB table corruption

**Symptoms:** Mass writes to wrong keys; bulk delete that shouldn't have happened.

**Recovery:**
```bash
# 1. STOP all writes — disable EventBridge schedules
aws events list-rules --region us-west-2 \
    --query 'Rules[?State==`ENABLED`].Name' --output text \
    | tr '\t' '\n' \
    | xargs -I{} aws events disable-rule --name {} --region us-west-2

# 2. PITR restore to a clean state (just BEFORE the bad writes)
aws dynamodb restore-table-to-point-in-time \
    --source-table-name life-platform \
    --target-table-name life-platform-restored \
    --restore-date-time 2026-05-19T07:00:00 \
    --region us-west-2

# 3. Verify the restored table has expected content
aws dynamodb scan --table-name life-platform-restored --max-items 5 --region us-west-2

# 4. Swap names (table renaming is not a thing in DDB — use one of two paths):
#    Path A (VERIFIED 2026-07-12, #936): leave restored as life-platform-restored and
#    cut the whole fleet over with ONE env-var-prefixed deploy:
#
#        cd cdk && TABLE_NAME=life-platform-restored npx cdk deploy --all --require-approval never
#
#    Every stack derives table name, env vars AND IAM policy resources from
#    stacks/constants.py TABLE_NAME (os.environ-driven since #936), so the deploy
#    moves permissions and configuration together. DO NOT repoint a function's
#    TABLE_NAME env var by itself: roles are least-privilege scoped to the exact
#    table ARN, so an env-only repoint gets AccessDenied (proven via
#    iam simulate-principal-policy in the 2026-07-12 drill — implicitDeny on every
#    action against the restored table).
#    Path B: delete corrupted + rename via boto3 export/import (slow)

# 5. Re-enable EventBridge schedules
# (manual: enable rules one-by-one to confirm each pipeline)
```

**Key insight:** Practice scenario 1 first (cheap, low-stakes); scenario 2 is rare and high-stakes.

**Measured RTO (2026-07-12 drill, #936):** PITR restore to ACTIVE **4m32s** (32k items);
fleet cutover deploy ≈ **6 min** (CI's `cdk deploy --all` job: 5m31s measured 2026-07-12) —
call it **~15 min end-to-end** including verification, vs. the 30 min previously asserted.

---

## Monthly table export (#6352) — table loss or corruption older than 35 days

**What it is.** On the first of each month at 03:00 Pacific, `life-platform-data-export` (schedule row
`life-platform-data-export#MonthlyTableSnapshot` in `config/schedules.json`, event
`{"export_type": "table_snapshot"}`) calls DynamoDB `ExportTableToPointInTime` for the whole
`life-platform` table. DynamoDB writes the export itself, from the point-in-time-recovery stream; the
function only starts it. Code: `lambdas/operational/recovery_posture.py`.

| Question | Answer |
|---|---|
| What it covers | Every item in the `life-platform` DynamoDB table as of the export time, in `DYNAMODB_JSON` (gzip), with a manifest and an item count |
| What it does NOT cover | S3 (`raw/` has its own us-east-2 replica; `config/`, `uploads/`, `imports/` have versioning only), Secrets Manager, SSM parameters, the table's settings (TTL, PITR, deletion protection, GSIs are re-declared at import), anything written after the export time |
| Value beyond PITR | PITR reaches back 35 days; if the table itself is deleted, DynamoDB keeps one system backup for 35 days and then nothing. The export is the only copy older than 35 days and it outlives the table: it is plain objects in S3. A corruption noticed after day 35 is recoverable to the nearest first-of-month |
| What it does NOT protect against | **Account loss or compromise**: the export, its bucket and its key are in the same account as the table. It is a second copy in time, under a second key; it is not a copy in separate custody. It also does not survive the loss of ITS OWN key — see the key row below for what guards that |
| Encryption | SSE-KMS under a dedicated customer-managed key, `alias/life-platform-recovery-export` (`cdk/stacks/recovery_export_key.py`, in `LifePlatformOperational`, us-west-2 as KMS requires for the bucket's region). Owner decision 2026-11-29; the comparison is the table below |
| The key | Annual rotation on. `RemovalPolicy.RETAIN`: deleting the stack leaves it. Key policy, two statements: the account root with `kms:*` (the table key's admin statement), and a Deny of `kms:ScheduleKeyDeletion` and `kms:DisableKey` for the admin user and the SSO admin role — the same two principals, in the same shape, as the bucket's delete Deny. `kms:PutKeyPolicy` is NOT denied, so the account can always edit the policy: break-glass is to edit the Deny out, act, and put it back. CloudFormation cannot rewrite the policy, disable the key or schedule its deletion (the cfn-exec boundary denies all three) |
| Who may use the key | The data-export role: `kms:GenerateDataKey` and `kms:Decrypt`, the pair S3 requires for a multipart upload under SSE-KMS. It holds no `s3:GetObject` on the prefix, so it cannot read an export. No other function is granted the key. Decrypting for a restore is an admin act |
| S3 permissions | The role holds `s3:PutObject` and `s3:AbortMultipartUpload` on the prefix. DynamoDB's documentation also names `s3:PutObjectAcl`; it is not granted, because the bucket is `BucketOwnerEnforced` (object ACLs have no effect) and the IAM gate forbids it. **Verified by the first export on 2026-12-01**: `01796122839246-e33d229d` COMPLETED (54,770 items) without `s3:PutObjectAcl` |
| Where | `s3://matthew-life-platform/backups/ddb-export/AWSDynamoDB/<export-id>/` (us-west-2). Not public: the bucket policy grants anonymous read on `site/*` and named `generated/*` keys only. **Not replicated**: the replication rule's filter is `raw/` |
| Who can read it | A principal that holds BOTH `s3:GetObject` on the prefix AND `kms:Decrypt` on the recovery key. Today that is the admin credentials only |
| Who can delete it | `backups/ddb-export/*` is in the `ProtectDataFromDeployScripts` Deny (owner approval 2026-11-29), so the admin user and the SSO admin role can delete neither an export object nor a version of one. No Lambda or CI role holds a delete grant on the prefix. The lifecycle rule deletes it at 400 days; S3 runs lifecycle as the service, so the Deny does not stop it |
| Retention | Twelve monthly exports approved as a floor (owner, 2026-11-29). The rule is 400 days, which keeps 13 once the schedule has run a full year, and 14 for a few days after each 1st (the new export lands before the oldest reaches 400 days and its delete marker is written). `ddb-export-expire-400d` writes a delete marker at 400 days, expires the bytes 7 days later and aborts incomplete uploads at 7 days; `ddb-export-clean-delete-markers` sweeps the marker (`deploy/s3_lifecycle.json`) |
| Cost | Measured 2026-11-29: table 118,153,368 bytes (0.11 GB), 54,471 items. Export $0.10/GB = **~$0.012 per export, ~$0.14/year**. Storage at 13 copies of at most the table size (gzip is smaller) = **~$0.035/month at steady state**. The recovery key is **$1.00/month**; each annual rotation keeps the old key material at $1/month more, to a ceiling of $3/month from the third year. About $1.05/month in the first year |
| Dead-man | A run that fails raises into `life-platform-data-export-errors`. An export fails inside DynamoDB after the call returns, so each run also looks in the bucket for the previous export's `manifest-summary.json` (written on completion) and raises if it is missing. Silence of the monthly run is graded by the producer census on the drift sentinel, on a window of about 62 days (two missed runs) |
| One a month | A run that finds an export already started in the current Pacific month (completed, or under a day old) starts nothing and returns `skipped`. Two runs seconds apart can both pass that check; DynamoDB's own idempotency then collapses them: the token is the month and every other parameter is constant, so the second caller is handed the first caller's export (an `ExportConflictException` is treated the same way). `{"export_type": "table_snapshot", "force": true}` is the deliberate second export after a failure and carries its own token |
| Existing backups | Unchanged: PITR, deletion protection, bucket versioning, the `raw/` replica and the backup stack are not touched. The export REQUIRES PITR (alarm: `life-platform-canary-pitr-disabled`) |

**Why a dedicated key** (owner: "The recovery export should ideally survive loss of the source table's encryption key while retaining appropriate encryption and access controls.")

| | Shared table key | Standard S3 encryption (SSE-S3) | Dedicated recovery key (chosen) |
|---|---|---|---|
| Native export support | Yes: `S3SseAlgorithm=KMS` + the table key's id | Yes: `S3SseAlgorithm=AES256`, DynamoDB's default | Yes: `S3SseAlgorithm=KMS` + any key in the bucket's region |
| Key policy | The table key's: account root, plus 37 function roles that hold `Decrypt` for the table | None to write; AWS owns the key | Two statements: account root, and a Deny on disable and schedule-deletion for the admin principals. Use is granted on one role |
| Deletion protection | Whatever the table key has: none in its policy today | Cannot be deleted by anyone | `RETAIN`, the Deny above, and the cfn-exec boundary. A deletion still has KMS's 7–30 day waiting period |
| Recovery independence | None: losing the table key loses the table, PITR and every export together | Full from any customer key. Reading needs only `s3:GetObject` on the prefix | Survives the table key. Reading needs the bucket AND this key. Lost only if this key is lost |
| Extra monthly cost | $0 | $0 | $1.00, rising $1 per annual rotation to $3 |

Choice: the dedicated key. It is the only row that both survives the table key and keeps a second lock on reading. Not covered by any row: loss of the account.

**Check the latest export**
```bash
TABLE_ARN=arn:aws:dynamodb:us-west-2:205930651321:table/life-platform
aws dynamodb list-exports --table-arn "$TABLE_ARN" --region us-west-2
aws dynamodb describe-export --export-arn <ExportArn> --region us-west-2 \
    --query 'ExportDescription.{status:ExportStatus,items:ItemCount,time:ExportTime,bytes:BilledSizeBytes,sse:S3SseAlgorithm,key:S3SseKmsKeyId,manifest:ExportManifest}'
# Reasonableness check, not a reconciliation: ItemCount should be within a few hundred of the live count
# (the table's count is approximate and refreshed about every six hours)
aws dynamodb describe-table --table-name life-platform --region us-west-2 --query 'Table.ItemCount'
```

**Check that an export reads back** (cheap; run after the first export and whenever in doubt). Import it into a throwaway table with keys only, compare the import count with the export's, then compare old, write-once rows with the live table and delete the throwaway table. The import is step 3 below with `"TableName":"life-platform-restore-test"`, no GSIs and no `SSESpecification`; cost is $0.15 per GB of uncompressed source, a few cents at this size. There is no tolerated number of differing rows. A difference with no stamp on the live row later than the export time stops the check; a later stamp is evidence of a subsequent write, not proof the difference is legitimate, so the result stays provisional until each such row is accounted for, and the throwaway table is deleted only after that.

```bash
export EXPORT_TIME=$(aws dynamodb describe-export --export-arn "$EXPORT_ARN" --region us-west-2 \
  --query ExportDescription.ExportTime --output text)
python3 - <<'PY'
import boto3, datetime, os
from boto3.dynamodb.conditions import Key
R, L = "life-platform-restore-test", "life-platform"
EXPORT_TIME = datetime.datetime.fromisoformat(os.environ["EXPORT_TIME"].replace("Z", "+00:00"))
# Day rows of device sources: written once by the ingester for that day, never recomputed.
SOURCES = ["whoop", "eightsleep", "withings", "weather", "strava"]
ddb = boto3.resource("dynamodb", region_name="us-west-2")
cutoff = "DATE#" + (EXPORT_TIME.date() - datetime.timedelta(days=30)).isoformat()

def stamps(item):  # every *_at attribute that parses as a time
    out = []
    for k, v in item.items():
        if not k.endswith("_at"):
            continue
        try:
            t = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            try:
                t = datetime.datetime.fromtimestamp(float(v), datetime.timezone.utc)
            except (ValueError, OverflowError, OSError):
                continue
        out.append(t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc))
    return out

compared = identical = missing = explained = unexplained = 0
for source in SOURCES:
    pk = f"USER#matthew#SOURCE#{source}"
    rows = ddb.Table(R).query(KeyConditionExpression=Key("pk").eq(pk) & Key("sk").between("DATE#", cutoff),
                              ScanIndexForward=False, Limit=5)["Items"]
    for it in rows:
        compared += 1
        live = ddb.Table(L).get_item(Key={"pk": pk, "sk": it["sk"]}, ConsistentRead=True).get("Item")
        where = f"{source} {str(it['sk'])[:15]}"
        if live is None:
            missing += 1
            print("MISSING     ", where)
        elif live == it:
            identical += 1
        elif any(t > EXPORT_TIME for t in stamps(live)):
            explained += 1
            print("explained?  ", where, "- the live row carries a stamp later than the export time; account for it")
        else:
            unexplained += 1
            print("UNEXPLAINED ", where, "- differs, and no stamp on the live row is later than the export time")
    print(f"  {source}: {len(rows)} rows sampled")
print(f"compared {compared}, identical {identical}, explained differences {explained}, "
      f"unexplained differences {unexplained}, missing {missing}")
print(("PASS (provisional until each 'explained?' line is accounted for)" if explained else "PASS")
      if compared >= 20 and missing == 0 and unexplained == 0 else "STOP")
PY
# EXPECT: five "<source>: 5 rows sampled" lines, then
#           compared 25, identical 25, explained differences 0, unexplained differences 0, missing 0
#           PASS
# What is sampled: the five newest day rows, at least 30 days older than the export, from whoop, eightsleep,
#   withings, weather and strava. Each is written once by that source's ingester for that day and is not
#   recomputed afterwards, so it should be byte-for-byte what the export holds.
# How a difference is judged: there is NO tolerated number. A differing row is counted as "explained?" when the
#   LIVE row carries an *_at stamp (ingested_at, enriched_at, ...) later than the export time. That stamp is
#   evidence the row was written again after the snapshot; it is NOT proof the difference is legitimate. The
#   line names the source and the date, never a value.
# The script's PASS needs all three: missing 0, unexplained differences 0, and at least 20 rows compared. With
#   any "explained?" line it is PROVISIONAL: integrity is declared only after each such row is accounted for
#   (which writer rewrote a 30-day-old device row, when, and that the export copy is the earlier correct value).
# STOP on anything else — do not declare integrity verified, keep life-platform-restore-test, and report
#   the printed lines.
# Delete the throwaway table only after integrity is declared (a PASS with no "explained?" line, or a
#   provisional PASS whose rows are all accounted for):
aws dynamodb delete-table --table-name life-platform-restore-test --region us-west-2
```

**Restore (never into the live table — ImportTable only creates a NEW table). Drilled 2026-12-01 as a keys-only import** (export `01796122839246-e33d229d`, 54,770 items, into `life-platform-restore-test`: import `01796140384470-abbb681a`, 54,770 processed = 54,770 imported, 0 errors; no GSIs declared, a DynamoDB-owned table key; the export decrypted with `alias/life-platform-recovery-export`; the 25-row record comparison passed; the test table was then deleted). **Not drilled:** an import with both GSIs as written in step 3, and the fleet cutover onto an imported table.
```bash
# 1. Stop writes if the live table is the corrupted one (Scenario 2, step 1).

# 2. Pick the export: the newest one taken BEFORE the damage (list-exports + describe-export above).

# 3. Import it into a new table. Keys and both GSIs must be declared; the import does not copy them.
#    The caller must be able to DECRYPT the export: s3:GetObject + s3:ListBucket on the prefix and kms:Decrypt on
#    alias/life-platform-recovery-export (the admin credentials have both; no function does). The NEW table is
#    encrypted with the table key below — if that key is the one that was lost, name another key, or drop
#    SSESpecification to use a DynamoDB-owned key and re-encrypt later.
#    Cost: $0.15 per GB of UNCOMPRESSED source data — a few cents at today's size.
aws dynamodb import-table --region us-west-2 \
    --s3-bucket-source S3Bucket=matthew-life-platform,S3KeyPrefix=backups/ddb-export/AWSDynamoDB/<export-id>/data/ \
    --input-format DYNAMODB_JSON --input-compression-type GZIP \
    --table-creation-parameters '{
      "TableName": "life-platform-restored",
      "BillingMode": "PAY_PER_REQUEST",
      "AttributeDefinitions": [
        {"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"},
        {"AttributeName": "GSI1PK", "AttributeType": "S"}, {"AttributeName": "GSI1SK", "AttributeType": "S"},
        {"AttributeName": "GSI2PK", "AttributeType": "S"}, {"AttributeName": "GSI2SK", "AttributeType": "S"}],
      "KeySchema": [{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
      "GlobalSecondaryIndexes": [
        {"IndexName": "GSI1", "Projection": {"ProjectionType": "ALL"},
         "KeySchema": [{"AttributeName": "GSI1PK", "KeyType": "HASH"}, {"AttributeName": "GSI1SK", "KeyType": "RANGE"}]},
        {"IndexName": "GSI2", "Projection": {"ProjectionType": "ALL"},
         "KeySchema": [{"AttributeName": "GSI2PK", "KeyType": "HASH"}, {"AttributeName": "GSI2SK", "KeyType": "RANGE"}]}],
      "SSESpecification": {"Enabled": true, "SSEType": "KMS",
        "KMSMasterKeyId": "arn:aws:kms:us-west-2:205930651321:key/444438d1-a5e0-43b8-9391-3cd2d70dde4d"}
    }'

# 4. Verify before anything points at it.
aws dynamodb describe-import --import-arn <ImportArn> --region us-west-2 \
    --query 'ImportTableDescription.{status:ImportStatus,imported:ImportedItemCount,processed:ProcessedItemCount,errors:ErrorCount}'
#    ImportStatus COMPLETED, ErrorCount 0, ImportedItemCount == the export's ItemCount.
#    (Import against export is exact: both count the same files. Export against the LIVE table is only a
#    reasonableness check.)
#    Then read a few known items (Scenario 1, step 3) from life-platform-restored.

# 5. Re-apply what an import does not carry: PITR, deletion protection, TTL on attribute `ttl`.
aws dynamodb update-continuous-backups --table-name life-platform-restored --region us-west-2 \
    --point-in-time-recovery-specification PointInTimeRecoveryEnabled=true
aws dynamodb update-table --table-name life-platform-restored --region us-west-2 --deletion-protection-enabled
aws dynamodb update-time-to-live --table-name life-platform-restored --region us-west-2 \
    --time-to-live-specification Enabled=true,AttributeName=ttl

# 6. Cut the fleet over: Scenario 2, step 4, Path A (TABLE_NAME=life-platform-restored cdk deploy --all).
#    Items written between the export time and the loss are gone unless PITR still holds them.

# 7. Re-enable schedules (Scenario 2, step 5).
```

The table settings in step 3 were read from the live table on 2026-11-29 (`describe-table`: keys `pk`/`sk`,
`GSI1` and `GSI2` with `ALL` projection, on-demand billing, TTL attribute `ttl`). Re-read them before a
real restore.

---

## Scenario 3 — S3 path corruption

**Symptoms:** `aws s3 sync` ran with wrong path; specific objects overwritten.

**Recovery:**
```bash
# 1. List object versions
aws s3api list-object-versions --bucket matthew-life-platform \
    --prefix site/index.html --region us-west-2

# 2. Find the good version ID (one before the corruption)
# 3. Copy it back as current
aws s3api copy-object \
    --copy-source "matthew-life-platform/site/index.html?versionId=<good-id>" \
    --bucket matthew-life-platform --key "site/index.html" \
    --region us-west-2

# 4. Invalidate CloudFront
aws cloudfront create-invalidation --distribution-id E3S424OXQZ8NBE \
    --paths "/index.html" --region us-west-2
```

**Restoring never deletes.** Step 3 copies the good version forward as a new current version; no version is
removed, so the delete Deny does not stand in the way of a restore on any prefix.

**Removing a version on a protected prefix (break-glass, #6352).** For the admin user and the SSO admin
role, `ProtectDataFromDeployScripts` (`deploy/bucket_policy.json`) denies `s3:DeleteObject` and
`s3:DeleteObjectVersion` on `raw/`, `config/`, `uploads/`, `dashboard/`, `exports/`, `deploys/`,
`cloudtrail/`, `imports/`, `generated/`, `buddy/`, `blog/`, `mcp-audit/`, `datadrops-archive/`,
`claude-memory-backup/` and `backups/ddb-export/`. There is no standing exception. When a version on one of those prefixes truly
must be destroyed (a privacy removal, an object written in error):

1. Prefer waiting: a noncurrent version expires by lifecycle (`raw/` 7 days, `config/` 30 days), and S3
   runs lifecycle as the service, so the Deny does not stop it.
2. Otherwise edit the Deny out of a copy of the policy, `put-bucket-policy` it (an owner act with the admin
   credential — the bucket policy is owner-applied, never by CI), delete the one version, and re-apply `deploy/bucket_policy.json` in the same
   sitting. The nightly `config-drift` workflow and the drift sentinel both report the policy as
   drifted until it is back.

What the Deny does not bind: S3 lifecycle (not an IAM principal) and the replication role
(`life-platform-raw-replication` is neither named principal, holds no delete action, and writes only to the
us-east-2 bucket). Lambda and CI roles are outside the statement too; they are bounded by their own
least-privilege policies and by the IAM gate, which derives its protected prefixes from the same file.

---

## Scenario 4 — Lambda code corruption (mass deploy went bad)

**Symptoms:** Multiple Lambdas failing after a CDK deploy.

**Recovery:**
```bash
# 1. STOP — don't keep pushing fixes
# 2. Identify the bad commit
git log --oneline -20

# 3. Revert source
git revert <bad-sha>  # or git reset --hard <good-sha> if you're sure

# 4. Re-deploy via CDK
cd cdk && npx cdk deploy --all

# 5. If individual Lambda needs rollback faster than CDK deploy:
bash deploy/rollback_lambda.sh <fn>
#    Only within 30 days of that function's last deploy: deploys/<fn>/{latest,previous}.zip
#    expire 30 days after they are written (lifecycle rule expire-lambda-deploy-artifacts).
#    After that the script has nothing to restore — redeploy from a known-good commit
#    (steps 3-4, or bash deploy/deploy_fleet.sh from that commit).
```

---

## Scenario 5 — Account compromise

**Symptoms:** Unexpected charges, foreign IPs in CloudTrail, secrets seen externally.

**Immediate response (within 1 hour):**
```bash
# 1. ROTATE the AWS account root password via Console (root has MFA and no access keys —
#    verified 2026-12-13: AccountMFAEnabled=1, AccountAccessKeysPresent=0)
# 2. Reset the human logins. matthew-admin has NO access keys (verified 2026-12-13,
#    list-access-keys is empty) — it is a console break-glass user. Reset its console
#    password and re-register its MFA devices (Console -> IAM -> Users -> matthew-admin ->
#    Security credentials), and do the same for the IAM Identity Center user
#    (docs/AWS_ACCESS.md §2). Confirm no key has appeared since:
aws iam list-access-keys --user-name matthew-admin     # must be empty

# 3. Invalidate ALL platform credentials — rotate-secret alone is FALSE SECURITY here:
#    only mcp-api-key has a rotation Lambda; the other ~20 secrets would silently
#    NOT rotate (the || fallback swallows the failure) while the attacker's copies
#    stay valid. Do all three classes:
#    (a) the one auto-rotatable secret:
aws secretsmanager rotate-secret --secret-id life-platform/mcp-api-key --region us-west-2
#    (b) vendor API keys (Hevy, Todoist, Habitify,
#        google-tts, pexels, …): REVOKE at each provider console, reissue, put-secret-value —
#        per-secret procedures in docs/SECRETS_ROTATION.md.
#    (c) OAuth refresh tokens (whoop/withings/strava/garmin/eightsleep): revoke the app
#        grant at the provider, then redo each auth flow (setup/ scripts; Whoop is manual —
#        SECRETS_ROTATION §Whoop). Internal HMAC signing secrets (subscriber-token-secret,
#        ritual-token-secret, site-api-origin-secret): generate new random values and
#        put-secret-value (invalidates outstanding tokens — acceptable in a compromise).

# 4. Check CloudTrail for unauthorized API calls
aws cloudtrail lookup-events --region us-west-2 \
    --start-time $(date -u -v-1d '+%Y-%m-%dT%H:%M:%S') \
    --query 'Events[?ErrorCode!=null].[EventTime,UserIdentity.UserName,EventName,ErrorCode]' \
    --output table

# 5. Disable any IAM users/roles that look suspicious
```

**Follow-up (within 24 hours):**
- Audit S3 raw/ + uploads/ for data exfiltration (CloudTrail data events catch this)
- No Anthropic API key to rotate — inference is Bedrock/IAM and the legacy key secrets are retired (#6351)
- Reset Garmin / Whoop / etc. external service passwords (the platform's tokens were potentially compromised)
- Notify Partner / Matthew of potential email-recipient exposure if SES was used by attacker

---

## Scenario 6 — us-west-2 region outage

**Reality:** No DR region exists. AWS region outages have happened (the famous us-east-1 outages of 2017/2021). us-west-2 has had localized outages too.

**Response sequence:**

**Day 0 (during outage):**
- Site averagejoematt.com may be down (CloudFront → S3 in us-west-2)
- Daily-brief won't send (Lambda + DDB in us-west-2)
- Accept the gap — it's a personal-scale platform

**Day 1 (post-outage):**
- AWS will restore data; no action needed
- Re-run any failed scheduled Lambdas manually:
  ```bash
  aws lambda invoke --function-name daily-brief --payload '{}' --region us-west-2 /tmp/out.json
  ```

**What is NOT at risk during the outage (since 2026-08-24, DIL-027):** the `raw/` captures.
They replicate continuously to `matthew-life-platform-raw-backup` in us-east-2, so a us-west-2
event is downtime, not a data horizon — the unrecomputable half of the platform stays readable
and every derived surface can be rebuilt from it afterwards.

**Long-term mitigation (if outages become recurrent):**
- Enable DynamoDB Global Tables (us-west-2 + us-east-1)
- Replicate S3 bucket to us-east-1 (or different account)
- Lambda functions deployed to both regions, Route53 health-check failover

Per ADR-057 W-03, the compute/DDB half of this is still deferred — overkill for current
scale. The **data** half shipped 2026-08-24 (DIL-027): `raw/*` replicates to us-east-2.

---

## Scenario 6b — Restore `raw/` from the us-east-2 replica

**When:** the primary bucket (or its `raw/` prefix) is gone, corrupted, or unreachable.

> **Copy-back drilled 2026-11-29** (drill log below): 41,685 objects copied from the replica
> into an isolated bucket in 172 s, 0 errors, 0 missing against the replica, 0 checksum
> mismatches. Step 3 — re-creating the primary bucket and re-applying its policy, lifecycle
> and replication — has NOT been drilled; treat that part's timing as an estimate.

```bash
# 1. Confirm the replica is what you think it is BEFORE trusting it.
aws s3 ls s3://matthew-life-platform-raw-backup/raw/ --recursive --summarize \
    | tail -3                       # object count + total bytes vs. the last known-good
aws s3api get-bucket-versioning --bucket matthew-life-platform-raw-backup

# 2. If the primary bucket still exists, copy back in place. Nothing here deletes:
#    raw/* is delete-protected on the primary, and the replica's own Deny blocks
#    DeleteObject for matthew-admin. NEVER add --delete to either side.
aws s3 sync s3://matthew-life-platform-raw-backup/raw/ \
            s3://matthew-life-platform/raw/ \
            --source-region us-east-2 --region us-west-2

# 3. If the primary bucket is GONE, recreate it first (the name is global and is
#    referenced by cdk/stacks/constants.py S3_BUCKET, every Lambda env var and the
#    CloudFront origins), then re-apply its policy and lifecycle, THEN sync:
#      aws s3api create-bucket --bucket matthew-life-platform --region us-west-2 \
#          --create-bucket-configuration LocationConstraint=us-west-2
#      aws s3api put-bucket-versioning --bucket matthew-life-platform \
#          --versioning-configuration Status=Enabled
#      aws s3api put-bucket-policy --bucket matthew-life-platform \
#          --policy file://deploy/bucket_policy.json
#      bash deploy/apply_s3_lifecycle.sh --apply
#      bash deploy/apply_s3_replication.sh --apply     # re-establish the backup itself

# 4. Rebuild everything downstream FROM raw/ — that is the whole premise of backing up
#    only this prefix. DDB metrics come back via each ingestion Lambda's gap-aware
#    backfill; the site + generated artifacts rebuild from git + the generators.

# 5. Re-assert, do not assume:
python3 deploy/drift_sentinel.py --no-write     # raw_replication must return to clean
```

**What this cannot restore:** anything outside `raw/` (see the NOT-protected list) and any
capture written during the outage window that never reached S3 at all.

### Replication failure notice (#6352)

**How a replication failure reaches a person.** `.github/workflows/drift-sentinel.yml` runs
`deploy/drift_sentinel.py --fail-on raw_replication` Mon/Wed/Fri at 19:50 UTC. The sweep's
other checks stay report-only. If `raw_replication` is anything but clean, the step exits 1
and the run fails, and GitHub's failed-workflow notification is the alert. GitHub sends a
scheduled run's notice to the account that last changed the workflow's cron line (the owner's),
subject to that account's Actions notification setting. No alarm, no new service. The run log
carries the `FAIL-ON: raw_replication: …` line with the reason, and `drift-log/latest.json`
keeps the full verdict.

**What turns it red** (`deploy/sentinel_replication.py`):

- drift: no replication configuration, or one that differs from `deploy/s3_replication.json`;
  an unversioned destination; a sampled object FAILED, or still PENDING after 60 minutes; a
  COMPLETED object whose replica is missing; the zone's oldest object with no replica.
- degraded: no daily-writer source has an object newer than 48 h
  (`MAX_SAMPLE_AGE_HOURS`), no recent object could be confirmed replicated, or the registry
  could not be read.
- error: the check itself could not run.

**The sample.** Up to five daily-writer sources from `lambdas/ingestion/source_registry.py`
(date-tree `raw_layout`, not paused, not behavioral, stale window ≤ 72 h). Empty and quiet
sources are skipped. The first three with a recent object are probed, at most nine
`head_object` calls a run. On 2026-12-08 it sampled eightsleep, habitify and todoist.

**Worst-case latency: about 72 hours**, Fri 19:50 UTC → Mon 19:50 UTC, plus the 60-minute
PENDING grace. The owner accepts 2–3 days, provided it is demonstrated (#6352). Faster detection would need S3
replication metrics and an alarm on `OperationsFailedReplication`. Neither was built.

**When it fires:** read the `FAIL-ON` line, then `aws s3api get-bucket-replication --bucket
matthew-life-platform`, the replica bucket's versioning, and `head-object` on the named key on
both sides. Re-apply with `bash deploy/apply_s3_replication.sh --apply` (an AWS write: owner
present). Confirm with `python3 deploy/drift_sentinel.py --no-write --fail-on raw_replication`.

---

## Scenario 7 — Anthropic API outage

**Symptoms:** Daily-brief logs Anthropic 429 / 500 / network errors; coach outputs empty.

**Auto-degradation (already in place):**
- `retry_utils.py` retries 4 attempts with exponential backoff (5s, 15s, 45s)
- After retry exhaustion, falls back to placeholder narratives
- `daily_brief_lambda.py` substitutes a stub for empty journal coach output (V2 P3.5)
- Daily-brief still sends an email even if 3 of 10 coaches fail — quality gate flags it but doesn't block

**Manual intervention (rare):**
- If Anthropic is fully down >1h: pause daily-brief schedule manually
  ```bash
  aws events disable-rule --name daily-brief-schedule --region us-west-2
  # Re-enable when Anthropic recovers
  aws events enable-rule --name daily-brief-schedule --region us-west-2
  ```
- Optional: switch model env var to a cheaper/different Claude model if specific model is degraded
  ```bash
  aws lambda update-function-configuration --function-name daily-brief \
    --environment 'Variables={...,AI_MODEL=claude-sonnet-4-5}' --region us-west-2
  ```

---

## Scenario 8 — Stolen / lost laptop

**Symptoms:** the development laptop is stolen, lost, or otherwise out of your physical
control. This is the consolidated device-loss playbook from the stolen-laptop resilience
audit (epic #1024, 2026-07-11). Audit verdict: **~90% of the platform is recoverable from
AWS + git** — nothing production-critical lives only on the laptop — but a small set of
device-resident credentials and un-pushed work needs deliberate handling.

**First decision — is this a breach or an inconvenience? (FileVault)**
The entire severity of this scenario hinges on macOS FileVault full-disk encryption:
- **FileVault ON and the machine was locked / powered off when lost** → the disk is
  unreadable without your login password. Theft is an *inconvenience*: buy a new machine,
  rebuild it (Scenario: rebuild via the from-zero bootstrap runbook, #1028), and treat the
  rotation checklist below as *precautionary*, not an emergency.
- **FileVault OFF, or the machine was awake / unlocked when taken** → assume **full
  compromise** of everything a logged-in shell could reach. Execute the rotation checklist
  **immediately** — this is Scenario 5 (account compromise) with a device-loss ordering.

FileVault being enabled is the single control that turns this from a breach into a
shrug. It is an owner-verifiable setting (`System Settings → Privacy & Security →
FileVault`); confirming it is tracked in the re-entry hardening story #1029.

### Recovery Point Objective (what could be lost)

**RPO line:** pushed git is safe to the last push; **Claude memory + `datadrops/`
originals are ≤24h behind — the launchd backup job (#1026) is live and covers both legs**,
with the caveat that a scheduled leg is only as good as its last exit code (see the table
note); **un-pushed git WIP = whatever's on `origin`, everything else is gone.**

Grounded in what actually lives *only* on the laptop:

| Laptop-only asset | Backed by | RPO |
|---|---|---|
| Git-tracked code + docs | GitHub `origin` | Last push (near-zero if you push per session) |
| Un-pushed commits / working-tree edits / `git stash` entries | **nothing** | Total loss beyond `origin`; today's orphaned commits + stashes are being rescued under #1025 |
| Claude memory dir (`MEMORY.md` + topic files) | **S3 daily via launchd (#1026 live)** + `/wrap` manual sync | ≤24h (reads `~/.claude`, never TCC-blocked) |
| `datadrops/` originals (raw source drops) | **S3 daily via launchd (#1026)** — the second leg of the same job, unconditional | ≤24h **when the leg is actually succeeding** — it failed daily 2026-07-11→2026-08-30; check the log's `rc=` line, not the schedule |
| On-device break-glass AWS keys | Secrets/IAM (not a data-loss risk — a *compromise* risk) | n/a — see rotation checklist |

The practical takeaway: **push often, and land #1026** so the two laptop-only data
directories stop being a silent loss surface.

### Credential / secret rotation checklist (compromised laptop)

Priority order = blast radius first. The rotation *mechanics* live in Scenario 5 above
and in `docs/SECRETS_ROTATION.md`; this is the device-loss ordering. Do **not** enumerate
key file paths here (defense-in-depth — this doc is exportable and the repo can flip public again) — the device-resident credential inventory is in
`docs/AWS_ACCESS.md` and `docs/ACCOUNTS.md`.

1. **AWS access — do this first (highest blast radius).** `matthew-admin` has no access
   keys (verified 2026-12-13), so there are no long-lived AWS keys on the laptop to kill;
   check that is still true (`aws iam list-access-keys --user-name matthew-admin` → empty)
   and delete any key that has appeared. The laptop's AWS path is IAM Identity Center
   (SSO, `docs/AWS_ACCESS.md` §2): revoke its active sessions and reset that user's
   password and MFA, then the `matthew-admin` console password and MFA (Scenario 5 step 2).
2. **GitHub session + token revocation.** Revoke all other web sessions
   (github.com → Settings → Sessions → *Revoke all other sessions*), regenerate any `gh`
   CLI token / personal access token the laptop held, and audit registered SSH keys
   (remove the stolen machine's key). This stops an attacker pushing to `origin` or
   reading the repo.
3. **Secrets Manager `life-platform/` prefix.** A logged-in shell on the laptop could
   read and write every secret under the prefix. Rotate per the Scenario 5 three-class
   sequence and `docs/SECRETS_ROTATION.md` §"Compromise procedure", in this order:
   (a) internal HMAC signing secrets (`subscriber-token-secret`, `ritual-token-secret`,
   `site-api-origin-secret`) — generate new random values (invalidates outstanding
   tokens, acceptable here); (b) vendor API keys — Hevy / Todoist / Habitify / etc.,
   revoked at each provider then `put-secret-value` (the two legacy Anthropic keys are retired, already disabled
   2026-12-13 and not reissued — nothing reads them, #6351); (c) OAuth refresh tokens — revoke the
   app grant at the provider, then re-run each `setup/` auth flow.
4. **The Whoop single-use-refresh-token trap.** Whoop rotates the refresh token on every
   use, so a *leaked refresh response permanently invalidates it* — if the attacker
   redeems it once, your ingestion 401s; if you re-auth, theirs dies. Either way the fix
   is a full browser re-auth via `setup/setup_whoop_auth.py` (see `docs/SECRETS_ROTATION.md`
   §Whoop). Do this deliberately — a half-finished Whoop re-auth leaves ingestion broken.
5. **Everything else the browser/keychain held.** claude.ai / Claude Code session,
   third-party connector tokens (Notion, Dropbox, …), and any browser-saved provider
   logins. The successor-facing inventory of these accounts is `docs/ACCOUNTS.md`
   (see its estate / break-glass section).

### What's recoverable vs. what's truly lost

**Recoverable from AWS + git (the ~90%):**
- All Lambda code, the 10 CDK stacks, and the site — reproducible from git +
  `deploy/build_bundle.py` + `cdk deploy --all` (see "What IS protected").
- All production data — DynamoDB via 35-day PITR, S3 via versioning.
- All wiki/docs — in git.
- A brand-new machine is brought back online by re-authenticating per
  `docs/AWS_ACCESS.md` and following the from-zero rebuild runbook (#1028).

**Truly lost (the gap the RPO quantifies):**
- Un-pushed git commits, working-tree edits, and `git stash` entries beyond what's on
  `origin` (today's are being rescued under #1025).
- Claude memory changes since the last backup — bounded to ≤24h (the #1026 daily launchd
  backup is live). `datadrops/` rides the same daily job — but "scheduled" is not
  "succeeding": that leg failed on every run from 2026-07-11 to 2026-08-30 while the docs
  called it a deliberate manual push. Confirm freshness from
  `~/Library/Logs/claude-backup/backup-YYYYMMDD.log`, never from the cron entry.
- Any purely-local scratch that was never committed or uploaded.

**Cross-refs:** epic #1024 · git-WIP rescue #1025 · launchd backup that sets the RPO
#1026 · from-zero rebuild runbook #1028 · re-entry hardening (Identity Center, FileVault,
ACCOUNTS estate rows) #1029 · rotation mechanics: Scenario 5 above +
`docs/SECRETS_ROTATION.md`.

---

## Pre-emptive: Daily/weekly backups to keep

Although automatic backups handle most cases, periodically (e.g. monthly):

```bash
# 1. Export full DDB to S3 (one-time snapshot, ~$0.10)
aws dynamodb export-table-to-point-in-time \
    --table-arn arn:aws:dynamodb:us-west-2:205930651321:table/life-platform \
    --s3-bucket matthew-life-platform \
    --s3-prefix backups/ddb/$(date +%Y-%m-%d)/ \
    --export-time $(date -u '+%s') \
    --region us-west-2

# 2. Keep CloudWatch dashboards as JSON
aws cloudwatch list-dashboards --region us-west-2 --query 'DashboardEntries[].DashboardName' --output text \
    | tr '\t' '\n' \
    | xargs -I{} bash -c 'aws cloudwatch get-dashboard --dashboard-name "{}" --region us-west-2 > backups/dashboards/{}.json'

# 3. Lambda code recovery is already covered — no layer snapshot needed.
#    The shared layer (life-platform-shared-utils) was RETIRED 2026-07-06 (#781);
#    shared modules now ship inside every function's own bundle. Per-function code
#    is recoverable from s3://matthew-life-platform/deploys/<fn>/{latest,previous}.zip
#    for 30 days after its last deploy (lifecycle expiry — see "What IS protected"), and
#    the whole tree rebuilds from git + build_bundle.py at any time.
```

---

## Testing the playbook

Once per quarter, rehearse a scenario:
- **Easy:** Restore one DDB item from PITR
- **Medium:** Restore one S3 object from versioning
- **Hard:** Roll back a Lambda via the script + verify

Document outcomes in `docs/INCIDENT_LOG.md` as "DR drill" entries and in the log below.

### DR drills exercised

| Date | Scope | Result | Gaps found |
|---|---|---|---|
| 2026-12-01 | **Monthly table export → ImportTable** (#6352) — export `01796122839246-e33d229d` imported keys-only into the throwaway `life-platform-restore-test`, verified, then deleted | ✅ **54,770 items imported, 0 errors**; the sampled write-once rows matched (see "Monthly table export" above). Evidence: private cost-programme workspace, gate 2 | The drill imported keys only, without the GSIs (a real restore declares them, Restore step 3); an import carries no PITR, deletion protection or TTL (Restore step 5); the fleet cutover from an imported table was not drilled |
| 2026-11-29 | **`raw/` replica copy-back** (Scenario 6b) — every object in `matthew-life-platform-raw-backup` (us-east-2) copied into an isolated restore-test bucket, not the primary | ✅ **41,685 objects copied back in 172 s, 0 errors, 0 missing against the replica, 0 checksum mismatches.** The only source objects absent from the replica are the 25 already KMS-unreadable ones (ADR-053 amendment). Evidence: private cost-programme workspace, gate 2 | Re-creating the primary bucket (Scenario 6b step 3) was not exercised |
| 2026-07-12 | **Scenario-2 swap-back cutover** (#936) — PITR restore into isolated `life-platform-dr-drill-936` + the previously-unexercised repoint path, exercised without touching prod: (a) restored-table content spot-checked against live (whoop DATE#2026-07-12 matched exactly); (b) `iam simulate-principal-policy` on a prod role (site-stats-refresh) vs the restored table; (c) `TABLE_NAME=life-platform-dr-drill-936 cdk diff` on Serve showing IAM + env repointing together; (d) default-`TABLE_NAME` diff showing zero infra change. Drill table torn down after. | ✅ **Cutover path now executable + measured.** Restore to ACTIVE **4m32s**; fleet cutover ≈ 6 min (CI `cdk deploy --all` = 5m31s); **measured RTO ~15 min** vs the asserted 30. | (1) **The documented Path A was broken as written** — every role is least-privilege scoped to the exact `table/life-platform` ARN, so an env-only repoint gets implicitDeny (proven by simulation). (2) **7 hardcoded `"TABLE_NAME": "life-platform"` env literals + 4 `LIFE_PLATFORM_TABLE` literals + core/web/monitoring fallbacks** would have partially reverted any cutover — all now derive from `stacks/constants.py TABLE_NAME` (#936 fix), making Path A a one-env-var deploy. Scenario 2 step 4 rewritten. |
| 2026-07-10 | **DDB PITR restore** (Scenario 1/2) — `restore-table-to-point-in-time --use-latest-restorable-time` into isolated `life-platform-dr-drill`; **+ S3 versioned restore** (Scenario 3) — prior version of `generated/public_stats.json` copied into isolated `backups/dr-drill/` prefix | ✅ **Both paths work.** Restored table ACTIVE in ~10 min (32,152 items ≈ prod's 32,162); spot-checked partition `USER#matthew#SOURCE#whoop / DATE#2026-07-01` matched prod exactly (recovery 88, hrv 52.87, rhr 56). S3 prior version restored to the drill prefix; **live object untouched**. Both drill artifacts torn down after verification. First verifiably-exercised DDB PITR restore (#755). | (1) This doc's pre-emptive "Snapshot the layer" step referenced the retired `life-platform-shared-utils` layer (#781) — **fixed**. (2) `--use-latest-restorable-time` is simpler than the hardcoded `--restore-date-time` in the Scenario 1/2 examples for a drill; examples left as-is (a real incident restores to *before* the bad write). No functional gaps in the restore procedures themselves. | **Scope caveat:** the drill exercised restore-to-isolated-table only — the Scenario-2 swap-back (repoint prod `TABLE_NAME` / export-import) and its 30-min RTO remain UNEXERCISED; tracked in #936.

---

**Verified:** 2026-12-13 (#6652 — read-only re-check of the drill log, the `raw/` replica and export-import drill rows, the `deploys/` lifecycle expiry, the off-account NAS assets, Scenario 5's and Scenario 8's credential steps and the GitHub table below; the other scenarios were not re-verified. Prior: 2026-07-12 Scenario-2 swap-back drill #936; measured RTO ~15 min; Scenario 8 added 2026-07-11, first PITR drill 2026-07-10)


## GitHub repo-configuration reconstruction

The repo's *settings* are reproducible state that lives only in GitHub (wiki-panel
finding, 2026-07-10). If the repo/org were lost, rebuild:

| Setting | Value / where defined |
|---|---|
| Default branch | `main`; squash-merge is the merge convention |
| `production` environment | Required reviewer: Matthew — this is CI's deploy approval gate (`ci-cd.yml` `environment: production`) |
| OIDC identity provider | `token.actions.githubusercontent.com` in IAM (account 205930651321); trust policies on the 5 CI roles — `github-actions-deploy-role`, `-diagnosis-role`, `-golden-eval-role`, `-readonly-role`, `-remediation-role` (inventory: `AWS_ACCESS.md` §4) |
| Other environments | `ungated-deploy` (branch policy only — the deploy role trusts it; ADR-158 "code ships on green") and `github-pages` (branch policy) |
| Actions | Enabled; workflows in `.github/workflows/` (all in-repo — nothing console-only) |
| Repo visibility | **PUBLIC** (verified 2026-12-13). Everything committed — including a pushed branch's history — is world-readable; privacy controls are in `docs/DATA_GOVERNANCE.md` |
| `main` protection | **Two active rulesets**, not classic branch protection (`gh api repos/{owner}/{repo}/branches/main/protection` returns 404 by design): `main-block-force-push-and-deletion` (blocks deletion and non-fast-forward pushes, no bypass) and `main-required-fast-lane` (four required status checks; one `User` bypass actor). Re-derive: `gh api repos/averagejoematt/life-platform/rulesets` |
| Webhooks | None (verified 2026-12-13) |

Re-derive current truth: `gh api repos/averagejoematt/life-platform` + `gh api repos/averagejoematt/life-platform/environments`.
