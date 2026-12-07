"""vaultgw — the agent-facing credentials gateway.

Implements the split-role design in ``vaultctl/docs/gateway.md``: the store
(``vaultctl``) stays the zero-knowledge root and sits off the agent's request
path; this gateway holds identity tokens, policy and capability placeholders,
and materializes values from the store over its internal unix socket.
"""
__all__ = ["__version__"]
__version__ = "0.1.0"
