"""Internship eligibility, exclusion, deadline/safety checks, and smart prioritization engine."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.models import EligibilityResult, Internship


def _compile_keyword_pattern(keyword: str) -> re.Pattern[str]:
    """Compile a word-boundary-safe regex for technical terms (handles C++, C#, .NET, full-stack)."""
    escaped = re.escape(keyword.strip().lower())
    prefix = r"(?<![a-z0-9_])"
    suffix = r"(?![a-z0-9_])"
    return re.compile(prefix + escaped + suffix, flags=re.IGNORECASE)


def parse_stipend_value(stipend: str) -> int:
    """Extract the highest monthly rupee figure from a stipend string like '₹10,000 - ₹15,000'."""
    if not stipend:
        return 0
    numbers = re.findall(r"\d[\d,]*", stipend)
    values: list[int] = []
    for num in numbers:
        try:
            values.append(int(num.replace(",", "")))
        except ValueError:
            continue
    return max(values) if values else 0


class EligibilityChecker:
    """Evaluates internships against payment, location, safety, deadline, domain, and exclusion rules."""

    def __init__(self, rules: dict[str, Any]) -> None:
        self.rules = rules
        self.excluded_companies = [
            c.strip().lower() for c in rules.get("excluded_companies", []) if c.strip()
        ]
        self.excluded_title_patterns = [
            (kw, _compile_keyword_pattern(kw))
            for kw in rules.get("excluded_title_keywords", [])
            if kw.strip()
        ]
        self.accepted_payments = {
            re.sub(r"\s+", " ", p.strip().lower())
            for p in rules.get("accepted_payment_types", ["free", "stipend"])
        }
        self.rejected_payments = {
            re.sub(r"\s+", " ", p.strip().lower())
            for p in rules.get(
                "rejected_payment_types",
                ["paid", "paid + stipend", "paid+stipend", "paid & stipend", "paid&stipend", "paid and stipend"],
            )
        }
        loc_cfg = rules.get("location", {})
        self.remote_keywords = [
            k.strip().lower()
            for k in loc_cfg.get("accepted_remote_keywords", ["remote", "work from home", "wfh", "online"])
        ]
        self.city_aliases = [
            c.strip().lower()
            for c in loc_cfg.get(
                "accepted_city_aliases",
                ["bengaluru urban", "bengaluru", "bangalore urban", "bangalore"],
            )
        ]
        self.excluded_city_aliases = [
            c.strip().lower()
            for c in loc_cfg.get(
                "excluded_city_aliases",
                ["bengaluru rural", "bangalore rural"],
            )
        ]
        self.work_mode_priority = [
            m.strip().lower() for m in rules.get("work_mode_priority", ["remote", "hybrid", "offline"])
        ]

        domains = rules.get("domains", {})
        self.domain_patterns: dict[str, list[tuple[str, re.Pattern[str]]]] = {
            domain_name: [
                (kw, _compile_keyword_pattern(kw))
                for kw in keywords
                if str(kw).strip()
            ]
            for domain_name, keywords in domains.items()
            if isinstance(keywords, list)
        }
        self.cyber_patterns = self.domain_patterns.get("cybersecurity", [])
        self.swe_patterns = self.domain_patterns.get("software_engineering", [])

    def is_excluded_company(self, company: str) -> bool:
        norm = company.strip().lower()
        return any(excl in norm for excl in self.excluded_companies if excl)

    def has_excluded_title(self, title: str) -> str:
        """Return matched excluded title keyword if role title is non-CS/non-IT."""
        if not title:
            return ""
        # If the title itself directly matches a target CSE/IT domain keyword, allow it.
        for patterns in self.domain_patterns.values():
            if any(pat.search(title) for _, pat in patterns):
                return ""
        for kw, pat in self.excluded_title_patterns:
            if pat.search(title):
                return kw
        return ""

    def check_deadline(self, deadline: str, today: date | None = None) -> tuple[bool, str]:
        """Return (is_open, reason). Accepts missing deadlines; rejects past YYYY-MM-DD dates."""
        if not deadline:
            return True, ""
        match = re.search(r"(\d{4}-\d{2}-\d{2})", deadline)
        if not match:
            return True, ""
        try:
            dl_date = date.fromisoformat(match.group(1))
        except ValueError:
            return True, ""
        ref = today or date.today()
        if dl_date < ref:
            return False, f"Application deadline expired ({match.group(1)})"
        return True, ""

    def check_payment(self, payment_type: str) -> tuple[bool, bool, str]:
        """Return (accepted, needs_manual_review, reason)."""
        norm = re.sub(r"\s+", " ", payment_type.strip().lower())
        if not norm:
            return False, True, "Unclear payment type (empty)"
        # Always check rejected types FIRST so 'Paid & Stipend' / 'Paid + Stipend' are rejected.
        if any(rej == norm or rej in norm for rej in self.rejected_payments):
            return False, False, f"Rejected payment type: {payment_type}"
        if any(acc == norm or acc in norm for acc in self.accepted_payments):
            return True, False, f"Accepted payment type: {payment_type}"
        return False, True, f"Unclear payment type: {payment_type}"

    def check_location_and_mode(self, location: str, work_mode: str) -> tuple[bool, int, str]:
        """Return (accepted, work_mode_rank, reason)."""
        loc_norm = re.sub(r"\s+", " ", location.strip().lower())
        mode_norm = re.sub(r"\s+", " ", work_mode.strip().lower())

        is_remote = any(k in mode_norm or k in loc_norm for k in self.remote_keywords)
        if is_remote:
            rank = self.work_mode_priority.index("remote") if "remote" in self.work_mode_priority else 0
            return True, rank, "Remote internship accepted"

        if not loc_norm or loc_norm == "not specified":
            return False, 99, "Unclear location requirement"

        # Explicitly reject excluded cities such as 'Bangalore Rural' / 'Bengaluru Rural'
        # unless an explicit accepted urban alias is also present.
        has_excluded_city = any(excl in loc_norm for excl in self.excluded_city_aliases)
        has_urban_explicit = any(
            alias in loc_norm for alias in ("bengaluru urban", "bangalore urban")
        )
        if has_excluded_city and not has_urban_explicit:
            return False, 99, f"Location outside Bengaluru Urban: {location}"

        is_bengaluru = any(
            _compile_keyword_pattern(alias).search(loc_norm) for alias in self.city_aliases
        )
        if not is_bengaluru:
            return False, 99, f"Location outside Bengaluru Urban: {location}"

        if "hybrid" in mode_norm:
            rank = self.work_mode_priority.index("hybrid") if "hybrid" in self.work_mode_priority else 1
            return True, rank, "Hybrid internship in Bengaluru Urban"

        rank = self.work_mode_priority.index("offline") if "offline" in self.work_mode_priority else 2
        return True, rank, "Offline/On-site internship in Bengaluru Urban"

    def match_domain(self, internship: Internship) -> str:
        """Return best-matching configured CSE/IT domain name or '' using weighted word-boundary matching.

        Categories are excluded from being the SOLE trigger because many VTU listings
        tag all 10 portal categories indiscriminately.
        """
        title_text = internship.title or ""
        skills_text = " ".join(internship.skills or [])
        desc_text = internship.description or ""

        def _score(patterns: list[tuple[str, re.Pattern[str]]]) -> float:
            total = 0.0
            for _kw, pat in patterns:
                if pat.search(title_text):
                    total += 3.0
                if skills_text and pat.search(skills_text):
                    total += 2.0
                if desc_text and pat.search(desc_text):
                    total += 1.0
            return total

        best_domain = ""
        best_score = 0.0
        for domain_name, patterns in self.domain_patterns.items():
            score = _score(patterns)
            if score > best_score:
                best_score = score
                best_domain = domain_name
        return best_domain

    def passes_fast_prefilter(
        self, internship: Internship, today: date | None = None
    ) -> tuple[bool, str, bool]:
        """Cheap list-level check run BEFORE fetching the detail API endpoint.

        Returns (should_enrich, skip_reason, needs_manual_review).
        """
        if self.is_excluded_company(internship.company):
            return False, f"Excluded company: {internship.company}", False
        excl_title = self.has_excluded_title(internship.title)
        if excl_title:
            return False, f"Excluded non-target role title ({excl_title}): {internship.title}", False
        if internship.already_applied:
            return False, "Already applied on website", False
        if internship.is_closed_or_removed:
            return False, "Internship is closed or removed", False
        if not internship.is_application_enabled:
            return False, "Applications disabled by company/portal", False
        if internship.is_under_scrutiny:
            return False, "Company is under VTU scrutiny", False

        dl_ok, dl_reason = self.check_deadline(internship.deadline, today=today)
        if not dl_ok:
            return False, dl_reason, False

        pay_ok, pay_manual, pay_reason = self.check_payment(internship.payment_type)
        if not pay_ok:
            return False, pay_reason, pay_manual

        # Only reject on location at prefilter if location IS present and clearly outside Bengaluru
        # (non-remote listings with null city in list response may still have city in detail response).
        if internship.location or any(
            k in (internship.work_mode or "").lower() for k in self.remote_keywords
        ):
            loc_ok, _, loc_reason = self.check_location_and_mode(
                internship.location, internship.work_mode
            )
            if not loc_ok:
                return False, loc_reason, False

        return True, "", False

    def evaluate(
        self, internship: Internship, today: date | None = None, skill_score: int = 0
    ) -> EligibilityResult:
        """Evaluate all eligibility rules in strict order."""
        if self.is_excluded_company(internship.company):
            return EligibilityResult(False, f"Excluded company: {internship.company}")

        excl_title = self.has_excluded_title(internship.title)
        if excl_title:
            return EligibilityResult(
                False, f"Excluded non-target role title ({excl_title}): {internship.title}"
            )

        if internship.already_applied:
            return EligibilityResult(False, "Already applied on website")

        if internship.is_closed_or_removed:
            return EligibilityResult(False, "Internship is closed or removed")

        if not internship.is_application_enabled:
            return EligibilityResult(False, "Applications disabled by company/portal")

        if internship.is_under_scrutiny:
            return EligibilityResult(False, "Company is under VTU scrutiny")

        dl_ok, dl_reason = self.check_deadline(internship.deadline, today=today)
        if not dl_ok:
            return EligibilityResult(False, dl_reason)

        pay_ok, pay_manual, pay_reason = self.check_payment(internship.payment_type)
        if not pay_ok:
            return EligibilityResult(False, pay_reason, needs_manual_review=pay_manual)

        loc_ok, mode_rank, loc_reason = self.check_location_and_mode(
            internship.location, internship.work_mode
        )
        if not loc_ok:
            return EligibilityResult(False, loc_reason)

        domain = self.match_domain(internship)
        if not domain:
            return EligibilityResult(
                False, "Domain outside CSE/IT roles"
            )

        stipend_val = parse_stipend_value(internship.stipend)
        is_stipend = "stipend" in internship.payment_type.lower()
        priority_score = (
            (1000.0 if is_stipend else 0.0)
            + min(stipend_val / 100.0, 500.0)
            + (200.0 if internship.is_job_offer else 0.0)
            + (skill_score * 15.0)
        )

        return EligibilityResult(
            eligible=True,
            reason=f"Eligible ({domain}; {loc_reason}; {pay_reason})",
            matched_domain=domain,
            work_mode_rank=mode_rank,
            stipend_value=stipend_val,
            priority_score=priority_score,
        )

    @staticmethod
    def sort_fairly(
        items: list[tuple[Internship, EligibilityResult]]
    ) -> list[tuple[Internship, EligibilityResult]]:
        """Interleave all matched CSE/IT domains fairly.

        Within each domain, orders by:
        1. work_mode_rank ascending (Remote > Hybrid > Offline)
        2. priority_score descending (Stipend + PPO + Resume Match Score)
        """
        sort_key = lambda x: (x[1].work_mode_rank, -x[1].priority_score, -x[1].stipend_value)
        preferred_order = ["cybersecurity", "software_engineering", "cse_it"]
        buckets: dict[str, list[tuple[Internship, EligibilityResult]]] = {}
        for entry in items:
            buckets.setdefault(entry[1].matched_domain, []).append(entry)

        domain_keys = [d for d in preferred_order if d in buckets] + [
            d for d in buckets if d not in preferred_order
        ]
        sorted_buckets = [sorted(buckets[d], key=sort_key) for d in domain_keys]

        ordered: list[tuple[Internship, EligibilityResult]] = []
        max_len = max((len(b) for b in sorted_buckets), default=0)
        for i in range(max_len):
            for bucket in sorted_buckets:
                if i < len(bucket):
                    ordered.append(bucket[i])
        return ordered
