"""Onboarding downloads (slice 7)."""
from .models import (MANIFEST, DownloadError, DownloadResult,
                     ModelDownloader, ModelSpec, manifest_view)

__all__ = ["MANIFEST", "DownloadError", "DownloadResult",
           "ModelDownloader", "ModelSpec", "manifest_view"]
