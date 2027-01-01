"""ServeFold native adapter. Importing the package does not initialize vLLM."""
from .engine import Session

__all__ = ["Session"]
