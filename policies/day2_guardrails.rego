package day2.guardrails

default allow := false
default disposition := "NOTIFICATION_ONLY"

max_blast_radius := 0.20
min_auto_confidence := 0.85

supported_resource_types := {
  "gke",
  "cloud_run",
  "cloud_sql",
  "gce",
  "dataproc",
  "vertex_ai",
}

action_min_level := {
  "read_telemetry": 0,
  "detect_drift": 0,
  "analyze_finops": 0,
  "prioritize_cves": 0,
  "validate_policy": 0,
  "publish_admin_report": 0,
  "propose_gitops_pr": 1,
  "assisted_rollout_restart": 2,
  "assisted_scale": 2,
  "cleanup_unattached_resource": 3,
  "canary_patch_deploy": 3,
}

# Conservative fallback to L3 for unrecognized action types.
required_level := object.get(action_min_level, input.action_type, 3)

valid_resource_type if {
  not input.resource_type
}

valid_resource_type if {
  input.resource_type in supported_resource_types
}

is_mutating if {
  required_level >= 1
}

# Read-only L0 actions and reporting are always permitted for valid services.
allow if {
  valid_resource_type
  not is_mutating
}

# Mutating actions require automatic mode, required level, dry-run, and caps.
allow if {
  valid_resource_type
  is_mutating
  input.execution_mode == "automatic"
  input.autonomy_level >= required_level
  input.dry_run_passed == true
  input.target_ratio <= max_blast_radius
  not tier0_blocked
  has_resource_limits
}

# Dry run never mutates and never sends external Essential Contacts reports.
disposition := "DRY_RUN" if {
  input.execution_mode == "dry_run"
}

# Execute only under automatic mode when policy, confidence, and Tier-0 pass.
disposition := "EXECUTE" if {
  allow
  is_mutating
  input.execution_mode == "automatic"
  input.confidence >= min_auto_confidence
  not tier0_unapproved
}

tier0_unapproved if {
  input.service_tier == "tier-0"
  input.human_approved != true
}

tier0_blocked if {
  input.service_tier == "tier-0"
  required_level >= 2
  input.human_approved != true
}

has_resource_limits if {
  not input.manifest
}

has_resource_limits if {
  input.resource_type
  input.resource_type != "gke"
}

has_resource_limits if {
  every container in input.manifest.spec.template.spec.containers {
    container.resources.requests.cpu != ""
    container.resources.requests.memory != ""
    container.resources.limits.memory != ""
  }
}

deny contains msg if {
  not valid_resource_type
  msg := sprintf("Unsupported resource_type %q", [input.resource_type])
}

deny contains msg if {
  is_mutating
  input.autonomy_level < required_level
  msg := sprintf("Autonomy level %d is below required level %d for %s", [input.autonomy_level, required_level, input.action_type])
}

deny contains msg if {
  input.target_ratio > max_blast_radius
  msg := sprintf("Blast radius %.2f exceeds cap %.2f", [input.target_ratio, max_blast_radius])
}

deny contains msg if {
  is_mutating
  input.dry_run_passed != true
  msg := "Dry-run validation must pass before mutating actions or PR proposals"
}

deny contains msg if {
  tier0_blocked
  msg := "Tier-0 runtime mutations require explicit human approval"
}
