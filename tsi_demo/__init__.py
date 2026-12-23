"""A demo app that reads from TSI for a person who has allowed it. Only Python's standard library."""
from .api import Client, NeedsLogin, api_for
from .calls import TsiError
from .oauth import LoginFailed
from .store import TokenStore

__all__ = ["Client", "NeedsLogin", "TsiError", "LoginFailed", "TokenStore", "api_for"]
__version__ = "1.0.0"
