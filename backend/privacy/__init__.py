"""AIBridge data masking.

detect   find sensitive columns (name + validated value patterns)
mask     masking methods + free-text scrubbing
policy   approved policies and user roles
enforce  the four enforcement points (AI boundary, results, logs/audit, warehouse load)
api      /privacy endpoints
"""
from .enforce import (guard_prompt, guarded_call, mask_record, mask_rows, mask_staging, masked_columns,
                      redact_line, restore, scan_connector)
from .policy import role_of

__all__ = ["guard_prompt", "guarded_call", "mask_record", "mask_rows", "mask_staging", "masked_columns",
           "redact_line", "restore", "scan_connector", "role_of"]
