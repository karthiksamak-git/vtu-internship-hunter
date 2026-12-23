"""Hybrid listing extractor for VTU InternYet: v2 REST API primary + DOM infinite-scroll fallback."""

from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from app.models import Internship
from app.utils.retry import retry_call

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


class RateLimitOrBlockError(Exception):
    """Raised when VTU API returns HTTP 403 or 429."""

    def __init__(self, message: str, status_code: int = 429, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


def _parse_retry_after(headers: Any) -> float | None:
    """Parse Retry-After header (seconds or HTTP-date) if present."""
    if not headers:
        return None
    val = None
    if hasattr(headers, "get"):
        val = headers.get("retry-after") or headers.get("Retry-After")
    if val is None:
        return None
    raw = str(val).strip()
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    try:
        from datetime import datetime, timezone
        from email.utils import parsedate_to_datetime

        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, delta)
    except Exception:
        return None


def strip_html(raw: str | None) -> str:
    """Convert rich HTML content from VTU detail responses into clean plain text."""
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    text = _TAG_RE.sub(" ", unescaped)
    return _WS_RE.sub(" ", text).strip()


class ListingExtractor:
    """Scrapes VTU InternYet listings via v2 REST API with fixed Playwright DOM fallback."""

    DEFAULT_API_BASE = "https://vtuapi.internyet.in/api/v2"
    USER_AGENT = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )

    def __init__(
        self,
        base_url: str,
        api_base_url: str = DEFAULT_API_BASE,
        page_delay_seconds: float = 0.35,
        max_pages_per_type: int = 50,
        logger: logging.Logger | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_base_url = api_base_url.rstrip("/")
        self.page_delay_seconds = max(0.0, page_delay_seconds)
        self.max_pages_per_type = max(1, max_pages_per_type)
        self.logger = logger

    # ------------------------------------------------------------------
    # Public extraction entry points
    # ------------------------------------------------------------------
    def extract_all(
        self,
        page: Any | None,
        internships_url: str,
        internship_types: list[str] | None = None,
        max_pages: int | None = None,
        api_only: bool = False,
    ) -> list[Internship]:
        """Extract listings via VTU v2 REST API first, falling back to DOM if API fails."""
        try:
            listings = self.extract_via_api(
                page=page,
                internship_types=internship_types,
                max_pages=max_pages,
            )
            if listings or api_only:
                return listings
            if self.logger:
                self.logger.warning("[SCRAPE] API returned 0 listings; falling back to DOM scraper.")
        except RateLimitOrBlockError:
            raise
        except Exception as exc:
            if api_only or page is None:
                raise
            if self.logger:
                self.logger.warning("[SCRAPE] API extraction failed (%s); falling back to DOM.", exc)

        return self.extract_via_dom(page, internships_url, max_scrolls=max_pages or 15)

    def extract_via_api(
        self,
        page: Any | None = None,
        internship_types: list[str] | None = None,
        max_pages: int | None = None,
    ) -> list[Internship]:
        """Fetch structured JSON listings directly from VTU InternYet v2 REST API.

        When `internship_types` is provided (e.g. ['Stipend', 'Free']), queries each
        type server-side to avoid wasting bandwidth on Paid listings.
        """
        types_to_query: list[str | None] = (
            list(internship_types) if internship_types else [None]
        )
        page_limit = max_pages if max_pages is not None else self.max_pages_per_type

        listings: list[Internship] = []
        seen_ids: set[str] = set()

        for itype in types_to_query:
            page_num = 1
            while page_num <= page_limit:
                params: dict[str, Any] = {"page": page_num}
                if itype:
                    params["internship_type"] = itype
                query = urllib.parse.urlencode(params)
                url = f"{self.api_base_url}/internships?{query}"

                payload = self._fetch_json(url, page=page)
                items = payload.get("data") or []
                meta = payload.get("meta") or {}
                pagination = meta.get("pagination") or {}

                if self.logger:
                    self.logger.debug(
                        "[API] type=%s page=%d/%s fetched=%d",
                        itype or "ALL",
                        page_num,
                        pagination.get("last_page", "?"),
                        len(items),
                    )

                for raw in items:
                    item = self.parse_api_item(raw)
                    if item and item.listing_id not in seen_ids:
                        seen_ids.add(item.listing_id)
                        listings.append(item)

                has_more = bool(pagination.get("has_more"))
                last_page = pagination.get("last_page")
                if not items or not has_more or (last_page and page_num >= int(last_page)):
                    break

                page_num += 1
                if self.page_delay_seconds > 0:
                    time.sleep(self.page_delay_seconds)

        return listings

    def enrich_detail(self, internship: Internship, page: Any | None = None) -> Internship:
        """Fetch full detail JSON (/api/v2/internships/<slug>) to populate skills, categories, and full JD."""
        if internship.detail_loaded or not internship.listing_id:
            return internship

        url = f"{self.api_base_url}/internships/{urllib.parse.quote(internship.listing_id, safe='')}"
        try:
            payload = self._fetch_json(url, page=page)
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, dict):
                return internship
            return self.merge_detail_payload(internship, data)
        except RateLimitOrBlockError:
            raise
        except Exception as exc:
            if self.logger:
                self.logger.debug("[API] Detail enrich skipped for %s: %s", internship.listing_id, exc)
            return internship

    def parse_api_item(self, raw: dict[str, Any]) -> Internship | None:
        """Normalize a single VTU v2 API listing dictionary into an Internship model."""
        if not isinstance(raw, dict):
            return None

        slug = str(raw.get("slug") or "").strip()
        api_id = raw.get("id")
        listing_id = slug or (str(api_id) if api_id is not None else "")
        if not listing_id:
            return None

        company_obj = raw.get("company") if isinstance(raw.get("company"), dict) else {}
        city_obj = raw.get("city") if isinstance(raw.get("city"), dict) else {}

        company_name = str(company_obj.get("name") or raw.get("company_name") or "Unknown Company").strip()
        location_name = str(city_obj.get("name") or raw.get("city") or "").strip()
        if not location_name and isinstance(company_obj.get("city"), str):
            location_name = company_obj["city"].strip()

        work_mode = str(raw.get("work_mode") or "").strip()
        payment_type = str(raw.get("type") or "").strip()
        duration_raw = raw.get("duration")
        duration = str(duration_raw).strip() if duration_raw is not None else ""

        app_enabled = raw.get("is_application_enabled")
        comp_enabled = company_obj.get("is_application_enabled")
        is_application_enabled = (
            (True if app_enabled is None else bool(app_enabled))
            and (True if comp_enabled is None else bool(comp_enabled))
        )

        skills = [str(s).strip() for s in (raw.get("skills") or []) if str(s).strip()]
        categories = [str(c).strip() for c in (raw.get("categories") or []) if str(c).strip()]

        return Internship(
            listing_id=listing_id,
            api_id=int(api_id) if api_id is not None else None,
            title=str(raw.get("title") or "Unknown Title").strip(),
            company=company_name,
            company_slug=str(company_obj.get("slug") or "").strip(),
            url=f"{self.base_url}/internships/{listing_id}",
            category=", ".join(categories),
            categories=categories,
            location=location_name,
            work_mode=work_mode,
            payment_type=payment_type,
            stipend=str(raw.get("stipend") or "").strip(),
            fee=str(raw.get("fee") or "").strip(),
            duration=duration,
            deadline=str(raw.get("deadline") or "").strip(),
            total_positions=raw.get("total_positions"),
            is_job_offer=bool(raw.get("is_job_offer", False)),
            job_offer_package=str(raw.get("job_offer_package") or "").strip(),
            is_application_enabled=is_application_enabled,
            is_under_scrutiny=bool(company_obj.get("is_under_scrutiny", False)),
            is_closed_or_removed=bool(raw.get("is_closed_or_removed", False)),
            description=str(raw.get("description") or "").strip(),
            skills=skills,
            apply_locations=list(raw.get("apply_locations") or []),
            already_applied=bool(raw.get("internship_applied", False)),
        )

    def merge_detail_payload(self, internship: Internship, data: dict[str, Any]) -> Internship:
        """Merge detail API response fields into an existing Internship instance."""
        full_desc_parts = [str(data.get("description") or "").strip()]
        content_text = strip_html(data.get("content"))
        if content_text and content_text not in full_desc_parts[0]:
            full_desc_parts.append(content_text)
        merged_desc = "\n".join(p for p in full_desc_parts if p).strip()
        if merged_desc:
            internship.description = merged_desc

        skills = [str(s).strip() for s in (data.get("skills") or []) if str(s).strip()]
        if skills:
            internship.skills = skills

        categories = [str(c).strip() for c in (data.get("categories") or []) if str(c).strip()]
        if categories:
            internship.categories = categories
            internship.category = ", ".join(categories)

        if data.get("apply_locations"):
            internship.apply_locations = list(data["apply_locations"])

        # Fallback city from detail payload / company / apply_locations if list had null city
        if not internship.location:
            city_val = data.get("city")
            if isinstance(city_val, dict) and city_val.get("name"):
                internship.location = str(city_val["name"]).strip()
            elif isinstance(city_val, str) and city_val.strip():
                internship.location = city_val.strip()
            elif internship.apply_locations:
                loc_cities = [
                    str(loc.get("city") or "").strip()
                    for loc in internship.apply_locations
                    if isinstance(loc, dict) and loc.get("city")
                ]
                if loc_cities:
                    internship.location = ", ".join(dict.fromkeys(loc_cities))
            elif isinstance(data.get("company"), dict) and data["company"].get("city"):
                internship.location = str(data["company"]["city"]).strip()

        if "is_closed_or_removed" in data:
            internship.is_closed_or_removed = bool(data["is_closed_or_removed"])
        if "is_application_enabled" in data:
            internship.is_application_enabled = (
                internship.is_application_enabled and bool(data["is_application_enabled"])
            )
        if "internship_applied" in data:
            internship.already_applied = internship.already_applied or bool(data["internship_applied"])

        internship.detail_loaded = True
        return internship

    # ------------------------------------------------------------------
    # Fixed DOM fallback (React SPA + infinite scroll)
    # ------------------------------------------------------------------
    def extract_via_dom(
        self, page: Any, internships_url: str, max_scrolls: int = 15
    ) -> list[Internship]:
        """Scrape internship <article> cards from the live React SPA using infinite scroll."""
        listings: list[Internship] = []
        seen_ids: set[str] = set()

        page.goto(internships_url, wait_until="domcontentloaded")
        self._wait_for_spa_ready(page)

        prev_count = 0
        for scroll_idx in range(max_scrolls):
            cards = page.locator("article")
            count = cards.count()
            if self.logger:
                self.logger.debug("[DOM] Scroll %d: %d <article> cards visible", scroll_idx + 1, count)

            for idx in range(prev_count, count):
                internship = self._parse_article_card(cards.nth(idx))
                if internship and internship.listing_id not in seen_ids:
                    seen_ids.add(internship.listing_id)
                    listings.append(internship)

            # Trigger infinite scroll sentinel at bottom of page
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            try:
                page.wait_for_function(
                    "(prev) => document.querySelectorAll('article').length > prev",
                    arg=count,
                    timeout=3500,
                )
            except Exception:
                break
            prev_count = count

        return listings

    def _wait_for_spa_ready(self, page: Any, timeout_ms: int = 15000) -> None:
        """Wait for initial VTU React SPA loading spinner to clear and cards to mount."""
        try:
            spinner = page.get_by_text("Loading...", exact=False).first
            if spinner.is_visible(timeout=1500):
                spinner.wait_for(state="hidden", timeout=timeout_ms)
        except Exception:
            pass
        try:
            page.locator("article").first.wait_for(state="visible", timeout=timeout_ms)
        except Exception:
            pass

    def _parse_article_card(self, card: Any) -> Internship | None:
        """Parse a live VTU InternYet <article> card using its exact DOM structure."""
        try:
            text = card.inner_text(timeout=2000).strip()
            if not text:
                return None

            link = card.locator("header a[href^='/internships/']").first
            if link.count() == 0:
                link = card.locator("a[href*='/internships/']").first
            href = (link.get_attribute("href") or "").strip() if link.count() > 0 else ""

            url = href if href.startswith("http") else f"{self.base_url}{href}"
            listing_id = (
                href.rstrip("/").split("/")[-1]
                if href
                else hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
            )

            # Title from header h3
            title_loc = card.locator("header h3").first
            title = title_loc.inner_text(timeout=1500).strip() if title_loc.count() > 0 else ""

            # Company from header company link (strips leading "at ")
            comp_loc = card.locator("header a[href^='/companies/']").first
            company = ""
            if comp_loc.count() > 0:
                company = re.sub(r"^at\s+", "", comp_loc.inner_text(timeout=1500).strip(), flags=re.I)

            # Payment badge from header pill span
            badge_loc = card.locator("header span.rounded-full").first
            payment_type = badge_loc.inner_text(timeout=1500).strip() if badge_loc.count() > 0 else ""

            # Labeled metadata rows inside section
            location = self._extract_labeled_value(text, "Internship Location:")
            if location.lower() == "not specified":
                location = ""
            work_mode = self._extract_labeled_value(text, "Work mode:")
            duration = self._extract_labeled_value(text, "Duration:")
            stipend = self._extract_labeled_value(text, "Stipend (Per Month):")
            fee = self._extract_labeled_value(text, "Fees:")

            deadline_match = re.search(r"Apply by\s+(\d{4}-\d{2}-\d{2})", text, flags=re.I)
            deadline = deadline_match.group(1) if deadline_match else ""

            lower_text = text.lower()
            already_applied = "already applied" in lower_text
            btn = card.locator("footer button").first
            if btn.count() > 0:
                btn_text = btn.inner_text(timeout=1000).strip().lower()
                if btn_text == "applied" or "already applied" in btn_text:
                    already_applied = True

            if not title:
                lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                title = lines[1] if len(lines) > 1 else (lines[0] if lines else "Unknown Title")
            if not company:
                company = "Unknown Company"

            return Internship(
                listing_id=listing_id,
                title=title,
                company=company,
                url=url,
                location=location,
                work_mode=work_mode,
                payment_type=payment_type,
                stipend=stipend,
                fee=fee,
                duration=duration,
                deadline=deadline,
                description=text,
                already_applied=already_applied,
            )
        except Exception:
            return None

    @staticmethod
    def _extract_labeled_value(text: str, label: str) -> str:
        pattern = re.escape(label) + r"\s*(.+)"
        match = re.search(pattern, text, flags=re.I)
        if not match:
            return ""
        return match.group(1).strip()

    # ------------------------------------------------------------------
    # HTTP JSON fetcher (Playwright APIRequestContext or urllib fallback)
    # ------------------------------------------------------------------
    def _fetch_json(self, url: str, page: Any | None = None) -> dict[str, Any]:
        def _do_request() -> dict[str, Any]:
            if page is not None and hasattr(page, "request"):
                resp = page.request.get(
                    url,
                    headers={"Accept": "application/json"},
                    timeout=20000,
                )
                status = resp.status
                if status in (403, 429):
                    retry_after = _parse_retry_after(getattr(resp, "headers", None))
                    raise RateLimitOrBlockError(
                        f"VTU API returned HTTP {status} for {url}",
                        status_code=status,
                        retry_after=retry_after,
                    )
                if status >= 400:
                    raise RuntimeError(f"VTU API HTTP {status} for {url}")
                return resp.json()

            req = urllib.request.Request(
                url,
                headers={
                    "Accept": "application/json",
                    "User-Agent": self.USER_AGENT,
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code in (403, 429):
                    retry_after = _parse_retry_after(getattr(exc, "headers", None))
                    raise RateLimitOrBlockError(
                        f"VTU API returned HTTP {exc.code} for {url}",
                        status_code=exc.code,
                        retry_after=retry_after,
                    ) from exc
                raise RuntimeError(f"VTU API HTTP {exc.code} for {url}") from exc

        return retry_call(
            _do_request,
            max_retries=3,
            backoff_seconds=2.0,
            recoverable_exceptions=(RuntimeError, OSError, urllib.error.URLError, TimeoutError),
            logger=self.logger,
            operation_name=f"GET {url}",
        )
