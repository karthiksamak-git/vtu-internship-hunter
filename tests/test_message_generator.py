from pathlib import Path
from app.config import load_config
from app.message_generator import MessageGenerator
from app.models import Internship
from app.skill_matcher import SkillMatcher


def test_message_under_1000_chars():
    cfg = load_config(Path(__file__).resolve().parent.parent)
    resume = cfg.eligibility["resume"]
    matcher = SkillMatcher(resume)
    gen = MessageGenerator(resume, provider="template", max_length=1000)

    item = Internship(
        listing_id="11",
        title="Full-Stack MERN Developer Intern",
        company="TechLabs",
        url="https://vtu.internyet.in/internships/11",
        description="Build web apps with JavaScript, HTML, CSS, SQL, and Python.",
    )
    msg = gen.generate(item, matcher.match(item))
    assert 50 < len(msg) <= 1000
    assert "TechLabs" in msg
    assert "Full-Stack MERN Developer Intern" in msg
