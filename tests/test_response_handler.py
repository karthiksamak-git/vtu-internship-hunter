from app.response_handler import ResponseHandler, ResponseOutcome


def test_response_classification():
    rh = ResponseHandler()
    assert rh.classify("Application submitted successfully!") == ResponseOutcome.SUCCESS
    assert (
        rh.classify("This company has reached its maximum limit for accepting applications. Please explore other listings!")
        == ResponseOutcome.COMPANY_LIMIT
    )
    assert rh.classify("You have already applied for this role.") == ResponseOutcome.ALREADY_APPLIED
    assert rh.classify("Please verify you are human (CAPTCHA)") == ResponseOutcome.CAPTCHA_OR_BLOCKED
    assert rh.classify("Rate limit", http_status=429) == ResponseOutcome.CAPTCHA_OR_BLOCKED
    assert rh.classify("Forbidden", http_status=403) == ResponseOutcome.CAPTCHA_OR_BLOCKED
