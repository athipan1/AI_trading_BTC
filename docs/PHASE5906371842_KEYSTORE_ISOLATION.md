# Phase 5.9.0.6.3.7.18.4.2 — Cross-UID synthetic Keystore verification

Gateway 0.5-prototype and BTC Security Probe 0.5-prototype are two release
applications with different application IDs and no sharedUserId, network
permission, service, receiver or provider. Both have only a launcher activity.
The probe is independent of the live trading engine. All keys in this challenge
are newly scoped synthetic aliases; the prior Gateway vault is untouched.
Neither app accepts API keys or has trading authority.

## Build and signing

CI builds both unsigned release APKs, runs both modules' unit tests, inspects
permissions, debuggability, merged manifest components and shared UID, and
verifies actual package/version and challenge DEX markers. One versioned
artifact contains both APKs, apk.sha256, role-specific provenance files, and
inspection reports. Check the final main run and artifact ZIP checksum, extract
into a new directory, verify apk.sha256 and both provenance records, and check
actual package/version with aapt. The GitHub PR artifact is not the main
artifact.

Sign Gateway with the existing prototype signing key and verify the certificate
matches the installed 0.4 APK. Do not uninstall or generate a replacement key.
For the new Probe package use a separate local synthetic-probe signing key
(never a production or Gateway key); create it only if it does not exist and
retain it for updates. Never share keystore files or passwords. Verify both APK
signatures, confirm different certificate SHA-256 digests, then install Gateway
as an update and Probe as a new app. Stop if the expected package, version,
signature, or UID evidence differs. Do not enable root or relax permissions.

## Paired device procedure

1. Open Gateway and Probe, record package/role and UIDs, and retain the existing
   Termux namespace evidence. Both must show the 0.5 prototype and different
   UIDs from each other and from Termux.
2. Each must show Owner alias round trip PASS and Same alias round trip PASS.
   Each creates its own exclusive sentinel and a local AES-GCM key with the same
   shared alias string. A peer exclusive alias lookup through the ordinary
   AndroidKeyStore API must report NOT_VISIBLE in both directions.
   Once both keys exist, reopen Gateway and then Probe for fresh observations.
3. Copy only the exact displayed BTC-KS5:G: or BTC-KS5:P: synthetic token (130
   characters) from the sender, paste it in the opposite app and tap Verify.
   No key is exported: the token contains a random 12-byte IV and authenticated
   ciphertext of a random 32-byte canary plus its tag. Role is bound by AAD.
   No automatic clipboard access, intent payload, file transfer or network is
   implemented. The paste-only input accepts a complete token for the opposite role or an empty field;
   do not paste credentials. Input is cleared and view-state saving disabled.
4. Match the entire Received SHA-256 to the exact source SHA-256 displayed on
   the sender before accepting AUTH_TAG_REJECTED. Source must have passed its
   local decryption. Verification also rechecks both local round trips and peer
   exclusive alias absence without creating any keys. Repeat in the opposite
   direction with the other token.
   Do not rotate/recreate keys or reopen an app between recording its token and
   comparing its source fingerprint; if it regenerates a token, repeat that
   direction with the fresh token. A malformed token, own-role token, missing
   alias, mismatched fingerprint, generic error, or incomplete evidence is
   UNVERIFIED; DECRYPTED_UNEXPECTED or VISIBLE_UNEXPECTED is a failure.
5. Record paired reports. Re-run the native namespace diagnostic if needed.
   Clear synthetic tokens from clipboard using device UI when finished.

## Limits and acceptance

The experiment tests ordinary app-scoped alias lookup and inability to decrypt
the exact peer ciphertext using the same-named local synthetic key. Distinct
UIDs and certificates, both local controls, peer alias absence after both
owners exist, and matching source/receiver fingerprints are essential. A tag
failure on arbitrary bytes is not evidence. This is not a privileged Keystore
namespace API test, hardware attestation, malicious OS defense, live credential
containment proof, or authenticated production transport. No test key is
granted to the other UID and no real credential is used. The UI deliberately
keeps Cross-UID Keystore and Independent UID UNVERIFIED until manual review.
ObserverPolicy remains unchanged; Deployment BLOCKED. No trading, restart,
research or runtime changes are authorized by this slice.
