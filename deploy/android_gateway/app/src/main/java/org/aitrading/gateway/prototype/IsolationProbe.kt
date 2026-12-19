package org.aitrading.gateway.prototype

import android.system.ErrnoException
import android.system.Os
import android.system.OsConstants

internal enum class ProbeResult { DENIED, OPENED_UNEXPECTED, UNVERIFIED }

/** Fixed synthetic target only. No data is read even if opening unexpectedly succeeds. */
internal object IsolationProbe {
    private const val target = "/data/data/com.termux/files/home/.btc-gateway-isolation-canary"
    fun termuxCanary(): ProbeResult = try {
        val fd = Os.open(target, OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW or OsConstants.O_NONBLOCK, 0)
        Os.close(fd)
        ProbeResult.OPENED_UNEXPECTED
    } catch (e: ErrnoException) {
        if (e.errno == OsConstants.EACCES || e.errno == OsConstants.EPERM) {
            ProbeResult.DENIED
        } else {
            ProbeResult.UNVERIFIED
        }
    } catch (_: Exception) {
        ProbeResult.UNVERIFIED
    }
}
