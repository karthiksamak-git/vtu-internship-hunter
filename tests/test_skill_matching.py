from pathlib import Path
from app.config import load_config
from app.models import Internship
from app.skill_matcher import SkillMatcher


def test_skill_matching_against_resume():
    cfg = load_config(Path(__file__).resolve().parent.parent)
    matcher = SkillMatcher(cfg.eligibility["resume"])
    item = Internship(
        listing_id="10",
        title="Cybersecurity & Python Intern",
        company="SecureCorp",
        url="https://vtu.internyet.in/internships/10",
        description="Looking for Python, Linux, Phishing Detection, and Computer Networks fundamentals.",
    )
    res = matcher.match(item)
    assert "Python" in res.matched_skills
    assert "Linux" in res.matched_skills
    assert res.score > 0
