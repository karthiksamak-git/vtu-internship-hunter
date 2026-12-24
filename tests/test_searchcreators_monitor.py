"""Tests for searchcreators.org new-opening monitor."""

from pathlib import Path
from unittest.mock import MagicMock

from app.searchcreators_monitor import (
    SearchCreatorsOpening,
    parse_searchcreators_html,
    run_check,
)

SAMPLE_HTML = """
<a href="/vtu-internship/internships/stipend/?branch=CSE"><span class="num">40</span></a>
<a href="/vtu-internship/internships/free/?branch=CSE"><span class="num">247</span></a>
<article class="card job-card hl-stipend" id="job-557" data-job="557" data-title="Software Development Intern (Full-Stack, Cloud &amp; AI)" data-co="KRIMSON Technologies">
  <div class="money"><span class="amt">₹10,000</span><span class="per">per month</span></div>
  <div class="job-facts"><span>Offline (on-site)</span><span>⏱ 6 months</span><span>📍 Bengaluru Urban</span><span>Last date 31 Dec 2026</span></div>
  <div class="co-actions"><a href="https://vtu.internyet.in/internships/13187-software-development-intern-full-stack-cloud-ai">Apply</a></div>
</article>
"""


def test_parse_searchcreators_html_extracts_card_and_totals():
    items, totals = parse_searchcreators_html(SAMPLE_HTML, "Stipend", "https://searchcreators.org/")
    assert len(items) == 1
    assert items[0].job_id == "557"
    assert items[0].title == "Software Development Intern (Full-Stack, Cloud & AI)"
    assert items[0].company == "KRIMSON Technologies"
    assert items[0].stipend == "₹10,000"
    assert items[0].url == "https://vtu.internyet.in/internships/13187-software-development-intern-full-stack-cloud-ai"
    assert totals["site_stipend"] == 40
    assert totals["site_free"] == 247


def test_run_check_seeds_baseline_then_notifies_only_new_openings(tmp_path: Path):
    db_path = tmp_path / "sc.db"
    ntfy = MagicMock()

    initial = [
        SearchCreatorsOpening("101", "Python Intern", "CoA", "https://vtu.internyet.in/internships/101", "Stipend", "₹10,000", "Remote"),
        SearchCreatorsOpening("102", "Web Intern", "CoB", "https://vtu.internyet.in/internships/102", "Free", "", "Hybrid"),
    ]
    totals = {"bengaluru_stipend": 1, "bengaluru_free_only": 1, "bengaluru_total": 2, "site_stipend": 40, "site_free": 247}

    # 1st run: seeds baseline, sends 1 armed confirmation (NOT 2 spam alerts)
    new_cnt, seeded = run_check(db_path, ntfy=ntfy, fetcher=lambda: (initial, totals))
    assert seeded is True
    assert new_cnt == 0
    assert ntfy.send.call_count == 1
    assert "Armed" in ntfy.send.call_args.kwargs["title"]

    # 2nd run: no new openings -> 0 notifications
    new_cnt, seeded = run_check(db_path, ntfy=ntfy, fetcher=lambda: (initial, totals))
    assert seeded is False
    assert new_cnt == 0
    assert ntfy.send.call_count == 1

    # 3rd run: 1 brand-new stipend opening -> immediately pushes 1 high-priority notification with direct link
    updated = initial + [
        SearchCreatorsOpening("103", "ML Engineer Intern", "NewCo", "https://vtu.internyet.in/internships/103", "Stipend", "₹15,000", "Remote"),
    ]
    new_cnt, seeded = run_check(db_path, ntfy=ntfy, fetcher=lambda: (updated, totals))
    assert seeded is False
    assert new_cnt == 1
    assert ntfy.send.call_count == 2
    kwargs = ntfy.send.call_args.kwargs
    assert kwargs["click_url"] == "https://vtu.internyet.in/internships/103"
    assert kwargs["priority"] == "high"
    assert "ML Engineer Intern" in kwargs["title"]


def test_limit_reached_and_passed_cards_are_excluded():
    from unittest.mock import patch
    from app.searchcreators_monitor import fetch_all_openings, is_limit_reached

    seats = {
        "557": ["full", 5, "today"],
        "558": ["open", 2, "today"],
    }
    assert is_limit_reached("557", seats) is True
    assert is_limit_reached("558", seats) is False
    assert is_limit_reached("999", seats) is False

    html_two = SAMPLE_HTML + """
    <article class="card job-card" id="job-558" data-job="558" data-title="Available CSE Intern" data-co="OpenCo">
      <div class="co-actions"><a href="https://vtu.internyet.in/internships/558-open">Apply</a></div>
    </article>
    <article class="card job-card passed" id="job-559" data-job="559" data-title="Expired Intern" data-co="OldCo">
      <div class="co-actions"><a href="https://vtu.internyet.in/internships/559-old">Apply</a></div>
    </article>
    """
    with (
        patch("app.searchcreators_monitor.fetch_html", return_value=html_two),
        patch("app.searchcreators_monitor.fetch_seats", return_value=seats),
    ):
        items, totals = fetch_all_openings()

    assert [i.job_id for i in items] == ["558"]
    assert totals["skipped_full_or_passed"] == 2
