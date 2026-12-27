"""The key broker (docs/designs/key-broker.md): the keys live here, in a Windows service, never in
a process the owner runs. This package must not import `cuse`: it is copied alone into Program Files.
Stdlib, `requests` and `certifi` only."""
VERSION = "2"
