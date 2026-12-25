# Freefall Release Packaging, Signing & Update Feed Runbook

This runbook documents the verified signing contract used by [channel66.py](../scripts/channel66.py), [setup22.py](../scripts/setup22.py), and [release66.py](../scripts/release66.py).

## 1. Two Independent Trust Layers

1. **Ed25519 Feed Signature (`channel66.py` + `setup22.py`):**
   - Message signed: ASCII `Freefall/Windows/x64\n{build}\n{sha256}\n`
   - Public key pinned by the user locally at `%LOCALAPPDATA%\Freefall66\publisher53.pub` (64 hex chars).
   - **Never** commit `publisher53.key` to Git. Keep it offline or in CI secrets.
2. **Authenticode Code Signing (`installer53.nsi` + `freefall-windows.exe`):**
   - Optional host-side Windows SmartScreen signing via `signtool.exe` when building the NSIS `.exe` wrapper on a machine with a code-signing certificate.

## 2. Generate Publisher Keypair (One-Time)

```powershell
.venv\Scripts\python.exe scripts\release66.py keygen --out-dir C:\SecureKeys\freefall
```

Record the printed `fingerprint_sha256` and share `publisher53.pub` out-of-band.

## 3. Build & Sign a Release Feed

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build-release.ps1 `
    -Build 6602 `
    -RuntimeDir E:\path\to\runtime `
    -OutDir Results\Release-6602 `
    -SigningKeyPath C:\SecureKeys\freefall\publisher53.key
```

Use `-SourceOnly` instead of `-RuntimeDir` when building a lightweight source package without embedded CPython. Cargo intermediate folders under `clients/target/` (everything except `clients/target/release/freefall-windows.exe`), `.scratch/`, `legacy/`, `.venv/`, `Results/`, `Photos/`, `.env`, and `*.sqlite` are excluded automatically.

Outputs:
- `Freefall-6602.zip` (deterministic archive with `BUILD.txt` and `files35.json`, excluding `.venv/`, `Results/`, `Photos/`, `.env`, `*.sqlite`)
- `SHA256SUMS.txt`
- `latest.json` (Ed25519-signed manifest matching `channel66.py`)

Modular UI check: whenever `scripts/freefall-windows.ps1` references `ui-settings.ps1`, both `release66.py pack` and `setup22.py unpack` require all four `scripts/ui/ui-*.ps1` files to be present.

## 4. Verify Before Publishing

```powershell
.venv\Scripts\python.exe scripts\release66.py verify `
    --feed-dir Results\Release-6602 `
    --pub-key C:\SecureKeys\freefall\publisher53.pub
```

Upload `Freefall-6602.zip`, `latest.json`, and `SHA256SUMS.txt` to an HTTPS directory without redirects or query parameters (e.g., GitHub Pages / R2 / S3 static folder), and point `%LOCALAPPDATA%\Freefall66\Updates\source.txt` at that folder URL.

## 5. Local End-to-End Dry Run

```powershell
.venv\Scripts\python.exe scripts\release66.py smoke
```

Runs an isolated `keygen → pack(6601) → install → pack(6602) → channel66.refresh → update → tampered signature reject → tampered SHA-256 reject → rollback` cycle in a temporary directory.
