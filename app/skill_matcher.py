"""Matches internship requirements against the user's actual resume using word-boundary rules."""

from __future__ import annotations

import re
from typing import Any

from app.models import Internship, SkillMatchResult


def _skill_regex(term: str) -> re.Pattern[str]:
    escaped = re.escape(term.strip().lower())
    return re.compile(r"(?<![a-z0-9_])" + escaped + r"(?![a-z0-9_])", flags=re.IGNORECASE)


class SkillMatcher:
    """Extracts relevant skills, projects, and certifications from resume config."""

    def __init__(self, resume_cfg: dict[str, Any]) -> None:
        self.resume_cfg = resume_cfg
        skills_cfg = resume_cfg.get("skills", {})
        self.all_skills: list[str] = (
            list(skills_cfg.get("programming_and_dev", []))
            + list(skills_cfg.get("cybersecurity", []))
            + list(skills_cfg.get("foundations", []))
        )
        self._skill_patterns = [(s, _skill_regex(s)) for s in self.all_skills if s.strip()]
        self.projects: list[dict[str, Any]] = list(resume_cfg.get("projects", []))
        self.certifications: list[str] = list(resume_cfg.get("certifications", []))

    def match(self, internship: Internship) -> SkillMatchResult:
        """Return matched skills, projects, and certifications for the internship."""
        api_skills_lower = {s.strip().lower() for s in (internship.skills or []) if s.strip()}
        full_text = " ".join(
            [
                internship.title or "",
                internship.category or "",
                internship.description or "",
                " ".join(internship.skills or []),
            ]
        )

        # Rank skills that appear in explicit API skills tags ahead of description-only matches
        exact_tag_hits: list[str] = []
        text_hits: list[str] = []
        for skill, pat in self._skill_patterns:
            if skill.lower() in api_skills_lower:
                exact_tag_hits.append(skill)
            elif pat.search(full_text):
                text_hits.append(skill)

        matched_skills = list(dict.fromkeys(exact_tag_hits + text_hits))
        if not matched_skills:
            # Fall back to the first 4 foundational skills actually listed in the user's resume
            matched_skills = self.all_skills[:4] if self.all_skills else ["Python", "SQL", "Git"]

        scored_projects: list[tuple[int, dict[str, Any]]] = []
        for proj in self.projects:
            hits = 0
            for tech in proj.get("tech", []):
                if tech and _skill_regex(str(tech)).search(full_text):
                    hits += 2
            for word in str(proj.get("name", "")).split():
                clean_w = re.sub(r"[^a-zA-Z0-9]", "", word)
                if len(clean_w) >= 4 and _skill_regex(clean_w).search(full_text):
                    hits += 1
            if hits > 0:
                scored_projects.append((hits, proj))

        scored_projects.sort(key=lambda x: x[0], reverse=True)
        matched_projects = [p for _, p in scored_projects]
        if not matched_projects and self.projects:
            matched_projects = [self.projects[0]]

        matched_certs: list[str] = []
        stop_words = {"introduction", "certified", "fundamentals", "learning", "simulation", "related", "with"}
        for cert in self.certifications:
            words = [
                w for w in re.findall(r"[a-zA-Z0-9]+", cert.lower())
                if len(w) > 3 and w not in stop_words
            ]
            if any(_skill_regex(w).search(full_text) for w in words):
                matched_certs.append(cert)

        score = (
            len(exact_tag_hits) * 3
            + len(text_hits) * 2
            + len(matched_projects) * 3
            + len(matched_certs) * 2
        )
        return SkillMatchResult(
            matched_skills=matched_skills[:6],
            matched_projects=matched_projects[:2],
            matched_certifications=matched_certs[:2],
            score=score,
        )
