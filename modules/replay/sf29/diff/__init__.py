"""Pure-Python receipt comparison and opt-in, caller-driven reduction."""
from .report import compare
from .reduce import reduce_case

from .triage import triage

__all__ = ['compare', 'reduce_case', 'triage']
