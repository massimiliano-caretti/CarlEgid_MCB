"""
Confidential professional data (health, legal, financial): one rule for every reader and every path out of this
computer. See engine/security/privacy/sensitive.py.
"""

from engine.security.privacy.sensitive import (CATEGORIES, FINANCIAL, HEALTH, LEGAL, NOT_A_MEDICAL_DEVICE, NOT_LEGAL_ADVICE,
                                      NOT_TAX_ADVICE, is_sensitive, mark_sensitive, mask_identifiers,
                                      sensitive_categories)

__all__ = ["CATEGORIES", "FINANCIAL", "HEALTH", "LEGAL", "NOT_A_MEDICAL_DEVICE", "NOT_LEGAL_ADVICE", "NOT_TAX_ADVICE",
           "is_sensitive", "mark_sensitive", "mask_identifiers", "sensitive_categories"]
