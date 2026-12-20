# Gateway 0.14 owner transaction negative tests

The private service and owner self-test share the same endpoint and pure policy.
Android FIRST_CALL_TRANSACTION is 1. The production endpoint obtains caller UID from Binder, never from input.
The manual Gateway button exercises local onTransact dispatch with real Android Parcel objects and a synthetic report provider. It does not exercise kernel IPC or the actual service instance.
Foreign UID is a policy fixture only. FD payload tests combined payload/FD rejection; the JVM test independently checks the FD flag with zero size.
Each rejection must leave the reply empty and never invoke the report provider. A subsequent valid request must succeed.
Run with synthetic Binder stopped. Capture all results, then repeat the Probe private binding denial from 0.13.
No manifest changes, permissions, trust grants or trading. Termux transport remains unverified.
Android references: https://developer.android.com/reference/android/os/Binder and https://developer.android.com/reference/android/os/Parcel
