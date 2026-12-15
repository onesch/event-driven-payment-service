class WebhookDeliveryError(Exception):
    """
    A webhook notification was not accepted by the receiver.

    ``retryable`` tells whether a later attempt may succeed: network errors,
    timeouts and 5xx responses are temporary, while most 4xx responses are
    the receiver's final answer and repeating the request will not help.
    """

    def __init__(self, url: str, reason: str, *, retryable: bool):
        super().__init__(f"Webhook delivery to {url} failed: {reason}")
        self.url = url
        self.reason = reason
        self.retryable = retryable
