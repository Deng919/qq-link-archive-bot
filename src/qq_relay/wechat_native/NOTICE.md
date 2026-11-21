# Third party source

`database.py` derives from `wechatauto-replica` 1.2.10, commit
`7314a40a0e5ec8847e046ac8c51ba01ecdcdd024`, under Apache-2.0.
The original license is in `LICENSE-replica.txt`. Changes: replace the GUI
package logger dependency with a silent standard-library logger, require DPAPI
for persisted key caches, reject plaintext fallback and suppress account-bearing
console diagnostics. A bound
subclass disables other-account discovery, fallback and plaintext key stores.

The native JavaScript agents, bridge and incremental receive adapter were
written independently for the exact installed Weixin 4.2.0.53 DLL hash.
They do not use the incompatible fixed offsets from WeChat-Hook 4.1.10.27.
