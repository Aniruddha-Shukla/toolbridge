"""Code that talks to target systems. Called only by gateway.pipeline.

Connectors get a tool's binding and already-validated arguments, never request headers
or the caller's credentials: they connect with the gateway's own service account.
"""
