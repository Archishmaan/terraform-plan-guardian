"""Deterministic checks on `terraform show -json` output.

The verdict is decided here, in plain code. The model never sees attribute
values and cannot change the verdict.
"""
from dataclasses import asdict, dataclass, replace

STATEFUL = {
    "google_sql_database_instance", "google_storage_bucket", "google_bigquery_dataset",
    "google_spanner_instance", "google_compute_disk", "aws_db_instance", "aws_rds_cluster",
    "aws_s3_bucket", "aws_dynamodb_table", "aws_ebs_volume", "aws_efs_file_system",
}
ANYWHERE = {"0.0.0.0/0", "::/0"}
PUBLIC_MEMBERS = {"allUsers", "allAuthenticatedUsers"}
BROAD_ROLES = {"roles/owner", "roles/editor"}


# Safer options are written here, so the model passes them on instead of inventing them.
FIXES = {
    "stateful-destroy": "Avoid the change that forces it, or migrate the data first; add lifecycle prevent_destroy.",
    "destroy": "Confirm nothing depends on it; use create_before_destroy if it is being replaced.",
    "open-ingress": "Limit the source range to known networks, or use a private path such as IAP or a VPN.",
    "unknown-ingress": "Set the source range from a value known at plan time, then plan again.",
    "public-iam": "Grant access to a named group or service account instead.",
    "broad-role": "Use a predefined or custom role with only the permissions needed.",
}


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str  # "block" or "approval"
    address: str
    detail: str
    fix: str = ""


def summarise(plan: dict) -> list[dict]:
    """Every real change, with attribute NAMES only. Values may be secrets."""
    if not isinstance(plan.get("resource_changes", []), list) or "format_version" not in plan:
        raise ValueError("not a Terraform plan: run `terraform show -json tfplan`")
    out = []
    for rc in plan.get("resource_changes", []):
        ch = rc["change"]
        actions = ch["actions"]
        if actions in (["no-op"], ["read"]):
            continue
        before, after = ch.get("before") or {}, ch.get("after") or {}
        unknown = {k for k, v in (ch.get("after_unknown") or {}).items() if v}
        changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)} | unknown
        out.append({"address": rc["address"], "type": rc["type"], "action": _action(actions),
                    "changed_attributes": sorted(changed)})
    return out


def _action(actions: list[str]) -> str:
    return "replace" if {"create", "delete"} <= set(actions) else actions[0]


def _cidrs(kind: str, after: dict) -> set[str]:
    if kind == "google_compute_firewall":
        # An egress or deny rule, or one that is switched off, opens nothing.
        if after.get("direction") == "EGRESS" or after.get("disabled") or not after.get("allow"):
            return set()
        return set(after.get("source_ranges") or [])
    if kind == "aws_security_group":
        blocks = after.get("ingress") or []
    elif kind == "aws_security_group_rule" and after.get("type") == "ingress":
        blocks = [after]
    elif kind == "aws_vpc_security_group_ingress_rule":
        return {after.get("cidr_ipv4"), after.get("cidr_ipv6")} - {None}
    else:
        return set()
    return {c for b in blocks for key in ("cidr_blocks", "ipv6_cidr_blocks") for c in b.get(key) or []}


NETWORK_FIELDS = {"google_compute_firewall": {"source_ranges"},
                  "aws_security_group": {"ingress"},
                  "aws_security_group_rule": {"cidr_blocks", "ipv6_cidr_blocks"},
                  "aws_vpc_security_group_ingress_rule": {"cidr_ipv4", "cidr_ipv6"}}


def run_checks(plan: dict) -> list[Finding]:
    found = []
    for rc in plan.get("resource_changes", []):
        ch, kind, addr = rc["change"], rc["type"], rc["address"]
        actions, after = ch["actions"], ch.get("after") or {}
        if "delete" in actions and kind in STATEFUL:
            found.append(Finding("stateful-destroy", "block", addr,
                                 f"{_action(actions)} would destroy a resource that holds data"))
        elif "delete" in actions:
            found.append(Finding("destroy", "approval", addr, f"{_action(actions)} removes a running resource"))
        if not {"create", "update"} & set(actions):
            continue
        if _cidrs(kind, after) & ANYWHERE:
            found.append(Finding("open-ingress", "block", addr, "allows ingress from the whole internet"))
        unknown = ch.get("after_unknown") or {}
        if any(unknown.get(f) for f in NETWORK_FIELDS.get(kind, ())):
            found.append(Finding("unknown-ingress", "approval", addr,
                                 "the source range is only known after apply, so it cannot be checked"))
        if "_iam_" in kind:
            members = set(after.get("members") or []) | {after.get("member")}
            if members & PUBLIC_MEMBERS:
                found.append(Finding("public-iam", "block", addr, "grants access to everyone"))
            if after.get("role") in BROAD_ROLES:
                found.append(Finding("broad-role", "approval", addr, "grants a project-wide owner or editor role"))
    return [replace(f, fix=FIXES[f.rule]) for f in found]


def verdict(findings: list[Finding]) -> str:
    severities = {f.severity for f in findings}
    return "block" if "block" in severities else "needs_approval" if severities else "pass"


def review(plan: dict) -> dict:
    changes, findings = summarise(plan), run_checks(plan)
    return {"verdict": verdict(findings), "changes": changes, "findings": [asdict(f) for f in findings]}
