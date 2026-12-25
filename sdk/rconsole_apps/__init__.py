"""Build apps for Rconsole (``ra-apps``). Standard library only."""
from .app import App, File, Request, Response
from .manifest import ManifestError, validate

__version__ = "0.1.0"
__all__ = ["App", "File", "Request", "Response", "ManifestError", "validate", "__version__"]
