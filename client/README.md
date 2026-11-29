# tracebook-client

Python client for [Tracebook](../README.md). It hooks uncaught exceptions and sends them to the
Tracebook API in a background thread, so your project keeps running even when Tracebook is down.

Status: package skeleton only. Capture, the decorator, the logging handler and secret
scrubbing land in phase 2.
