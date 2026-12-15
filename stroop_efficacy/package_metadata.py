"""Identifiers shared by release builders and packaged runtime."""

BUILD_INFO_SCHEMA_VERSION = 2
BUNDLE_KIND = "bundle"
LOCAL_PSYCHOPY_KIND = "local_psychopy"


def platform_key(system, machine):
    """Normalize CPU architecture aliases without changing build records."""
    machine = machine.lower()
    aliases = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}
    return system, aliases.get(machine, machine)
