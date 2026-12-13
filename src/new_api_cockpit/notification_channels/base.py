"""Safe channel errors may be displayed; arbitrary upstream response text may not."""


class DeliveryError(Exception):
    """Sanitized delivery failure without credentials or raw response bodies."""


class DeliveryUnconfirmed(DeliveryError):
    """The provider may have accepted a submitted message. Never replay."""
