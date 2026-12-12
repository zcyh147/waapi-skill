"""Disclose the result-only boundary for combined property paste selection."""

from __future__ import annotations



def disclose_selection(*, call_args, call_metadata, warnings) -> None:
    if "inclusion" not in call_args or "exclusion" not in call_args:
        return
    call_metadata["paste_selection"] = {
        "verification_strength": "result_schema_only", "business_state_verified": False,
        "boundary": "Combined inclusion/exclusion effect remains unverified; no selection precedence or copied-field effect is promised.",
    }
    warnings.append(
        "Paste submits both documented selection lists; the combined inclusion/exclusion effect remains unverified. "
        "Verification checks the native result schema only, not selection precedence or copied field effects.")
