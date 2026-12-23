"""Shared data models for VTU Internship Hunter."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ApplicationStatus(str, Enum):
    DISCOVERED = "discovered"
    SKIPPED = "skipped"
    APPLIED = "applied"
    COMPANY_LIMIT = "company_limit"
    MANUAL_REQUIRED = "manual_required"
    FAILED = "failed"
    DRY_RUN = "dry_run"
    NOTIFIED = "notified"


@dataclass
class Internship:
    """Normalized representation of a VTU InternYet listing."""

    listing_id: str
    title: str
    company: str
    url: str
    category: str = ""
    location: str = ""
    work_mode: str = ""
    payment_type: str = ""
    description: str = ""
    skills: list[str] = field(default_factory=list)
    already_applied: bool = False
    # Enriched metadata from VTU InternYet v2 API / detail view
    api_id: int | None = None
    company_slug: str = ""
    categories: list[str] = field(default_factory=list)
    stipend: str = ""
    fee: str = ""
    duration: str = ""
    deadline: str = ""
    total_positions: int | None = None
    is_job_offer: bool = False
    job_offer_package: str = ""
    is_application_enabled: bool = True
    is_under_scrutiny: bool = False
    is_closed_or_removed: bool = False
    apply_locations: list[dict[str, Any]] = field(default_factory=list)
    detail_loaded: bool = False


@dataclass
class EligibilityResult:
    """Outcome of evaluating an internship against all eligibility rules."""

    eligible: bool
    reason: str
    matched_domain: str = ""  # "cybersecurity" | "software_engineering" | ""
    work_mode_rank: int = 99  # 0=remote, 1=hybrid, 2=offline
    needs_manual_review: bool = False
    stipend_value: int = 0
    priority_score: float = 0.0


@dataclass
class SkillMatchResult:
    """Resume-to-internship skill matching result."""

    matched_skills: list[str] = field(default_factory=list)
    matched_projects: list[dict[str, Any]] = field(default_factory=list)
    matched_certifications: list[str] = field(default_factory=list)
    score: int = 0
