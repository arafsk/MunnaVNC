# Release signing runbook — FreeVNC Server

Purpose: sign the AppImages and checksums produced by `.github/workflows/release.yml`, and
let verifiers confirm which key built a release. The release workflow refuses to publish
without `GPG_PRIVATE_KEY`; an unsigned release is not production.

## 1. Key generation (offline/secure host)

Use a dedicated release signing key, separate from any everyday GPG key. Example with
ed25519 (adjust the identity/email):

```bash
gpg --quick-gen-key "FreeVNC Release <release@example.com>" ed25519 sign 2y
gpg --list-keys --keyid-format=long
```

Record the fingerprint (40 hex characters) in the release notes and in the repository's
published public key. Use a strong passphrase; do not use an empty passphrase for a
signing key that protects release artifacts.

Back up the secret key and passphrase immediately:

```bash
gpg --armor --export-secret-keys <fingerprint> > freevnc-release-private.asc
```

Store the private key and passphrase in separate offline/secret stores (encrypted media,
password manager/secret store), test recovery, and never commit either to the repository.
Keep a revocation certificate offline:

```bash
gpg --output freevnc-release-revocation.asc --gen-revoke <fingerprint>
```

## 2. GitHub configuration

Repository/environment secrets:

- `GPG_PRIVATE_KEY` — the armored **secret** key (`gpg --armor --export-secret-keys`).
- `GPG_PASSPHRASE` — the key passphrase.

Scope them to a GitHub environment used by the release job, require review/approval for
that environment, and restrict who can read/modify them. Do not echo secrets; GitHub masks
registered secret values, but avoid printing key material in logs. The release workflow
imports the key, signs each `*.AppImage`, writes `.asc` and `.sha256`, verifies the
signature, and creates the release with all assets.

Publish the public key so verifiers can trust it:

```bash
gpg --armor --export <fingerprint> > packaging/licenses/FREVNC-RELEASE-KEY.asc
```

Commit the public key (not the private key), and state the fingerprint in release notes.
Prefer a keyserver or a signed release note in addition to the repository copy.

## 3. Signing/verification (local or release run)

The release workflow performs:

```bash
echo "$GPG_PRIVATE_KEY" | gpg --batch --import
for f in dist/*.AppImage; do
  gpg --batch --yes --pinentry-mode loopback --passphrase "$GPG_PASSPHRASE" \
    --detach-sign --armor "$f"
  sha256sum "$f" > "$f.sha256"
  gpg --batch --verify "$f.asc" "$f"
done
```

Local verification:

```bash
gpg --import FREVNC-RELEASE-KEY.asc
gpg --verify FreeVNC-Server-x86_64.AppImage.asc FreeVNC-Server-x86_64.AppImage
sha256sum -c FreeVNC-Server-x86_64.AppImage.sha256
```

Check the fingerprint against the published value before trusting the signature. A valid
signature from an unknown key is not sufficient.

## 4. Rotation

Plan a key rotation before expiration. Generate a new key, upload/publish its public key,
update the `GPG_PRIVATE_KEY`/`GPG_PASSPHRASE` secrets, and sign new releases with it. Keep
the old public key for verifying older releases during a transition period. Update the
runbook/release notes with the new fingerprint and transition dates.

## 5. Revocation/compromise

If the private key or passphrase is compromised: revoke the key with the offline revocation
certificate, publish the revocation, remove/rotate the GitHub secrets, re-sign or re-release
affected artifacts if possible, and notify verifiers/users. Publish the revocation and the
new key fingerprint. Treat artifacts signed with the compromised key as untrusted.

## 6. Troubleshooting

- Import fails: ensure the secret key is armored and complete; do not paste a public key.
- Signing fails on the passphrase: use `--pinentry-mode loopback --passphrase-fd 0` or the
  workflow's environment; avoid putting the passphrase on a command line visible in process
  lists where possible.
- Multiple keys: select the release key explicitly (`--local-user <fingerprint>`) and verify
  the fingerprint after import.
- Expiration: extend/rotate before expiry; an expired key cannot sign new releases.
- CI cannot find the key: check the environment/scoping of the secrets and that the release
  job has access to the environment.

## 7. Keyless option (supplement, not a replacement)

GitHub artifact attestation (`actions/attest-build-provenance`) and SHA-256 checksums provide
build provenance/integrity, but they do not replace a long-lived release key for
verifiers who need a stable signing identity. If keyless signing is adopted, document the
trust chain and keep checksums; do not present attestation as a substitute for GPG without
a deliberate decision.