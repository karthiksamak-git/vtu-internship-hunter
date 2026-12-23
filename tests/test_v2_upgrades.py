"""Tests for VTU Internship Hunter v2.0 upgrades and live-portal bug fixes."""

from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

from app.authentication import AuthenticationManager
from app.config import load_config
from app.database import Database
from app.duplicate_checker import DuplicateChecker
from app.eligibility import EligibilityChecker, parse_stipend_value
from app.listing_extractor import ListingExtractor, strip_html
from app.message_generator import MessageGenerator
from app.models import ApplicationStatus, Internship
from app.monitor import InternshipMonitor
from app.response_handler import ResponseHandler, ResponseOutcome
from app.skill_matcher import SkillMatcher


def _checker() -> EligibilityChecker:
    cfg = load_config(Path(__file__).resolve().parent.parent)
    return EligibilityChecker(cfg.eligibility)


def test_parse_v2_api_item_and_merge_detail():
    ext = ListingExtractor("https://vtu.internyet.in")
    raw_list = {
        "id": 21835,
        "title": "Security Analyst Intern",
        "slug": "3896-security-analyst-intern",
        "type": "Stipend",
        "fee": None,
        "stipend": "15000",
        "duration": "6 month",
        "deadline": "2026-12-31",
        "description": "Short teaser...",
        "work_mode": "Remote",
        "is_job_offer": True,
        "job_offer_package": "5,00,000",
        "company": {
            "name": "CyberSafe Labs",
            "slug": "cybersafe-labs",
            "is_application_enabled": True,
            "is_under_scrutiny": False,
        },
        "city": {"name": "Bengaluru Urban"},
        "internship_applied": False,
    }
    item = ext.parse_api_item(raw_list)
    assert item is not None
    assert item.listing_id == "3896-security-analyst-intern"
    assert item.api_id == 21835
    assert item.company == "CyberSafe Labs"
    assert item.stipend == "15000"
    assert item.location == "Bengaluru Urban"
    assert item.is_job_offer is True

    detail = {
        "description": "Full role description for SOC and Python scripting.",
        "content": "<p>Work with <strong>Wireshark</strong> &amp; <em>Splunk</em>.</p>",
        "skills": ["Python", "Wireshark", "Splunk"],
        "categories": ["Cybersecurity", "Software"],
        "is_closed_or_removed": False,
        "is_application_enabled": True,
    }
    ext.merge_detail_payload(item, detail)
    assert item.detail_loaded is True
    assert "Wireshark & Splunk" in item.description
    assert item.skills == ["Python", "Wireshark", "Splunk"]
    assert strip_html("<div>Hello &amp; <b>World</b></div>") == "Hello & World"


def test_rejects_paid_and_stipend_with_ampersand():
    c = _checker()
    item = Internship(
        "paid-amp",
        "Python Developer",
        "Acme",
        "https://vtu.internyet.in/internships/paid-amp",
        location="Remote",
        work_mode="Remote",
        payment_type="Paid & Stipend",
    )
    res = c.evaluate(item, today=date(2026, 12, 23))
    assert not res.eligible
    assert "Rejected payment type" in res.reason


def test_rejects_bangalore_rural_accepts_bengaluru_urban():
    c = _checker()
    rural = Internship(
        "rural-1",
        "Python Developer",
        "Acme",
        "https://vtu.internyet.in/internships/rural-1",
        location="Bangalore Rural",
        work_mode="Onsite",
        payment_type="Free",
    )
    assert not c.evaluate(rural, today=date(2026, 12, 23)).eligible

    urban = Internship(
        "urban-1",
        "Python Developer",
        "Acme",
        "https://vtu.internyet.in/internships/urban-1",
        location="Bengaluru Urban",
        work_mode="Onsite",
        payment_type="Free",
    )
    assert c.evaluate(urban, today=date(2026, 12, 23)).eligible


def test_rejects_expired_closed_scrutiny_and_disabled():
    c = _checker()
    base = dict(
        listing_id="x",
        title="Python Developer",
        company="Acme",
        url="https://vtu.internyet.in/internships/x",
        location="Remote",
        work_mode="Remote",
        payment_type="Stipend",
    )
    expired = Internship(**base, deadline="2026-12-01")
    assert not c.evaluate(expired, today=date(2026, 12, 23)).eligible

    scrutiny = Internship(**base, is_under_scrutiny=True)
    assert not c.evaluate(scrutiny, today=date(2026, 12, 23)).eligible

    disabled = Internship(**base, is_application_enabled=False)
    assert not c.evaluate(disabled, today=date(2026, 12, 23)).eligible

    closed = Internship(**base, is_closed_or_removed=True)
    assert not c.evaluate(closed, today=date(2026, 12, 23)).eligible


def test_word_boundary_domain_matching_avoids_false_positives():
    c = _checker()
    # "Williams" contains "iam" and "Equal" contains "qa" - must NOT match cyber/SWE!
    civil = Internship(
        "civil-1",
        "Civil Site Engineer Intern",
        "Williams Builders",
        "https://vtu.internyet.in/internships/civil-1",
        location="Bengaluru Urban",
        work_mode="Onsite",
        payment_type="Stipend",
        description="Equal opportunity construction role with AutoCAD and concrete QA checks.",
        categories=["Software", "Cybersecurity", "Civil"],
    )
    # Note: "QA" as standalone word would match SWE, so test pure non-tech description:
    civil_clean = Internship(
        "civil-2",
        "Civil Site Engineer Intern",
        "Williams Builders",
        "https://vtu.internyet.in/internships/civil-2",
        location="Bengaluru Urban",
        work_mode="Onsite",
        payment_type="Stipend",
        description="Williams equal opportunity structural supervision and concrete curing.",
        categories=["Software", "Cybersecurity", "Civil"],
    )
    assert c.match_domain(civil_clean) == ""
    assert not c.evaluate(civil_clean, today=date(2026, 12, 23)).eligible

    # Civil site engineer mentioning construction QA must ALSO be rejected!
    assert not c.evaluate(civil, today=date(2026, 12, 23)).eligible


def test_smart_ranking_prefers_stipend_and_match_score():
    c = _checker()
    assert parse_stipend_value("₹10,000 - ₹18,000") == 18000

    free_swe = Internship(
        "s1", "Backend Developer", "A", "u1", location="Remote", work_mode="Remote", payment_type="Free"
    )
    stipend_swe = Internship(
        "s2",
        "Backend Developer",
        "B",
        "u2",
        location="Remote",
        work_mode="Remote",
        payment_type="Stipend",
        stipend="15000",
        is_job_offer=True,
    )
    ordered = c.sort_fairly(
        [
            (free_swe, c.evaluate(free_swe, skill_score=5)),
            (stipend_swe, c.evaluate(stipend_swe, skill_score=10)),
        ]
    )
    assert ordered[0][0].listing_id == "s2"


def test_auth_and_response_detect_sign_in_hyphen_route():
    auth = AuthenticationManager("https://vtu.internyet.in/sign-in")
    assert auth.is_login_url("https://vtu.internyet.in/sign-in")
    assert auth.is_login_url("https://vtu.internyet.in/sign-in?redirect=/internships")

    rh = ResponseHandler()
    assert (
        rh.classify("Welcome back", current_url="https://vtu.internyet.in/sign-in")
        == ResponseOutcome.LOGIN_EXPIRED
    )


def test_ai_prompt_uses_dynamic_resume_config():
    custom_resume = {
        "education": {"degree": "B.Tech IT", "expected_graduation": 2028, "cgpa": "9.1/10"},
        "skills": {"programming_and_dev": ["Python", "React"]},
        "projects": [{"name": "CloudGuard", "tech": ["Python"], "summary": "Built a scanner."}],
        "certifications": ["AWS Cloud Practitioner"],
    }
    gen = MessageGenerator(custom_resume, provider="gemini", max_length=1000)
    matcher = SkillMatcher(custom_resume)
    item = Internship("p1", "Python Intern", "Co", "u1", skills=["Python"])
    prompt = gen._build_ai_prompt(item, matcher.match(item))
    assert "B.Tech IT" in prompt
    assert "9.1/10" in prompt
    assert "CloudGuard" in prompt
    assert "Cipher-Lab" not in prompt


def test_database_stats_and_csv_export(tmp_path: Path):
    db = Database(tmp_path / "v2.db")
    item = Internship(
        "101-python-intern",
        "Python Backend Intern",
        "TechCo",
        "https://vtu.internyet.in/internships/101-python-intern",
        location="Bengaluru Urban",
        work_mode="Remote",
        payment_type="Stipend",
        stipend="12000",
        skills=["Python", "SQL"],
    )
    db.upsert_listing(
        item,
        ApplicationStatus.DRY_RUN,
        "Eligible",
        domain="software_engineering",
        match_score=12,
        recruiter_message="Hello TechCo!",
    )
    stats = db.get_stats()
    assert stats["dry_run"] == 1
    assert stats["total"] == 1

    csv_path = tmp_path / "export.csv"
    count = db.export_csv(csv_path)
    assert count == 1
    csv_text = csv_path.read_text(encoding="utf-8")
    assert "Python Backend Intern" in csv_text
    assert "Hello TechCo!" in csv_text


def test_monitor_respects_max_apply_cap(tmp_path: Path):
    cfg = load_config(Path(__file__).resolve().parent.parent)
    db = Database(tmp_path / "cap.db")
    extractor = MagicMock()
    extractor.extract_all.return_value = [
        Internship(
            f"slug-{i}",
            "Python Developer Intern",
            f"Co{i}",
            f"https://vtu.internyet.in/internships/slug-{i}",
            location="Remote",
            work_mode="Remote",
            payment_type="Stipend",
            stipend="10000",
            detail_loaded=True,
        )
        for i in range(5)
    ]
    app_mgr = MagicMock()
    app_mgr.dry_run = False
    app_mgr.apply.return_value = ResponseOutcome.SUCCESS

    mon = InternshipMonitor(
        config=cfg,
        browser=MagicMock(),
        auth=MagicMock(),
        extractor=extractor,
        eligibility=EligibilityChecker(cfg.eligibility),
        duplicate_checker=DuplicateChecker(db),
        app_manager=app_mgr,
        db=db,
        notifier=MagicMock(),
        logger=MagicMock(),
        skill_matcher=SkillMatcher(cfg.eligibility["resume"]),
        api_only=True,
        max_apply=2,
    )
    assert mon.run_once() is True
    assert app_mgr.apply.call_count == 2


def test_notify_matches_sends_once_and_deduplicates_across_runs(tmp_path: Path):
    from app.application_manager import ApplicationManager

    cfg = load_config(Path(__file__).resolve().parent.parent)
    db = Database(tmp_path / "notify.db")
    item = Internship(
        "slug-notify-1",
        "Python Developer Intern",
        "CloudCo",
        "https://vtu.internyet.in/internships/slug-notify-1",
        location="Remote",
        work_mode="Remote",
        payment_type="Stipend",
        stipend="12000",
        detail_loaded=True,
    )
    extractor = MagicMock()
    extractor.extract_all.return_value = [item]

    notifier = MagicMock()
    skill_matcher = SkillMatcher(cfg.eligibility["resume"])
    app_mgr = ApplicationManager(
        browser=MagicMock(),
        db=db,
        skill_matcher=skill_matcher,
        message_gen=MessageGenerator(cfg.eligibility["resume"], provider="template"),
        response_handler=ResponseHandler(),
        notifier=notifier,
        dry_run=True,
        notify_matches=True,
    )
    mon = InternshipMonitor(
        config=cfg,
        browser=MagicMock(),
        auth=MagicMock(),
        extractor=extractor,
        eligibility=EligibilityChecker(cfg.eligibility),
        duplicate_checker=DuplicateChecker(db, skip_notified=True),
        app_manager=app_mgr,
        db=db,
        notifier=notifier,
        logger=MagicMock(),
        skill_matcher=skill_matcher,
        api_only=True,
        max_apply=10,
    )

    # First run notifies once and stores NOTIFIED status
    assert mon.run_once() is True
    assert notifier.notify_match.call_count == 1
    assert db.get_listing("slug-notify-1")["status"] == ApplicationStatus.NOTIFIED.value

    # Second run skips already-notified listing (no duplicate spam)
    assert mon.run_once() is True
    assert notifier.notify_match.call_count == 1

    # Live auto-apply (skip_notified=False) still treats NOTIFIED as eligible to apply
    assert DuplicateChecker(db, skip_notified=False).is_duplicate(item)[0] is False


def test_accepts_any_cse_it_role_and_rejects_non_cs():
    c = _checker()
    for title in (
        "Machine Learning Intern",
        "Data Science & Analytics Intern",
        "Android App Developer Intern",
        "Cloud Computing (AWS) Intern",
        "IoT & Embedded Systems Intern",
    ):
        item = Internship(
            f"cse-{title}",
            title,
            "TechCo",
            "https://vtu.internyet.in/internships/x",
            location="Remote",
            work_mode="Remote",
            payment_type="Stipend",
        )
        res = c.evaluate(item, today=date(2026, 12, 23))
        assert res.eligible, f"Expected eligible for {title}: {res.reason}"

    for title in (
        "Mechanical Design Intern",
        "HR Intern",
        "Sales & Marketing Intern",
        "Civil Site Engineer",
    ):
        item = Internship(
            f"noncs-{title}",
            title,
            "OtherCo",
            "https://vtu.internyet.in/internships/y",
            location="Remote",
            work_mode="Remote",
            payment_type="Stipend",
        )
        assert not c.evaluate(item, today=date(2026, 12, 23)).eligible


def test_ntfy_notifier_sends_direct_click_link_and_action():
    from unittest.mock import patch
    from app.notifications.webhook import NtfyNotifier

    notifier = NtfyNotifier(topic="vtu-test-topic")
    captured = {}

    class _FakeResp:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=10):
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        captured["body"] = req.data.decode("utf-8")
        return _FakeResp()

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        ok = notifier.send(
            message="New Match: ML Intern @ Acme",
            title="New VTU Match: ML Intern @ Acme (₹10000)",
            click_url="https://vtu.internyet.in/internships/123-ml-intern",
            priority="high",
            tags="briefcase,moneybag",
        )

    assert ok is True
    assert captured["url"] == "https://ntfy.sh/vtu-test-topic"
    headers_lower = {k.lower(): v for k, v in captured["headers"].items()}
    assert headers_lower["click"] == "https://vtu.internyet.in/internships/123-ml-intern"
    assert "https://vtu.internyet.in/internships/123-ml-intern" in headers_lower["actions"]
    assert headers_lower["priority"] == "high"
    assert "Rs.10000" in headers_lower["title"]
