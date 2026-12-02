"""Failure codes emitted by the standalone video CLI."""

from enum import StrEnum


class FailureDomain(StrEnum):
    INPUT_DATA = "INPUT_DATA"
    ADAPTER_DEFECT = "ADAPTER_DEFECT"
    ENVIRONMENT_DRIFT = "ENVIRONMENT_DRIFT"


class DiagnosisConfidence(StrEnum):
    CONFIRMED = "CONFIRMED"
    PROBABLE = "PROBABLE"
    UNKNOWN = "UNKNOWN"
