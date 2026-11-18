class AskServiceError(Exception):
    code = "upstream_failure"
    message = "The answer service could not complete the request. Please try again."
    status_code = 502


class AskTimeout(AskServiceError):
    code = "upstream_timeout"
    message = "The answer service took too long. Please try again."
    status_code = 504


class AskRateLimited(AskServiceError):
    code = "upstream_rate_limited"
    message = "The answer service is busy. Please try again shortly."
    status_code = 503


class AskUpstreamFailure(AskServiceError):
    code = "upstream_failure"


class InvalidModelOutput(AskServiceError):
    code = "invalid_model_output"
    message = "The answer service returned an invalid response. Please try again."

