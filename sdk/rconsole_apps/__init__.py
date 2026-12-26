"""Build apps for Rconsole (``ra-apps``). Standard library only."""
from .app import App, File, HTTPError, Request, Response
from .manifest import ManifestError, validate

__version__ = "1.0.0-alpha1"
__all__ = ["App", "File", "HTTPError", "Request", "Response", "ManifestError", "validate", "__version__"]
