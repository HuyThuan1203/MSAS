"""MSAS V7 plugin framework (bundled, local, disabled by default). See docs/v7/PLUGIN_SDK.md."""
from .registry import CONTRACT_SUPPORTED, PluginError, Registry, validate_manifest  # noqa: F401
from .runtime import PluginHost, PermissionDenied, Context  # noqa: F401
