"""Personalized recruiter message generator with strict 1,000-character limit."""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

from app.models import Internship, SkillMatchResult


class MessageGenerator:
    """Generates tailored recruiter messages using optional AI or verified local template."""

    DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
    DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"

    def __init__(
        self,
        resume_cfg: dict[str, Any],
        provider: str = "template",
        max_length: int = 1000,
        model: str = "",
    ) -> None:
        self.resume_cfg = resume_cfg
        self.provider = provider.lower()
        self.max_length = max_length
        self.model = model.strip()

    def generate(self, internship: Internship, match: SkillMatchResult) -> str:
        """Generate a personalized message strictly <= max_length characters."""
        if self.provider == "openai" and os.getenv("OPENAI_API_KEY"):
            msg = self._try_openai(internship, match)
            if msg:
                return self._enforce_limit(msg)
        elif self.provider == "gemini" and os.getenv("GEMINI_API_KEY"):
            msg = self._try_gemini(internship, match)
            if msg:
                return self._enforce_limit(msg)

        return self._enforce_limit(self._template_message(internship, match))

    def _education_summary(self) -> tuple[str, str, str]:
        edu = self.resume_cfg.get("education", {})
        degree = str(edu.get("degree", "B.E. Computer Science and Engineering"))
        grad = str(edu.get("expected_graduation", 2027))
        cgpa = str(edu.get("cgpa", ""))
        return degree, grad, cgpa

    def _template_message(self, internship: Internship, match: SkillMatchResult) -> str:
        degree, grad, cgpa = self._education_summary()
        cgpa_part = f", CGPA {cgpa}" if cgpa else ""

        skills_str = ", ".join(match.matched_skills[:5])
        proj = match.matched_projects[0] if match.matched_projects else None
        if proj:
            summary = str(proj.get("summary") or "").strip()
            if summary:
                proj_sentence = f" Notably, for {proj['name']}, I {summary[0].lower() + summary[1:]}"
            else:
                proj_sentence = (
                    f" In my {proj['name']} project, I worked with "
                    f"{', '.join(proj.get('tech', [])[:3])}."
                )
        else:
            proj_sentence = ""

        cert_sentence = (
            f" I have also completed {match.matched_certifications[0]}."
            if match.matched_certifications
            else ""
        )

        mode_hint = ""
        if internship.work_mode:
            mode_hint = f" I am available for the {internship.work_mode} setup"
            if internship.duration:
                mode_hint += f" ({internship.duration})"
            mode_hint += "."

        return (
            f"Hello {internship.company} Hiring Team,\n\n"
            f"I am a {degree} student (Class of {grad}{cgpa_part}) applying for the "
            f"{internship.title} internship. My practical experience with {skills_str} "
            f"matches your requirements.{proj_sentence}{cert_sentence}{mode_hint}\n\n"
            f"I am keen to contribute from day one and learn from your engineering team. "
            f"Thank you for considering my application."
        )

    def _try_openai(self, internship: Internship, match: SkillMatchResult) -> str | None:
        try:
            prompt = self._build_ai_prompt(internship, match)
            body = json.dumps(
                {
                    "model": self.model or self.DEFAULT_OPENAI_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 300,
                    "temperature": 0.4,
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                "https://api.openai.com/v1/chat/completions",
                data=body,
                headers={
                    "Authorization": f"Bearer {os.getenv('OPENAI_API_KEY')}",
                    "Content-Type": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data["choices"][0]["message"]["content"].strip()
        except Exception:
            return None

    def _try_gemini(self, internship: Internship, match: SkillMatchResult) -> str | None:
        try:
            api_key = os.getenv("GEMINI_API_KEY")
            model_name = self.model or self.DEFAULT_GEMINI_MODEL
            prompt = self._build_ai_prompt(internship, match)
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model_name}:generateContent?key={api_key}"
            )
            body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
            req = urllib.request.Request(
                url, data=body, headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception:
            return None

    def _build_ai_prompt(self, internship: Internship, match: SkillMatchResult) -> str:
        degree, grad, cgpa = self._education_summary()
        edu_fact = f"{degree} (graduating {grad}" + (f", CGPA {cgpa})" if cgpa else ")")

        proj_fact = "none listed"
        if match.matched_projects:
            p = match.matched_projects[0]
            proj_fact = f"{p.get('name', 'Project')}: {p.get('summary', ', '.join(p.get('tech', [])))}"

        cert_fact = ", ".join(match.matched_certifications) if match.matched_certifications else "none"
        role_skills = ", ".join(internship.skills[:8]) if internship.skills else "general software/security"
        jd_excerpt = (internship.description or "")[:400]

        return (
            f"Write a concise, genuine internship application note (strictly under {self.max_length} characters, "
            f"plain text, no markdown bullets or placeholders) for '{internship.title}' at '{internship.company}'.\n"
            f"Role skills: {role_skills}\n"
            f"Role excerpt: {jd_excerpt}\n"
            f"Candidate verified facts ONLY (do NOT invent any skills, companies, or metrics):\n"
            f"- Education: {edu_fact}\n"
            f"- Matched skills: {', '.join(match.matched_skills)}\n"
            f"- Relevant project: {proj_fact}\n"
            f"- Certifications: {cert_fact}\n"
        )

    def _enforce_limit(self, text: str) -> str:
        cleaned = text.strip()
        if len(cleaned) <= self.max_length:
            return cleaned
        return cleaned[: self.max_length - 3].rstrip() + "..."
