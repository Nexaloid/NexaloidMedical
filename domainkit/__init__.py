"""Nexaloid domain-kit: generic release bundling and runtime loading.

This kit is the canonical template for domain repositories (finance, and future
domains). A domain repo vendors a copy of this directory and drives it with a
``domain.json`` config:

    domainkit/
      releasekit.py   generic build + gate + bundle + index + zip
      loader.py       generic runtime loader (verifies release.json hashes)
      scaffold.py     generate a new domain repository skeleton
      VERSION         kit version, recorded by generated repos

Keeping the kit vendored (instead of importing a sibling repository) means a
domain repo builds and publishes from a clean checkout, including CI.
"""

KIT_VERSION = "1.0.0"
