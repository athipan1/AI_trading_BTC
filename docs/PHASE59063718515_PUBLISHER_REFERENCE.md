# Gateway 0.12 — independent reference and transport feasibility

Upstream source: https://github.com/termux/termux-app/blob/master/termux-shared/src/main/java/com/termux/shared/termux/TermuxConstants.java
Retrieved blob: 534936ffcab7d6b36fb12f847ff6fdaf43ac69a6.
The Play reference matches the observed device fingerprint. This is not independent verification of the current Play publisher signing authority or proof of possession.
The upstream announcement https://github.com/termux/termux-app/discussions/4000 distinguishes the Play release maintainers from the core team.
The GitHub public test key is not a trust anchor.

Android supported component binding: https://developer.android.com/develop/background-work/services/bound-services
Caller UID: https://developer.android.com/reference/android/os/Binder#getCallingUid()
A separate companion cannot establish Termux caller identity. No supported native Termux component binding path has been demonstrated. No hidden API, root, shell identity substitution or endpoint export is authorized.
Private diagnostic service and existing synthetic Probe gate remain unchanged.
Device negative reachability testing remains pending. Publisher trust, transport and Binder identity remain UNVERIFIED; deployment BLOCKED.
