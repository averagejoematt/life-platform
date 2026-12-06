"""tests/test_operational_delete_scope_5513.py — the canary and delete-user-data roles delete only where they must (#5513).

Before #5513 both roles held DynamoDB DeleteItem (and delete-user-data BatchWriteItem + PutItem) on the WHOLE table, so a
bug or a crafted `user_id` could erase any partition, the owner's included. The grants are now partition-scoped:

* canary: one statement per job, each on its own partition (round trip, subscribe check, gate-recheck state);
* delete-user-data: reads stay table-wide (a filtered Scan cannot be key-scoped), writes reach `USER#*` only, and an
  explicit Deny in operational_stack.py takes the protected owner/admin/system partitions back out except the two rows
  the role owns there (the subscriber list and the deletion log).

These are source-level pins: every partition the code writes must sit in the matching allowlist, and the lists cannot
quietly widen. The live proof is the IAM simulator run recorded on #5513 (32 cases, own partitions allowed, every
protected or foreign partition denied).
"""

from __future__ import annotations

import ast
import os
import re
from fnmatch import fnmatch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLICIES = os.path.join(ROOT, "cdk", "stacks", "role_policies_operational.py")
STACK = os.path.join(ROOT, "cdk", "stacks", "operational_stack.py")
CANARY = os.path.join(ROOT, "lambdas", "operational", "canary_lambda.py")
DELETE = os.path.join(ROOT, "lambdas", "operational", "delete_user_data_lambda.py")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _constants() -> dict:
    out = {}
    for node in ast.parse(_read(POLICIES)).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name.startswith(("CANARY_", "DELETE_USER_DATA_")):
                out[name] = ast.literal_eval(node.value)
    return out


def _function_src(name: str) -> str:
    src = _read(POLICIES)
    start = src.index(f"def {name}(")
    end = src.find("\ndef ", start + 5)
    return src[start : end if end != -1 else len(src)]


def _covered(pk: str, allow: tuple) -> bool:
    return any(fnmatch(pk, pat) for pat in allow)


def test_the_partition_lists_are_pinned():
    c = _constants()
    assert c["CANARY_ROUND_TRIP_PARTITIONS"] == ("CANARY#matthew",)
    assert c["CANARY_SUBSCRIBER_PARTITIONS"] == ("USER#matthew#SOURCE#subscribers",)
    assert c["CANARY_STATE_PARTITIONS"] == ("USER#system",)
    assert c["DELETE_USER_DATA_WRITE_PARTITIONS"] == ("USER#*",)
    assert c["DELETE_USER_DATA_WRITE_ACTIONS"] == ["dynamodb:BatchWriteItem", "dynamodb:DeleteItem", "dynamodb:PutItem"]
    assert set(c["DELETE_USER_DATA_PROTECTED_PARTITIONS"]) == {"USER#matthew#*", "USER#admin#*", "USER#system", "USER#system#*"}
    assert set(c["DELETE_USER_DATA_OWNED_PROTECTED_PARTITIONS"]) == {
        "USER#matthew#SOURCE#subscribers",
        "USER#admin#SOURCE#deletion_log",
    }


def test_no_dynamodb_statement_in_either_role_is_table_wide_for_a_write():
    """Every DynamoDB statement granting a write or delete verb carries a LeadingKeys condition."""
    writes = ("PutItem", "DeleteItem", "BatchWriteItem", "UpdateItem")
    for fn in ("operational_canary", "operational_delete_user_data"):
        body = _function_src(fn)
        for stmt in body.split("iam.PolicyStatement(")[1:]:
            granted = re.findall(r'"dynamodb:(\w+)"', stmt) + (["BatchWriteItem"] if "DELETE_USER_DATA_WRITE_ACTIONS" in stmt else [])
            if any(v in writes for v in granted):
                assert "conditions=_leading_keys(" in stmt, f"{fn}: a DynamoDB write statement has no LeadingKeys scope"


def test_every_partition_the_canary_writes_is_in_its_allowlist():
    c = _constants()
    allow = c["CANARY_ROUND_TRIP_PARTITIONS"] + c["CANARY_SUBSCRIBER_PARTITIONS"] + c["CANARY_STATE_PARTITIONS"]
    src = _read(CANARY)
    pks = set(re.findall(r'(?:CANARY_PK|SUBSCRIBERS_PK)\s*=\s*"([^"]+)"', src)) | set(re.findall(r'"pk":\s*\{"S":\s*"([^"]+)"\}', src))
    assert {"CANARY#matthew", "USER#matthew#SOURCE#subscribers", "USER#system"} <= pks, pks
    for pk in pks:
        assert _covered(pk, allow), f"canary writes {pk}, outside its scoped grant"


def test_delete_user_data_writes_land_inside_the_scope_and_the_owned_rows_survive_the_deny():
    c = _constants()
    src = _read(DELETE)
    assert '"pk": "USER#admin#SOURCE#deletion_log"' in src
    assert 'SUBSCRIBERS_PK = f"USER#{SUBSCRIBERS_OWNER_USER_ID}#SOURCE#subscribers"' in src
    assert '":p": f"USER#{user_id}#"' in src, "the user path deletes USER#<id>#* — re-derive the write scope"
    for owned in c["DELETE_USER_DATA_OWNED_PROTECTED_PARTITIONS"]:
        assert _covered(owned, c["DELETE_USER_DATA_WRITE_PARTITIONS"])
        assert _covered(owned, c["DELETE_USER_DATA_PROTECTED_PARTITIONS"]), "an exemption must name a protected row"
    for victim in ("USER#matthew#SOURCE#whoop", "USER#matthew#SOURCE#journal", "USER#admin#SOURCE#other", "USER#system"):
        assert _covered(victim, c["DELETE_USER_DATA_PROTECTED_PARTITIONS"])
        assert victim not in c["DELETE_USER_DATA_OWNED_PROTECTED_PARTITIONS"]
    assert not _covered("USER#matthew2#SOURCE#x", c["DELETE_USER_DATA_PROTECTED_PARTITIONS"])


def test_the_protected_partition_deny_is_wired_on_the_delete_user_data_role():
    stack = _read(STACK)
    at = stack.index("delete_user_data_fn.role.add_to_principal_policy(")
    deny = stack[at : at + 1400]
    assert 'sid="DenyProtectedPartitionWrites"' in deny
    assert "effect=iam.Effect.DENY" in deny
    assert '"ForAnyValue:StringLike": {"dynamodb:LeadingKeys": list(rpo.DELETE_USER_DATA_PROTECTED_PARTITIONS)}' in deny
    assert "rpo.DELETE_USER_DATA_OWNED_PROTECTED_PARTITIONS" in deny and "ForAnyValue:StringNotEquals" in deny
    assert '"dynamodb:UpdateItem"' in deny
