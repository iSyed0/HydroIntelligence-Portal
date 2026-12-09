"""
Services: the work behind each endpoint (database queries, loading models, predicting).
The route functions in app/api/ stay thin and only translate HTTP <-> these functions.
"""


class NotFoundError(Exception):
    """Something the client asked for does not exist (becomes HTTP 404)."""


class BadRequestError(Exception):
    """The request is valid in form but makes no sense, e.g. start after end (becomes HTTP 400)."""


class ServiceUnavailableError(Exception):
    """A needed resource is missing on the server, e.g. a model file (becomes HTTP 503)."""
