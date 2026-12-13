"""Ownership labels for channels returned by Telegram's admined-public-channel API."""
from __future__ import annotations


def admined_public_channel_ownership(entity) -> str:
    """Classify a channel returned by GetAdminedPublicChannelsRequest.

    The Telegram API call already scopes the result to channels administered by
    the authenticated account. The creator flag distinguishes ownership from
    delegated admin access.
    """
    return "creator" if bool(getattr(entity, "creator", False)) else "admin"
