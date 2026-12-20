"""Onboarding downloads (slice 7)."""
from .models import (MANIFEST, DownloadError, DownloadResult,
                     ModelDownloader, ModelSpec,
                     default_download_specs, manifest_view)

__all__ = ["MANIFEST", "DownloadError", "DownloadResult",
           "ModelDownloader", "ModelSpec",
           "default_download_specs", "manifest_view"]
