from pathlib import Path
from app.config import load_config
from app.eligibility import EligibilityChecker
from app.models import Internship


def _checker() -> EligibilityChecker:
    cfg = load_config(Path(__file__).resolve().parent.parent)
    return EligibilityChecker(cfg.eligibility)


def test_excluded_companies():
    c = _checker()
    for comp in ("QSpiders", "Pentagon Space", "qspiders bangalore"):
        item = Internship("1", "Python Developer", comp, "https://vtu.internyet.in/internships/1",
                          location="Bengaluru Urban", work_mode="Offline", payment_type="Free")
        res = c.evaluate(item)
        assert not res.eligible
        assert "Excluded" in res.reason


def test_payment_filtering():
    c = _checker()
    paid = Internship("2", "SOC Analyst", "Acme", "https://vtu.internyet.in/internships/2",
                      location="Remote", work_mode="Remote", payment_type="Paid + Stipend")
    assert not c.evaluate(paid).eligible

    unclear = Internship("3", "SOC Analyst", "Acme", "https://vtu.internyet.in/internships/3",
                         location="Remote", work_mode="Remote", payment_type="")
    res_unclear = c.evaluate(unclear)
    assert not res_unclear.eligible
    assert res_unclear.needs_manual_review

    stipend = Internship("4", "SOC Analyst", "Acme", "https://vtu.internyet.in/internships/4",
                         location="Remote", work_mode="Remote", payment_type="Stipend")
    assert c.evaluate(stipend).eligible


def test_location_and_work_mode_priority():
    c = _checker()
    outside = Internship("5", "Backend Developer", "Acme", "https://vtu.internyet.in/internships/5",
                         location="Mysuru, Karnataka", work_mode="Offline", payment_type="Free")
    assert not c.evaluate(outside).eligible

    remote = Internship("6", "Backend Developer", "Acme", "https://vtu.internyet.in/internships/6",
                        location="Anywhere", work_mode="Remote", payment_type="Free")
    res_remote = c.evaluate(remote)
    assert res_remote.eligible
    assert res_remote.work_mode_rank == 0


def test_equal_domain_prioritization():
    c = _checker()
    cyber = Internship("7", "SOC Analyst", "A", "u1", location="Remote", work_mode="Remote", payment_type="Free")
    swe = Internship("8", "Python Developer", "B", "u2", location="Remote", work_mode="Remote", payment_type="Free")
    ordered = c.sort_fairly([(cyber, c.evaluate(cyber)), (swe, c.evaluate(swe))])
    assert [x[1].matched_domain for x in ordered] == ["cybersecurity", "software_engineering"]
